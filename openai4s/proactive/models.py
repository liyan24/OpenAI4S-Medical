"""Validated, standard-library-only proactive work-order domain values."""

from __future__ import annotations

import hashlib
import json
import math
import uuid
from dataclasses import dataclass, field, fields
from enum import Enum
from typing import Any, Mapping, Sequence


def canonical_json(value: Any) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def sha256_hex(value: str | bytes) -> str:
    raw = value.encode("utf-8") if isinstance(value, str) else value
    return hashlib.sha256(raw).hexdigest()


def new_id(prefix: str) -> str:
    return f"{prefix}-{uuid.uuid4().hex[:24]}"


class SourceKind(str, Enum):
    DOCTOR_REQUEST = "doctor_request"
    HIS_INCREMENT = "his_increment"
    LITERATURE_WATCH = "literature_watch"
    DATA_QUALITY = "data_quality"


class Mode(str, Enum):
    SHADOW = "shadow"
    MANUAL = "manual"
    AUTO = "auto"


class Strength(str, Enum):
    EXPLICIT = "explicit"
    INFERRED = "inferred"


class EvalStatus(str, Enum):
    QUEUED = "queued"
    RUNNING = "running"
    DECIDED = "decided"
    UNAVAILABLE = "unavailable"


class DecisionKind(str, Enum):
    ACCEPT = "accept"
    STOP = "stop"
    IGNORE = "ignore"
    UNAVAILABLE = "unavailable"


class TicketPhase(str, Enum):
    QUEUED = "queued"
    PLANNING = "planning"
    AWAITING_PLAN = "awaiting_plan"
    EXECUTING = "executing"
    WAITING = "waiting"
    BLOCKED = "blocked"
    READY = "ready"
    STOPPED = "stopped"
    FAILED = "failed"
    DROPPED = "dropped"


class AssignmentStatus(str, Enum):
    PENDING = "pending"
    RUNNING = "running"
    ENDED = "ended"


class EndedReason(str, Enum):
    READY = "ready"
    WAITING = "waiting"
    BLOCKED = "blocked"
    FAILED = "failed"
    DROPPED = "dropped"
    STOPPED = "stopped"
    INTERRUPTED = "interrupted"
    SUPERSEDED = "superseded"


AssignmentEndedReason = EndedReason


class ReportKind(str, Enum):
    PROGRESS = "progress"
    WAITING = "waiting"
    READY = "ready"
    BLOCKED = "blocked"
    FAILED = "failed"
    DROPPED = "dropped"
    ATTENTION = "attention"


class AttentionKind(str, Enum):
    PLAN = "plan"
    PERMISSION = "permission"
    REVIEW = "review"
    EFFICACY = "efficacy"
    POLICY = "policy"
    RECOVERY = "recovery"
    SOURCE_ERROR = "source_error"


class EffectKind(str, Enum):
    RUN_ASSIGNMENT = "run_assignment"
    DELIVER_REPORT = "deliver_report"
    PUBLISH_ATTENTION = "publish_attention"
    NOTIFY_POLICY = "notify_policy"
    EMIT_PROJECTION = "emit_projection"


class EffectStatus(str, Enum):
    WAITING = "waiting"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


class ProactiveError(RuntimeError):
    def __init__(self, code: str, message: str, retryable: bool = False):
        self.code = str(code)
        self.message = str(message)
        self.retryable = bool(retryable)
        super().__init__(f"[{self.code}] {self.message}")


def _mapping(value: Mapping[str, Any] | None) -> Mapping[str, Any]:
    return value if value is not None else {}


def scope_is_subset(scope: Mapping[str, Any], gate_scope: Mapping[str, Any]) -> bool:
    scope = _mapping(scope)
    gate_scope = _mapping(gate_scope)
    if scope.get("project_id") != gate_scope.get("project_id"):
        return False
    departments = scope.get("department_ids", ())
    allowed = gate_scope.get("department_ids", ())
    if not isinstance(departments, (list, tuple, set, frozenset)) or not isinstance(
        allowed, (list, tuple, set, frozenset)
    ):
        return False
    try:
        return set(departments).issubset(set(allowed))
    except TypeError:
        return False


@dataclass(frozen=True)
class SourceEvent:
    external_id: str
    thread_key: str
    kind: str
    title: str
    body: Mapping[str, Any]
    evidence: Sequence[Mapping[str, Any]]
    observed_at: int
    actor_id: str | None = None
    strength_hint: Strength = Strength.INFERRED
    injection_status: str = "unavailable"

    def __post_init__(self) -> None:
        object.__setattr__(self, "strength_hint", Strength(self.strength_hint))
        if self.injection_status not in ("clean", "flagged", "unavailable"):
            raise ValueError("injection_status must be clean, flagged or unavailable")


@dataclass(frozen=True)
class SourceBatch:
    events: tuple[SourceEvent, ...]
    next_cursor: Mapping[str, Any]
    batch_key: str
    next_poll_after_s: int | None = None
    warnings: tuple[Mapping[str, Any], ...] = ()


@dataclass(frozen=True)
class GateResult:
    allowed: bool
    reason_code: str
    rule_id: str | None
    scope: Mapping[str, Any]
    strength: Strength
    mandate_template: Mapping[str, Any]
    policy_version_id: str
    checks_json: str = "{}"
    mode: Mode | str | None = None

    def __post_init__(self) -> None:
        object.__setattr__(self, "strength", Strength(self.strength))


