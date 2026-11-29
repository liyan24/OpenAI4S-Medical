"""Plan-approval bridge: a stock plan approval becomes the Ticket's Assignment."""

import json

import pytest

from openai4s.proactive.execution_context import current_proactive_execution
from openai4s.proactive.models import Assessment, GateResult, Mandate, SourceEvent
from openai4s.store import Store
from tests.test_proactive_executor import add_artifact, executor  # noqa: F401

pytestmark = pytest.mark.integration


@pytest.fixture
def env(tmp_path):
    store = Store(tmp_path / "executor.db")
    repo = store.proactive
    repo._clock_ms = lambda: 1000
    root = store.new_frame(project_id="p1", name="Cohort report", status="ready")
    scope = {"project_id": "p1", "department_ids": []}
    draft = repo.insert_policy_draft(1, {"projects": ["p1"]}, "seed", "admin")
    policy = repo.activate_policy(draft["policy_version_id"])
    source = repo.upsert_source(
        "doctor_request", "requests", {}, enabled=True, mode="manual"
    )
    event = SourceEvent(
        "doctor-1:one",
        root,
        "doctor_request",
        "Cohort report",
        {"project_id": "p1", "root_frame_id": root, "request": "Aggregate cohort"},
        [{"id": "evidence-1"}],
        1000,
        "doctor-1",
        "explicit",
    )
    repo.insert_intake(source["source_id"], [event], {}, "doctor-1:one")
    evaluation = repo.claim_next_eval("setup", 1000)
    gate = GateResult(
        True, "allowed", None, scope, "explicit", {}, policy["policy_version_id"]
    )
    assessment = Assessment("accept", 1, scope, ("evidence-1",), gate_scope=scope)
    decision = repo.finish_eval(
        evaluation["eval_id"], gate, assessment, "accept", reason_code="ok"
    )

    def ticket(*, require_plan=False, efficacy=False):
        mandate = Mandate(
            decision["decision_id"],
            policy["policy_version_id"],
            "doctor-1",
            "human",
            "accept-one",
            "explicit",
            "p1",
            scope,
            ("his_query",),
            ("his",),
            100,
            8,
            4,
            300,
            require_plan=require_plan,
        )
        return repo.create_ticket_bundle(
            decision["decision_id"],
            mandate,
            root,
            "Cohort report",
            "doctor-1",
            "doctor-1",
        )

    yield store, root, ticket, tmp_path
    store.close()


def test_approval_turn_is_claimed_as_the_tickets_human_assignment(env):
    store, root, make_ticket, tmp_path = env
    ticket = make_ticket(require_plan=True)
    assignment = store.proactive.latest_assignment(ticket["ticket_id"])

    def run_message(
        root_frame_id,
        project_id,
        user_text,
        model=None,
        plan=False,
        annos=None,
        explore=False,
        frozen_binding=None,
        task_mode=None,
    ):
        plan_row = store.create_plan(
            frame_id=root_frame_id,
            project_id=project_id,
            title="Approved cohort plan",
            rationale="aggregate",
            confidence="high",
            steps=[
                {
                    "id": "s1",
                    "title": "Aggregate",
                    "detail": "Count",
                    "deliverables": [],
                }
            ],
            status="executing",
        )
        return {
            "status": "completed",
            "frame_id": root_frame_id,
            "execution_id": "e1",
            "error": None,
            "plan_captured": True,
            "plan_id": plan_row["plan_id"],
        }

    first = executor(store, tmp_path, run_message).run(assignment["assignment_id"])
    assert first["ended_reason"] == "waiting"

    seen = []

    def execute():
        seen.append(current_proactive_execution())
        artifact = add_artifact(store, root, tmp_path)
        return {
            "status": "completed",
            "frame_id": root,
            "execution_id": "e2",
            "error": None,
            "structured_completion": {
                "output": "done",
                "artifact": artifact["version_id"],
            },
        }

    result = executor(store, tmp_path, run_message).run_plan_approval_if_ticket(
        root, execute
    )
    assert result == {
        "ticket_id": ticket["ticket_id"],
        "assignment_id": result["assignment_id"],
        "ended_reason": "ready",
    }
    assert seen and seen[0] is not None
    assert seen[0].worker_slot == "human"
    assert seen[0].ticket_id == ticket["ticket_id"]
    assert current_proactive_execution() is None
    latest = store.proactive.latest_assignment(ticket["ticket_id"])
    assert latest["worker_slot"] == "human"
    assert latest["assignment_id"] == result["assignment_id"]
    assert int(latest["ticket_seq"]) == 2
    manifest = json.loads(latest["artifact_manifest_json"])
    assert manifest["artifacts"][0]["filename"] == "aggregate.csv"
    assert store.proactive.get_ticket(ticket["ticket_id"])["phase"] == "ready"


def test_frame_without_a_proactive_ticket_falls_through(env):
    store, _root, _make_ticket, tmp_path = env
    called = []

    def execute():
        called.append(True)
        return {"status": "completed"}

    result = executor(
        store, tmp_path, lambda *a, **k: None
    ).run_plan_approval_if_ticket("frame-with-no-ticket", execute)
    assert result is None
    assert called == []


def test_failed_approval_execution_finishes_failed(env):
    store, root, make_ticket, tmp_path = env
    ticket = make_ticket(require_plan=True)
    assignment = store.proactive.latest_assignment(ticket["ticket_id"])

    def run_message(
        root_frame_id,
        project_id,
        user_text,
        model=None,
        plan=False,
        annos=None,
        explore=False,
        frozen_binding=None,
        task_mode=None,
    ):
        store.create_plan(
            frame_id=root_frame_id,
            project_id=project_id,
            title="Approved cohort plan",
            rationale="aggregate",
            confidence="high",
            steps=[
                {
                    "id": "s1",
                    "title": "Aggregate",
                    "detail": "Count",
                    "deliverables": [],
                }
            ],
            status="executing",
        )
        return {
            "status": "completed",
            "frame_id": root_frame_id,
            "execution_id": "e1",
            "error": None,
            "plan_captured": True,
        }

    first = executor(store, tmp_path, run_message).run(assignment["assignment_id"])
    assert first["ended_reason"] == "waiting"

    result = executor(store, tmp_path, run_message).run_plan_approval_if_ticket(
        root, lambda: {"status": "failed", "error": "provider unavailable"}
    )
    assert result["ended_reason"] == "failed"
    latest = store.proactive.latest_assignment(ticket["ticket_id"])
    assert latest["ended_reason"] == "failed"
    assert store.proactive.get_ticket(ticket["ticket_id"])["phase"] == "failed"
