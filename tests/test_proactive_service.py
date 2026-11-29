from types import SimpleNamespace

import pytest

from openai4s.proactive.models import (
    Assessment,
    GateResult,
    Mandate,
    ProactiveError,
    SourceEvent,
    canonical_json,
    sha256_hex,
)
from openai4s.proactive.service import ProactiveService
from openai4s.store import Store

pytestmark = pytest.mark.integration


def make_ticket(repo, policy, actor, project, suffix):
    source = repo.upsert_source(
        "doctor_request",
        f"requests-{suffix}",
        {"allowed_projects": [project]},
        enabled=True,
        mode="manual",
    )
    external_id = f"{actor}:{suffix}"
    root = f"root-{suffix}"
    scope = {"project_id": project, "department_ids": []}
    event = SourceEvent(
        external_id,
        root,
        "doctor_request",
        f"Report {suffix}",
        {"project_id": project, "root_frame_id": root},
        [{"id": external_id}],
        1000,
        actor,
        "explicit",
    )
    created = repo.insert_intake(source["source_id"], [event], {}, suffix)
    evaluation = repo.claim_next_eval("setup", 1000)
    gate = GateResult(
        True, "allowed", None, scope, "explicit", {}, policy["policy_version_id"]
    )
    assessment = Assessment("accept", 1.0, scope, (external_id,), gate_scope=scope)
    decision = repo.finish_eval(
        evaluation["eval_id"], gate, assessment, "accept", reason_code="ok"
    )
    mandate = Mandate(
        decision["decision_id"],
        policy["policy_version_id"],
        actor,
        "human",
        f"accept-{suffix}",
        "explicit",
        project,
        scope,
        (),
        (),
        100,
        8,
        4,
        300,
    )
    ticket = repo.create_ticket_bundle(
        decision["decision_id"], mandate, root, f"Report {suffix}", actor, actor
    )
    return ticket, created["triggers"][0]


def test_status_filters_tickets_suggestions_and_attentions_by_caller_scope(tmp_path):
    store = Store(tmp_path / "service.db")
    try:
        repo = store.proactive
        repo._clock_ms = lambda: 1000
        draft = repo.insert_policy_draft(1, {"projects": ["p1", "p2"]}, "seed", "admin")
        policy = repo.activate_policy(draft["policy_version_id"])
        first, _ = make_ticket(repo, policy, "doctor-1", "p1", "one")
        second, _ = make_ticket(repo, policy, "doctor-2", "p2", "two")
        manifest = {"artifacts": [{"version_id": "v1"}]}
        first_attention = repo.append_report(
            first["ticket_id"],
            1,
            "attention",
            "Confirm first",
            "attention-1",
            attention_kind="efficacy",
            artifact_manifest=manifest,
        )
        repo.append_report(
            second["ticket_id"],
            1,
            "attention",
            "Confirm second",
            "attention-2",
            attention_kind="efficacy",
            artifact_manifest=manifest,
        )
        service = ProactiveService(lambda: store, SimpleNamespace(enabled=True))
        result = service.status({"actor_id": "doctor-1", "allowed_projects": ["p1"]})
        assert [row["ticket_id"] for row in result["tickets"]] == [first["ticket_id"]]
        assert [row["report_id"] for row in result["attentions"]] == [
            first_attention["report_id"]
        ]
        assert result["policy_version"] == policy["policy_version_id"]
        own = service.status("doctor-1")
        assert [row["ticket_id"] for row in own["tickets"]] == [first["ticket_id"]]
        with pytest.raises(ProactiveError) as caught:
            service.resolve_attention(
                repo.list_reports(second["ticket_id"])[0]["report_id"],
                sha256_hex(canonical_json(manifest)),
                "confirm",
                "ok",
                {"actor_id": "doctor-1", "allowed_projects": ["p1"]},
                "resolve-x",
            )
        assert caught.value.code == "scope_denied"
    finally:
        store.close()


