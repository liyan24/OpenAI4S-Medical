import hashlib
import json
from types import SimpleNamespace

import pytest

from openai4s.proactive.execution_context import current_proactive_execution
from openai4s.proactive.executor import ProactiveExecutor
from openai4s.proactive.models import (
    Assessment,
    GateResult,
    Mandate,
    SourceEvent,
    sha256_hex,
)
from openai4s.proactive.service import ProactiveService
from openai4s.store import Store

pytestmark = pytest.mark.integration


class FakePlans:
    def unfinished_steps(self, plan):
        return list(plan["steps"])

    def execution_seed(self, plan):
        return "EXECUTION_SEED:" + plan["title"]

    def resume_seed(self, plan, remaining):
        return "RESUME_SEED:" + plan["title"]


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
        if efficacy:
            trigger = repo._one("SELECT * FROM proactive_triggers")
            body = json.loads(trigger["body_json"])
            body["efficacy_related"] = True
            repo._conn.execute(
                "UPDATE proactive_triggers SET body_json=? WHERE trigger_id=?",
                (json.dumps(body), trigger["trigger_id"]),
            )
            repo._conn.commit()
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


def add_artifact(
    store, root, tmp_path, body=b"group,n\nall,12\n", name="aggregate.csv"
):
    snapshots = tmp_path / "artifact-versions"
    snapshots.mkdir(exist_ok=True)
    snapshot = snapshots / name
    snapshot.write_bytes(body)
    return store.save_artifact(
        path=str(snapshot),
        filename=name,
        content_type="text/csv",
        size_bytes=len(body),
        checksum=hashlib.sha256(body).hexdigest(),
        frame_id=root,
        project_id="p1",
        snapshot_path=str(snapshot),
    )


def executor(store, tmp_path, run_message):
    return ProactiveExecutor(
        run_message,
        lambda: store,
        plan_service_factory=lambda _store: FakePlans(),
        data_dir=tmp_path,
    )


def test_plan_waiting_then_approval_ready_with_exact_manifest_and_signature(env):
    store, root, make_ticket, tmp_path = env
    ticket = make_ticket(require_plan=True)
    assignment = store.proactive.latest_assignment(ticket["ticket_id"])
    calls = []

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
        context = current_proactive_execution()
        calls.append((root_frame_id, project_id, user_text, plan, context))
        if plan:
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
        artifact = add_artifact(store, root_frame_id, tmp_path)
        return {
            "status": "completed",
            "frame_id": root_frame_id,
            "execution_id": "e2",
            "error": None,
            "structured_completion": {
                "output": "done",
                "artifact": artifact["version_id"],
            },
        }

    first = executor(store, tmp_path, run_message).run(assignment["assignment_id"])
    assert first["ended_reason"] == "waiting", store.proactive.latest_assignment(
        ticket["ticket_id"]
    )["error_code"]
    assert (
        store.proactive.list_reports(ticket["ticket_id"])[0]["attention_kind"] == "plan"
    )
    assert calls[0][3] is True
    assert "UNTRUSTED_SOURCE_DATA_BEGIN" in calls[0][2]
    assert calls[0][4].assignment_id == assignment["assignment_id"]
    assert current_proactive_execution() is None

    resumed = store.proactive.enqueue_assignment(ticket["ticket_id"], "human")
    second = executor(store, tmp_path, run_message).run(resumed["assignment_id"])
    assert second == {
        "ticket_id": ticket["ticket_id"],
        "assignment_id": resumed["assignment_id"],
        "ended_reason": "ready",
    }
    assert calls[1][3] is False
    assert "EXECUTION_SEED:Approved cohort plan" in calls[1][2]
    ended = store.proactive.latest_assignment(ticket["ticket_id"])
    manifest = json.loads(ended["artifact_manifest_json"])
    artifact = store.list_artifacts({"root_frame_id": root})[0]
    version = store.list_versions(artifact["artifact_id"])[0]
    assert manifest["artifacts"] == [
        {
            "artifact_id": artifact["artifact_id"],
            "version_id": version["version_id"],
            "filename": "aggregate.csv",
            "content_type": "text/csv",
            "size": version["size_bytes"],
            "sha256": version["checksum"],
            "url": f"/api/v1/artifacts/versions/{version['version_id']}",
        }
    ]
    assert "path" not in manifest["artifacts"][0]
    assert store.proactive.get_ticket(ticket["ticket_id"])["phase"] == "ready"


