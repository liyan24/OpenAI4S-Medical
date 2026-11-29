import json
from types import SimpleNamespace

import pytest

from openai4s.host_dispatch import HostDispatcher
from openai4s.proactive.assignments import AssignmentService
from openai4s.proactive.engine import ProactiveEngine
from openai4s.proactive.evals import EvalService
from openai4s.proactive.executor import ProactiveExecutor
from openai4s.proactive.models import (
    Assessment,
    GateResult,
    Mandate,
    ProactiveError,
    SourceEvent,
)
from openai4s.proactive.policy import Gate
from openai4s.proactive.service import ProactiveService
from openai4s.server import proactive_routes
from openai4s.server.errors import GatewayError
from openai4s.store import Store

pytestmark = pytest.mark.integration


class FakeAssessor:
    def __init__(self):
        self.calls = 0

    def assess_detailed(self, trigger, gate, _policy):
        self.calls += 1
        evidence = json.loads(trigger["evidence_json"])
        return {
            "assessment": Assessment(
                "accept",
                1,
                gate.scope,
                (evidence[0]["id"],),
                gate_scope=gate.scope,
            ),
            "audit": {"provider": "fake", "model": "fake"},
        }


class Handler:
    def __init__(self, body, actor):
        self.body = body
        self.headers = {}
        self.responses = []
        self._team_identity = SimpleNamespace(
            user_id=actor, role="user", is_admin=False
        )

    def _body(self):
        return self.body

    def _json(self, payload, status=200):
        self.responses.append((status, payload))


