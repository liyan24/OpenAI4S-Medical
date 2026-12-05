import sqlite3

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
from openai4s.storage.migrations import (
    SCHEMA_VERSION,
    applied_migrations,
    current_version,
)
from openai4s.store import QUERY_DENYLIST, Store

TABLES = {
    "proactive_sources",
    "proactive_threads",
    "proactive_triggers",
    "proactive_evals",
    "proactive_decisions",
    "proactive_mandates",
    "proactive_tickets",
    "proactive_assignments",
    "proactive_subscriptions",
    "proactive_inputs",
    "proactive_reports",
    "proactive_effects",
    "proactive_outbox_receipts",
    "proactive_policy_versions",
}
INDEXES = {
    "ix_proactive_sources_poll",
    "ix_proactive_sources_kind",
    "ix_proactive_threads_root",
    "ix_proactive_threads_ticket",
    "ix_proactive_triggers_thread",
    "ix_proactive_triggers_observed",
    "ux_proactive_eval_running_thread",
    "ix_proactive_evals_queue",
    "ix_proactive_evals_lease",
    "ix_proactive_decisions_kind",
    "ix_proactive_decisions_policy",
    "ix_proactive_mandates_policy",
    "ix_proactive_mandates_decision",
    "ix_proactive_tickets_status",
    "ix_proactive_tickets_root",
    "ix_proactive_tickets_project",
    "ux_proactive_assignment_live",
    "ix_proactive_assignments_queue",
    "ix_proactive_assignments_owner",
    "ux_proactive_subscription_live",
    "ix_proactive_subscription_route",
    "ix_proactive_inputs_ticket",
    "ix_proactive_inputs_queue",
    "ix_proactive_reports_ticket",
    "ix_proactive_reports_attention",
    "ix_proactive_reports_kind",
    "ix_proactive_effects_due",
    "ix_proactive_effects_lease",
    "ix_proactive_effects_ticket",
    "ix_proactive_outbox_effect",
    "ux_proactive_policy_active",
    "ix_proactive_policy_versions",
}


@pytest.fixture
def store(tmp_path):
    value = Store(tmp_path / "proactive.db")
    value.proactive._clock_ms = lambda: 1000
    yield value
    value.close()


@pytest.fixture
def repo(store):
    repo = store.proactive
    policy = repo.insert_policy_draft(1, {"rules": ["doctor_request"]}, "seed", "admin")
    repo.activate_policy(policy["policy_version_id"])
    return repo


def _source(repo, name="requests", mode="manual"):
    return repo.upsert_source(
        "doctor_request", name, {"project": "default"}, enabled=True, mode=mode
    )


def _event(external_id="request-1", title="Analyse cohort", thread="thread-1"):
    return SourceEvent(
        external_id,
        thread,
        "doctor_request",
        title,
        {"request": title},
        [{"kind": "request", "id": external_id}],
        10,
        "doctor-1",
        "explicit",
    )


def _accept_decision(repo, external_id="request-1"):
    source = _source(repo, name=f"source-{external_id}")
    intake = repo.insert_intake(
        source["source_id"], [_event(external_id)], {"seen": external_id}, external_id
    )
    evaluation = repo.claim_next_eval("daemon", 60_000)
    assert evaluation["eval_id"] == intake["evals"][0]["eval_id"]
    scope = {"project_id": "default", "department_ids": []}
    gate = GateResult(
        True,
        "allowed",
        "rule-1",
        scope,
        "explicit",
        {},
        evaluation["policy_version_id"],
    )
    assessment = Assessment("accept", 0.9, scope, ("evidence-1",), gate_scope=scope)
    return repo.finish_eval(
        evaluation["eval_id"],
        gate,
        assessment,
        "accept",
        reason_code="allowed",
        decided_by="doctor-1",
    )


