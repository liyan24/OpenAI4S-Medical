"""Fixed-template, aggregate-only HIS visit increment source."""

from __future__ import annotations

from collections import Counter
from collections.abc import Mapping
from datetime import datetime, timedelta, timezone
from typing import Any

from openai4s.proactive.models import (
    ProactiveError,
    SourceBatch,
    SourceEvent,
    SourceKind,
    canonical_json,
    sha256_hex,
)
from openai4s.proactive.sources.base import SourceContext, SourceError

_QUERY_TEMPLATE = (
    "SELECT visit_key,dept_id,visit_time FROM visit "
    "WHERE visit_time>={lower} {dept_filter} {seen_filter} "
    "ORDER BY visit_time ASC,visit_key ASC LIMIT {limit}"
)


def _timestamp(value: datetime) -> str:
    return (
        value.astimezone(timezone.utc)
        .isoformat(timespec="microseconds")
        .replace("+00:00", "Z")
    )


def _parse_time(value: Any) -> datetime:
    if not isinstance(value, str) or not value.strip():
        raise ValueError("visit time is empty")
    text = value.strip()
    try:
        parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d"):
            try:
                parsed = datetime.strptime(text, fmt)
                break
            except ValueError:
                continue
        else:
            raise ValueError("visit time is invalid") from None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def _quote(value: str) -> str:
    return "'" + value.replace("'", "''") + "'"