@pytest.fixture
def env(tmp_path):
    store = Store(tmp_path / "followup.db")
    repo = store.proactive
    repo._clock_ms = lambda: 1000
    config = SimpleNamespace(
        enabled=True,
        mode="manual",
        doctor_request_enabled=True,
        max_assignment_turns=32,
        max_assignment_wall_time_s=1800,
    )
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
    policy = repo.activate_policy(
        repo.insert_policy_draft(1, content, "seed", "admin")["policy_version_id"]
    )
    source = repo.upsert_source(
        "doctor_request",
        "requests",
        {"allowed_projects": ["p1"]},
        enabled=True,
        mode="manual",
    )
    root = store.new_frame(project_id="p1", name="Cohort report", status="ready")
    scope = {"project_id": "p1", "department_ids": ["a"]}
    event = SourceEvent(
        "doctor-1:initial",
        root,
        "doctor_request",
        "Cohort report",
        {
            "request": "Aggregate cohort",
            "project_id": "p1",
            "root_frame_id": root,
            "desired_scope": scope,
            "mandate_ack": True,
            "action": "doctor_request",
        },
        [{"id": "initial-evidence"}],
        1000,
        "doctor-1",
        "explicit",
    )
    repo.insert_intake(source["source_id"], [event], {}, "doctor-1:initial")
    evaluation = repo.claim_next_eval("setup", 1000)
    gate = GateResult(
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
    decision = repo.finish_eval(
        evaluation["eval_id"],
        gate,
        Assessment("accept", 1, scope, ("initial-evidence",), gate_scope=scope),
        "accept",
        reason_code="allowed",
    )
    mandate = Mandate(
        decision["decision_id"],
        policy["policy_version_id"],
        "doctor-1",
        "human",
        "accept-initial",
        "explicit",
        "p1",
        scope,
        ("his_query",),
        ("his",),
        100,
        8,
        4,
        300,
        require_plan=False,
    )
    ticket = repo.create_ticket_bundle(
        decision["decision_id"],
        mandate,
        root,
        "Cohort report",
        "doctor-1",
        "doctor-1",
    )
    assessor = FakeAssessor()
    evals = EvalService(repo, Gate(config, repo), assessor, owner_instance_id="test")
    engine = ProactiveEngine(config, services={"evals": evals}, repository=repo)
    service = ProactiveService(
        lambda: store,
        config,
        engine=engine,
        root_frame_factory=lambda title, project, actor: store.new_frame(
            parent_id=None, project_id=project, kind="turn", name=title, status="ready"
        ),
    )
    calls = []

    def run_message(root_frame_id, project_id, user_text, model=None, plan=False):
        calls.append((root_frame_id, project_id, user_text, plan))
        return {"status": "completed", "structured_completion": {"output": "waiting"}}

    executor = ProactiveExecutor(run_message, lambda: store, data_dir=tmp_path)
    yield SimpleNamespace(
        store=store,
        repo=repo,
        service=service,
        policy=policy,
        ticket=ticket,
        executor=executor,
        calls=calls,
        assessor=assessor,
    )
    engine.close()
    store.close()


def make_waiting(env):
    initial = env.repo.latest_assignment(env.ticket["ticket_id"])
    result = env.executor.run(initial["assignment_id"])
    assert result["ended_reason"] == "waiting"
    return env.repo.get_ticket(env.ticket["ticket_id"])


def test_open_waiting_followup_creates_one_human_assignment_and_replays(env):
    waiting = make_waiting(env)
    first = env.service.followup(
        waiting["ticket_id"], "Group by syndrome", "doctor-1", "followup-1"
    )
    assignment = first["assignment"]
    assert assignment["ticket_seq"] == 2
    assert assignment["worker_slot"] == "human"
    assert first["ticket"]["status"] == "open"
    assert first["ticket"]["phase"] == "queued"
    assert first["ticket"]["resume_count"] == 0
    saved_input = env.repo._one(
        "SELECT * FROM proactive_inputs WHERE input_id=?", (assignment["input_id"],)
    )
    assert saved_input["kind"] == "followup"
    assert saved_input["status"] == "queued"

    repeated = env.service.resume(
        waiting["ticket_id"],
        waiting["revision"],
        "Group by syndrome",
        "doctor-1",
        "followup-1",
    )
    assert repeated["assignment"]["assignment_id"] == assignment["assignment_id"]
    assert len(env.repo.list_assignments(waiting["ticket_id"])) == 2
    assert env.repo._one("SELECT COUNT(*) AS n FROM proactive_inputs")["n"] == 1
    assert (
        env.repo._one(
            "SELECT COUNT(*) AS n FROM proactive_effects WHERE kind='run_assignment'"
        )["n"]
        == 2
    )
    assert len(env.calls) == 1

    dispatcher = object.__new__(HostDispatcher)
    dispatcher._proactive_service = lambda: env.service
    dispatcher._proactive_actor = lambda: "doctor-1"
    host_replay = dispatcher._m_proactive_resume(
        {
            "ticket_id": waiting["ticket_id"],
            "expected_revision": waiting["revision"],
            "request": "Group by syndrome",
            "idempotency_key": "followup-1",
        }
    )
    assert host_replay["assignment"]["assignment_id"] == assignment["assignment_id"]

    handler = Handler(
        {
            "expected_revision": waiting["revision"],
            "request": "Group by syndrome",
            "idempotency_key": "followup-1",
        },
        "doctor-1",
    )
    runtime = SimpleNamespace(enabled=True, service=lambda: env.service)
    assert proactive_routes.handle(
        handler,
        "POST",
        f"/proactive/tickets/{waiting['ticket_id']}/resume",
        {},
        env.store,
        runtime,
    )
    assert handler.responses[-1][0] == 202
    assert (
        handler.responses[-1][1]["assignment"]["assignment_id"]
        == assignment["assignment_id"]
    )


def test_open_blocked_followup_is_accepted(env):
    initial = env.repo.latest_assignment(env.ticket["ticket_id"])
    claimed = AssignmentService(env.repo).claim(initial["assignment_id"], "owner")
    AssignmentService(env.repo).finish(
        claimed["assignment_id"], "blocked", report={"summary": "Recover HIS"}
    )
    ticket = env.repo.get_ticket(env.ticket["ticket_id"])
    assert ticket["phase"] == "blocked"
    result = env.service.followup(
        ticket["ticket_id"], "Retry with recovered HIS", "doctor-1", "followup-blocked"
    )
    assert result["assignment"]["worker_slot"] == "human"
    assert result["ticket"]["phase"] == "queued"


def test_executing_ticket_rejects_followup_without_input(env):
    initial = env.repo.latest_assignment(env.ticket["ticket_id"])
    env.repo.claim_assignment(initial["assignment_id"], "owner", "execution-1")
    with pytest.raises(ProactiveError) as caught:
        env.service.followup(
            env.ticket["ticket_id"], "Do not interrupt", "doctor-1", "followup-running"
        )
    assert caught.value.code == "state_conflict"
    assert len(env.repo.list_assignments(env.ticket["ticket_id"])) == 1
    assert env.repo._one("SELECT COUNT(*) AS n FROM proactive_inputs")["n"] == 0


def test_resume_route_maps_non_subscriber_to_403(env):
    waiting = make_waiting(env)
    handler = Handler(
        {
            "expected_revision": waiting["revision"],
            "request": "Not my ticket",
            "idempotency_key": "followup-stranger",
        },
        "stranger",
    )
    runtime = SimpleNamespace(enabled=True, service=lambda: env.service)
    with pytest.raises(GatewayError) as caught:
        proactive_routes.handle(
            handler,
            "POST",
            f"/proactive/tickets/{waiting['ticket_id']}/resume",
            {},
            env.store,
            runtime,
        )
    assert caught.value.code == 403
    assert caught.value.error_code == "unauthorized_actor"
    assert env.repo._one("SELECT COUNT(*) AS n FROM proactive_inputs")["n"] == 0


@pytest.mark.parametrize("ended", [False, True])
def test_scope_change_creates_new_eval_and_requires_accept_for_new_ticket(env, ended):
    waiting = make_waiting(env)
    if ended:
        old = env.service.stop(
            waiting["ticket_id"], waiting["revision"], "done", "doctor-1", "stop-scope"
        )["ticket"]
    else:
        old = waiting
    request = {
        "request": "Include the other department",
        "desired_scope": {"project_id": "p1", "department_ids": ["a", "b"]},
    }
    if ended:
        routed = env.service.resume(
            old["ticket_id"], old["revision"], request, "doctor-1", "scope-change-1"
        )
    else:
        routed = env.service.followup(
            old["ticket_id"], request, "doctor-1", "scope-change-1"
        )
    assert routed["error"] == "scope_expansion_requires_eval"
    assert routed["eval"]["kind"] == "accept"
    new_eval = env.repo.get_eval(routed["eval"]["eval_id"])
    old_eval = env.repo._one(
        "SELECT e.* FROM proactive_evals e JOIN proactive_decisions d "
        "ON d.eval_id=e.eval_id WHERE d.decision_id=?",
        (env.ticket["decision_id"],),
    )
    assert new_eval["eval_id"] != old_eval["eval_id"]
    new_trigger = env.repo._one(
        "SELECT * FROM proactive_triggers WHERE trigger_id=?",
        (new_eval["trigger_id"],),
    )
    assert new_trigger["strength_hint"] == "explicit"
    assert env.repo.get_ticket(old["ticket_id"])["revision"] == old["revision"]
    assert len(env.repo.list_assignments(old["ticket_id"])) == 1
    assert env.repo._one("SELECT COUNT(*) AS n FROM proactive_tickets")["n"] == 1
    assert env.repo._one("SELECT COUNT(*) AS n FROM proactive_evals")["n"] == 2
    assert env.assessor.calls == 1
    saved_input = env.repo._one(
        "SELECT * FROM proactive_inputs WHERE client_request_id='scope-change-1'"
    )
    assert saved_input["kind"] == ("resume" if ended else "followup")
    assert saved_input["assignment_id"] is None
    assert saved_input["rejection_code"] == "scope_expansion_requires_eval"

    if ended:
        replay = env.service.resume(
            old["ticket_id"], old["revision"], request, "doctor-1", "scope-change-1"
        )
    else:
        replay = env.service.followup(
            old["ticket_id"], request, "doctor-1", "scope-change-1"
        )
    assert replay == routed
    assert env.assessor.calls == 1
    assert env.repo._one("SELECT COUNT(*) AS n FROM proactive_evals")["n"] == 2
    with pytest.raises(ProactiveError) as caught:
        env.service.followup(
            old["ticket_id"],
            {"request": "different", "desired_scope": request["desired_scope"]},
            "doctor-1",
            "scope-change-1",
        )
    assert caught.value.code == "idempotency_conflict"

    accepted = env.service.accept(
        routed["eval"]["decision_id"],
        env.policy["policy_version_id"],
        new_trigger["payload_sha256"],
        True,
        "doctor-1",
        "accept-expanded-scope",
    )
    new_ticket = accepted["ticket"]
    assert new_ticket["ticket_id"] != old["ticket_id"]
    new_mandate = env.repo._one(
        "SELECT * FROM proactive_mandates WHERE mandate_id=?",
        (new_ticket["mandate_id"],),
    )
    assert json.loads(new_mandate["scope_json"]) == request["desired_scope"]
    assert env.repo._one("SELECT COUNT(*) AS n FROM proactive_tickets")["n"] == 2


def test_ended_resume_still_uses_original_ticket(env):
    stopped = env.service.stop(
        env.ticket["ticket_id"],
        env.ticket["revision"],
        "done",
        "doctor-1",
        "stop-resume",
    )["ticket"]
    resumed = env.service.resume(
        stopped["ticket_id"], stopped["revision"], "Continue", "doctor-1", "resume-1"
    )
    assert resumed["ticket"]["ticket_id"] == stopped["ticket_id"]
    assert resumed["ticket"]["resume_count"] == 1
    assert resumed["assignment"]["ticket_seq"] == 2
    assert resumed["assignment"]["worker_slot"] == "human"
    saved_input = env.repo._one(
        "SELECT * FROM proactive_inputs WHERE input_id=?",
        (resumed["assignment"]["input_id"],),
    )
    assert saved_input["kind"] == "resume"