def _ticket(repo, external_id="request-1"):
    decision = _accept_decision(repo, external_id)
    mandate = Mandate(
        decision["decision_id"],
        decision["policy_version_id"],
        "doctor-1",
        "human",
        f"approval-{external_id}",
        "explicit",
        "default",
        {"project_id": "default", "department_ids": []},
        ("his_query",),
        ("his",),
        100,
        8,
        4,
        300,
    )
    ticket = repo.create_ticket_bundle(
        decision["decision_id"],
        mandate,
        f"root-{external_id}",
        "Analyse cohort",
        "doctor-1",
        "doctor-1",
    )
    return ticket, mandate


def test_new_v36_store_has_all_proactive_objects_and_denylist(store):
    assert SCHEMA_VERSION == 39
    assert current_version(store._conn) == 39
    tables = {
        row[0]
        for row in store._conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table'"
        )
    }
    indexes = {
        row[0]
        for row in store._conn.execute(
            "SELECT name FROM sqlite_master WHERE type='index'"
        )
    }
    assert TABLES <= tables
    assert INDEXES <= indexes
    assert TABLES <= QUERY_DENYLIST
    assert len(TABLES) == 14
    migration = [
        item for item in applied_migrations(store._conn) if item["version"] == 36
    ]
    assert len(migration) == 1 and migration[0]["name"] == "proactive_work_orders"
    with pytest.raises(Exception):
        store.query("SELECT * FROM proactive_tickets")


def test_v35_to_v36_upgrade_installs_and_records_schema(tmp_path):
    path = tmp_path / "upgrade.db"
    store = Store(path)
    store.close()
    conn = sqlite3.connect(path)
    for table in (
        "proactive_outbox_receipts",
        "proactive_effects",
        "proactive_reports",
        "proactive_inputs",
        "proactive_subscriptions",
        "proactive_assignments",
        "proactive_tickets",
        "proactive_mandates",
        "proactive_decisions",
        "proactive_evals",
        "proactive_triggers",
        "proactive_threads",
        "proactive_policy_versions",
        "proactive_sources",
        "routing_graphs",
    ):
        conn.execute(f"DROP TABLE {table}")
    conn.execute("DELETE FROM schema_migrations WHERE version>=36")
    conn.execute("PRAGMA user_version=35")
    conn.commit()
    conn.close()

    upgraded = Store(path)
    try:
        assert current_version(upgraded._conn) == 39
        tables = {
            row[0]
            for row in upgraded._conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table'"
            )
        }
        assert TABLES <= tables
        assert (
            upgraded._conn.execute(
                "SELECT name FROM schema_migrations WHERE version=36"
            ).fetchone()[0]
            == "proactive_work_orders"
        )
    finally:
        upgraded.close()


def test_intake_is_idempotent_and_conflict_rolls_back_whole_batch(repo):
    source = _source(repo)
    first = repo.insert_intake(
        source["source_id"], [_event()], {"cursor": 1}, "batch-1"
    )
    repeated = repo.insert_intake(
        source["source_id"], [_event()], {"cursor": 1}, "batch-1"
    )
    assert repeated["triggers"][0]["trigger_id"] == first["triggers"][0]["trigger_id"]
    assert repeated["evals"] == []
    assert repo.get_source(source["source_id"])["cursor_revision"] == 2

    before = repo.get_source(source["source_id"])
    with pytest.raises(ProactiveError, match="idempotency_conflict"):
        repo.insert_intake(
            source["source_id"],
            [_event("request-2"), _event(title="changed")],
            {"cursor": 2},
            "batch-2",
        )
    after = repo.get_source(source["source_id"])
    assert after["cursor_revision"] == before["cursor_revision"]
    assert after["cursor_json"] == before["cursor_json"]
    assert repo._one("SELECT COUNT(*) AS n FROM proactive_triggers")["n"] == 1
    assert repo._one("SELECT COUNT(*) AS n FROM proactive_evals")["n"] == 1


