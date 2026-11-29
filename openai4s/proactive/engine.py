"""Single-writer command loop and daemon recovery for proactive work orders."""

from __future__ import annotations

import threading
import time
from collections import deque
from concurrent.futures import Future
from dataclasses import dataclass, field
from typing import Any, Callable, Mapping

from openai4s.proactive.effects import EffectExecutor
from openai4s.proactive.models import (
    DecisionKind,
    GateResult,
    ProactiveError,
    Strength,
    canonical_json,
)


@dataclass(frozen=True)
class Command:
    name: str
    payload: Mapping[str, Any] = field(default_factory=dict)


class ProactiveEngine:
    def __init__(
        self,
        config: Any,
        *,
        services: Mapping[str, Any] | None = None,
        repository: Any = None,
        store_provider: Callable[[], Any] | None = None,
        owner_instance_id: str = "proactive",
        clock_ms: Callable[[], int] | None = None,
        monotonic: Callable[[], float] = time.monotonic,
        close_timeout_s: float = 5.0,
    ):
        self._config = config
        self._services = dict(services or {})
        self._repository = repository
        self._store_provider = store_provider
        self._owner = owner_instance_id
        self._clock_ms = clock_ms or (lambda: int(time.time() * 1000))
        self._monotonic = monotonic
        self._close_timeout_s = close_timeout_s
        self._commands: deque[tuple[Command, Future[Any]]] = deque()
        self._condition = threading.Condition()
        self._pending = 0
        self._closing = False
        self._stopped = False
        self._thread: threading.Thread | None = None

    @property
    def running(self) -> bool:
        with self._condition:
            return self._thread is not None and self._thread.is_alive()

    def submit(self, command: Command | tuple[Any, ...]) -> Future[Any]:
        command = self._command(command)
        with self._condition:
            if not getattr(self._config, "enabled", False):
                raise ProactiveError("disabled", "proactive engine is disabled")
            if self._closing:
                raise ProactiveError("engine_closed", "proactive engine is closing")
            future: Future[Any] = Future()
            self._commands.append((command, future))
            self._pending += 1
            if self._thread is None:
                self._thread = threading.Thread(
                    target=self._run,
                    name="proactive-engine",
                    daemon=True,
                )
                self._thread.start()
            self._condition.notify_all()
            return future

    def _run(self) -> None:
        while True:
            with self._condition:
                while not self._commands and not self._closing:
                    self._condition.wait()
                if not self._commands:
                    if self._closing:
                        self._stopped = True
                        self._condition.notify_all()
                        return
                    continue
                command, future = self._commands.popleft()
            if not future.set_running_or_notify_cancel():
                with self._condition:
                    self._pending -= 1
                    self._condition.notify_all()
                continue
            try:
                if self._closing and command.name in (
                    "evals.run_once",
                    "effects.run_once",
                    "run_eval",
                    "run_effects",
                ):
                    raise ProactiveError("engine_closed", "new claims are stopped")
                result = self._dispatch(command)
            except BaseException as error:
                future.set_exception(error)
            else:
                future.set_result(result)
            finally:
                with self._condition:
                    self._pending -= 1
                    self._condition.notify_all()

    def _dispatch(self, command: Command) -> Any:
        if command.name == "recover":
            return self.recover(**dict(command.payload))
        bound_service = command.payload.get("_bound_service")
        if bound_service is not None:
            method = command.name.rsplit(".", 1)[-1]
            payload = {
                key: value
                for key, value in command.payload.items()
                if key != "_bound_service"
            }
            return getattr(bound_service, method)(**payload)
        aliases = {
            "run_eval": ("evals", "run_once"),
            "run_effects": ("effects", "run_once"),
            "accept": ("tickets", "accept"),
            "stop": ("tickets", "stop"),
            "resume": ("tickets", "resume"),
        }
        service_name, separator, method = command.name.partition(".")
        if not separator:
            service_name, method = aliases.get(command.name, (command.name, "run_once"))
        service = self._services.get(service_name)
        if service is None or not hasattr(service, method):
            raise ProactiveError("unknown_command", f"unknown command: {command.name}")
        return getattr(service, method)(**dict(command.payload))

    def recover(self) -> dict[str, int]:
        counts = {
            "evals_queued": 0,
            "evals_unavailable": 0,
            "assignments_interrupted": 0,
            "effects_requeued": 0,
            "effects_superseded": 0,
            "assignments_recovered": 0,
            "sources_due": 0,
        }
        if not getattr(self._config, "enabled", False):
            return counts
        repository = self._resolve_repository()
        now = int(self._clock_ms())
        for evaluation in repository.list_running_evals():
            if evaluation.get("owner_instance_id") == self._owner:
                continue
            if evaluation["assessment_attempts"] >= int(
                getattr(self._config, "max_assessment_attempts", 3)
            ):
                gate = GateResult(
                    False,
                    "recovery",
                    None,
                    {"project_id": "", "department_ids": []},
                    Strength.INFERRED,
                    {},
                    evaluation["policy_version_id"],
                )
                repository.finish_eval(
                    evaluation["eval_id"],
                    gate,
                    None,
                    DecisionKind.UNAVAILABLE,
                    reason_code="daemon_recovered",
                    decided_by="recovery",
                    expected_revision=evaluation["revision"],
                    error_code="daemon_recovered",
                )
                counts["evals_unavailable"] += 1
            else:
                with repository._lock, repository._transaction():
                    result = repository._conn.execute(
                        "UPDATE proactive_evals SET status='queued',assessment_status='pending',"
                        "owner_instance_id=NULL,lease_expires_at=NULL,error_code='daemon_recovered',"
                        "queued_at=?,revision=revision+1,updated_at=? WHERE eval_id=? "
                        "AND status='running' AND revision=?",
                        (now, now, evaluation["eval_id"], evaluation["revision"]),
                    )
                    counts["evals_queued"] += int(result.rowcount)

        interrupted: list[dict[str, Any]] = []
        for assignment in repository.list_running_assignments():
            if assignment.get("owner_instance_id") == self._owner:
                continue
            note = canonical_json(
                {
                    "old_assignment_id": assignment["assignment_id"],
                    "last_turn_status": assignment.get("turn_status"),
                    "last_plan_id": assignment.get("plan_id"),
                    "artifact_manifest_json": assignment.get("artifact_manifest_json"),
                    "execution_id": assignment.get("execution_id"),
                    "kernel_generation": "unknown",
                }
            )
            with repository._lock, repository._transaction():
                result = repository._conn.execute(
                    "UPDATE proactive_assignments SET status='ended',ended_reason='interrupted',"
                    "owner_instance_id=NULL,recovery_note=?,ended_at=?,revision=revision+1,"
                    "updated_at=? WHERE assignment_id=? AND status='running' AND revision=?",
                    (
                        note,
                        now,
                        now,
                        assignment["assignment_id"],
                        assignment["revision"],
                    ),
                )
                if result.rowcount == 1:
                    repository._conn.execute(
                        "UPDATE proactive_tickets SET status='open',phase='blocked',"
                        "current_assignment_id=NULL,end_reason=NULL,ended_at=NULL,"
                        "revision=revision+1,updated_at=? WHERE ticket_id=?",
                        (now, assignment["ticket_id"]),
                    )
                    assignment = dict(assignment)
                    assignment["recovery_note"] = note
                    interrupted.append(assignment)
            counts["assignments_interrupted"] += 1

        with repository._lock, repository._transaction():
            result = repository._conn.execute(
                "UPDATE proactive_effects SET status=CASE WHEN kind='run_assignment' THEN 'waiting' "
                "WHEN attempt_count>=max_attempts THEN 'failed' ELSE 'waiting' END,"
                "owner_instance_id=NULL,lease_expires_at=NULL,"
                "uncertain=1,last_error_code='daemon_recovered',last_error_retryable=1,"
                "revision=revision+1,updated_at=? WHERE status='running' "
                "AND (owner_instance_id IS NULL OR owner_instance_id<>?)",
                (now, self._owner),
            )
            counts["effects_requeued"] = int(result.rowcount)

        effects = self._services.get("effects") or EffectExecutor(
            repository, owner_instance_id=self._owner, clock_ms=self._clock_ms
        )
        for assignment in interrupted:
            ticket = repository.get_ticket(assignment["ticket_id"])
            for effect in repository.list_effects(
                ticket_id=assignment["ticket_id"], limit=200
            ):
                if (
                    effect["assignment_id"] == assignment["assignment_id"]
                    and effect["kind"] == "run_assignment"
                    and effect["status"] in ("waiting", "running")
                ):
                    effects.supersede(effect["effect_id"], "superseded")
                    counts["effects_superseded"] += 1
            if ticket is None or ticket["status"] != "open":
                continue
            previous = repository.list_assignments(ticket["ticket_id"])
            recovery_count = sum(1 for row in previous if row.get("recovery_of"))
            if recovery_count >= int(getattr(self._config, "max_recovery_attempts", 2)):
                continue
            repository.enqueue_assignment(
                ticket["ticket_id"],
                assignment.get("worker_slot") or "auto",
                recovery_of=assignment["assignment_id"],
                idempotency_key=f"recovery:{assignment['assignment_id']}:{recovery_count + 1}",
                recovery_note=assignment["recovery_note"],
            )
            counts["assignments_recovered"] += 1

        with repository._lock, repository._transaction():
            rows = repository._many("SELECT * FROM proactive_sources WHERE enabled=1")
            for source in rows:
                due = (
                    None
                    if source["kind"] == "doctor_request"
                    else (
                        now
                        if source["next_poll_at"] is None
                        or source["next_poll_at"] <= now
                        else source["next_poll_at"]
                    )
                )
                if (
                    source["kind"] != "doctor_request"
                    and due == now
                    and source["next_poll_at"] != now
                ):
                    counts["sources_due"] += 1
                repository._conn.execute(
                    "UPDATE proactive_sources SET next_poll_at=?,updated_at=? WHERE source_id=?",
                    (due, now, source["source_id"]),
                )
        return counts

    def close(self, timeout_s: float | None = None) -> bool:
        timeout = self._close_timeout_s if timeout_s is None else float(timeout_s)
        deadline = self._monotonic() + max(0.0, timeout)
        with self._condition:
            self._closing = True
            self._condition.notify_all()
            while self._pending and not self._stopped:
                remaining = deadline - self._monotonic()
                if remaining <= 0:
                    return False
                self._condition.wait(remaining)
            if not self._pending:
                self._stopped = True
                self._condition.notify_all()
            thread = self._thread
        if thread is not None and thread is not threading.current_thread():
            thread.join(max(0.0, deadline - self._monotonic()))
        with self._condition:
            return self._pending == 0 and self._stopped

    def _resolve_repository(self) -> Any:
        if self._store_provider is not None:
            store = self._store_provider()
            return store.proactive if hasattr(store, "proactive") else store
        if self._repository is not None:
            return self._repository
        raise ProactiveError(
            "store_unavailable", "no proactive Store provider is configured"
        )

    @staticmethod
    def _command(value: Command | tuple[Any, ...]) -> Command:
        if isinstance(value, Command):
            return value
        if isinstance(value, tuple) and len(value) == 2 and isinstance(value[0], str):
            payload = value[1]
            if isinstance(payload, Mapping):
                return Command(value[0], payload)
        raise TypeError("command must be Command(name, payload) or (name, payload)")

    def __enter__(self) -> "ProactiveEngine":
        return self

    def __exit__(self, *args: Any) -> None:
        self.close()
