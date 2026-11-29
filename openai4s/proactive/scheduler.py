"""Wall-clock Source schedules with monotonic-loop friendly polling."""

from __future__ import annotations

import json
import time
from collections.abc import Mapping
from typing import Any, Callable

from openai4s.proactive.intake import IntakeService
from openai4s.proactive.models import ProactiveError, canonical_json, sha256_hex
from openai4s.proactive.sources.base import Source, SourceContext, SourceError

_INTERVAL_FIELDS = {
    "his_increment": "his_increment_interval_s",
    "literature_watch": "literature_interval_s",
    "data_quality": "data_quality_interval_s",
}


def deterministic_jitter(source_id: str) -> float:
    value = int(sha256_hex(source_id)[:8], 16) % 2001
    return (value - 1000) / 10000


def poll_delay_s(source_id: str, interval_s: int, *, error_count: int = 0) -> int:
    if type(interval_s) is not int or interval_s < 1:
        raise ValueError("interval_s must be positive")
    if type(error_count) is not int or error_count < 0:
        raise ValueError("error_count must be non-negative")
    base = min(3600, interval_s * (2**error_count)) if error_count else interval_s
    return max(1, round(base * (1 + deterministic_jitter(source_id))))


class SourceScheduler:
    def __init__(
        self,
        repository: Any,
        sources: Mapping[str, Source],
        context: SourceContext,
        evals: Any,
        config: Any,
        *,
        intake: IntakeService | None = None,
        clock_ms: Callable[[], int] | None = None,
    ):
        self._repository = repository
        self._sources = dict(sources)
        self._context = context
        self._evals = evals
        self._config = config
        self._clock_ms = clock_ms or (lambda: int(time.time() * 1000))
        self._intake = intake or IntakeService(repository, clock_ms=self._clock_ms)

    def due_sources(self, now_ms: int) -> list[dict[str, Any]]:
        return [
            row
            for row in self._repository.list_sources()
            if row["kind"] in self._sources
            and bool(row["enabled"])
            and (row["next_poll_at"] is None or int(row["next_poll_at"]) <= int(now_ms))
        ]

    def poll_due(self, now_ms: int) -> list[dict[str, Any]]:
        return [
            self.poll_once(row["source_id"], now_ms) for row in self.due_sources(now_ms)
        ]

    def poll_once(self, source_id: str, now_ms: int) -> dict[str, Any]:
        row = self._repository.get_source(source_id)
        if row is None:
            raise ProactiveError("source_not_found", "proactive source was not found")
        if not row["enabled"] or row["kind"] not in self._sources:
            return {"source": row, "skipped": "disabled"}
        try:
            cursor = json.loads(row["cursor_json"])
            if not isinstance(cursor, Mapping):
                raise SourceError(
                    "invalid_cursor", False, "source cursor must be an object"
                )
            batch = self._sources[row["kind"]].poll(self._context, cursor, int(now_ms))
            intake = self._intake.accept_batch(source_id, batch)
        except Exception as error:
            return self._failure(row, error, int(now_ms))
        interval = self._interval(row, batch.next_poll_after_s)
        next_poll_at = int(now_ms) + poll_delay_s(source_id, interval) * 1000
        source = self._repository.record_source_poll_result(
            source_id, True, next_poll_at=next_poll_at
        )
        evaluation = None
        evaluation_error = None
        try:
            evaluation = self._evals.run_once(int(now_ms))
        except Exception as error:
            evaluation_error = self._error_code(error)
        return {
            "source": source,
            "intake": intake,
            "eval": evaluation,
            "eval_error_code": evaluation_error,
            "attention": None,
        }

    def source_attentions(self) -> list[dict[str, Any]]:
        attentions = [
            self._attention(row, str(row["last_error_code"] or "source_unavailable"))
            for row in self._repository.list_sources()
            if int(row["consecutive_errors"]) >= 3
        ]
        return sorted(attentions, key=lambda item: item["dedup_key"])

    def close(self) -> None:
        for source in self._sources.values():
            source.close()

    def _failure(
        self, row: Mapping[str, Any], error: Exception, now_ms: int
    ) -> dict[str, Any]:
        code = self._error_code(error)
        error_count = int(row["consecutive_errors"]) + 1
        interval = self._interval(row, None)
        next_poll_at = (
            now_ms
            + poll_delay_s(str(row["source_id"]), interval, error_count=error_count)
            * 1000
        )
        source = self._repository.record_source_poll_result(
            str(row["source_id"]),
            False,
            error_code=code,
            next_poll_at=next_poll_at,
        )
        attention = self._attention(source, code) if error_count == 3 else None
        return {
            "source": source,
            "error_code": code,
            "attention": attention,
        }

    @staticmethod
    def _attention(row: Mapping[str, Any], code: str) -> dict[str, Any]:
        dedup_key = sha256_hex(
            canonical_json([row["source_id"], code, row.get("last_success_at") or 0])
        )
        return {
            "kind": "source_error",
            "source_id": row["source_id"],
            "source_kind": row["kind"],
            "error_code": code,
            "dedup_key": dedup_key,
            "created_at": row.get("last_error_at"),
        }

    def _interval(self, row: Mapping[str, Any], override: int | None) -> int:
        if override is not None:
            return max(1, int(override))
        try:
            config = json.loads(row["config_json"])
        except (TypeError, ValueError):
            config = {}
        if type(config.get("interval_s")) is int and config["interval_s"] > 0:
            return config["interval_s"]
        field = _INTERVAL_FIELDS.get(str(row["kind"]))
        return int(getattr(self._config, field, 300)) if field else 300

    @staticmethod
    def _error_code(error: Exception) -> str:
        if isinstance(error, (SourceError, ProactiveError)):
            return str(error.code)
        return "source_unavailable"


__all__ = ["SourceScheduler", "deterministic_jitter", "poll_delay_s"]
