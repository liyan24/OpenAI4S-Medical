"""Persistent Effect claiming, idempotent handlers, and deterministic retry."""

from __future__ import annotations

import json
import time
from collections.abc import Mapping
from typing import Any, Callable, Protocol

from openai4s.proactive.models import (
    EffectKind,
    ProactiveError,
    canonical_json,
    sha256_hex,
)


class EffectHandler(Protocol):
    def __call__(self, effect: Mapping[str, Any]) -> Mapping[str, Any] | None: ...


class EffectExecutor:
    def __init__(
        self,
        repository: Any,
        *,
        owner_instance_id: str = "proactive",
        lease_ms: int = 60_000,
        base_backoff_s: int = 1,
        max_backoff_s: int = 300,
        claim_limit: int = 2,
        max_response_chars: int = 64_000,
        clock_ms: Callable[[], int] | None = None,
        paused: Callable[[], bool] | None = None,
    ):
        self._paused = paused or (lambda: False)
        self._repository = repository
        self._owner = owner_instance_id
        self._lease_ms = lease_ms
        self._base_backoff_s = base_backoff_s
        self._max_backoff_s = max_backoff_s
        self._claim_limit = claim_limit
        self._max_response_chars = max_response_chars
        self._clock_ms = clock_ms or (lambda: int(time.time() * 1000))
        self._handlers: dict[str, tuple[str, EffectHandler]] = {}

    def register(
        self,
        kind: EffectKind | str,
        handler: EffectHandler | None = None,
        *,
        name: str | None = None,
    ) -> Any:
        kind_value = EffectKind(kind).value

        def install(callback: EffectHandler) -> EffectHandler:
            if not callable(callback):
                raise TypeError("effect handler must be callable")
            if kind_value in self._handlers:
                raise ProactiveError(
                    "handler_exists", f"handler already registered: {kind_value}"
                )
            self._handlers[kind_value] = (name or kind_value, callback)
            return callback

        return install if handler is None else install(handler)

    def run_once(self, now_ms: int) -> list[dict[str, Any]]:
        if self._paused():
            return []
        self._repository.requeue_expired_effects(int(now_ms), uncertain=True)
        claimed = self._repository.claim_due_effects(
            int(now_ms), self._claim_limit, self._owner, self._lease_ms
        )
        return [self._run(effect) for effect in claimed]

    def _run(self, effect: Mapping[str, Any]) -> dict[str, Any]:
        kind = effect["kind"]
        registration = self._handlers.get(kind)
        if registration is None:
            return self._repository.fail_effect(
                effect["effect_id"],
                kind,
                "handler_unavailable",
                False,
                None,
                expected_attempt=effect["attempt_count"],
            )
        handler_name, handler = registration
        receipt = self._repository._one(
            "SELECT * FROM proactive_outbox_receipts WHERE handler=? AND idempotency_key=?",
            (handler_name, effect["idempotency_key"]),
        )
        if receipt is not None and receipt["outcome"] == "succeeded":
            return self._repository.finish_effect_success(
                effect["effect_id"],
                handler_name,
                json.loads(receipt["response_json"]),
                expected_attempt=effect["attempt_count"],
            )
        if kind == EffectKind.RUN_ASSIGNMENT.value and effect["uncertain"]:
            return self._repository.fail_effect(
                effect["effect_id"],
                handler_name,
                "recovery_required",
                False,
                None,
                expected_attempt=effect["attempt_count"],
            )
        try:
            response = handler(effect)
            if response is None:
                response = {}
            if not isinstance(response, Mapping):
                raise ProactiveError(
                    "invalid_handler_response", "handler response must be an object"
                )
            if len(canonical_json(response)) > self._max_response_chars:
                raise ProactiveError(
                    "response_too_large", "handler response exceeds the size limit"
                )
        except Exception as error:
            retryable = isinstance(error, (TimeoutError, ConnectionError)) or (
                isinstance(error, ProactiveError) and error.retryable
            )
            code = (
                error.code
                if isinstance(error, ProactiveError)
                else (
                    "handler_timeout"
                    if isinstance(error, TimeoutError)
                    else "handler_error"
                )
            )
            next_attempt = self.next_attempt_at(effect, int(self._clock_ms()))
            return self._repository.fail_effect(
                effect["effect_id"],
                handler_name,
                code,
                retryable,
                next_attempt,
                expected_attempt=effect["attempt_count"],
            )
        return self._repository.finish_effect_success(
            effect["effect_id"],
            handler_name,
            response,
            expected_attempt=effect["attempt_count"],
        )

    def next_attempt_at(self, effect: Mapping[str, Any], now_ms: int) -> int:
        attempt = int(effect["attempt_count"])
        base = min(
            self._max_backoff_s,
            self._base_backoff_s * 2 ** (attempt - 1),
        )
        digest = sha256_hex(f"{effect['effect_id']}{attempt}")
        jitter = 0.8 + (int(digest[:8], 16) / 0xFFFFFFFF) * 0.4
        return int(now_ms) + round(base * jitter * 1000)

    def supersede(self, effect_id: str, reason: str) -> dict[str, Any]:
        repository = self._repository
        now = int(self._clock_ms())
        with repository._lock, repository._transaction():
            effect = repository._require("proactive_effects", "effect_id", effect_id)
            if effect["status"] == "done":
                return effect
            if effect["status"] == "failed":
                raise ProactiveError(
                    "state_conflict", "a failed Effect cannot be superseded"
                )
            handler = self._handlers.get(effect["kind"], (effect["kind"], None))[0]
            existing = repository._one(
                "SELECT * FROM proactive_outbox_receipts WHERE handler=? AND idempotency_key=?",
                (handler, effect["idempotency_key"]),
            )
            if existing is None:
                repository._insert_receipt_locked(
                    effect,
                    effect["attempt_count"],
                    handler,
                    "superseded",
                    canonical_json({"reason": reason}),
                    effect["payload_sha256"],
                    None,
                    effect["started_at"],
                    now,
                )
            repository._conn.execute(
                "UPDATE proactive_effects SET status='done',owner_instance_id=NULL,"
                "lease_expires_at=NULL,last_error_code=?,last_error_retryable=0,"
                "finished_at=?,revision=revision+1,updated_at=? WHERE effect_id=?",
                (reason, now, now, effect_id),
            )
            return repository._require("proactive_effects", "effect_id", effect_id)