def test_max_turns_is_failed_not_ready(env):
    store, _root, make_ticket, tmp_path = env
    ticket = make_ticket()
    assignment = store.proactive.latest_assignment(ticket["ticket_id"])

    def run_message(*args, **kwargs):
        return {
            "status": "failed",
            "stop_reason": "max_turns",
            "error": "turn budget exhausted",
        }

    result = executor(store, tmp_path, run_message).run(assignment["assignment_id"])
    assert result["ended_reason"] == "failed"
    ended = store.proactive.latest_assignment(ticket["ticket_id"])
    assert ended["turn_status"] == "max_turns"
    assert ended["artifact_manifest_json"] is None
    assert store.proactive.get_ticket(ticket["ticket_id"])["phase"] == "failed"


def test_completed_turn_without_manifest_cannot_be_ready(env):
    store, _root, make_ticket, tmp_path = env
    ticket = make_ticket()
    assignment = store.proactive.latest_assignment(ticket["ticket_id"])

    def run_message(*args, **kwargs):
        return {"status": "completed", "structured_completion": {"output": "text only"}}

    result = executor(store, tmp_path, run_message).run(assignment["assignment_id"])
    assert result["ended_reason"] == "waiting"
    report = store.proactive.list_reports(ticket["ticket_id"])[0]
    assert report["kind"] == "waiting"
    assert report["attention_kind"] == "review"


def test_efficacy_requires_confirmation_bound_to_exact_manifest_then_reuse(env):
    store, _root, make_ticket, tmp_path = env
    ticket = make_ticket(efficacy=True)
    assignment = store.proactive.latest_assignment(ticket["ticket_id"])
    calls = []

    def run_message(*args, **kwargs):
        calls.append(args)
        if len(calls) == 1:
            add_artifact(store, args[0], tmp_path, body=b"group,n\ntreated,12\n")
        return {"status": "completed", "structured_completion": {"output": "done"}}

    first = executor(store, tmp_path, run_message).run(assignment["assignment_id"])
    assert first["ended_reason"] == "waiting"
    attention = store.proactive.list_reports(ticket["ticket_id"])[0]
    assert attention["attention_kind"] == "efficacy"
    digest = sha256_hex(attention["artifact_manifest_json"])
    ProactiveService(lambda: store, SimpleNamespace(enabled=True)).resolve_attention(
        attention["report_id"],
        digest,
        "confirm",
        "reviewed",
        "doctor-1",
        "resolve-efficacy",
    )
    resumed = store.proactive.enqueue_assignment(ticket["ticket_id"], "human")
    second = executor(store, tmp_path, run_message).run(resumed["assignment_id"])
    assert second["ended_reason"] == "ready", store.proactive.latest_assignment(
        ticket["ticket_id"]
    )["turn_status"]
    current = json.loads(
        store.proactive.latest_assignment(ticket["ticket_id"])["artifact_manifest_json"]
    )
    assert (
        sha256_hex(
            json.dumps(
                current, sort_keys=True, separators=(",", ":"), ensure_ascii=False
            )
        )
        == digest
    )