def test_default_off_service_does_not_create_or_use_engine(tmp_path):
    store = Store(tmp_path / "disabled.db")
    try:

        class ForbiddenEngine:
            def submit(self, command):
                raise AssertionError("disabled service created an Engine command")

        service = ProactiveService(
            lambda: store, SimpleNamespace(enabled=False), engine=ForbiddenEngine()
        )
        assert service._engine is None
        result = service.status({"actor_id": "doctor-1", "allowed_projects": []})
        assert result == {
            "tickets": [],
            "suggestions": [],
            "attentions": [],
            "next_cursor": None,
            "policy_version": None,
        }
    finally:
        store.close()


def test_each_status_call_resolves_the_current_store_generation(tmp_path):
    path = tmp_path / "generations.db"
    current = Store(path)
    service = ProactiveService(lambda: current, SimpleNamespace(enabled=True))
    try:
        assert service.status("doctor-1")["tickets"] == []
        current.close()
        current = Store(path)
        current.proactive._clock_ms = lambda: 1000
        draft = current.proactive.insert_policy_draft(
            1, {"projects": ["p1"]}, "seed", "admin"
        )
        policy = current.proactive.activate_policy(draft["policy_version_id"])
        ticket, _ = make_ticket(current.proactive, policy, "doctor-1", "p1", "new")
        result = service.status("doctor-1")
        assert [row["ticket_id"] for row in result["tickets"]] == [ticket["ticket_id"]]
    finally:
        current.close()


def test_shadow_suggestions_are_filtered_by_actor_and_project(tmp_path):
    store = Store(tmp_path / "suggestions.db")
    try:
        repo = store.proactive
        repo._clock_ms = lambda: 1000
        draft = repo.insert_policy_draft(1, {"projects": ["p1", "p2"]}, "seed", "admin")
        policy = repo.activate_policy(draft["policy_version_id"])
        for actor, project in (("doctor-1", "p1"), ("doctor-2", "p2")):
            source = repo.upsert_source(
                "doctor_request", f"shadow-{project}", {}, enabled=True, mode="shadow"
            )
            external_id = f"{actor}:suggestion"
            scope = {"project_id": project, "department_ids": []}
            event = SourceEvent(
                external_id,
                f"thread-{project}",
                "doctor_request",
                "Suggestion",
                {"project_id": project},
                [{"id": external_id}],
                1000,
                actor,
                "explicit",
            )
            repo.insert_intake(source["source_id"], [event], {}, external_id)
            evaluation = repo.claim_next_eval("setup", 1000)
            gate = GateResult(
                True,
                "allowed",
                None,
                scope,
                "explicit",
                {},
                policy["policy_version_id"],
            )
            assessment = Assessment(
                "accept", 1, scope, (external_id,), gate_scope=scope
            )
            repo.finish_eval(
                evaluation["eval_id"], gate, assessment, "accept", reason_code="ok"
            )
        service = ProactiveService(lambda: store, SimpleNamespace(enabled=True))
        result = service.status({"actor_id": "doctor-1", "allowed_projects": ["p1"]})
        assert len(result["suggestions"]) == 1
        decision = result["suggestions"][0]
        evaluation = repo._one(
            "SELECT * FROM proactive_evals WHERE eval_id=?", (decision["eval_id"],)
        )
        trigger = repo._one(
            "SELECT * FROM proactive_triggers WHERE trigger_id=?",
            (evaluation["trigger_id"],),
        )
        assert trigger["actor_id"] == "doctor-1"
    finally:
        store.close()


def test_engine_write_executes_the_service_bound_to_the_current_store(tmp_path):
    from openai4s.proactive.engine import ProactiveEngine

    store = Store(tmp_path / "engine-service.db")
    engine = ProactiveEngine(SimpleNamespace(enabled=True))
    try:
        repo = store.proactive
        repo._clock_ms = lambda: 1000
        draft = repo.insert_policy_draft(1, {"projects": ["p1"]}, "seed", "admin")
        policy = repo.activate_policy(draft["policy_version_id"])
        ticket, _ = make_ticket(repo, policy, "doctor-1", "p1", "engine")
        service = ProactiveService(
            lambda: store, SimpleNamespace(enabled=True), engine=engine
        )
        result = service.stop(
            ticket["ticket_id"], ticket["revision"], "done", "doctor-1", "stop-engine"
        )
        assert result["ticket"]["phase"] == "stopped"
        assert engine.running
        assert engine.close()
    finally:
        engine.close()
        store.close()
