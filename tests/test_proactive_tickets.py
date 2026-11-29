from types import SimpleNamespace

import pytest

from openai4s.proactive.models import (
    Assessment,
    GateResult,
    ProactiveError,
    SourceEvent,
)
from openai4s.proactive.policy import Gate, PolicyService
from openai4s.proactive.tickets import TicketService
from openai4s.store import Store

pytestmark = pytest.mark.integration


@pytest.fixture
def env(tmp_path):
    store = Store(tmp_path / "tickets.db")
    repo = store.proactive
    repo._clock_ms = lambda: 1000
    content = {
        "principals": [
            {"actor_id": "doctor-1", "strengths": ["explicit"], "projects": ["p1"]}
        ],
        "projects": [{"project_id": "p1", "department_ids": ["a", "b"]}],
        "source_rules": [],
        "mandate_templates": [],
        "auto_accept_rules": [],
        "quotas": {},
    }
    draft = repo.insert_policy_draft(1, content, "seed", "admin")
    policy = repo.activate_policy(draft["policy_version_id"])
    config = SimpleNamespace(
        enabled=True,
        mode="manual",
        doctor_request_enabled=True,
        max_assignment_turns=32,
        max_assignment_wall_time_s=1800,
    )
    source = repo.upsert_source(
        "doctor_request",
        "requests",
        {"allowed_projects": ["p1"]},
        enabled=True,
        mode="manual",
    )
    service = TicketService(
        repo,
        Gate(config, repo),
        PolicyService(repo, config),
        config=config,
        clock_ms=lambda: 1000,
    )
    yield repo, service, source, policy
    store.close()


def accepted_decision(repo, source, policy, external_id="doctor-1:r1"):
    body = {
        "request": "Aggregate cohort",
        "project_id": "p1",
        "root_frame_id": f"root-{external_id}",
        "desired_scope": {"project_id": "p1", "department_ids": ["a"]},
        "mandate_ack": True,
        "action": "doctor_request",
    }
    event = SourceEvent(
        external_id,
        body["root_frame_id"],
        "doctor_request",
        "Cohort report",
        body,
        [{"id": external_id, "kind": "doctor_request"}],
        1000,
        "doctor-1",
        "explicit",
    )
    created = repo.insert_intake(source["source_id"], [event], {}, external_id)
    evaluation = repo.claim_next_eval("owner", 1000)
    trigger = created["triggers"][0]
    scope = body["desired_scope"]
    gate_result = GateResult(
        True,
        "allowed",
        None,
        scope,
        "explicit",
        {
            "allowed_tools": ["his_query"],
            "allowed_sources": ["his"],
            "max_rows": 100,
            "max_turns": 8,
            "max_cells": 4,
            "max_runtime_s": 300,
        },
        policy["policy_version_id"],
    )
    assessment = Assessment("accept", 0.9, scope, (external_id,), gate_scope=scope)
    decision = repo.finish_eval(
        evaluation["eval_id"],
        gate_result,
        assessment,
        "accept",
        reason_code="allowed",
        decided_by="doctor-1",
    )
    return decision, trigger


def test_accept_is_idempotent_and_rechecks_actor_policy_and_hash(env):
    repo, service, source, policy = env
    decision, trigger = accepted_decision(repo, source, policy)
    args = (
        decision["decision_id"],
        policy["policy_version_id"],
        trigger["payload_sha256"],
        True,
    )
    with pytest.raises(ProactiveError) as caught:
        service.accept(*args, "stranger", "accept-1")
    assert caught.value.code == "unauthorized_actor"
    ticket = service.accept(*args, "doctor-1", "accept-1")
    repeated = service.accept(*args, "doctor-1", "accept-2")
    assert repeated["ticket_id"] == ticket["ticket_id"]
    assert repo._one("SELECT COUNT(*) AS n FROM proactive_mandates")["n"] == 1
    assert repo._one("SELECT COUNT(*) AS n FROM proactive_assignments")["n"] == 1
    assert repo._one("SELECT COUNT(*) AS n FROM proactive_effects")["n"] == 1
    with pytest.raises(ProactiveError) as caught:
        service.accept(
            decision["decision_id"],
            "pol-old",
            trigger["payload_sha256"],
            True,
            "doctor-1",
            "accept-3",
        )
    assert caught.value.code == "policy_version_conflict"
    with pytest.raises(ProactiveError) as caught:
        service.accept(
            decision["decision_id"],
            policy["policy_version_id"],
            "0" * 64,
            True,
            "doctor-1",
            "accept-4",
        )
    assert caught.value.code == "trigger_conflict"
    with pytest.raises(ProactiveError) as caught:
        service.accept(*args[:3], False, "doctor-1", "accept-5")
    assert caught.value.code == "mandate_ack_required"