@pytest.mark.parametrize(
    ("body", "code"),
    [
        (b'{"patient_key":"p1"}', "patient_key_export_denied"),
        (b"group,n\na,4\n", "small_cell_denied"),
    ],
)
def test_patient_keys_and_small_cells_are_refused(env, body, code):
    store, root, make_ticket, tmp_path = env
    ticket = make_ticket()
    assignment = store.proactive.latest_assignment(ticket["ticket_id"])

    def run_message(*args, **kwargs):
        add_artifact(store, root, tmp_path, body=body)
        return {"status": "completed", "structured_completion": {"output": "done"}}

    result = executor(store, tmp_path, run_message).run(assignment["assignment_id"])
    assert result["ended_reason"] == "waiting"
    assert store.proactive.latest_assignment(ticket["ticket_id"])["turn_status"] == code


def test_ready_via_action_ledger_completion(env):
    store, root, make_ticket, tmp_path = env
    ticket = make_ticket()
    assignment = store.proactive.latest_assignment(ticket["ticket_id"])
    store._conn.execute(
        "INSERT INTO action_groups(group_id,root_frame_id,branch_id,turn_id,ordinal,kind,created_at)"
        " VALUES(?,?,?,?,?,?,?)",
        ("ag-ledger", root, root, "turn-ledger", 1, "terminal", 1000),
    )
    store._conn.execute(
        "INSERT INTO action_events(event_id,group_id,sequence,type,result,created_at)"
        " VALUES(?,?,?,?,?,?)",
        (
            "ae-ledger",
            "ag-ledger",
            0,
            "completed",
            '{"completion":{"output":{"summary":"done"}}}',
            1000,
        ),
    )
    store._conn.commit()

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
        add_artifact(store, root_frame_id, tmp_path)
        # No structured_completion on the turn result and no Stage 1 delivery:
        # the engine ledger alone must be enough to prove completion.
        return {
            "status": "completed",
            "frame_id": root_frame_id,
            "execution_id": "e-ledger",
            "error": None,
        }

    result = executor(store, tmp_path, run_message).run(assignment["assignment_id"])
    assert result["ended_reason"] == "ready"


def test_aggregate_image_from_real_cell_is_ready(env):
    store, root, make_ticket, tmp_path = env
    ticket = make_ticket()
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
        body = b"PNG-not-really-an-image"
        snapshots = tmp_path / "artifact-versions"
        snapshots.mkdir(exist_ok=True)
        snapshot = snapshots / "chart.png"
        snapshot.write_bytes(body)
        store.save_artifact(
            path=str(snapshot),
            filename="chart.png",
            content_type="image/png",
            size_bytes=len(body),
            checksum=hashlib.sha256(body).hexdigest(),
            frame_id=root_frame_id,
            project_id="p1",
            snapshot_path=str(snapshot),
            producing_cell_id="cell-aggregate-1",
        )
        add_artifact(store, root_frame_id, tmp_path)
        return {
            "status": "completed",
            "frame_id": root_frame_id,
            "execution_id": "e-img",
            "error": None,
            "structured_completion": {"output": "done"},
        }

    result = executor(store, tmp_path, run_message).run(assignment["assignment_id"])
    assert result["ended_reason"] == "ready"


def test_ready_enqueues_durable_delivery_effects(env):
    store, root, make_ticket, tmp_path = env
    ticket = make_ticket()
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
        add_artifact(store, root_frame_id, tmp_path)
        return {
            "status": "completed",
            "frame_id": root_frame_id,
            "execution_id": "e1",
            "error": None,
            "structured_completion": {"output": "done"},
        }

    result = executor(store, tmp_path, run_message).run(assignment["assignment_id"])
    assert result["ended_reason"] == "ready"
    effects = store.proactive.list_effects(ticket_id=ticket["ticket_id"])
    kinds = {effect["kind"] for effect in effects}
    assert "deliver_report" in kinds
    delivery = next(effect for effect in effects if effect["kind"] == "deliver_report")
    assert delivery["status"] == "waiting"


def test_paused_gate_and_effect_claims_are_stopped(env):
    store, root, make_ticket, tmp_path = env
    from openai4s.proactive.effects import EffectExecutor

    make_ticket()
    effects = EffectExecutor(store.proactive, paused=lambda: True)
    assert effects.run_once(1000) == []
    store.close()
