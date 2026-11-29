import json
from types import SimpleNamespace

import pytest

from openai4s.proactive.effects import EffectExecutor
from openai4s.proactive.engine import ProactiveEngine
from openai4s.proactive.models import Assessment, GateResult, Mandate, SourceEvent
from openai4s.store import Store

pytestmark = pytest.mark.integration


def accepted_ticket(repo, source, policy):
    event = SourceEvent(
        "doctor-1:ticket",
        "root-ticket",
        "doctor_request",
        "Cohort",
        {"project_id": "p1", "root_frame_id": "root-ticket"},
        [{"id": "doctor-1:ticket"}],
        1000,
        "doctor-1",
        "explicit",
    )
    repo.insert_intake(source["source_id"], [event], {}, "ticket")
    evaluation = repo.claim_next_eval("setup", 1000)
    scope = {"project_id": "p1", "department_ids": []}
    gate = GateResult(
        True, "allowed", None, scope, "explicit", {}, policy["policy_version_id"]
    )
    assessment = Assessment(
        "accept", 1.0, scope, ("doctor-1:ticket",), gate_scope=scope
    )
    decision = repo.finish_eval(
        evaluation["eval_id"], gate, assessment, "accept", reason_code="ok"
    )
    mandate = Mandate(
        decision["decision_id"],
        policy["policy_version_id"],
        "doctor-1",
        "human",
        "accept-1",
        "explicit",
        "p1",
        scope,
        (),
        (),
        100,
        8,
        4,
        300,
    )
    return repo.create_ticket_bundle(
        decision["decision_id"],
        mandate,
        "root-ticket",
        "Cohort",
        "doctor-1",
        "doctor-1",
    )


def queued_eval(repo, source, external_id):
    event = SourceEvent(
        external_id,
        f"thread-{external_id}",
        "doctor_request",
        "Request",
        {"project_id": "p1"},
        [{"id": external_id}],
        1000,
        "doctor-1",
        "explicit",
    )
    created = repo.insert_intake(source["source_id"], [event], {}, external_id)
    evaluation = repo.claim_next_eval("old-owner", 1000)
    assert evaluation["eval_id"] == created["evals"][0]["eval_id"]
    return evaluation


def test_startup_recovery_reconciles_each_object_without_blind_replay(tmp_path):
    store = Store(tmp_path / "recovery.db")
    try:
        repo = store.proactive
        clock = {"now": 1000}
        repo._clock_ms = lambda: clock["now"]
        draft = repo.insert_policy_draft(1, {"projects": ["p1"]}, "seed", "admin")
        policy = repo.activate_policy(draft["policy_version_id"])
        source = repo.upsert_source(
            "doctor_request", "requests", {}, enabled=True, mode="manual"
        )
        repo.upsert_source(
            "literature_watch",
            "watch",
            {},
            enabled=True,
            mode="shadow",
            next_poll_at=500,
        )
        ticket = accepted_ticket(repo, source, policy)
        first_eval = queued_eval(repo, source, "eval-queued")
        second_eval = queued_eval(repo, source, "eval-unavailable")
        repo._conn.execute(
            "UPDATE proactive_evals SET assessment_attempts=3 WHERE eval_id=?",
            (second_eval["eval_id"],),
        )
        repo._conn.commit()
        assignment = repo.latest_assignment(ticket["ticket_id"])
        repo.claim_assignment(assignment["assignment_id"], "old-owner", "execution-old")
        projection = repo.enqueue_effect("emit_projection", "projection-old", {})
        claimed = repo.claim_due_effects(clock["now"], 10, "old-owner", 60_000)
        assert {row["kind"] for row in claimed} == {"run_assignment", "emit_projection"}
        calls = []
        effects = EffectExecutor(
            repo, owner_instance_id="new-owner", clock_ms=lambda: clock["now"]
        )
        effects.register(
            "emit_projection", lambda effect: calls.append(effect["effect_id"])
        )
        effects.register(
            "run_assignment", lambda effect: calls.append(effect["effect_id"])
        )
        config = SimpleNamespace(
            enabled=True, max_assessment_attempts=3, max_recovery_attempts=2
        )
        engine = ProactiveEngine(
            config,
            services={"effects": effects},
            repository=repo,
            owner_instance_id="new-owner",
            clock_ms=lambda: clock["now"],
        )
        clock["now"] = 2000
        counts = engine.recover()
        assert counts["evals_queued"] == 1
        assert counts["evals_unavailable"] == 1
        assert counts["assignments_interrupted"] == 1
        assert counts["effects_requeued"] == 2
        assert counts["effects_superseded"] == 1
        assert counts["assignments_recovered"] == 1
        assert counts["sources_due"] == 1
        assert repo.get_eval(first_eval["eval_id"])["status"] == "queued"
        assert repo.get_eval(second_eval["eval_id"])["status"] == "unavailable"
        assignments = repo.list_assignments(ticket["ticket_id"])
        assert len(assignments) == 2
        assert assignments[0]["ended_reason"] == "interrupted"
        assert assignments[1]["ticket_seq"] == 2
        assert assignments[1]["recovery_of"] == assignments[0]["assignment_id"]
        note = json.loads(assignments[1]["recovery_note"])
        assert note["old_assignment_id"] == assignments[0]["assignment_id"]
        old_effect = repo._one(
            "SELECT * FROM proactive_effects WHERE assignment_id=?",
            (assignments[0]["assignment_id"],),
        )
        assert old_effect["status"] == "done"
        receipt = repo._one(
            "SELECT * FROM proactive_outbox_receipts WHERE effect_id=?",
            (old_effect["effect_id"],),
        )
        assert receipt["outcome"] == "superseded"
        new_effect = repo._one(
            "SELECT * FROM proactive_effects WHERE assignment_id=?",
            (assignments[1]["assignment_id"],),
        )
        assert new_effect["status"] == "waiting"
        assert repo.get_effect(projection["effect_id"])["status"] == "waiting"
        assert repo.get_effect(projection["effect_id"])["uncertain"] == 1
        assert calls == []
        assert engine.recover()["assignments_recovered"] == 0
        assert len(repo.list_assignments(ticket["ticket_id"])) == 2
        assert engine.close()
    finally:
        store.close()