def test_double_stop_and_resume_preserve_sequence_and_scope(env):
    repo, service, source, policy = env
    decision, trigger = accepted_decision(repo, source, policy)
    ticket = service.accept(
        decision["decision_id"],
        policy["policy_version_id"],
        trigger["payload_sha256"],
        True,
        "doctor-1",
        "accept-1",
    )
    stopped = service.stop(
        ticket["ticket_id"],
        ticket["revision"],
        "doctor requested",
        "stop-1",
        "doctor-1",
    )
    repeated = service.stop(
        ticket["ticket_id"], ticket["revision"], "duplicate", "stop-2", "doctor-1"
    )
    assert repeated["revision"] == stopped["revision"]
    assert repeated["phase"] == "stopped"
    with pytest.raises(ProactiveError) as caught:
        service.resume(
            ticket["ticket_id"],
            stopped["revision"],
            {
                "request": "Expand",
                "desired_scope": {"project_id": "p1", "department_ids": ["a", "b"]},
            },
            "doctor-1",
            "resume-wide",
        )
    assert caught.value.code == "scope_expansion"
    resumed = service.resume(
        ticket["ticket_id"], stopped["revision"], "Continue", "doctor-1", "resume-1"
    )
    assert resumed["assignment"]["ticket_seq"] == 2
    assert resumed["assignment"]["worker_slot"] == "human"
    assert len(repo.list_assignments(ticket["ticket_id"])) == 2
    saved_input = repo._one(
        "SELECT * FROM proactive_inputs WHERE input_id=?",
        (resumed["assignment"]["input_id"],),
    )
    assert saved_input["body_json"] == '{"request":"Continue"}'
    assert saved_input["status"] == "queued"
    repeated_resume = service.resume(
        ticket["ticket_id"], stopped["revision"], "Continue", "doctor-1", "resume-1"
    )
    assert (
        repeated_resume["assignment"]["assignment_id"]
        == resumed["assignment"]["assignment_id"]
    )


def test_auto_workers_never_consume_the_reserved_human_slot():
    from openai4s.proactive.assignments import WorkerSlotAllocator

    allocator = WorkerSlotAllocator(auto_slots=1, human_slots=1, queue_limit=0)
    automatic = allocator.acquire("auto", timeout_s=0)
    human = allocator.acquire("human", timeout_s=0)
    with pytest.raises(ProactiveError) as caught:
        allocator.acquire("auto", timeout_s=0)
    assert caught.value.code == "queue_full"
    automatic.release()
    human.release()
    assert allocator.snapshot()["human"]["used"] == 0


def test_assignment_finish_updates_phase_and_appends_caller_report(env):
    from openai4s.proactive.assignments import AssignmentService

    repo, tickets, source, policy = env
    decision, trigger = accepted_decision(repo, source, policy)
    ticket = tickets.accept(
        decision["decision_id"],
        policy["policy_version_id"],
        trigger["payload_sha256"],
        True,
        "doctor-1",
        "accept-report",
    )
    service = AssignmentService(repo)
    pending = repo.latest_assignment(ticket["ticket_id"])
    claimed = service.claim(pending["assignment_id"], "owner", "execution-1")
    ended = service.finish(
        claimed["assignment_id"],
        "waiting",
        turn_status="needs_human",
        report={"summary": "Approve the plan", "attention_kind": "plan"},
    )
    assert ended["ended_reason"] == "waiting"
    assert repo.get_ticket(ticket["ticket_id"])["phase"] == "waiting"
    report = repo.list_reports(ticket["ticket_id"])[0]
    assert report["kind"] == "waiting"
    assert report["summary"] == "Approve the plan"


def test_terminal_report_validation_rolls_back_assignment_and_ticket(env):
    from openai4s.proactive.assignments import AssignmentService

    repo, tickets, source, policy = env
    decision, trigger = accepted_decision(repo, source, policy)
    ticket = tickets.accept(
        decision["decision_id"],
        policy["policy_version_id"],
        trigger["payload_sha256"],
        True,
        "doctor-1",
        "accept-rollback",
    )
    service = AssignmentService(repo)
    pending = repo.latest_assignment(ticket["ticket_id"])
    claimed = service.claim(pending["assignment_id"], "owner", "execution-rollback")
    with pytest.raises(TypeError):
        service.finish(
            claimed["assignment_id"],
            "waiting",
            report={"summary": "Invalid", "detail": {"not-json": set()}},
        )
    assert repo.latest_assignment(ticket["ticket_id"])["status"] == "running"
    assert repo.get_ticket(ticket["ticket_id"])["phase"] == "executing"
    assert repo.list_reports(ticket["ticket_id"]) == []