class HisIncrementSource:
    kind = SourceKind.HIS_INCREMENT.value

    def __init__(self, config: Mapping[str, Any] | None = None):
        self._config = self.validate_config(config or {})

    def validate_config(self, config: Mapping[str, Any]) -> Mapping[str, Any]:
        if not isinstance(config, Mapping):
            raise ProactiveError(
                "invalid_source_config", "source config must be an object"
            )
        batch_size = config.get("batch_size", 200)
        lookback_s = config.get("lookback_s", 600)
        interval_s = config.get("interval_s", 300)
        for name, value, low, high in (
            ("batch_size", batch_size, 1, 500),
            ("lookback_s", lookback_s, 0, 86400),
            ("interval_s", interval_s, 60, 3600),
        ):
            if type(value) is not int or not low <= value <= high:
                raise ProactiveError(
                    "invalid_source_config", f"{name} must be in [{low}, {high}]"
                )
        departments = config.get("allowed_dept_ids", ())
        if not isinstance(departments, (list, tuple)) or any(
            not isinstance(item, str) or not item.strip() for item in departments
        ):
            raise ProactiveError(
                "invalid_source_config", "allowed_dept_ids must be strings"
            )
        if len(set(departments)) != len(departments):
            raise ProactiveError(
                "invalid_source_config", "allowed_dept_ids must be unique"
            )
        projects = config.get(
            "allowed_projects", (config.get("project_id", "default"),)
        )
        if not isinstance(projects, (list, tuple)) or any(
            not isinstance(item, str) or not item.strip() for item in projects
        ):
            raise ProactiveError(
                "invalid_source_config", "allowed_projects must be strings"
            )
        project_id = str(config.get("project_id", projects[0] if projects else ""))
        if project_id not in projects:
            raise ProactiveError(
                "invalid_source_config", "project_id must be in allowed_projects"
            )
        if config.get("event_granularity", "department_batch") != "department_batch":
            raise ProactiveError(
                "invalid_source_config", "event_granularity must be department_batch"
            )
        initial = config.get("initial_position", "latest")
        if initial not in ("latest", "explicit"):
            raise ProactiveError(
                "invalid_source_config", "initial_position must be latest or explicit"
            )
        initial_time = config.get("initial_time")
        if initial == "explicit":
            try:
                initial_time = _timestamp(_parse_time(initial_time))
            except ValueError as error:
                raise ProactiveError(
                    "invalid_source_config", "initial_time must be ISO-8601"
                ) from error
        return {
            "enabled": config.get("enabled", False) is True,
            "source_id": str(config.get("source_id") or self.kind),
            "project_id": project_id,
            "allowed_projects": tuple(projects),
            "interval_s": interval_s,
            "batch_size": batch_size,
            "lookback_s": lookback_s,
            "event_granularity": "department_batch",
            "allowed_dept_ids": tuple(departments),
            "allow_sqlite_fallback": config.get("allow_sqlite_fallback", False) is True,
            "initial_position": initial,
            "initial_time": initial_time,
        }

    def poll(
        self, ctx: SourceContext, cursor: Mapping[str, Any], now_ms: int
    ) -> SourceBatch:
        if not isinstance(cursor, Mapping):
            raise SourceError("invalid_cursor", False, "HIS cursor must be an object")
        next_cursor = dict(cursor)
        if not self._config["allowed_dept_ids"]:
            return SourceBatch((), next_cursor, self._batch_key(cursor, now_ms))
        backend_cursor = self._initial_cursor(now_ms)
        departments = ",".join(
            _quote(item) for item in self._config["allowed_dept_ids"]
        )

        def query_for(backend: str) -> str:
            state = self._backend_cursor(cursor.get(backend), backend_cursor)
            seen_filter = ""
            if state["recent_keys"]:
                seen_filter = (
                    "AND visit_key NOT IN ("
                    + ",".join(_quote(str(item)) for item in state["recent_keys"])
                    + ")"
                )
            high_time = _parse_time(state["time"])
            lower = high_time - timedelta(seconds=int(self._config["lookback_s"]))
            start_time = state.get("start_time")
            if start_time:
                lower = max(lower, _parse_time(start_time))
            return _QUERY_TEMPLATE.format(
                lower=_quote(_timestamp(lower)),
                dept_filter=f"AND dept_id IN ({departments})",
                seen_filter=seen_filter,
                limit=int(self._config["batch_size"]) + 1,
            )

        result = ctx.his_query(
            {
                "sql": query_for("postgres"),
                "sqlite_sql": query_for("sqlite"),
                "limit": int(self._config["batch_size"]) + 1,
                "allow_sqlite_fallback": self._config["allow_sqlite_fallback"],
            }
        )
        if not isinstance(result, Mapping) or result.get("error"):
            raise SourceError(
                "his_unavailable", True, "HIS increment is temporarily unavailable"
            )
        backend = str(result.get("source") or "")
        if backend not in ("postgres", "sqlite"):
            raise SourceError("his_unavailable", True, "HIS backend is unavailable")
        if backend == "sqlite" and not self._config["allow_sqlite_fallback"]:
            raise SourceError(
                "his_unavailable", True, "HIS PostgreSQL backend is unavailable"
            )
        state = self._backend_cursor(cursor.get(backend), backend_cursor)
        rows = [
            row
            for row in self._rows(result)
            if row["visit_key"] not in state["recent_keys"]
        ]
        selected = rows[: int(self._config["batch_size"])]
        if not selected:
            next_cursor[backend] = state
            return SourceBatch((), next_cursor, self._batch_key(cursor, now_ms))
        first = selected[0]
        last = selected[-1]
        for row in selected:
            _parse_time(row["visit_time"])
        high = max(
            selected,
            key=lambda row: (_parse_time(row["visit_time"]), row["visit_key"]),
        )
        if (_parse_time(state["time"]), state["key"]) > (
            _parse_time(high["visit_time"]),
            high["visit_key"],
        ):
            high = {"visit_time": state["time"], "visit_key": state["key"]}
        keys = [row["visit_key"] for row in selected]
        recent = list(dict.fromkeys([*state["recent_keys"], *keys]))[-500:]
        next_state = {
            "time": _timestamp(_parse_time(high["visit_time"])),
            "key": high["visit_key"],
            "start_time": state.get("start_time"),
            "recent_keys": recent,
            "last_batch_sha256": sha256_hex(canonical_json(selected)),
        }
        next_cursor[backend] = next_state
        counts = Counter(row["dept_id"] for row in selected)
        external_id = sha256_hex(
            canonical_json(
                [
                    self._config["source_id"],
                    backend,
                    first["visit_key"],
                    last["visit_key"],
                    len(selected),
                    self._config["event_granularity"],
                ]
            )
        )
        body = {
            "project_id": self._config["project_id"],
            "desired_scope": {
                "project_id": self._config["project_id"],
                "department_ids": sorted(counts),
            },
            "action": "aggregate_visit_summary",
            "backend": backend,
            "granularity": self._config["event_granularity"],
            "window_start": first["visit_time"],
            "window_end": last["visit_time"],
            "increment_count": len(selected),
            "department_counts": dict(sorted(counts.items())),
            "has_more": len(rows) > int(self._config["batch_size"]),
            "query_template_sha256": sha256_hex(_QUERY_TEMPLATE),
            "aggregate_only": True,
        }
        event = SourceEvent(
            external_id=external_id,
            thread_key=f"his:{self._config['project_id']}:{backend}",
            kind=self.kind,
            title=f"HIS visit increment ({len(selected)})",
            body=body,
            evidence=(
                {
                    "id": external_id,
                    "kind": "his_increment",
                    "sha256": next_state["last_batch_sha256"],
                    "backend": backend,
                },
            ),
            observed_at=int(now_ms),
        )
        return SourceBatch((event,), next_cursor, f"{self.kind}:{external_id}")

    def _initial_cursor(self, now_ms: int) -> dict[str, Any]:
        initial = (
            self._config["initial_time"]
            if self._config["initial_position"] == "explicit"
            else _timestamp(datetime.fromtimestamp(now_ms / 1000, timezone.utc))
        )
        return {
            "time": initial,
            "key": "",
            "start_time": initial,
            "recent_keys": [],
            "last_batch_sha256": "",
        }

    @staticmethod
    def _backend_cursor(value: Any, default: Mapping[str, Any]) -> dict[str, Any]:
        if value is None:
            return dict(default)
        if not isinstance(value, Mapping):
            raise SourceError("invalid_cursor", False, "HIS backend cursor is invalid")
        try:
            _parse_time(value.get("time"))
            if value.get("start_time"):
                _parse_time(value["start_time"])
        except ValueError as error:
            raise SourceError(
                "invalid_cursor", False, "HIS backend cursor is invalid"
            ) from error
        key = value.get("key")
        recent = value.get("recent_keys", ())
        if (
            not isinstance(key, str)
            or not isinstance(recent, (list, tuple))
            or any(not isinstance(item, str) for item in recent)
        ):
            raise SourceError("invalid_cursor", False, "HIS backend cursor is invalid")
        return {
            "time": value["time"],
            "key": key,
            "start_time": value.get("start_time"),
            "recent_keys": list(recent)[-500:],
            "last_batch_sha256": str(value.get("last_batch_sha256") or ""),
        }

    @staticmethod
    def _rows(result: Mapping[str, Any]) -> list[dict[str, str]]:
        columns = [str(item) for item in result.get("columns") or ()]
        if columns != ["visit_key", "dept_id", "visit_time"]:
            raise SourceError(
                "his_schema_invalid", True, "HIS result schema is invalid"
            )
        rows = result.get("rows")
        if not isinstance(rows, (list, tuple)):
            raise SourceError("his_schema_invalid", True, "HIS result rows are invalid")
        normalized = []
        for raw in rows:
            if not isinstance(raw, (list, tuple)) or len(raw) != 3:
                raise SourceError(
                    "his_schema_invalid", True, "HIS result row is invalid"
                )
            key, department, visit_time = raw
            if not all(isinstance(item, str) and item for item in (key, department)):
                raise SourceError(
                    "his_schema_invalid", True, "HIS increment row is incomplete"
                )
            normalized.append(
                {"visit_key": key, "dept_id": department, "visit_time": visit_time}
            )
        return normalized

    def _batch_key(self, cursor: Mapping[str, Any], now_ms: int) -> str:
        digest = sha256_hex(canonical_json(cursor))[:16]
        return (
            f"{self.kind}:{digest}:{int(now_ms) // (self._config['interval_s'] * 1000)}"
        )

    def close(self) -> None:
        return None


__all__ = ["HisIncrementSource"]
