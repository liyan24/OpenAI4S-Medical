"""SQLite persistence for proactive research work orders.

The constructor is passive. The numbered Store migration owns all DDL.
"""

from __future__ import annotations

import json
import sqlite3
import time
from contextlib import contextmanager
from dataclasses import asdict, is_dataclass
from enum import Enum
from typing import Any, Callable, Iterator, Mapping, Sequence

from openai4s.proactive.models import (
    Assessment,
    AssignmentStatus,
    DecisionKind,
    EffectKind,
    EndedReason,
    GateResult,
    Mandate,
    Mode,
    ProactiveError,
    ReportKind,
    SourceKind,
    TicketPhase,
    canonical_json,
    new_id,
    sha256_hex,
)
from openai4s.storage.migrations import apply_ddl_script

PROACTIVE_SCHEMA = """
CREATE TABLE proactive_sources (
    source_id            TEXT PRIMARY KEY,
    kind                 TEXT NOT NULL CHECK(kind IN (
                             'doctor_request','his_increment',
                             'literature_watch','data_quality')),
    name                 TEXT NOT NULL,
    enabled              INTEGER NOT NULL DEFAULT 0 CHECK(enabled IN (0,1)),
    mode                 TEXT NOT NULL DEFAULT 'shadow'
                         CHECK(mode IN ('shadow','manual','auto')),
    config_json          TEXT NOT NULL,
    config_sha256        TEXT NOT NULL,
    cursor_json          TEXT NOT NULL DEFAULT '{}',
    cursor_revision      INTEGER NOT NULL DEFAULT 0,
    next_poll_at         INTEGER,
    last_poll_at         INTEGER,
    last_success_at      INTEGER,
    last_error_code      TEXT,
    last_error_at        INTEGER,
    consecutive_errors   INTEGER NOT NULL DEFAULT 0,
    created_at           INTEGER NOT NULL,
    updated_at           INTEGER NOT NULL,
    UNIQUE(kind, name)
);
CREATE INDEX ix_proactive_sources_poll ON proactive_sources(enabled, next_poll_at);
CREATE INDEX ix_proactive_sources_kind ON proactive_sources(kind, enabled);

CREATE TABLE proactive_threads (
    thread_id            TEXT PRIMARY KEY,
    source_id            TEXT NOT NULL REFERENCES proactive_sources(source_id),
    external_key         TEXT NOT NULL,
    project_id           TEXT NOT NULL DEFAULT 'default',
    root_frame_id        TEXT,
    subject_json         TEXT NOT NULL DEFAULT '{}',
    next_trigger_seq     INTEGER NOT NULL DEFAULT 1,
    active_eval_id       TEXT,
    active_ticket_id     TEXT,
    revision             INTEGER NOT NULL DEFAULT 0,
    created_at           INTEGER NOT NULL,
    updated_at           INTEGER NOT NULL,
    UNIQUE(source_id, external_key)
);
CREATE INDEX ix_proactive_threads_root ON proactive_threads(root_frame_id, updated_at);
CREATE INDEX ix_proactive_threads_ticket ON proactive_threads(active_ticket_id);

CREATE TABLE proactive_triggers (
    trigger_id           TEXT PRIMARY KEY,
    source_id            TEXT NOT NULL REFERENCES proactive_sources(source_id),
    thread_id            TEXT NOT NULL REFERENCES proactive_threads(thread_id),
    thread_seq           INTEGER NOT NULL,
    idempotency_key      TEXT NOT NULL,
    payload_sha256       TEXT NOT NULL,
    kind                 TEXT NOT NULL,
    title                TEXT NOT NULL,
    body_json            TEXT NOT NULL,
    evidence_json        TEXT NOT NULL,
    observed_at          INTEGER NOT NULL,
    received_at          INTEGER NOT NULL,
    actor_id             TEXT,
    strength_hint        TEXT NOT NULL DEFAULT 'inferred'
                         CHECK(strength_hint IN ('explicit','inferred')),
    injection_status     TEXT NOT NULL
                         CHECK(injection_status IN ('clean','flagged','unavailable')),
    injection_reason     TEXT,
    screening_version    TEXT,
    created_at           INTEGER NOT NULL,
    UNIQUE(source_id, idempotency_key),
    UNIQUE(thread_id, thread_seq)
);
CREATE INDEX ix_proactive_triggers_thread ON proactive_triggers(thread_id, thread_seq);
CREATE INDEX ix_proactive_triggers_observed ON proactive_triggers(source_id, observed_at, trigger_id);

CREATE TABLE proactive_evals (
    eval_id              TEXT PRIMARY KEY,
    trigger_id           TEXT NOT NULL UNIQUE REFERENCES proactive_triggers(trigger_id),
    thread_id            TEXT NOT NULL REFERENCES proactive_threads(thread_id),
    thread_seq           INTEGER NOT NULL,
    status               TEXT NOT NULL
                         CHECK(status IN ('queued','running','decided','unavailable')),
    mode                 TEXT NOT NULL CHECK(mode IN ('shadow','manual','auto')),
    policy_version_id    TEXT NOT NULL,
    gate_json            TEXT,
    assessment_json      TEXT,
    assessment_status    TEXT NOT NULL DEFAULT 'pending'
                         CHECK(assessment_status IN (
                             'pending','not_required','running','done','unavailable')),
    assessor_provider    TEXT,
    assessor_model       TEXT,
    assessment_attempts  INTEGER NOT NULL DEFAULT 0,
    owner_instance_id    TEXT,
    lease_expires_at     INTEGER,
    error_code           TEXT,
    revision             INTEGER NOT NULL DEFAULT 0,
    queued_at            INTEGER NOT NULL,
    started_at           INTEGER,
    decided_at           INTEGER,
    created_at           INTEGER NOT NULL,
    updated_at           INTEGER NOT NULL,
    UNIQUE(thread_id, thread_seq)
);
CREATE UNIQUE INDEX ux_proactive_eval_running_thread ON proactive_evals(thread_id) WHERE status='running';
CREATE INDEX ix_proactive_evals_queue ON proactive_evals(status, queued_at, eval_id);
CREATE INDEX ix_proactive_evals_lease ON proactive_evals(status, lease_expires_at);

CREATE TABLE proactive_decisions (
    decision_id          TEXT PRIMARY KEY,
    eval_id              TEXT NOT NULL UNIQUE REFERENCES proactive_evals(eval_id),
    kind                 TEXT NOT NULL
                         CHECK(kind IN ('accept','stop','ignore','unavailable')),
    mode                 TEXT NOT NULL CHECK(mode IN ('shadow','manual','auto')),
    would_accept         INTEGER NOT NULL DEFAULT 0 CHECK(would_accept IN (0,1)),
    reason_code          TEXT NOT NULL,
    reason_json          TEXT NOT NULL,
    policy_version_id    TEXT NOT NULL,
    gate_sha256          TEXT,
    assessment_sha256    TEXT,
    decided_by           TEXT NOT NULL,
    created_at           INTEGER NOT NULL
);
CREATE INDEX ix_proactive_decisions_kind ON proactive_decisions(kind, mode, created_at);
CREATE INDEX ix_proactive_decisions_policy ON proactive_decisions(policy_version_id, created_at);

CREATE TABLE proactive_mandates (
    mandate_id           TEXT PRIMARY KEY,
    decision_id          TEXT NOT NULL REFERENCES proactive_decisions(decision_id),
    policy_version_id    TEXT NOT NULL,
    authorized_by        TEXT NOT NULL,
    authorization_kind   TEXT NOT NULL
                         CHECK(authorization_kind IN ('human','policy_rule')),
    authorization_ref    TEXT NOT NULL,
    strength             TEXT NOT NULL CHECK(strength IN ('explicit','inferred')),
    project_id           TEXT NOT NULL,
    scope_json           TEXT NOT NULL,
    allowed_tools_json   TEXT NOT NULL,
    allowed_sources_json TEXT NOT NULL,
    read_only            INTEGER NOT NULL DEFAULT 1 CHECK(read_only=1),
    patient_export_allowed INTEGER NOT NULL DEFAULT 0
                         CHECK(patient_export_allowed=0),
    efficacy_human_required INTEGER NOT NULL DEFAULT 1
                         CHECK(efficacy_human_required=1),
    aggregate_only       INTEGER NOT NULL DEFAULT 1 CHECK(aggregate_only IN (0,1)),
    small_cell_threshold INTEGER NOT NULL DEFAULT 5 CHECK(small_cell_threshold >= 5),
    max_rows             INTEGER NOT NULL CHECK(max_rows BETWEEN 1 AND 10000),
    max_turns            INTEGER NOT NULL CHECK(max_turns BETWEEN 1 AND 64),
    max_cells            INTEGER NOT NULL CHECK(max_cells BETWEEN 0 AND 256),
    max_runtime_s        INTEGER NOT NULL CHECK(max_runtime_s BETWEEN 1 AND 86400),
    require_plan         INTEGER NOT NULL DEFAULT 1 CHECK(require_plan IN (0,1)),
    require_result_review INTEGER NOT NULL DEFAULT 1
                         CHECK(require_result_review IN (0,1)),
    mandate_sha256       TEXT NOT NULL UNIQUE,
    created_at           INTEGER NOT NULL
);
CREATE INDEX ix_proactive_mandates_policy ON proactive_mandates(policy_version_id, created_at);
CREATE INDEX ix_proactive_mandates_decision ON proactive_mandates(decision_id);

CREATE TABLE proactive_tickets (
    ticket_id            TEXT PRIMARY KEY,
    decision_id          TEXT NOT NULL UNIQUE REFERENCES proactive_decisions(decision_id),
    mandate_id           TEXT NOT NULL REFERENCES proactive_mandates(mandate_id),
    thread_id            TEXT NOT NULL REFERENCES proactive_threads(thread_id),
    project_id           TEXT NOT NULL,
    root_frame_id        TEXT NOT NULL,
    title                TEXT NOT NULL,
    status               TEXT NOT NULL CHECK(status IN ('open','ended')),
    phase                TEXT NOT NULL CHECK(phase IN (
                             'queued','planning','awaiting_plan','executing',
                             'waiting','blocked','ready','stopped','failed','dropped')),
    end_reason           TEXT,
    current_assignment_id TEXT,
    revision             INTEGER NOT NULL DEFAULT 0,
    resume_count         INTEGER NOT NULL DEFAULT 0,
    policy_notice_version_id TEXT,
    created_by           TEXT NOT NULL,
    created_at           INTEGER NOT NULL,
    updated_at           INTEGER NOT NULL,
    ended_at             INTEGER
);
CREATE INDEX ix_proactive_tickets_status ON proactive_tickets(status, phase, updated_at);
CREATE INDEX ix_proactive_tickets_root ON proactive_tickets(root_frame_id, updated_at);
CREATE INDEX ix_proactive_tickets_project ON proactive_tickets(project_id, status, updated_at);

CREATE TABLE proactive_assignments (
    assignment_id        TEXT PRIMARY KEY,
    ticket_id            TEXT NOT NULL REFERENCES proactive_tickets(ticket_id),
    ticket_seq           INTEGER NOT NULL,
    recovery_of          TEXT REFERENCES proactive_assignments(assignment_id),
    input_id             TEXT,
    status               TEXT NOT NULL CHECK(status IN ('pending','running','ended')),
    ended_reason         TEXT CHECK(ended_reason IS NULL OR ended_reason IN (
                             'ready','waiting','blocked','failed','dropped',
                             'stopped','interrupted','superseded')),
    idempotency_key      TEXT NOT NULL UNIQUE,
    owner_instance_id    TEXT,
    execution_id         TEXT,
    worker_slot          TEXT CHECK(worker_slot IS NULL OR worker_slot IN ('auto','human')),
    recovery_note        TEXT,
    turn_status          TEXT,
    plan_id              TEXT,
    review_ref           TEXT,
    artifact_manifest_json TEXT,
    error_code           TEXT,
    revision             INTEGER NOT NULL DEFAULT 0,
    created_at           INTEGER NOT NULL,
    started_at           INTEGER,
    ended_at             INTEGER,
    updated_at           INTEGER NOT NULL,
    UNIQUE(ticket_id, ticket_seq)
);
CREATE UNIQUE INDEX ux_proactive_assignment_live ON proactive_assignments(ticket_id) WHERE status IN ('pending','running');
CREATE INDEX ix_proactive_assignments_queue ON proactive_assignments(status, created_at, assignment_id);
CREATE INDEX ix_proactive_assignments_owner ON proactive_assignments(owner_instance_id, status);

CREATE TABLE proactive_subscriptions (
    subscription_id      TEXT PRIMARY KEY,
    ticket_id            TEXT NOT NULL REFERENCES proactive_tickets(ticket_id),
    thread_id            TEXT NOT NULL REFERENCES proactive_threads(thread_id),
    root_frame_id        TEXT NOT NULL,
    subscriber_id        TEXT NOT NULL,
    project_id           TEXT NOT NULL,
    active               INTEGER NOT NULL DEFAULT 1 CHECK(active IN (0,1)),
    match_json           TEXT NOT NULL,
    created_at           INTEGER NOT NULL,
    revoked_at           INTEGER,
    revoked_by           TEXT
);
CREATE UNIQUE INDEX ux_proactive_subscription_live ON proactive_subscriptions(ticket_id) WHERE active=1;
CREATE INDEX ix_proactive_subscription_route ON proactive_subscriptions(root_frame_id, subscriber_id, active);

CREATE TABLE proactive_inputs (
    input_id             TEXT PRIMARY KEY,
    ticket_id            TEXT REFERENCES proactive_tickets(ticket_id),
    subscription_id      TEXT REFERENCES proactive_subscriptions(subscription_id),
    root_frame_id        TEXT NOT NULL,
    actor_id             TEXT NOT NULL,
    client_request_id    TEXT NOT NULL,
    kind                 TEXT NOT NULL CHECK(kind IN (
                             'followup','resume','stop','plan_approval',
                             'attention_resolution','policy_ack')),
    body_json            TEXT NOT NULL,
    scope_sha256         TEXT NOT NULL,
    priority             TEXT NOT NULL DEFAULT 'human' CHECK(priority='human'),
    status               TEXT NOT NULL CHECK(status IN (
                             'received','queued','consumed','rejected')),
    rejection_code       TEXT,
    assignment_id        TEXT,
    created_at           INTEGER NOT NULL,
    consumed_at          INTEGER,
    UNIQUE(actor_id, client_request_id)
);
CREATE INDEX ix_proactive_inputs_ticket ON proactive_inputs(ticket_id, status, created_at);
CREATE INDEX ix_proactive_inputs_queue ON proactive_inputs(status, priority, created_at);

CREATE TABLE proactive_reports (
    report_id            TEXT PRIMARY KEY,
    ticket_id            TEXT NOT NULL REFERENCES proactive_tickets(ticket_id),
    assignment_id        TEXT REFERENCES proactive_assignments(assignment_id),
    ticket_seq           INTEGER NOT NULL,
    kind                 TEXT NOT NULL CHECK(kind IN (
                             'progress','waiting','ready','blocked',
                             'failed','dropped','attention')),
    attention_kind       TEXT CHECK(attention_kind IS NULL OR attention_kind IN (
                             'plan','permission','review','efficacy',
                             'policy','recovery','source_error')),
    attention_status     TEXT CHECK(attention_status IS NULL OR
                             attention_status IN ('open','resolved')),
    summary              TEXT NOT NULL,
    detail_json          TEXT NOT NULL,
    artifact_manifest_json TEXT,
    evidence_json        TEXT NOT NULL,
    idempotency_key      TEXT NOT NULL UNIQUE,
    resolved_by          TEXT,
    resolved_at          INTEGER,
    created_at           INTEGER NOT NULL,
    UNIQUE(ticket_id, ticket_seq)
);
CREATE INDEX ix_proactive_reports_ticket ON proactive_reports(ticket_id, ticket_seq);
CREATE INDEX ix_proactive_reports_attention ON proactive_reports(attention_status, attention_kind, created_at);
CREATE INDEX ix_proactive_reports_kind ON proactive_reports(kind, created_at);

CREATE TABLE proactive_effects (
    effect_id            TEXT PRIMARY KEY,
    kind                 TEXT NOT NULL CHECK(kind IN (
                             'run_assignment','deliver_report','publish_attention',
                             'notify_policy','emit_projection')),
    idempotency_key      TEXT NOT NULL UNIQUE,
    ticket_id            TEXT,
    assignment_id        TEXT,
    payload_json         TEXT NOT NULL,
    payload_sha256       TEXT NOT NULL,
    status               TEXT NOT NULL CHECK(status IN (
                             'waiting','running','done','failed')),
    attempt_count        INTEGER NOT NULL DEFAULT 0,
    max_attempts         INTEGER NOT NULL DEFAULT 8,
    next_attempt_at      INTEGER NOT NULL,
    owner_instance_id    TEXT,
    lease_expires_at     INTEGER,
    last_error_code      TEXT,
    last_error_retryable INTEGER CHECK(last_error_retryable IS NULL OR
                             last_error_retryable IN (0,1)),
    uncertain            INTEGER NOT NULL DEFAULT 0 CHECK(uncertain IN (0,1)),
    revision             INTEGER NOT NULL DEFAULT 0,
    created_at           INTEGER NOT NULL,
    started_at           INTEGER,
    finished_at          INTEGER,
    updated_at           INTEGER NOT NULL
);
CREATE INDEX ix_proactive_effects_due ON proactive_effects(status, next_attempt_at, effect_id);
CREATE INDEX ix_proactive_effects_lease ON proactive_effects(status, lease_expires_at);
CREATE INDEX ix_proactive_effects_ticket ON proactive_effects(ticket_id, created_at);

CREATE TABLE proactive_outbox_receipts (
    receipt_id           TEXT PRIMARY KEY,
    effect_id            TEXT NOT NULL REFERENCES proactive_effects(effect_id),
    attempt_no           INTEGER NOT NULL,
    handler              TEXT NOT NULL,
    idempotency_key      TEXT NOT NULL,
    request_sha256       TEXT NOT NULL,
    outcome              TEXT NOT NULL CHECK(outcome IN (
                             'succeeded','failed','uncertain','superseded')),
    response_json        TEXT NOT NULL,
    external_receipt_json TEXT,
    started_at           INTEGER NOT NULL,
    finished_at          INTEGER NOT NULL,
    UNIQUE(effect_id, attempt_no),
    UNIQUE(handler, idempotency_key)
);
CREATE INDEX ix_proactive_outbox_effect ON proactive_outbox_receipts(effect_id, attempt_no);

CREATE TABLE proactive_policy_versions (
    policy_version_id    TEXT PRIMARY KEY,
    version              INTEGER NOT NULL UNIQUE,
    status               TEXT NOT NULL CHECK(status IN ('draft','active','retired')),
    content_json         TEXT NOT NULL,
    content_sha256       TEXT NOT NULL UNIQUE,
    supersedes_id        TEXT REFERENCES proactive_policy_versions(policy_version_id),
    change_summary       TEXT NOT NULL,
    created_by           TEXT NOT NULL,
    created_at           INTEGER NOT NULL,
    activated_at         INTEGER,
    retired_at           INTEGER
);
CREATE UNIQUE INDEX ux_proactive_policy_active ON proactive_policy_versions(status) WHERE status='active';
CREATE INDEX ix_proactive_policy_versions ON proactive_policy_versions(version, status);
"""


