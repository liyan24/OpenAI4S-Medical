"""Assignment persistence helpers and independent worker capacities."""

from __future__ import annotations

import threading
import time
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, Callable

from openai4s.proactive.models import (
    AssignmentStatus,
    AttentionKind,
    EndedReason,
    ProactiveError,
    ReportKind,
    canonical_json,
    new_id,
)


@dataclass
class WorkerSlotLease:
    allocator: "WorkerSlotAllocator"
    kind: str
    active: bool = True

    def release(self) -> None:
        if self.active:
            self.active = False
            self.allocator.release(self.kind)

    def __enter__(self) -> "WorkerSlotLease":
        return self

    def __exit__(self, *args: Any) -> None:
        self.release()


class WorkerSlotAllocator:
    KINDS = frozenset(("auto", "human", "eval", "effect"))

    def __init__(
        self,
        config: Any = None,
        *,
        auto_slots: int | None = None,
        human_slots: int | None = None,
        eval_slots: int | None = None,
        effect_slots: int | None = None,
        queue_limit: int = 64,
        monotonic: Callable[[], float] = time.monotonic,
    ):
        self._limits = {
            "auto": (
                auto_slots
                if auto_slots is not None
                else getattr(config, "worker_slots", 2)
            ),
            "human": (
                human_slots
                if human_slots is not None
                else getattr(config, "human_reserved_slots", 1)
            ),
            "eval": (
                eval_slots
                if eval_slots is not None
                else getattr(config, "eval_slots", 1)
            ),
            "effect": (
                effect_slots
                if effect_slots is not None
                else getattr(config, "effect_slots", 2)
            ),
        }
        if any(type(value) is not int or value < 1 for value in self._limits.values()):
            raise ValueError("worker slot limits must be positive integers")
        if type(queue_limit) is not int or queue_limit < 0:
            raise ValueError("queue_limit must be non-negative")
        self._queue_limit = queue_limit
        self._monotonic = monotonic
        self._condition = threading.Condition()
        self._used = {kind: 0 for kind in self.KINDS}
        self._waiting = 0

    def acquire(
        self,
        kind: str,
        timeout_s: float = 30.0,
        *,
        cancel_event: threading.Event | None = None,
    ) -> WorkerSlotLease:
        if kind not in self.KINDS:
            raise ValueError(f"unknown worker slot: {kind}")
        deadline = self._monotonic() + max(0.0, float(timeout_s))
        with self._condition:
            if self._used[kind] < self._limits[kind]:
                self._used[kind] += 1
                return WorkerSlotLease(self, kind)
            if self._waiting >= self._queue_limit:
                raise ProactiveError("queue_full", "worker slot queue is full", True)
            self._waiting += 1
            try:
                while self._used[kind] >= self._limits[kind]:
                    if cancel_event is not None and cancel_event.is_set():
                        raise ProactiveError(
                            "cancelled", "worker slot wait was cancelled"
                        )
                    remaining = deadline - self._monotonic()
                    if remaining <= 0:
                        raise ProactiveError(
                            "slot_timeout", "worker slot wait timed out", True
                        )
                    self._condition.wait(min(remaining, 0.1))
                self._used[kind] += 1
                return WorkerSlotLease(self, kind)
            finally:
                self._waiting -= 1

    def release(self, kind: str) -> None:
        if kind not in self.KINDS:
            raise ValueError(f"unknown worker slot: {kind}")
        with self._condition:
            if self._used[kind] <= 0:
                raise ProactiveError("slot_not_acquired", f"no {kind} slot is acquired")
            self._used[kind] -= 1
            self._condition.notify_all()

    def snapshot(self) -> dict[str, dict[str, int]]:
        with self._condition:
            return {
                kind: {"used": self._used[kind], "limit": self._limits[kind]}
                for kind in sorted(self.KINDS)
            }


