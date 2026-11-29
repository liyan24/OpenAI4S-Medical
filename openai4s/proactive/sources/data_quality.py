"""Built-in aggregate-only HIS data quality rules."""

from __future__ import annotations

from collections.abc import Mapping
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

RULE_TEMPLATES: Mapping[str, str] = {
    "visit_missing_key": (
        "SELECT COUNT(*) AS result_count FROM visit "
        "WHERE visit_key IS NULL OR TRIM(visit_key)=''"
    ),
    "visit_invalid_time": (
        "SELECT COUNT(*) AS result_count FROM visit "
        "WHERE visit_time IS NULL OR TRIM(CAST(visit_time AS TEXT))=''"
    ),
    "diagnosis_orphan_visit": (
        "SELECT COUNT(*) AS result_count FROM diagnosis d "
        "WHERE NOT EXISTS (SELECT 1 FROM visit v WHERE v.visit_key=d.visit_key)"
    ),
    "syndrome_missing_name": (
        "SELECT COUNT(*) AS result_count FROM syndrome "
        "WHERE standard_name IS NULL OR TRIM(standard_name)=''"
    ),
    "prescription_orphan_visit": (
        "SELECT COUNT(*) AS result_count FROM prescription p "
        "WHERE NOT EXISTS (SELECT 1 FROM visit v WHERE v.visit_key=p.visit_key)"
    ),
}
SQLITE_RULE_TEMPLATES: Mapping[str, str] = {
    "visit_invalid_time": (
        "SELECT COUNT(*) AS result_count FROM visit "
        "WHERE visit_time IS NULL OR TRIM(CAST(visit_time AS TEXT))='' "
        "OR datetime(visit_time) IS NULL"
    ),
}
RULE_VERSION = "dq-v1"


