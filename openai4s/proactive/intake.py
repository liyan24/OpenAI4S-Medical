"""Bounded, idempotent SourceBatch intake."""

from __future__ import annotations

import math
import time
from collections.abc import Mapping, Sequence
from dataclasses import asdict, replace
from typing import Any, Callable

from openai4s.proactive.models import (
    ProactiveError,
    SourceBatch,
    SourceEvent,
    canonical_json,
)
from openai4s.proactive.sources.base import SourceError


class IntakeService:
    def __init__(
        self,
        repository: Any,
        *,
        clock_ms: Callable[[], int] | None = None,
        max_event_chars: int = 128_000,
        max_text_chars: int = 32_000,
        max_depth: int = 8,
        max_array_length: int = 256,
        max_evidence_items: int = 64,
    ):
        self._repository = repository
        self._clock_ms = clock_ms or (lambda: int(time.time() * 1000))
        self._max_event_chars = max_event_chars
        self._max_text_chars = max_text_chars
        self._max_depth = max_depth
        self._max_array_length = max_array_length
        self._max_evidence_items = max_evidence_items

    def accept_batch(self, source_id: str, batch: SourceBatch) -> dict[str, Any]:
        if not isinstance(batch, SourceBatch):
            raise ProactiveError("invalid_trigger", "batch must be a SourceBatch")
        if not isinstance(batch.batch_key, str) or not batch.batch_key.strip():
            raise ProactiveError("invalid_trigger", "batch_key must be non-empty")
        if batch.next_poll_after_s is not None and (
            type(batch.next_poll_after_s) is not int or batch.next_poll_after_s < 0
        ):
            raise ProactiveError(
                "invalid_trigger", "next_poll_after_s must be non-negative"
            )
        if self._repository.get_source(source_id) is None:
            raise SourceError(
                "source_not_found", False, "proactive source was not found"
            )
        self._validate_cursor(batch.next_cursor)
        if not isinstance(batch.events, tuple) or any(
            not isinstance(event, SourceEvent) for event in batch.events
        ):
            raise ProactiveError(
                "invalid_trigger", "batch events must be SourceEvent values"
            )
        events = [self._validate_event(event) for event in batch.events]
        try:
            result = self._repository.insert_intake(
                source_id, events, batch.next_cursor, batch.batch_key
            )
        except (ProactiveError, SourceError):
            raise
        except Exception as error:
            raise SourceError(
                "intake_unavailable",
                True,
                "proactive intake is temporarily unavailable",
            ) from error
        next_poll = (
            None
            if batch.next_poll_after_s is None
            else int(self._clock_ms()) + batch.next_poll_after_s * 1000
        )
        if next_poll is not None:
            result["source"] = self._repository.record_source_poll_result(
                source_id, True, next_poll_at=next_poll
            )
        return result

    def _validate_event(self, event: SourceEvent) -> SourceEvent:
        for name in ("external_id", "thread_key", "kind", "title"):
            value = getattr(event, name)
            if not isinstance(value, str) or not value.strip():
                raise ProactiveError("invalid_trigger", f"{name} must be non-empty")
        if type(event.observed_at) is not int or event.observed_at < 0:
            raise ProactiveError(
                "invalid_trigger", "observed_at must be a non-negative integer"
            )
        if (
            not isinstance(event.body, Mapping)
            or not isinstance(event.evidence, Sequence)
            or isinstance(event.evidence, (str, bytes, bytearray))
        ):
            raise ProactiveError(
                "invalid_trigger", "body or evidence has an invalid type"
            )
        if not event.evidence or len(event.evidence) > self._max_evidence_items:
            raise ProactiveError("invalid_trigger", "evidence item count is invalid")
        body = self._clean(event.body, 1)
        evidence = self._clean(list(event.evidence), 1)
        for item in evidence:
            if not isinstance(item, Mapping) or not any(
                item.get(key) for key in ("id", "ref", "evidence_id", "url", "sha256")
            ):
                raise ProactiveError(
                    "invalid_trigger", "evidence reference is incomplete"
                )
        cleaned = replace(
            event,
            external_id=self._clean(event.external_id, 1),
            thread_key=self._clean(event.thread_key, 1),
            kind=self._clean(event.kind, 1),
            title=self._clean(event.title, 1),
            body=body,
            evidence=tuple(evidence),
            actor_id=self._clean(event.actor_id, 1) if event.actor_id else None,
        )
        try:
            encoded = canonical_json(asdict(cleaned))
        except (TypeError, ValueError) as error:
            raise ProactiveError(
                "invalid_trigger", "event is not JSON serializable"
            ) from error
        if len(encoded) > self._max_event_chars:
            raise ProactiveError("invalid_trigger", "event exceeds the size limit")
        # Screening happens at intake, not at decision time: auto mode must
        # never act on unscreened text, and manual/shadow keeps flagged
        # content for a human to judge.
        from openai4s.security.injection import scan_tool_result

        verdict = scan_tool_result(encoded[:32768])
        return replace(
            cleaned,
            injection_status="flagged" if verdict.injected else "clean",
        )

    def _clean(self, value: Any, depth: int) -> Any:
        if depth > self._max_depth:
            raise ProactiveError("invalid_trigger", "event nesting is too deep")
        if value is None or isinstance(value, (bool, int)):
            return value
        if isinstance(value, float):
            if not math.isfinite(value):
                raise ProactiveError("invalid_trigger", "event numbers must be finite")
            return value
        if isinstance(value, str):
            if len(value) > self._max_text_chars:
                raise ProactiveError(
                    "invalid_trigger", "event text exceeds the size limit"
                )
            return "".join(
                char
                for char in value
                if char in "\n\r\t" or ord(char) >= 32 and ord(char) != 127
            )
        if isinstance(value, Mapping):
            if len(value) > self._max_array_length:
                raise ProactiveError("invalid_trigger", "event object is too large")
            cleaned: dict[str, Any] = {}
            for key, member in value.items():
                if not isinstance(key, str) or not key:
                    raise ProactiveError(
                        "invalid_trigger", "event object keys must be strings"
                    )
                cleaned[self._clean(key, depth + 1)] = self._clean(member, depth + 1)
            return cleaned
        if isinstance(value, Sequence) and not isinstance(
            value, (str, bytes, bytearray)
        ):
            if len(value) > self._max_array_length:
                raise ProactiveError("invalid_trigger", "event array is too large")
            return [self._clean(member, depth + 1) for member in value]
        raise ProactiveError("invalid_trigger", "event contains a non-JSON value")

    def _validate_cursor(self, cursor: Mapping[str, Any]) -> None:
        if not isinstance(cursor, Mapping):
            raise ProactiveError("invalid_cursor", "next_cursor must be an object")
        try:
            encoded = canonical_json(cursor)
        except (TypeError, ValueError) as error:
            raise ProactiveError(
                "invalid_cursor", "next_cursor is not JSON serializable"
            ) from error
        if len(encoded) > 16_000:
            raise ProactiveError("invalid_cursor", "next_cursor exceeds the size limit")
        self._clean(cursor, 1)