PROACTIVE_TABLES = frozenset(
    {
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
)


def create_proactive_schema(conn: sqlite3.Connection) -> None:
    existing = {
        row[0]
        for row in conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name LIKE 'proactive_%'"
        )
    }
    if PROACTIVE_TABLES <= existing:
        return
    apply_ddl_script(conn, PROACTIVE_SCHEMA)


def _now_ms() -> int:
    return int(time.time() * 1000)


def _text(value: Any, name: str) -> str:
    text = str(value or "").strip()
    if not text:
        raise ValueError(f"{name} must be non-empty")
    return text


def _json(value: Any) -> str:
    if is_dataclass(value):
        value = asdict(value)
    if isinstance(value, Enum):
        value = value.value
    return canonical_json(value)


def _row(row: sqlite3.Row | None) -> dict[str, Any] | None:
    return dict(row) if row is not None else None


def _limit(value: int, maximum: int = 200) -> int:
    if type(value) is not int or not 1 <= value <= maximum:
        raise ValueError(f"limit must be an integer in [1, {maximum}]")
    return value


class ProactiveRepository:
    def __init__(
        self,
        conn: sqlite3.Connection,
        lock: Any,
        clock_ms: Callable[[], int] = _now_ms,
    ) -> None:
        self._conn = conn
        self._lock = lock
        self._clock_ms = clock_ms

    @contextmanager
    def _transaction(self) -> Iterator[None]:
        if self._conn.in_transaction:
            raise ProactiveError(
                "transaction_active", "a transaction is already active"
            )
        self._conn.execute("BEGIN IMMEDIATE")
        try:
            yield
        except BaseException:
            self._conn.rollback()
            raise
        else:
            self._conn.commit()

    def _one(self, sql: str, params: Sequence[Any] = ()) -> dict[str, Any] | None:
        return _row(self._conn.execute(sql, tuple(params)).fetchone())

    def _many(self, sql: str, params: Sequence[Any] = ()) -> list[dict[str, Any]]:
        return [dict(row) for row in self._conn.execute(sql, tuple(params)).fetchall()]

    def _require(self, table: str, key: str, value: str) -> dict[str, Any]:
        row = self._one(f"SELECT * FROM {table} WHERE {key}=?", (value,))
        if row is None:
            raise ProactiveError("not_found", f"{table} row not found: {value}")
        return row

    def upsert_source(
        self,
        kind: SourceKind | str,
        name: str,
        config: Mapping[str, Any],
        source_id: str | None = None,
        enabled: bool = False,
        mode: Mode | str = Mode.SHADOW,
        next_poll_at: int | None = None,
    ) -> dict[str, Any]:
        kind_value = SourceKind(kind).value
        mode_value = Mode(mode).value
        name = _text(name, "name")
        config_json = _json(config)
        now = int(self._clock_ms())
        with self._lock, self._transaction():
            existing = self._one(
                "SELECT * FROM proactive_sources WHERE kind=? AND name=?",
                (kind_value, name),
            )
            if source_id and existing and existing["source_id"] != source_id:
                raise ProactiveError(
                    "idempotency_conflict", "source id names another source"
                )
            if existing is None:
                source_id = source_id or new_id("src")
                self._conn.execute(
                    "INSERT INTO proactive_sources(source_id,kind,name,enabled,mode,"
                    "config_json,config_sha256,next_poll_at,created_at,updated_at) "
                    "VALUES(?,?,?,?,?,?,?,?,?,?)",
                    (
                        source_id,
                        kind_value,
                        name,
                        int(enabled),
                        mode_value,
                        config_json,
                        sha256_hex(config_json),
                        next_poll_at,
                        now,
                        now,
                    ),
                )
            else:
                source_id = existing["source_id"]
                self._conn.execute(
                    "UPDATE proactive_sources SET enabled=?,mode=?,config_json=?,"
                    "config_sha256=?,next_poll_at=?,updated_at=? WHERE source_id=?",
                    (
                        int(enabled),
                        mode_value,
                        config_json,
                        sha256_hex(config_json),
                        next_poll_at,
                        now,
                        source_id,
                    ),
                )
            return self._require("proactive_sources", "source_id", source_id)

    def get_source(self, source_id: str) -> dict[str, Any] | None:
        with self._lock:
            return self._one(
                "SELECT * FROM proactive_sources WHERE source_id=?", (source_id,)
            )

    def list_sources(
        self, kind: SourceKind | str | None = None
    ) -> list[dict[str, Any]]:
        with self._lock:
            if kind is None:
                return self._many("SELECT * FROM proactive_sources ORDER BY kind,name")
            return self._many(
                "SELECT * FROM proactive_sources WHERE kind=? ORDER BY name",
                (SourceKind(kind).value,),
            )

    def update_source_cursor(
        self,
        source_id: str,
        cursor: Mapping[str, Any],
        expected_revision: int | None = None,
        next_poll_at: int | None = None,
    ) -> dict[str, Any]:
        now = int(self._clock_ms())
        with self._lock, self._transaction():
            source = self._require("proactive_sources", "source_id", source_id)
            expected = (
                source["cursor_revision"]
                if expected_revision is None
                else expected_revision
            )
            result = self._conn.execute(
                "UPDATE proactive_sources SET cursor_json=?,cursor_revision=cursor_revision+1,"
                "next_poll_at=?,updated_at=? WHERE source_id=? AND cursor_revision=?",
                (_json(cursor), next_poll_at, now, source_id, expected),
            )
            if result.rowcount != 1:
                raise ProactiveError("revision_conflict", "source cursor changed")
            return self._require("proactive_sources", "source_id", source_id)

    def record_source_poll_result(
        self,
        source_id: str,
        success: bool,
        error_code: str | None = None,
        next_poll_at: int | None = None,
    ) -> dict[str, Any]:
        now = int(self._clock_ms())
        with self._lock, self._transaction():
            source = self._require("proactive_sources", "source_id", source_id)
            errors = 0 if success else int(source["consecutive_errors"]) + 1
            self._conn.execute(
                "UPDATE proactive_sources SET last_poll_at=?,last_success_at=?,"
                "last_error_code=?,last_error_at=?,consecutive_errors=?,next_poll_at=?,"
                "updated_at=? WHERE source_id=?",
                (
                    now,
                    now if success else source["last_success_at"],
                    None if success else _text(error_code, "error_code"),
                    None if success else now,
                    errors,
                    next_poll_at,
                    now,
                    source_id,
                ),
            )
            return self._require("proactive_sources", "source_id", source_id)

    def insert_intake(
        self,
        source_id: str,
        events: Sequence[Any],
        next_cursor: Mapping[str, Any],
        batch_key: str,
    ) -> dict[str, Any]:
        _text(batch_key, "batch_key")
        now = int(self._clock_ms())
        triggers: list[dict[str, Any]] = []
        evals: list[dict[str, Any]] = []
        with self._lock, self._transaction():
            source = self._require("proactive_sources", "source_id", source_id)
            policy = self._one(
                "SELECT * FROM proactive_policy_versions WHERE status='active'"
            )
            if policy is None:
                raise ProactiveError("policy_unavailable", "no active proactive policy")
            for event in events:
                # Idempotence is over the event's stable content, never its
                # observation timestamp: two identical submissions at different
                # times are the same request and must return the existing
                # Trigger rather than raise idempotency_conflict.
                event_json = _json(
                    {
                        "external_id": getattr(event, "external_id", None),
                        "thread_key": getattr(event, "thread_key", None),
                        "kind": getattr(event, "kind", None),
                        "title": getattr(event, "title", None),
                        "body": getattr(event, "body", {}),
                        "evidence": list(getattr(event, "evidence", ())),
                        "actor_id": getattr(event, "actor_id", None),
                        "strength_hint": getattr(event, "strength_hint", None),
                    }
                )
                digest = sha256_hex(event_json)
                external_id = str(getattr(event, "external_id", "") or "").strip()
                key = external_id or digest
                existing = self._one(
                    "SELECT * FROM proactive_triggers WHERE source_id=? AND idempotency_key=?",
                    (source_id, key),
                )
                if existing is not None:
                    if existing["payload_sha256"] != digest:
                        raise ProactiveError(
                            "idempotency_conflict",
                            "source event key has different content",
                        )
                    triggers.append(existing)
                    continue
                thread_key = _text(getattr(event, "thread_key", None), "thread_key")
                thread = self._one(
                    "SELECT * FROM proactive_threads WHERE source_id=? AND external_key=?",
                    (source_id, thread_key),
                )
                if thread is None:
                    thread_id = new_id("thr")
                    self._conn.execute(
                        "INSERT INTO proactive_threads(thread_id,source_id,external_key,"
                        "created_at,updated_at) VALUES(?,?,?,?,?)",
                        (thread_id, source_id, thread_key, now, now),
                    )
                    thread = self._require("proactive_threads", "thread_id", thread_id)
                seq = int(thread["next_trigger_seq"])
                trigger_id = new_id("trg")
                self._conn.execute(
                    "INSERT INTO proactive_triggers(trigger_id,source_id,thread_id,thread_seq,"
                    "idempotency_key,payload_sha256,kind,title,body_json,evidence_json,"
                    "observed_at,received_at,actor_id,strength_hint,injection_status,created_at) "
                    "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    (
                        trigger_id,
                        source_id,
                        thread["thread_id"],
                        seq,
                        key,
                        digest,
                        _text(getattr(event, "kind", None), "kind"),
                        _text(getattr(event, "title", None), "title"),
                        _json(getattr(event, "body", {})),
                        _json(list(getattr(event, "evidence", ()))),
                        int(getattr(event, "observed_at")),
                        now,
                        getattr(event, "actor_id", None),
                        getattr(
                            getattr(event, "strength_hint", None),
                            "value",
                            getattr(event, "strength_hint", "inferred"),
                        ),
                        getattr(event, "injection_status", "unavailable"),
                        now,
                    ),
                )
                eval_id = new_id("evl")
                self._conn.execute(
                    "INSERT INTO proactive_evals(eval_id,trigger_id,thread_id,thread_seq,status,"
                    "mode,policy_version_id,queued_at,created_at,updated_at) "
                    "VALUES(?,?,?,?,'queued',?,?,?,?,?)",
                    (
                        eval_id,
                        trigger_id,
                        thread["thread_id"],
                        seq,
                        source["mode"],
                        policy["policy_version_id"],
                        now,
                        now,
                        now,
                    ),
                )
                self._conn.execute(
                    "UPDATE proactive_threads SET next_trigger_seq=next_trigger_seq+1,"
                    "active_eval_id=?,revision=revision+1,updated_at=? WHERE thread_id=?",
                    (eval_id, now, thread["thread_id"]),
                )
                triggers.append(
                    self._require("proactive_triggers", "trigger_id", trigger_id)
                )
                evals.append(self._require("proactive_evals", "eval_id", eval_id))
            self._conn.execute(
                "UPDATE proactive_sources SET cursor_json=?,cursor_revision=cursor_revision+1,"
                "last_poll_at=?,last_success_at=?,last_error_code=NULL,last_error_at=NULL,"
                "consecutive_errors=0,updated_at=? WHERE source_id=?",
                (_json(next_cursor), now, now, now, source_id),
            )
            return {
                "triggers": triggers,
                "evals": evals,
                "source": self._require("proactive_sources", "source_id", source_id),
            }

    def get_eval(self, eval_id: str) -> dict[str, Any] | None:
        with self._lock:
            return self._one(
                "SELECT * FROM proactive_evals WHERE eval_id=?", (eval_id,)
            )

    def claim_next_eval(
        self,
        owner_instance_id: str,
        lease_ms: int,
        thread_id: str | None = None,
    ) -> dict[str, Any] | None:
        owner = _text(owner_instance_id, "owner_instance_id")
        if type(lease_ms) is not int or lease_ms < 1:
            raise ValueError("lease_ms must be positive")
        now = int(self._clock_ms())
        with self._lock, self._transaction():
            row = self._one(
                "SELECT e.* FROM proactive_evals e WHERE e.status='queued' "
                "AND (? IS NULL OR e.thread_id=?) "
                "AND NOT EXISTS(SELECT 1 FROM proactive_evals r WHERE r.thread_id=e.thread_id "
                "AND r.status='running') "
                "AND NOT EXISTS(SELECT 1 FROM proactive_evals p WHERE p.thread_id=e.thread_id "
                "AND p.status='queued' AND p.thread_seq<e.thread_seq) "
                "ORDER BY e.queued_at,e.eval_id LIMIT 1",
                (thread_id, thread_id),
            )
            if row is None:
                return None
            result = self._conn.execute(
                "UPDATE proactive_evals SET status='running',assessment_status='running',"
                "assessment_attempts=assessment_attempts+1,owner_instance_id=?,"
                "lease_expires_at=?,started_at=?,revision=revision+1,updated_at=? "
                "WHERE eval_id=? AND status='queued' AND revision=?",
                (owner, now + lease_ms, now, now, row["eval_id"], row["revision"]),
            )
            if result.rowcount != 1:
                raise ProactiveError("claim_conflict", "eval was claimed concurrently")
            return self._require("proactive_evals", "eval_id", row["eval_id"])

    def requeue_expired_evals(self, now: int) -> int:
        with self._lock, self._transaction():
            result = self._conn.execute(
                "UPDATE proactive_evals SET status='queued',assessment_status='pending',"
                "owner_instance_id=NULL,lease_expires_at=NULL,error_code='lease_expired',"
                "queued_at=?,revision=revision+1,updated_at=? "
                "WHERE status='running' AND lease_expires_at<=?",
                (int(now), int(now), int(now)),
            )
            return int(result.rowcount)

    def insert_decision(
        self,
        eval_id: str,
        kind: DecisionKind | str,
        *,
        reason_code: str,
        mode: Mode | str | None = None,
        would_accept: bool = False,
        reason: Mapping[str, Any] | None = None,
        policy_version_id: str | None = None,
        gate_sha256: str | None = None,
        assessment_sha256: str | None = None,
        decided_by: str = "proactive",
    ) -> dict[str, Any]:
        kind_value = DecisionKind(kind).value
        now = int(self._clock_ms())
        with self._lock, self._transaction():
            existing = self._one(
                "SELECT * FROM proactive_decisions WHERE eval_id=?", (eval_id,)
            )
            if existing is not None:
                return existing
            evaluation = self._require("proactive_evals", "eval_id", eval_id)
            if evaluation["status"] != "running":
                raise ProactiveError(
                    "state_conflict", "decisions require a running eval"
                )
            decision_id = new_id("dec")
            self._conn.execute(
                "INSERT INTO proactive_decisions(decision_id,eval_id,kind,mode,would_accept,"
                "reason_code,reason_json,policy_version_id,gate_sha256,assessment_sha256,"
                "decided_by,created_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    decision_id,
                    eval_id,
                    kind_value,
                    Mode(mode or evaluation["mode"]).value,
                    int(would_accept),
                    _text(reason_code, "reason_code"),
                    _json(reason or {}),
                    policy_version_id or evaluation["policy_version_id"],
                    gate_sha256,
                    assessment_sha256,
                    _text(decided_by, "decided_by"),
                    now,
                ),
            )
            return self._require("proactive_decisions", "decision_id", decision_id)

    def finish_eval(
        self,
        eval_id: str,
        gate: GateResult | Mapping[str, Any],
        assessment: Assessment | Mapping[str, Any] | None,
        decision: DecisionKind | str,
        *,
        reason_code: str,
        decided_by: str = "proactive",
        reason: Mapping[str, Any] | None = None,
        expected_revision: int | None = None,
        assessor_provider: str | None = None,
        assessor_model: str | None = None,
        error_code: str | None = None,
    ) -> dict[str, Any]:
        kind = DecisionKind(decision)
        gate_json = _json(gate)
        gate_allowed = (
            gate.allowed if isinstance(gate, GateResult) else bool(gate.get("allowed"))
        )
        if kind is DecisionKind.ACCEPT and not gate_allowed:
            raise ProactiveError(
                "gate_denied", "an accept decision requires an allowed gate"
            )
        if kind is DecisionKind.ACCEPT and assessment is None:
            raise ProactiveError("assessment_required", "accept requires an assessment")
        if kind is DecisionKind.ACCEPT:
            recommendation = (
                assessment.recommendation
                if isinstance(assessment, Assessment)
                else assessment.get("recommendation")
            )
            if DecisionKind(recommendation) is not DecisionKind.ACCEPT:
                raise ProactiveError(
                    "assessment_not_accepted", "accept requires an accept assessment"
                )
        assessment_json = _json(assessment) if assessment is not None else None
        now = int(self._clock_ms())
        with self._lock, self._transaction():
            evaluation = self._require("proactive_evals", "eval_id", eval_id)
            existing = self._one(
                "SELECT * FROM proactive_decisions WHERE eval_id=?", (eval_id,)
            )
            if existing is not None:
                return existing
            expected = (
                evaluation["revision"]
                if expected_revision is None
                else expected_revision
            )
            result = self._conn.execute(
                "UPDATE proactive_evals SET status=?,gate_json=?,assessment_json=?,"
                "assessment_status=?,assessor_provider=?,assessor_model=?,error_code=?,"
                "owner_instance_id=NULL,lease_expires_at=NULL,decided_at=?,"
                "revision=revision+1,updated_at=? WHERE eval_id=? AND status='running' AND revision=?",
                (
                    "unavailable" if kind is DecisionKind.UNAVAILABLE else "decided",
                    gate_json,
                    assessment_json,
                    (
                        "unavailable"
                        if kind is DecisionKind.UNAVAILABLE
                        else ("done" if assessment is not None else "not_required")
                    ),
                    assessor_provider,
                    assessor_model,
                    error_code,
                    now,
                    now,
                    eval_id,
                    expected,
                ),
            )
            if result.rowcount != 1:
                raise ProactiveError(
                    "state_conflict", "eval is not running at the expected revision"
                )
            self._conn.execute(
                "UPDATE proactive_threads SET active_eval_id=NULL,revision=revision+1,updated_at=? "
                "WHERE thread_id=? AND active_eval_id=?",
                (now, evaluation["thread_id"], eval_id),
            )
            return self._insert_decision_locked(
                evaluation,
                kind,
                reason_code=reason_code,
                decided_by=decided_by,
                reason=reason,
                gate_sha256=sha256_hex(gate_json),
                assessment_sha256=(
                    sha256_hex(assessment_json) if assessment_json else None
                ),
            )

    def _insert_decision_locked(
        self,
        evaluation: Mapping[str, Any],
        kind: DecisionKind,
        *,
        reason_code: str,
        decided_by: str,
        reason: Mapping[str, Any] | None,
        gate_sha256: str | None = None,
        assessment_sha256: str | None = None,
    ) -> dict[str, Any]:
        decision_id = new_id("dec")
        now = int(self._clock_ms())
        would_accept = int(
            evaluation["mode"] == Mode.SHADOW.value and kind is DecisionKind.ACCEPT
        )
        self._conn.execute(
            "INSERT INTO proactive_decisions(decision_id,eval_id,kind,mode,would_accept,"
            "reason_code,reason_json,policy_version_id,gate_sha256,assessment_sha256,"
            "decided_by,created_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                decision_id,
                evaluation["eval_id"],
                kind.value,
                evaluation["mode"],
                would_accept,
                _text(reason_code, "reason_code"),
                _json(reason or {}),
                evaluation["policy_version_id"],
                gate_sha256,
                assessment_sha256,
                _text(decided_by, "decided_by"),
                now,
            ),
        )
        return self._require("proactive_decisions", "decision_id", decision_id)

    def get_decision(self, decision_id: str) -> dict[str, Any] | None:
        with self._lock:
            return self._one(
                "SELECT * FROM proactive_decisions WHERE decision_id=?", (decision_id,)
            )

    def list_suggestions(self, limit: int = 100) -> list[dict[str, Any]]:
        limit = _limit(limit)
        with self._lock:
            return self._many(
                "SELECT * FROM proactive_decisions WHERE mode='shadow' AND would_accept=1 "
                "ORDER BY created_at,decision_id LIMIT ?",
                (limit,),
            )

    def create_ticket_bundle(
        self,
        decision_id: str,
        mandate: Mandate,
        root_frame_id: str,
        title: str,
        created_by: str,
        subscriber_id: str,
        *,
        match: Mapping[str, Any] | None = None,
        worker_slot: str = "auto",
    ) -> dict[str, Any]:
        if not isinstance(mandate, Mandate):
            mandate = Mandate(**mandate)
        root_frame_id = _text(root_frame_id, "root_frame_id")
        title = _text(title, "title")
        created_by = _text(created_by, "created_by")
        subscriber_id = _text(subscriber_id, "subscriber_id")
        if worker_slot not in ("auto", "human"):
            raise ValueError("worker_slot must be auto or human")
        now = int(self._clock_ms())
        with self._lock, self._transaction():
            existing = self._one(
                "SELECT * FROM proactive_tickets WHERE decision_id=?", (decision_id,)
            )
            if existing is not None:
                return existing
            decision = self._require("proactive_decisions", "decision_id", decision_id)
            if decision["kind"] != DecisionKind.ACCEPT.value:
                raise ProactiveError(
                    "decision_not_accepted", "only accept decisions create tickets"
                )
            if mandate.decision_id != decision_id:
                raise ProactiveError(
                    "mandate_mismatch", "mandate belongs to another decision"
                )
            if mandate.policy_version_id != decision["policy_version_id"]:
                raise ProactiveError(
                    "mandate_mismatch", "mandate policy differs from the decision"
                )
            evaluation = self._require(
                "proactive_evals", "eval_id", decision["eval_id"]
            )
            trigger = self._require(
                "proactive_triggers", "trigger_id", evaluation["trigger_id"]
            )
            ticket_id = new_id("tkt")
            assignment_id = new_id("asg")
            self._insert_mandate_locked(mandate, now)
            self._conn.execute(
                "INSERT INTO proactive_tickets(ticket_id,decision_id,mandate_id,thread_id,"
                "project_id,root_frame_id,title,status,phase,current_assignment_id,created_by,"
                "created_at,updated_at) VALUES(?,?,?,?,?,?,?,'open','queued',?,?,?,?)",
                (
                    ticket_id,
                    decision_id,
                    mandate.mandate_id,
                    trigger["thread_id"],
                    mandate.project_id,
                    root_frame_id,
                    title,
                    assignment_id,
                    created_by,
                    now,
                    now,
                ),
            )
            self._conn.execute(
                "INSERT INTO proactive_subscriptions(subscription_id,ticket_id,thread_id,"
                "root_frame_id,subscriber_id,project_id,match_json,created_at) "
                "VALUES(?,?,?,?,?,?,?,?)",
                (
                    new_id("sub"),
                    ticket_id,
                    trigger["thread_id"],
                    root_frame_id,
                    subscriber_id,
                    mandate.project_id,
                    _json(match or {}),
                    now,
                ),
            )
            self._insert_assignment_locked(
                ticket_id,
                assignment_id,
                1,
                worker_slot,
                f"assignment:{ticket_id}:1",
                None,
                None,
                None,
                now,
            )
            self._insert_effect_locked(
                EffectKind.RUN_ASSIGNMENT.value,
                f"run_assignment:{assignment_id}:1",
                {"assignment_id": assignment_id, "ticket_seq": 1},
                ticket_id,
                assignment_id,
                8,
                now,
                now,
            )
            self._conn.execute(
                "UPDATE proactive_threads SET active_ticket_id=?,revision=revision+1,updated_at=? "
                "WHERE thread_id=?",
                (ticket_id, now, trigger["thread_id"]),
            )
            return self._require("proactive_tickets", "ticket_id", ticket_id)

    def _insert_mandate_locked(self, mandate: Mandate, now: int) -> None:
        self._conn.execute(
            "INSERT INTO proactive_mandates(mandate_id,decision_id,policy_version_id,authorized_by,"
            "authorization_kind,authorization_ref,strength,project_id,scope_json,allowed_tools_json,"
            "allowed_sources_json,read_only,patient_export_allowed,efficacy_human_required,"
            "aggregate_only,small_cell_threshold,max_rows,max_turns,max_cells,max_runtime_s,"
            "require_plan,require_result_review,mandate_sha256,created_at) "
            "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                mandate.mandate_id,
                mandate.decision_id,
                mandate.policy_version_id,
                mandate.authorized_by,
                mandate.authorization_kind,
                mandate.authorization_ref,
                mandate.strength.value,
                mandate.project_id,
                _json(mandate.scope),
                _json(list(mandate.allowed_tools)),
                _json(list(mandate.allowed_sources)),
                mandate.read_only,
                mandate.patient_export_allowed,
                mandate.efficacy_human_required,
                int(mandate.aggregate_only),
                mandate.small_cell_threshold,
                mandate.max_rows,
                mandate.max_turns,
                mandate.max_cells,
                mandate.max_runtime_s,
                int(mandate.require_plan),
                int(mandate.require_result_review),
                mandate.mandate_sha256,
                mandate.created_at or now,
            ),
        )

    def get_ticket(self, ticket_id: str) -> dict[str, Any] | None:
        with self._lock:
            return self._one(
                "SELECT * FROM proactive_tickets WHERE ticket_id=?", (ticket_id,)
            )

    def list_tickets(
        self,
        *,
        root_frame_id: str | None = None,
        project_id: str | None = None,
        status: str | None = None,
        limit: int = 50,
        cursor: str | None = None,
    ) -> list[dict[str, Any]]:
        limit = _limit(limit)
        if status not in (None, "open", "ended"):
            raise ValueError("status must be open, ended, or None")
        clauses: list[str] = []
        params: list[Any] = []
        for column, value in (
            ("root_frame_id", root_frame_id),
            ("project_id", project_id),
            ("status", status),
        ):
            if value is not None:
                clauses.append(f"{column}=?")
                params.append(value)
        with self._lock:
            if cursor:
                previous = self._require("proactive_tickets", "ticket_id", cursor)
                clauses.append("(updated_at<? OR (updated_at=? AND ticket_id<?))")
                params.extend((previous["updated_at"], previous["updated_at"], cursor))
            where = " WHERE " + " AND ".join(clauses) if clauses else ""
            params.append(limit)
            return self._many(
                "SELECT * FROM proactive_tickets"
                + where
                + " ORDER BY updated_at DESC,ticket_id DESC LIMIT ?",
                params,
            )

    def update_ticket_phase(
        self, ticket_id: str, phase: TicketPhase | str, expected_revision: int
    ) -> dict[str, Any]:
        phase_value = TicketPhase(phase).value
        now = int(self._clock_ms())
        ended = phase_value in ("ready", "stopped", "failed", "dropped")
        with self._lock, self._transaction():
            self._require("proactive_tickets", "ticket_id", ticket_id)
            result = self._conn.execute(
                "UPDATE proactive_tickets SET status=?,phase=?,end_reason=?,ended_at=?,"
                "revision=revision+1,updated_at=? WHERE ticket_id=? AND status='open' AND revision=?",
                (
                    "ended" if ended else "open",
                    phase_value,
                    phase_value if ended else None,
                    now if ended else None,
                    now,
                    ticket_id,
                    expected_revision,
                ),
            )
            if result.rowcount != 1:
                raise ProactiveError(
                    "revision_conflict", "ticket is not open at the expected revision"
                )
            return self._require("proactive_tickets", "ticket_id", ticket_id)

    def stop_ticket(
        self, ticket_id: str, expected_revision: int | None = None
    ) -> dict[str, Any]:
        now = int(self._clock_ms())
        with self._lock, self._transaction():
            ticket = self._require("proactive_tickets", "ticket_id", ticket_id)
            if ticket["status"] == "ended":
                if ticket["phase"] == "stopped":
                    return ticket
                raise ProactiveError(
                    "state_conflict", "an ended ticket cannot be stopped"
                )
            expected = (
                ticket["revision"] if expected_revision is None else expected_revision
            )
            result = self._conn.execute(
                "UPDATE proactive_tickets SET status='ended',phase='stopped',end_reason='stopped',"
                "current_assignment_id=NULL,ended_at=?,revision=revision+1,updated_at=? "
                "WHERE ticket_id=? AND status='open' AND revision=?",
                (now, now, ticket_id, expected),
            )
            if result.rowcount != 1:
                raise ProactiveError("revision_conflict", "ticket changed before stop")
            self._conn.execute(
                "UPDATE proactive_assignments SET status='ended',ended_reason='stopped',ended_at=?,"
                "revision=revision+1,updated_at=? WHERE ticket_id=? AND status IN ('pending','running')",
                (now, now, ticket_id),
            )
            return self._require("proactive_tickets", "ticket_id", ticket_id)

    def enqueue_assignment(
        self,
        ticket_id: str,
        worker_slot: str,
        recovery_of: str | None = None,
        input_id: str | None = None,
        *,
        idempotency_key: str | None = None,
        recovery_note: str | None = None,
    ) -> dict[str, Any]:
        if worker_slot not in ("auto", "human"):
            raise ValueError("worker_slot must be auto or human")
        now = int(self._clock_ms())
        with self._lock, self._transaction():
            ticket = self._require("proactive_tickets", "ticket_id", ticket_id)
            if idempotency_key:
                existing = self._one(
                    "SELECT * FROM proactive_assignments WHERE idempotency_key=?",
                    (idempotency_key,),
                )
                if existing is not None:
                    if (
                        existing["ticket_id"] == ticket_id
                        and existing["recovery_of"] == recovery_of
                        and existing["input_id"] == input_id
                        and existing["worker_slot"] == worker_slot
                    ):
                        return existing
                    raise ProactiveError(
                        "idempotency_conflict", "assignment key has different content"
                    )
            if ticket["status"] != "open":
                raise ProactiveError(
                    "state_conflict", "assignments require an open ticket"
                )
            live = self._one(
                "SELECT * FROM proactive_assignments WHERE ticket_id=? AND status IN ('pending','running')",
                (ticket_id,),
            )
            if live is not None:
                raise ProactiveError(
                    "live_assignment_exists", "ticket already has a live assignment"
                )
            if recovery_of:
                previous = self._require(
                    "proactive_assignments", "assignment_id", recovery_of
                )
                if previous["ticket_id"] != ticket_id or previous["status"] != "ended":
                    raise ProactiveError(
                        "invalid_recovery",
                        "recovery_of must be an ended assignment of this ticket",
                    )
            if input_id:
                source_input = self._require("proactive_inputs", "input_id", input_id)
                if source_input["ticket_id"] != ticket_id:
                    raise ProactiveError(
                        "input_mismatch", "input belongs to another ticket"
                    )
            row = self._one(
                "SELECT COALESCE(MAX(ticket_seq),0)+1 AS seq FROM proactive_assignments WHERE ticket_id=?",
                (ticket_id,),
            )
            seq = int(row["seq"])
            assignment_id = new_id("asg")
            key = idempotency_key or f"assignment:{ticket_id}:{seq}"
            existing = self._one(
                "SELECT * FROM proactive_assignments WHERE idempotency_key=?", (key,)
            )
            if existing is not None:
                if existing["ticket_id"] == ticket_id and existing["ticket_seq"] == seq:
                    return existing
                raise ProactiveError(
                    "idempotency_conflict", "assignment key has different content"
                )
            self._insert_assignment_locked(
                ticket_id,
                assignment_id,
                seq,
                worker_slot,
                key,
                recovery_of,
                input_id,
                recovery_note,
                now,
            )
            self._insert_effect_locked(
                EffectKind.RUN_ASSIGNMENT.value,
                f"run_assignment:{assignment_id}:{seq}",
                {"assignment_id": assignment_id, "ticket_seq": seq},
                ticket_id,
                assignment_id,
                8,
                now,
                now,
            )
            self._conn.execute(
                "UPDATE proactive_tickets SET phase='queued',current_assignment_id=?,"
                "revision=revision+1,updated_at=? WHERE ticket_id=? AND status='open'",
                (assignment_id, now, ticket_id),
            )
            return self._require(
                "proactive_assignments", "assignment_id", assignment_id
            )

    def _insert_assignment_locked(
        self,
        ticket_id: str,
        assignment_id: str,
        seq: int,
        worker_slot: str,
        key: str,
        recovery_of: str | None,
        input_id: str | None,
        recovery_note: str | None,
        now: int,
    ) -> None:
        try:
            self._conn.execute(
                "INSERT INTO proactive_assignments(assignment_id,ticket_id,ticket_seq,recovery_of,"
                "input_id,status,idempotency_key,worker_slot,recovery_note,created_at,updated_at) "
                "VALUES(?,?,?,?,?,'pending',?,?,?,?,?)",
                (
                    assignment_id,
                    ticket_id,
                    seq,
                    recovery_of,
                    input_id,
                    key,
                    worker_slot,
                    recovery_note,
                    now,
                    now,
                ),
            )
        except sqlite3.IntegrityError as error:
            raise ProactiveError(
                "live_assignment_exists", "ticket already has a live assignment"
            ) from error

    def claim_assignment(
        self,
        assignment_id: str,
        owner_instance_id: str,
        execution_id: str | None = None,
        expected_revision: int | None = None,
    ) -> dict[str, Any]:
        now = int(self._clock_ms())
        with self._lock, self._transaction():
            row = self._require("proactive_assignments", "assignment_id", assignment_id)
            expected = (
                row["revision"] if expected_revision is None else expected_revision
            )
            result = self._conn.execute(
                "UPDATE proactive_assignments SET status='running',owner_instance_id=?,execution_id=?,"
                "started_at=?,revision=revision+1,updated_at=? "
                "WHERE assignment_id=? AND status='pending' AND revision=?",
                (
                    _text(owner_instance_id, "owner_instance_id"),
                    execution_id,
                    now,
                    now,
                    assignment_id,
                    expected,
                ),
            )
            if result.rowcount != 1:
                raise ProactiveError(
                    "state_conflict",
                    "assignment is not pending at the expected revision",
                )
            self._conn.execute(
                "UPDATE proactive_tickets SET phase='executing',revision=revision+1,updated_at=? "
                "WHERE ticket_id=? AND current_assignment_id=? AND status='open'",
                (now, row["ticket_id"], assignment_id),
            )
            return self._require(
                "proactive_assignments", "assignment_id", assignment_id
            )

    def finish_assignment(
        self,
        assignment_id: str,
        expected_status: AssignmentStatus | str,
        ended_reason: EndedReason | str,
        turn_status: str | None,
        artifact_manifest_json: str | Mapping[str, Any] | None,
        *,
        error_code: str | None = None,
        plan_id: str | None = None,
        review_ref: str | None = None,
        expected_revision: int | None = None,
    ) -> dict[str, Any]:
        status = AssignmentStatus(expected_status).value
        if status == AssignmentStatus.ENDED.value:
            raise ValueError("expected_status must be pending or running")
        reason = EndedReason(ended_reason).value
        manifest = (
            artifact_manifest_json
            if isinstance(artifact_manifest_json, str) or artifact_manifest_json is None
            else _json(artifact_manifest_json)
        )
        now = int(self._clock_ms())
        with self._lock, self._transaction():
            row = self._require("proactive_assignments", "assignment_id", assignment_id)
            expected = (
                row["revision"] if expected_revision is None else expected_revision
            )
            result = self._conn.execute(
                "UPDATE proactive_assignments SET status='ended',ended_reason=?,turn_status=?,"
                "artifact_manifest_json=?,error_code=?,plan_id=?,review_ref=?,owner_instance_id=NULL,"
                "ended_at=?,revision=revision+1,updated_at=? "
                "WHERE assignment_id=? AND status=? AND revision=?",
                (
                    reason,
                    turn_status,
                    manifest,
                    error_code,
                    plan_id,
                    review_ref,
                    now,
                    now,
                    assignment_id,
                    status,
                    expected,
                ),
            )
            if result.rowcount != 1:
                raise ProactiveError(
                    "state_conflict", "assignment is not in the expected state"
                )
            phase = {"interrupted": "blocked", "superseded": "waiting"}.get(
                reason, reason
            )
            ended = reason in ("ready", "failed", "dropped", "stopped")
            self._conn.execute(
                "UPDATE proactive_tickets SET status=?,phase=?,end_reason=?,current_assignment_id=NULL,"
                "ended_at=?,revision=revision+1,updated_at=? WHERE ticket_id=? AND current_assignment_id=?",
                (
                    "ended" if ended else "open",
                    phase,
                    reason if ended else None,
                    now if ended else None,
                    now,
                    row["ticket_id"],
                    assignment_id,
                ),
            )
            return self._require(
                "proactive_assignments", "assignment_id", assignment_id
            )

    def latest_assignment(self, ticket_id: str) -> dict[str, Any] | None:
        with self._lock:
            return self._one(
                "SELECT * FROM proactive_assignments WHERE ticket_id=? ORDER BY ticket_seq DESC LIMIT 1",
                (ticket_id,),
            )

    def list_assignments(self, ticket_id: str) -> list[dict[str, Any]]:
        with self._lock:
            return self._many(
                "SELECT * FROM proactive_assignments WHERE ticket_id=? ORDER BY ticket_seq",
                (ticket_id,),
            )

    def append_report(
        self,
        ticket_id: str,
        ticket_seq: int,
        kind: ReportKind | str,
        summary: str,
        idempotency_key: str,
        *,
        assignment_id: str | None = None,
        attention_kind: str | None = None,
        detail: Mapping[str, Any] | None = None,
        artifact_manifest: Mapping[str, Any] | None = None,
        evidence: Sequence[Mapping[str, Any]] = (),
    ) -> dict[str, Any]:
        kind_value = ReportKind(kind).value
        if kind_value == "attention" and attention_kind is None:
            raise ValueError("attention reports require attention_kind")
        now = int(self._clock_ms())
        values = (
            _json(detail or {}),
            _json(artifact_manifest) if artifact_manifest is not None else None,
            _json(list(evidence)),
        )
        with self._lock, self._transaction():
            self._require("proactive_tickets", "ticket_id", ticket_id)
            if assignment_id:
                assignment = self._require(
                    "proactive_assignments", "assignment_id", assignment_id
                )
                if (
                    assignment["ticket_id"] != ticket_id
                    or assignment["ticket_seq"] != ticket_seq
                ):
                    raise ProactiveError(
                        "assignment_mismatch",
                        "report assignment does not match ticket sequence",
                    )
            existing = self._one(
                "SELECT * FROM proactive_reports WHERE (ticket_id=? AND ticket_seq=?) OR idempotency_key=?",
                (ticket_id, ticket_seq, idempotency_key),
            )
            if existing is not None:
                same = (
                    existing["ticket_id"] == ticket_id
                    and existing["ticket_seq"] == ticket_seq
                    and existing["idempotency_key"] == idempotency_key
                    and existing["kind"] == kind_value
                    and existing["summary"] == summary
                    and existing["detail_json"] == values[0]
                    and existing["artifact_manifest_json"] == values[1]
                    and existing["evidence_json"] == values[2]
                )
                if not same:
                    raise ProactiveError(
                        "idempotency_conflict", "report key has different content"
                    )
                return existing
            report_id = new_id("rpt")
            self._conn.execute(
                "INSERT INTO proactive_reports(report_id,ticket_id,assignment_id,ticket_seq,kind,"
                "attention_kind,attention_status,summary,detail_json,artifact_manifest_json,"
                "evidence_json,idempotency_key,created_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    report_id,
                    ticket_id,
                    assignment_id,
                    ticket_seq,
                    kind_value,
                    attention_kind,
                    "open" if attention_kind else None,
                    _text(summary, "summary"),
                    *values,
                    _text(idempotency_key, "idempotency_key"),
                    now,
                ),
            )
            return self._require("proactive_reports", "report_id", report_id)

    def list_reports(self, ticket_id: str) -> list[dict[str, Any]]:
        with self._lock:
            return self._many(
                "SELECT * FROM proactive_reports WHERE ticket_id=? ORDER BY ticket_seq,created_at",
                (ticket_id,),
            )

    def list_open_attentions(
        self,
        *,
        project_id: str | None = None,
        root_frame_id: str | None = None,
        limit: int = 100,
    ) -> list[dict[str, Any]]:
        limit = _limit(limit)
        clauses = ["r.attention_status='open'"]
        params: list[Any] = []
        if project_id is not None:
            clauses.append("t.project_id=?")
            params.append(project_id)
        if root_frame_id is not None:
            clauses.append("t.root_frame_id=?")
            params.append(root_frame_id)
        params.append(limit)
        with self._lock:
            return self._many(
                "SELECT r.* FROM proactive_reports r JOIN proactive_tickets t ON t.ticket_id=r.ticket_id "
                "WHERE "
                + " AND ".join(clauses)
                + " ORDER BY r.created_at,r.report_id LIMIT ?",
                params,
            )

    def resolve_attention(
        self, report_id: str, expected_manifest_sha256: str, resolved_by: str
    ) -> dict[str, Any]:
        now = int(self._clock_ms())
        with self._lock, self._transaction():
            report = self._require("proactive_reports", "report_id", report_id)
            actual = sha256_hex(report["artifact_manifest_json"] or "")
            if actual != expected_manifest_sha256:
                raise ProactiveError(
                    "manifest_conflict", "attention manifest does not match"
                )
            if report["attention_status"] == "resolved":
                return report
            result = self._conn.execute(
                "UPDATE proactive_reports SET attention_status='resolved',resolved_by=?,resolved_at=? "
                "WHERE report_id=? AND attention_status='open'",
                (_text(resolved_by, "resolved_by"), now, report_id),
            )
            if result.rowcount != 1:
                raise ProactiveError("state_conflict", "attention is not open")
            return self._require("proactive_reports", "report_id", report_id)

    def enqueue_effect(
        self,
        kind: EffectKind | str,
        idempotency_key: str,
        payload: Mapping[str, Any],
        *,
        ticket_id: str | None = None,
        assignment_id: str | None = None,
        max_attempts: int = 8,
        next_attempt_at: int | None = None,
    ) -> dict[str, Any]:
        kind_value = EffectKind(kind).value
        if type(max_attempts) is not int or max_attempts < 1:
            raise ValueError("max_attempts must be positive")
        now = int(self._clock_ms())
        due = now if next_attempt_at is None else int(next_attempt_at)
        with self._lock, self._transaction():
            return self._insert_effect_locked(
                kind_value,
                _text(idempotency_key, "idempotency_key"),
                payload,
                ticket_id,
                assignment_id,
                max_attempts,
                due,
                now,
            )

    def _insert_effect_locked(
        self,
        kind: str,
        key: str,
        payload: Mapping[str, Any],
        ticket_id: str | None,
        assignment_id: str | None,
        max_attempts: int,
        due: int,
        now: int,
    ) -> dict[str, Any]:
        payload_json = _json(payload)
        digest = sha256_hex(payload_json)
        existing = self._one(
            "SELECT * FROM proactive_effects WHERE idempotency_key=?", (key,)
        )
        if existing is not None:
            if (
                existing["kind"] != kind
                or existing["payload_sha256"] != digest
                or existing["ticket_id"] != ticket_id
                or existing["assignment_id"] != assignment_id
            ):
                raise ProactiveError(
                    "idempotency_conflict", "effect key has different content"
                )
            return existing
        effect_id = new_id("eff")
        self._conn.execute(
            "INSERT INTO proactive_effects(effect_id,kind,idempotency_key,ticket_id,assignment_id,"
            "payload_json,payload_sha256,status,max_attempts,next_attempt_at,created_at,updated_at) "
            "VALUES(?,?,?,?,?,?,?,'waiting',?,?,?,?)",
            (
                effect_id,
                kind,
                key,
                ticket_id,
                assignment_id,
                payload_json,
                digest,
                max_attempts,
                due,
                now,
                now,
            ),
        )
        return self._require("proactive_effects", "effect_id", effect_id)

    def claim_due_effects(
        self, now: int, limit: int, owner_instance_id: str, lease_ms: int
    ) -> list[dict[str, Any]]:
        limit = _limit(limit)
        if type(lease_ms) is not int or lease_ms < 1:
            raise ValueError("lease_ms must be positive")
        owner = _text(owner_instance_id, "owner_instance_id")
        claimed: list[dict[str, Any]] = []
        with self._lock, self._transaction():
            rows = self._many(
                "SELECT * FROM proactive_effects WHERE status='waiting' AND next_attempt_at<=? "
                "AND attempt_count<max_attempts ORDER BY next_attempt_at,effect_id LIMIT ?",
                (int(now), limit),
            )
            for row in rows:
                result = self._conn.execute(
                    "UPDATE proactive_effects SET status='running',attempt_count=attempt_count+1,"
                    "owner_instance_id=?,lease_expires_at=?,started_at=?,finished_at=NULL,"
                    "revision=revision+1,updated_at=? WHERE effect_id=? AND status='waiting' AND revision=?",
                    (
                        owner,
                        int(now) + lease_ms,
                        int(now),
                        int(now),
                        row["effect_id"],
                        row["revision"],
                    ),
                )
                if result.rowcount == 1:
                    claimed.append(
                        self._require(
                            "proactive_effects", "effect_id", row["effect_id"]
                        )
                    )
            return claimed

    def finish_effect_success(
        self,
        effect_id: str,
        handler: str,
        response: Mapping[str, Any],
        *,
        request_sha256: str | None = None,
        external_receipt: Mapping[str, Any] | None = None,
        started_at: int | None = None,
        expected_attempt: int | None = None,
    ) -> dict[str, Any]:
        now = int(self._clock_ms())
        with self._lock, self._transaction():
            effect = self._require("proactive_effects", "effect_id", effect_id)
            attempt = (
                effect["attempt_count"]
                if expected_attempt is None
                else expected_attempt
            )
            existing = self._one(
                "SELECT * FROM proactive_outbox_receipts WHERE handler=? AND idempotency_key=?",
                (_text(handler, "handler"), effect["idempotency_key"]),
            )
            if existing is not None:
                if (
                    existing["effect_id"] != effect_id
                    or existing["outcome"] != "succeeded"
                ):
                    raise ProactiveError(
                        "receipt_conflict", "outbox receipt belongs to another result"
                    )
                return effect
            if effect["status"] == "done":
                return effect
            if effect["status"] != "running" or attempt != effect["attempt_count"]:
                raise ProactiveError(
                    "state_conflict", "effect is not running at the expected attempt"
                )
            self._insert_receipt_locked(
                effect,
                attempt,
                handler,
                "succeeded",
                _json(response),
                request_sha256 or effect["payload_sha256"],
                external_receipt,
                started_at,
                now,
            )
            self._conn.execute(
                "UPDATE proactive_effects SET status='done',owner_instance_id=NULL,lease_expires_at=NULL,"
                "last_error_code=NULL,last_error_retryable=NULL,finished_at=?,revision=revision+1,updated_at=? "
                "WHERE effect_id=? AND status='running' AND attempt_count=?",
                (now, now, effect_id, attempt),
            )
            return self._require("proactive_effects", "effect_id", effect_id)

    def fail_effect(
        self,
        effect_id: str,
        handler: str,
        error_code: str,
        retryable: bool,
        next_attempt_at: int | None,
        *,
        response: Mapping[str, Any] | None = None,
        request_sha256: str | None = None,
        started_at: int | None = None,
        expected_attempt: int | None = None,
    ) -> dict[str, Any]:
        now = int(self._clock_ms())
        with self._lock, self._transaction():
            effect = self._require("proactive_effects", "effect_id", effect_id)
            attempt = (
                effect["attempt_count"]
                if expected_attempt is None
                else expected_attempt
            )
            if effect["status"] != "running" or attempt != effect["attempt_count"]:
                raise ProactiveError(
                    "state_conflict", "effect is not running at the expected attempt"
                )
            retry = bool(retryable) and attempt < effect["max_attempts"]
            if retry and next_attempt_at is None:
                raise ValueError("next_attempt_at is required for a retryable failure")
            self._insert_receipt_locked(
                effect,
                attempt,
                handler,
                "failed",
                _json(response or {"error_code": error_code}),
                request_sha256 or effect["payload_sha256"],
                None,
                started_at,
                now,
            )
            self._conn.execute(
                "UPDATE proactive_effects SET status=?,next_attempt_at=?,owner_instance_id=NULL,"
                "lease_expires_at=NULL,last_error_code=?,last_error_retryable=?,finished_at=?,"
                "revision=revision+1,updated_at=? WHERE effect_id=? AND status='running' AND attempt_count=?",
                (
                    "waiting" if retry else "failed",
                    next_attempt_at if retry else effect["next_attempt_at"],
                    _text(error_code, "error_code"),
                    int(bool(retryable)),
                    None if retry else now,
                    now,
                    effect_id,
                    attempt,
                ),
            )
            return self._require("proactive_effects", "effect_id", effect_id)

    def _insert_receipt_locked(
        self,
        effect: Mapping[str, Any],
        attempt: int,
        handler: str,
        outcome: str,
        response_json: str,
        request_sha256: str,
        external_receipt: Mapping[str, Any] | None,
        started_at: int | None,
        now: int,
    ) -> None:
        receipt_key = effect["idempotency_key"]
        if outcome == "failed":
            receipt_key = f"{receipt_key}:failed:{attempt}"
        self._conn.execute(
            "INSERT INTO proactive_outbox_receipts(receipt_id,effect_id,attempt_no,handler,"
            "idempotency_key,request_sha256,outcome,response_json,external_receipt_json,"
            "started_at,finished_at) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
            (
                new_id("rcpt"),
                effect["effect_id"],
                attempt,
                _text(handler, "handler"),
                receipt_key,
                request_sha256,
                outcome,
                response_json,
                _json(external_receipt) if external_receipt is not None else None,
                effect["started_at"] if started_at is None else started_at,
                now,
            ),
        )

    def requeue_expired_effects(self, now: int, uncertain: bool = True) -> int:
        with self._lock, self._transaction():
            result = self._conn.execute(
                "UPDATE proactive_effects SET status=CASE WHEN attempt_count>=max_attempts "
                "THEN 'failed' ELSE 'waiting' END,owner_instance_id=NULL,lease_expires_at=NULL,"
                "uncertain=?,last_error_code='lease_expired',last_error_retryable=1,"
                "finished_at=CASE WHEN attempt_count>=max_attempts THEN ? ELSE NULL END,"
                "revision=revision+1,updated_at=? WHERE status='running' AND lease_expires_at<=?",
                (int(uncertain), int(now), int(now), int(now)),
            )
            return int(result.rowcount)

    def get_effect(self, effect_id: str) -> dict[str, Any] | None:
        with self._lock:
            return self._one(
                "SELECT * FROM proactive_effects WHERE effect_id=?", (effect_id,)
            )

    def list_effects(
        self,
        *,
        ticket_id: str | None = None,
        status: str | None = None,
        limit: int = 100,
    ) -> list[dict[str, Any]]:
        limit = _limit(limit)
        if status is not None and status not in (
            "waiting",
            "running",
            "done",
            "failed",
        ):
            raise ValueError("invalid effect status")
        clauses: list[str] = []
        params: list[Any] = []
        if ticket_id is not None:
            clauses.append("ticket_id=?")
            params.append(ticket_id)
        if status is not None:
            clauses.append("status=?")
            params.append(status)
        where = " WHERE " + " AND ".join(clauses) if clauses else ""
        params.append(limit)
        with self._lock:
            return self._many(
                "SELECT * FROM proactive_effects"
                + where
                + " ORDER BY created_at,effect_id LIMIT ?",
                params,
            )

    def get_active_policy(self) -> dict[str, Any] | None:
        with self._lock:
            return self._one(
                "SELECT * FROM proactive_policy_versions WHERE status='active'"
            )

    def insert_policy_draft(
        self,
        version: int,
        content: Mapping[str, Any],
        change_summary: str,
        created_by: str,
        *,
        policy_version_id: str | None = None,
        supersedes_id: str | None = None,
    ) -> dict[str, Any]:
        if type(version) is not int or version < 1:
            raise ValueError("version must be a positive integer")
        content_json = _json(content)
        digest = sha256_hex(content_json)
        now = int(self._clock_ms())
        with self._lock, self._transaction():
            by_version = self._one(
                "SELECT * FROM proactive_policy_versions WHERE version=?", (version,)
            )
            by_hash = self._one(
                "SELECT * FROM proactive_policy_versions WHERE content_sha256=?",
                (digest,),
            )
            if by_version is not None or by_hash is not None:
                existing = by_version or by_hash
                if (
                    by_version is not None
                    and by_hash is not None
                    and by_version["policy_version_id"] == by_hash["policy_version_id"]
                ):
                    return existing
                raise ProactiveError(
                    "policy_conflict", "policy version or content is already in use"
                )
            latest = self._one(
                "SELECT MAX(version) AS version FROM proactive_policy_versions"
            )
            if (
                latest
                and latest["version"] is not None
                and version <= latest["version"]
            ):
                raise ProactiveError(
                    "policy_version_conflict", "policy versions must increase"
                )
            policy_id = policy_version_id or new_id("pol")
            self._conn.execute(
                "INSERT INTO proactive_policy_versions(policy_version_id,version,status,content_json,"
                "content_sha256,supersedes_id,change_summary,created_by,created_at) "
                "VALUES(?,?, 'draft',?,?,?,?,?,?)",
                (
                    policy_id,
                    version,
                    content_json,
                    digest,
                    supersedes_id,
                    _text(change_summary, "change_summary"),
                    _text(created_by, "created_by"),
                    now,
                ),
            )
            return self._require(
                "proactive_policy_versions", "policy_version_id", policy_id
            )

    def activate_policy(self, policy_version_id: str) -> dict[str, Any]:
        now = int(self._clock_ms())
        with self._lock, self._transaction():
            policy = self._require(
                "proactive_policy_versions", "policy_version_id", policy_version_id
            )
            if policy["status"] == "active":
                return policy
            if policy["status"] != "draft":
                raise ProactiveError(
                    "state_conflict", "only a draft policy can be activated"
                )
            active = self._get_active_policy_locked()
            self._conn.execute(
                "UPDATE proactive_policy_versions SET status='retired',retired_at=? WHERE status='active'",
                (now,),
            )
            self._conn.execute(
                "UPDATE proactive_policy_versions SET status='active',activated_at=?,supersedes_id=? "
                "WHERE policy_version_id=? AND status='draft'",
                (
                    now,
                    active["policy_version_id"] if active else policy["supersedes_id"],
                    policy_version_id,
                ),
            )
            return self._require(
                "proactive_policy_versions", "policy_version_id", policy_version_id
            )

    def _get_active_policy_locked(self) -> dict[str, Any] | None:
        return self._one(
            "SELECT * FROM proactive_policy_versions WHERE status='active'"
        )

    def list_running_evals(
        self, owner_instance_id: str | None = None
    ) -> list[dict[str, Any]]:
        return self._list_running("proactive_evals", "eval_id", owner_instance_id)

    def list_running_assignments(
        self, owner_instance_id: str | None = None
    ) -> list[dict[str, Any]]:
        return self._list_running(
            "proactive_assignments", "assignment_id", owner_instance_id
        )

    def list_running_effects(
        self, owner_instance_id: str | None = None
    ) -> list[dict[str, Any]]:
        return self._list_running("proactive_effects", "effect_id", owner_instance_id)

    def _list_running(
        self, table: str, order_column: str, owner_instance_id: str | None
    ) -> list[dict[str, Any]]:
        with self._lock:
            if owner_instance_id is None:
                return self._many(
                    f"SELECT * FROM {table} WHERE status='running' ORDER BY {order_column}"
                )
            return self._many(
                f"SELECT * FROM {table} WHERE status='running' AND owner_instance_id=? ORDER BY {order_column}",
                (owner_instance_id,),
            )