@dataclass(frozen=True)
class Assessment:
    recommendation: DecisionKind | str
    confidence: float
    scope: Mapping[str, Any]
    evidence_refs: tuple[str, ...] = ()
    reason_code: str = ""
    rationale: str = ""
    gate_scope: Mapping[str, Any] = field(default_factory=dict, repr=False)

    def __post_init__(self) -> None:
        valid = True
        try:
            recommendation = DecisionKind(self.recommendation)
        except (TypeError, ValueError):
            recommendation = DecisionKind.UNAVAILABLE
            valid = False
        confidence = self.confidence
        if (
            isinstance(confidence, bool)
            or not isinstance(confidence, (int, float))
            or not math.isfinite(float(confidence))
            or not 0.0 <= float(confidence) <= 1.0
        ):
            valid = False
        if not isinstance(self.scope, Mapping) or not scope_is_subset(
            self.scope, self.gate_scope
        ):
            valid = False
        refs = self.evidence_refs
        if not isinstance(refs, (tuple, list)) or any(
            not isinstance(ref, str) or not ref.strip() for ref in refs
        ):
            valid = False
        if recommendation is DecisionKind.ACCEPT and not refs:
            valid = False
        object.__setattr__(
            self,
            "recommendation",
            recommendation if valid else DecisionKind.UNAVAILABLE,
        )
        object.__setattr__(
            self,
            "evidence_refs",
            tuple(refs) if isinstance(refs, (tuple, list)) else (),
        )
        if valid:
            object.__setattr__(self, "confidence", float(confidence))


@dataclass(frozen=True)
class Mandate:
    decision_id: str
    policy_version_id: str
    authorized_by: str
    authorization_kind: str
    authorization_ref: str
    strength: Strength
    project_id: str
    scope: Mapping[str, Any]
    allowed_tools: Sequence[str]
    allowed_sources: Sequence[str]
    max_rows: int
    max_turns: int
    max_cells: int
    max_runtime_s: int
    mandate_id: str = field(default_factory=lambda: new_id("mnd"))
    read_only: int = 1
    patient_export_allowed: int = 0
    efficacy_human_required: int = 1
    aggregate_only: bool = True
    small_cell_threshold: int = 5
    require_plan: bool = True
    require_result_review: bool = True
    mandate_sha256: str = ""
    created_at: int = 0

    def __post_init__(self) -> None:
        object.__setattr__(self, "strength", Strength(self.strength))
        if self.authorization_kind not in ("human", "policy_rule"):
            raise ValueError("authorization_kind must be human or policy_rule")
        for name, expected in (
            ("read_only", 1),
            ("patient_export_allowed", 0),
            ("efficacy_human_required", 1),
        ):
            value = getattr(self, name)
            if type(value) is not int or value != expected:
                raise ValueError(f"{name} must be {expected}")
        for name in ("aggregate_only", "require_plan", "require_result_review"):
            if type(getattr(self, name)) is not bool:
                raise ValueError(f"{name} must be a bool")
        for name, low, high in (
            ("small_cell_threshold", 5, None),
            ("max_rows", 1, 10000),
            ("max_turns", 1, 64),
            ("max_cells", 0, 256),
            ("max_runtime_s", 1, 86400),
        ):
            value = getattr(self, name)
            if (
                type(value) is not int
                or value < low
                or (high is not None and value > high)
            ):
                bound = f">= {low}" if high is None else f"in [{low}, {high}]"
                raise ValueError(f"{name} must be an integer {bound}")
        object.__setattr__(self, "allowed_tools", tuple(self.allowed_tools))
        object.__setattr__(self, "allowed_sources", tuple(self.allowed_sources))
        digest = sha256_hex(canonical_json(self._authorization_value()))
        if self.mandate_sha256 and self.mandate_sha256 != digest:
            raise ValueError("mandate_sha256 does not match the authorization fields")
        object.__setattr__(self, "mandate_sha256", digest)

    def _authorization_value(self) -> dict[str, Any]:
        value: dict[str, Any] = {}
        for item in fields(self):
            if item.name in ("mandate_id", "created_at", "mandate_sha256"):
                continue
            member = getattr(self, item.name)
            if isinstance(member, Enum):
                member = member.value
            elif isinstance(member, tuple):
                member = list(member)
            value[item.name] = member
        return value


@dataclass(frozen=True)
class Report:
    ticket_id: str
    ticket_seq: int
    kind: ReportKind
    summary: str
    idempotency_key: str
    report_id: str = field(default_factory=lambda: new_id("rpt"))
    assignment_id: str | None = None
    attention_kind: AttentionKind | None = None
    attention_status: str | None = None
    detail: Mapping[str, Any] = field(default_factory=dict)
    artifact_manifest: Mapping[str, Any] | None = None
    evidence: Sequence[Mapping[str, Any]] = ()
    resolved_by: str | None = None
    resolved_at: int | None = None
    created_at: int = 0

    def __post_init__(self) -> None:
        object.__setattr__(self, "kind", ReportKind(self.kind))
        if self.attention_kind is not None:
            object.__setattr__(
                self, "attention_kind", AttentionKind(self.attention_kind)
            )
        if self.attention_status not in (None, "open", "resolved"):
            raise ValueError("attention_status must be open, resolved, or None")
        if self.kind is ReportKind.ATTENTION and self.attention_kind is None:
            raise ValueError("attention reports require attention_kind")