def test_eval_claim_lease_requeue_and_finish(repo):
    source = _source(repo)
    created = repo.insert_intake(source["source_id"], [_event()], {}, "batch")
    running = repo.claim_next_eval("owner-a", 100)
    assert running["assessment_attempts"] == 1
    assert repo.claim_next_eval("owner-b", 100) is None
    assert repo.requeue_expired_evals(1099) == 0
    assert repo.requeue_expired_evals(1100) == 1
    reclaimed = repo.claim_next_eval("owner-b", 100)
    assert reclaimed["assessment_attempts"] == 2
    gate = GateResult(
        False, "disabled", None, {}, "inferred", {}, reclaimed["policy_version_id"]
    )
    decision = repo.finish_eval(
        reclaimed["eval_id"], gate, None, "ignore", reason_code="disabled"
    )
    assert decision["kind"] == "ignore"
    assert repo.get_eval(created["evals"][0]["eval_id"])["status"] == "decided"
    repeated = repo.finish_eval(
        reclaimed["eval_id"], gate, None, "stop", reason_code="late"
    )
    assert repeated["decision_id"] == decision["decision_id"]


def test_ticket_bundle_is_idempotent_and_assignment_has_one_live_row(repo):
    ticket, _ = _ticket(repo)
    decision_id = ticket["decision_id"]
    mandate = repo._one(
        "SELECT * FROM proactive_mandates WHERE decision_id=?", (decision_id,)
    )
    assert mandate["read_only"] == 1 and mandate["patient_export_allowed"] == 0
    again = repo.create_ticket_bundle(
        decision_id,
        _ticket_mandate(repo, decision_id),
        "root-other",
        "other",
        "doctor-1",
        "doctor-1",
    )
    assert again["ticket_id"] == ticket["ticket_id"]
    assert repo._one("SELECT COUNT(*) AS n FROM proactive_mandates")["n"] == 1
    assert repo._one("SELECT COUNT(*) AS n FROM proactive_assignments")["n"] == 1
    assert repo._one("SELECT COUNT(*) AS n FROM proactive_effects")["n"] == 1

    with pytest.raises(ProactiveError, match="live_assignment_exists"):
        repo.enqueue_assignment(ticket["ticket_id"], "human")
    first = repo.latest_assignment(ticket["ticket_id"])
    repo.claim_assignment(
        first["assignment_id"], "daemon", "execution-1", first["revision"]
    )
    repo.finish_assignment(
        first["assignment_id"], "running", "waiting", "awaiting_user", None
    )
    second = repo.enqueue_assignment(
        ticket["ticket_id"], "human", recovery_of=first["assignment_id"]
    )
    assert second["ticket_seq"] == 2
    assert second["recovery_of"] == first["assignment_id"]
    assert len(repo.list_assignments(ticket["ticket_id"])) == 2


def _ticket_mandate(repo, decision_id):
    decision = repo.get_decision(decision_id)
    return Mandate(
        decision_id,
        decision["policy_version_id"],
        "doctor-1",
        "human",
        "other",
        "explicit",
        "default",
        {"project_id": "default", "department_ids": []},
        (),
        (),
        100,
        8,
        4,
        300,
    )


def test_report_idempotency_and_manifest_checked_attention_resolution(repo):
    ticket, _ = _ticket(repo)
    assignment = repo.latest_assignment(ticket["ticket_id"])
    manifest = {"artifacts": [{"version_id": "v1", "sha256": "abc"}]}
    report = repo.append_report(
        ticket["ticket_id"],
        1,
        "attention",
        "Confirm efficacy",
        "report-1",
        assignment_id=assignment["assignment_id"],
        attention_kind="efficacy",
        artifact_manifest=manifest,
        evidence=[{"ref": "cell-1"}],
    )
    assert (
        repo.append_report(
            ticket["ticket_id"],
            1,
            "attention",
            "Confirm efficacy",
            "report-1",
            assignment_id=assignment["assignment_id"],
            attention_kind="efficacy",
            artifact_manifest=manifest,
            evidence=[{"ref": "cell-1"}],
        )["report_id"]
        == report["report_id"]
    )
    digest = sha256_hex(canonical_json(manifest))
    with pytest.raises(ProactiveError, match="manifest_conflict"):
        repo.resolve_attention(report["report_id"], "0" * 64, "doctor-1")
    resolved = repo.resolve_attention(report["report_id"], digest, "doctor-1")
    assert resolved["attention_status"] == "resolved"
    assert repo.list_open_attentions(project_id="default") == []