class DataQualitySource:
    kind = SourceKind.DATA_QUALITY.value

    def __init__(self, config: Mapping[str, Any] | None = None):
        self._config = self.validate_config(config or {})

    def validate_config(self, config: Mapping[str, Any]) -> Mapping[str, Any]:
        if not isinstance(config, Mapping):
            raise ProactiveError(
                "invalid_source_config", "source config must be an object"
            )
        raw_rules = config.get("rules", ())
        if not isinstance(raw_rules, (list, tuple)) or len(raw_rules) > 50:
            raise ProactiveError(
                "invalid_source_config", "rules must contain at most 50 entries"
            )
        rules = []
        seen = set()
        for raw in raw_rules:
            item = {"rule_id": raw} if isinstance(raw, str) else raw
            if not isinstance(item, Mapping):
                raise ProactiveError(
                    "invalid_source_config", "each data quality rule must be an object"
                )
            rule_id = item.get("rule_id", item.get("sql_template_id"))
            if rule_id not in RULE_TEMPLATES or rule_id in seen:
                raise ProactiveError(
                    "invalid_source_config",
                    "rules must reference unique built-in templates",
                )
            seen.add(rule_id)
            threshold = item.get("threshold", 0)
            if type(threshold) is not int or not 0 <= threshold <= 1_000_000_000:
                raise ProactiveError(
                    "invalid_source_config",
                    "rule threshold must be a non-negative integer",
                )
            severity = str(item.get("severity") or "warning")
            if severity not in ("info", "warning", "critical"):
                raise ProactiveError(
                    "invalid_source_config", "rule severity is invalid"
                )
            rules.append(
                {
                    "rule_id": rule_id,
                    "sql_template_id": rule_id,
                    "threshold": threshold,
                    "severity": severity,
                    "rule_version": str(item.get("rule_version") or RULE_VERSION),
                }
            )
        emit_on = config.get("emit_on", "threshold_crossing")
        if emit_on not in ("threshold_crossing", "change"):
            raise ProactiveError(
                "invalid_source_config", "emit_on must be threshold_crossing or change"
            )
        if config.get("include_samples", False) is not False:
            raise ProactiveError(
                "invalid_source_config", "patient-level samples are never allowed"
            )
        for name, default, low, high in (
            ("interval_s", 3600, 300, 86400),
            ("max_rules_per_poll", 50, 1, 50),
        ):
            value = config.get(name, default)
            if type(value) is not int or not low <= value <= high:
                raise ProactiveError(
                    "invalid_source_config", f"{name} must be in [{low}, {high}]"
                )
        projects = config.get(
            "allowed_projects", (config.get("project_id", "default"),)
        )
        departments = config.get("allowed_dept_ids", ())
        if (
            not isinstance(projects, (list, tuple))
            or any(not isinstance(item, str) or not item.strip() for item in projects)
            or not isinstance(departments, (list, tuple))
            or any(
                not isinstance(item, str) or not item.strip() for item in departments
            )
        ):
            raise ProactiveError(
                "invalid_source_config", "project and department scopes must be strings"
            )
        project_id = str(config.get("project_id", projects[0] if projects else ""))
        if project_id not in projects:
            raise ProactiveError(
                "invalid_source_config", "project_id must be in allowed_projects"
            )
        return {
            "enabled": config.get("enabled", False) is True,
            "project_id": project_id,
            "allowed_projects": tuple(projects),
            "allowed_dept_ids": tuple(departments),
            "rules": tuple(rules),
            "emit_on": emit_on,
            "max_rules_per_poll": config.get("max_rules_per_poll", 50),
            "interval_s": config.get("interval_s", 3600),
            "include_samples": False,
            "allow_sqlite_fallback": config.get("allow_sqlite_fallback", True)
            is not False,
        }

    def poll(
        self, ctx: SourceContext, cursor: Mapping[str, Any], now_ms: int
    ) -> SourceBatch:
        if not isinstance(cursor, Mapping):
            raise SourceError(
                "invalid_cursor", False, "data quality cursor must be an object"
            )
        rule_cursors = dict(cursor.get("rules") or {})
        events: list[SourceEvent] = []
        warnings: list[Mapping[str, Any]] = []
        failures: list[SourceError] = []
        rules = self._config["rules"][: int(self._config["max_rules_per_poll"])]
        for rule in rules:
            rule_id = rule["rule_id"]
            try:
                result = ctx.his_query(
                    {
                        "sql": RULE_TEMPLATES[rule_id],
                        "sqlite_sql": SQLITE_RULE_TEMPLATES.get(
                            rule_id, RULE_TEMPLATES[rule_id]
                        ),
                        "limit": 1,
                        "allow_sqlite_fallback": self._config["allow_sqlite_fallback"],
                    }
                )
                count = self._count(result)
            except SourceError as error:
                failures.append(error)
                warnings.append({"rule_id": rule_id, "error_code": error.code})
                continue
            except Exception:
                failure = SourceError(
                    "data_quality_unavailable",
                    True,
                    "data quality query is temporarily unavailable",
                )
                failures.append(failure)
                warnings.append({"rule_id": rule_id, "error_code": failure.code})
                continue
            previous = self._rule_cursor(rule_cursors.get(rule_id))
            above = count > int(rule["threshold"])
            changed = previous["count"] is None or count != previous["count"]
            should_emit = above and (
                changed
                if self._config["emit_on"] == "change"
                else not bool(previous["above"])
            )
            observed_window = int(now_ms) // (int(self._config["interval_s"]) * 1000)
            evidence_hash = sha256_hex(
                canonical_json(
                    {
                        "rule_id": rule_id,
                        "rule_version": rule["rule_version"],
                        "result_count": count,
                        "threshold": rule["threshold"],
                        "observed_window": observed_window,
                        "sql_template_sha256": sha256_hex(RULE_TEMPLATES[rule_id]),
                    }
                )
            )
            external_id = sha256_hex(
                canonical_json([rule_id, count, rule["threshold"], observed_window])
            )
            rule_cursors[rule_id] = {
                "count": count,
                "threshold": rule["threshold"],
                "above": above,
                "last_external_id": external_id,
                "last_evidence_sha256": evidence_hash,
                "rule_version": rule["rule_version"],
            }
            if not should_emit:
                continue
            body = {
                "project_id": self._config["project_id"],
                "desired_scope": {
                    "project_id": self._config["project_id"],
                    "department_ids": list(self._config["allowed_dept_ids"]),
                },
                "request": f"Generate an aggregate data quality report for {rule_id}",
                "action": "generate_quality_report",
                "rule_id": rule_id,
                "rule_version": rule["rule_version"],
                "result_count": count,
                "threshold": rule["threshold"],
                "severity": rule["severity"],
                "observed_window": observed_window,
                "evidence_sha256": evidence_hash,
                "aggregate_only": True,
                "include_samples": False,
            }
            events.append(
                SourceEvent(
                    external_id=external_id,
                    thread_key=f"data-quality:{self._config['project_id']}:{rule_id}",
                    kind=self.kind,
                    title=f"Data quality: {rule_id} ({count})",
                    body=body,
                    evidence=(
                        {
                            "id": external_id,
                            "kind": "data_quality",
                            "rule_id": rule_id,
                            "sha256": evidence_hash,
                        },
                    ),
                    observed_at=int(now_ms),
                )
            )
        if failures and len(failures) == len(rules) and rules:
            raise failures[0]
        next_cursor = dict(cursor)
        next_cursor["rules"] = rule_cursors
        digest = sha256_hex(canonical_json(rule_cursors))[:20]
        return SourceBatch(
            tuple(events),
            next_cursor,
            f"{self.kind}:{digest}",
            warnings=tuple(warnings),
        )

    @staticmethod
    def _count(result: Any) -> int:
        if not isinstance(result, Mapping) or result.get("error"):
            raise SourceError(
                "data_quality_unavailable",
                True,
                "data quality query is temporarily unavailable",
            )
        if result.get("columns") != ["result_count"]:
            raise SourceError(
                "data_quality_schema_invalid",
                True,
                "data quality result schema is invalid",
            )
        rows = result.get("rows")
        if not isinstance(rows, (list, tuple)) or len(rows) != 1:
            raise SourceError(
                "data_quality_schema_invalid", True, "data quality result is incomplete"
            )
        row = rows[0]
        if not isinstance(row, (list, tuple)) or len(row) != 1:
            raise SourceError(
                "data_quality_schema_invalid",
                True,
                "data quality result row is invalid",
            )
        count = row[0]
        if isinstance(count, bool) or not isinstance(count, int) or count < 0:
            raise SourceError(
                "data_quality_schema_invalid", True, "data quality count is invalid"
            )
        return count

    @staticmethod
    def _rule_cursor(value: Any) -> dict[str, Any]:
        if value is None:
            return {"count": None, "above": False}
        if not isinstance(value, Mapping):
            raise SourceError(
                "invalid_cursor", False, "data quality rule cursor is invalid"
            )
        count = value.get("count")
        if count is not None and (
            isinstance(count, bool) or not isinstance(count, int) or count < 0
        ):
            raise SourceError(
                "invalid_cursor", False, "data quality rule cursor is invalid"
            )
        return {"count": count, "above": value.get("above") is True}

    def close(self) -> None:
        return None


__all__ = ["DataQualitySource", "RULE_TEMPLATES", "RULE_VERSION"]