class AssignmentService:
    def __init__(self, repository: Any, allocator: WorkerSlotAllocator | None = None):
        self._repository = repository
        self._allocator = allocator
        self._leases: dict[str, WorkerSlotLease] = {}
        self._lock = threading.Lock()

    def enqueue(
        self,
        ticket_id: str,
        worker_slot: str = "auto",
        *,
        recovery_of: str | None = None,
        input_id: str | None = None,
        idempotency_key: str | None = None,
        recovery_note: str | None = None,
    ) -> dict[str, Any]:
        ticket = self._repository.get_ticket(ticket_id)
        if ticket is None:
            raise ProactiveError("not_found", f"ticket not found: {ticket_id}")
        if any(
            row["status"] in ("pending", "running")
            for row in self._repository.list_assignments(ticket_id)
        ):
            raise ProactiveError(
                "live_assignment_exists", "ticket already has a live assignment"
            )
        return self._repository.enqueue_assignment(
            ticket_id,
            worker_slot,
            recovery_of=recovery_of,
            input_id=input_id,
            idempotency_key=idempotency_key,
            recovery_note=recovery_note,
        )

    def claim(
        self,
        assignment_id: str,
        owner_instance_id: str,
        execution_id: str | None = None,
        *,
        expected_revision: int | None = None,
        timeout_s: float = 30.0,
        cancel_event: threading.Event | None = None,
    ) -> dict[str, Any]:
        current = self._repository._one(
            "SELECT * FROM proactive_assignments WHERE assignment_id=?",
            (assignment_id,),
        )
        if current is None:
            raise ProactiveError("not_found", f"assignment not found: {assignment_id}")
        lease = None
        if self._allocator is not None:
            lease = self._allocator.acquire(
                current["worker_slot"] or "auto",
                timeout_s,
                cancel_event=cancel_event,
            )
        try:
            claimed = self._repository.claim_assignment(
                assignment_id, owner_instance_id, execution_id, expected_revision
            )
        except Exception:
            if lease is not None:
                lease.release()
            raise
        if lease is not None:
            with self._lock:
                self._leases[assignment_id] = lease
        return claimed

    def finish(
        self,
        assignment_id: str,
        ended_reason: EndedReason | str,
        *,
        expected_status: AssignmentStatus | str = AssignmentStatus.RUNNING,
        turn_status: str | None = None,
        artifact_manifest: str | Mapping[str, Any] | None = None,
        report: Mapping[str, Any] | None = None,
        error_code: str | None = None,
        plan_id: str | None = None,
        review_ref: str | None = None,
        expected_revision: int | None = None,
    ) -> dict[str, Any]:
        try:
            if report is not None:
                return self._finish_with_report(
                    assignment_id,
                    expected_status,
                    ended_reason,
                    turn_status,
                    artifact_manifest,
                    report,
                    error_code,
                    plan_id,
                    review_ref,
                    expected_revision,
                )
            return self._repository.finish_assignment(
                assignment_id,
                expected_status,
                ended_reason,
                turn_status,
                artifact_manifest,
                error_code=error_code,
                plan_id=plan_id,
                review_ref=review_ref,
                expected_revision=expected_revision,
            )
        finally:
            self._release(assignment_id)

    def _finish_with_report(
        self,
        assignment_id: str,
        expected_status: AssignmentStatus | str,
        ended_reason: EndedReason | str,
        turn_status: str | None,
        artifact_manifest: str | Mapping[str, Any] | None,
        report: Mapping[str, Any],
        error_code: str | None,
        plan_id: str | None,
        review_ref: str | None,
        expected_revision: int | None,
    ) -> dict[str, Any]:
        status = AssignmentStatus(expected_status).value
        if status == AssignmentStatus.ENDED.value:
            raise ValueError("expected_status must be pending or running")
        reason = EndedReason(ended_reason).value
        summary = report.get("summary")
        if not isinstance(summary, str) or not summary.strip():
            raise ProactiveError(
                "invalid_report", "terminal report summary is required"
            )
        attention = report.get("attention_kind")
        if attention is not None:
            attention = AttentionKind(attention).value
        report_key = str(
            report.get("idempotency_key", f"assignment-report:{assignment_id}")
        )
        if not report_key.strip():
            raise ProactiveError("invalid_report", "report idempotency_key is required")
        repository = self._repository
        now = int(repository._clock_ms())
        with repository._lock, repository._transaction():
            current = repository._require(
                "proactive_assignments", "assignment_id", assignment_id
            )
            if current["status"] == AssignmentStatus.ENDED.value:
                if current["ended_reason"] == reason:
                    return current
                raise ProactiveError(
                    "state_conflict", "a terminal Assignment cannot be rewritten"
                )
            expected = (
                current["revision"] if expected_revision is None else expected_revision
            )
            manifest = (
                artifact_manifest
                if isinstance(artifact_manifest, str) or artifact_manifest is None
                else canonical_json(artifact_manifest)
            )
            detail_json = canonical_json(report.get("detail", {}))
            report_manifest = report.get("artifact_manifest")
            report_manifest_json = (
                canonical_json(report_manifest) if report_manifest is not None else None
            )
            evidence_json = canonical_json(list(report.get("evidence", ())))
            result = repository._conn.execute(
                "UPDATE proactive_assignments SET status='ended',ended_reason=?,turn_status=?,"
                "artifact_manifest_json=?,error_code=?,plan_id=?,review_ref=?,"
                "owner_instance_id=NULL,ended_at=?,revision=revision+1,updated_at=? "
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
            repository._conn.execute(
                "UPDATE proactive_tickets SET status=?,phase=?,end_reason=?,"
                "current_assignment_id=NULL,ended_at=?,revision=revision+1,updated_at=? "
                "WHERE ticket_id=? AND current_assignment_id=?",
                (
                    "ended" if ended else "open",
                    phase,
                    reason if ended else None,
                    now if ended else None,
                    now,
                    current["ticket_id"],
                    assignment_id,
                ),
            )
            kind = self._report_kind(EndedReason(reason)).value
            repository._conn.execute(
                "INSERT INTO proactive_reports(report_id,ticket_id,assignment_id,ticket_seq,"
                "kind,attention_kind,attention_status,summary,detail_json,"
                "artifact_manifest_json,evidence_json,idempotency_key,created_at) "
                "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    new_id("rpt"),
                    current["ticket_id"],
                    assignment_id,
                    current["ticket_seq"],
                    kind,
                    attention,
                    "open" if attention else None,
                    summary.strip(),
                    detail_json,
                    report_manifest_json,
                    evidence_json,
                    report_key,
                    now,
                ),
            )
            return repository._require(
                "proactive_assignments", "assignment_id", assignment_id
            )

    @staticmethod
    def _report_kind(reason: EndedReason) -> ReportKind:
        return {
            EndedReason.READY: ReportKind.READY,
            EndedReason.WAITING: ReportKind.WAITING,
            EndedReason.BLOCKED: ReportKind.BLOCKED,
            EndedReason.FAILED: ReportKind.FAILED,
            EndedReason.DROPPED: ReportKind.DROPPED,
            EndedReason.STOPPED: ReportKind.BLOCKED,
            EndedReason.INTERRUPTED: ReportKind.BLOCKED,
            EndedReason.SUPERSEDED: ReportKind.DROPPED,
        }[reason]

    def append_terminal_report(
        self, assignment: Mapping[str, Any], report: Mapping[str, Any]
    ) -> dict[str, Any]:
        summary = report.get("summary")
        if not isinstance(summary, str) or not summary.strip():
            raise ProactiveError(
                "invalid_report", "terminal report summary is required"
            )
        reason = EndedReason(assignment["ended_reason"])
        kind = {
            EndedReason.READY: ReportKind.READY,
            EndedReason.WAITING: ReportKind.WAITING,
            EndedReason.BLOCKED: ReportKind.BLOCKED,
            EndedReason.FAILED: ReportKind.FAILED,
            EndedReason.DROPPED: ReportKind.DROPPED,
            EndedReason.STOPPED: ReportKind.BLOCKED,
            EndedReason.INTERRUPTED: ReportKind.BLOCKED,
            EndedReason.SUPERSEDED: ReportKind.DROPPED,
        }[reason]
        return self._repository.append_report(
            assignment["ticket_id"],
            assignment["ticket_seq"],
            kind,
            summary,
            str(
                report.get(
                    "idempotency_key",
                    f"assignment-report:{assignment['assignment_id']}",
                )
            ),
            assignment_id=assignment["assignment_id"],
            attention_kind=report.get("attention_kind"),
            detail=report.get("detail", {}),
            artifact_manifest=report.get("artifact_manifest"),
            evidence=report.get("evidence", ()),
        )

    def _release(self, assignment_id: str) -> None:
        with self._lock:
            lease = self._leases.pop(assignment_id, None)
        if lease is not None:
            lease.release()