def test_effect_claim_backoff_receipt_and_lease_recovery(repo):
    effect = repo.enqueue_effect(
        "emit_projection", "effect-1", {"value": 1}, max_attempts=3
    )
    claimed = repo.claim_due_effects(1000, 10, "owner-a", 100)
    assert [row["effect_id"] for row in claimed] == [effect["effect_id"]]
    failed = repo.fail_effect(
        effect["effect_id"], "projection", "temporary", True, 5000
    )
    assert failed["status"] == "waiting" and failed["next_attempt_at"] == 5000
    assert repo.claim_due_effects(4999, 10, "owner-a", 100) == []
    retry = repo.claim_due_effects(5000, 10, "owner-a", 100)[0]
    assert retry["attempt_count"] == 2
    assert repo.requeue_expired_effects(5099) == 0
    assert repo.requeue_expired_effects(5100) == 1
    reclaimed = repo.claim_due_effects(5100, 10, "owner-b", 100)[0]
    assert reclaimed["uncertain"] == 1 and reclaimed["attempt_count"] == 3
    done = repo.finish_effect_success(effect["effect_id"], "projection", {"ok": True})
    assert done["status"] == "done"
    receipts = repo._many(
        "SELECT * FROM proactive_outbox_receipts WHERE effect_id=? ORDER BY attempt_no",
        (effect["effect_id"],),
    )
    assert [row["outcome"] for row in receipts] == ["failed", "succeeded"]
    assert (
        repo.finish_effect_success(effect["effect_id"], "projection", {"ok": True})[
            "status"
        ]
        == "done"
    )


def test_policy_activation_retires_previous_active_version(repo):
    first = repo.get_active_policy()
    second = repo.insert_policy_draft(
        2, {"rules": ["his_increment"]}, "add HIS", "admin"
    )
    repo.activate_policy(second["policy_version_id"])
    active = repo.get_active_policy()
    assert active["policy_version_id"] == second["policy_version_id"]
    assert active["supersedes_id"] == first["policy_version_id"]
    assert (
        repo._one(
            "SELECT status FROM proactive_policy_versions WHERE policy_version_id=?",
            (first["policy_version_id"],),
        )["status"]
        == "retired"
    )
    assert (
        repo._one(
            "SELECT COUNT(*) AS n FROM proactive_policy_versions WHERE status='active'"
        )["n"]
        == 1
    )
    with pytest.raises(ProactiveError, match="policy_conflict"):
        repo.insert_policy_draft(2, {"rules": ["different"]}, "conflict", "admin")


def test_invalid_assessment_cannot_be_overridden_by_accept_decision(repo):
    source = _source(repo, name="invalid-assessment")
    created = repo.insert_intake(
        source["source_id"], [_event("invalid-assessment")], {}, "batch"
    )
    evaluation = repo.claim_next_eval("daemon", 100)
    scope = {"project_id": "default", "department_ids": []}
    gate = GateResult(
        True, "allowed", "rule", scope, "explicit", {}, evaluation["policy_version_id"]
    )
    invalid = Assessment("accept", 0.9, scope, (), gate_scope=scope)
    assert invalid.recommendation.value == "unavailable"
    with pytest.raises(ProactiveError, match="assessment_not_accepted"):
        repo.finish_eval(
            evaluation["eval_id"], gate, invalid, "accept", reason_code="unsafe"
        )
    assert repo.get_eval(created["evals"][0]["eval_id"])["status"] == "running"
    decision = repo.finish_eval(
        evaluation["eval_id"],
        gate,
        invalid,
        "unavailable",
        reason_code="invalid_assessment",
    )
    assert decision["kind"] == "unavailable"
