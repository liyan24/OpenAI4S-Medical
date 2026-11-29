"""Versioned policy access and deterministic authorization for proactive work."""

from __future__ import annotations

import fnmatch
import json
import time
from collections.abc import Mapping, Sequence
from typing import Any, Callable

from openai4s.proactive.models import (
    GateResult,
    Mode,
    ProactiveError,
    SourceEvent,
    SourceKind,
    Strength,
    canonical_json,
    scope_is_subset,
)

_EMPTY_SCOPE: dict[str, Any] = {"project_id": "", "department_ids": []}
_FORBIDDEN_TOOLS = frozenset(
    {
        "patient_export",
        "raw_json",
        "his_write",
        "neo4j_write",
        "external_send",
        "auto_repair",
    }
)
_FORBIDDEN_FLAGS = frozenset(
    {
        "patient_export_allowed",
        "raw_json",
        "write_his",
        "write_neo4j",
        "external_send",
        "auto_repair",
        "allow_external_send",
    }
)


def _json_mapping(value: Any) -> dict[str, Any]:
    if isinstance(value, Mapping):
        return dict(value)
    if isinstance(value, str) and value:
        try:
            parsed = json.loads(value)
        except (TypeError, ValueError):
            return {}
        return dict(parsed) if isinstance(parsed, Mapping) else {}
    return {}


def _field(value: Any, name: str, default: Any = None) -> Any:
    if isinstance(value, Mapping):
        return value.get(name, default)
    return getattr(value, name, default)


def _actor_id(principal: Any) -> str:
    if isinstance(principal, str):
        return principal.strip()
    value = _field(principal, "actor_id", _field(principal, "id", ""))
    return str(value or "").strip()


def _string_set(value: Any) -> set[str]:
    if isinstance(value, str):
        return {value} if value else set()
    if not isinstance(value, Sequence) or isinstance(value, (bytes, bytearray)):
        return set()
    return {str(item) for item in value if isinstance(item, str) and item}


class PolicyService:
    def __init__(self, repository: Any, config: Any = None):
        self._repository = repository
        self._config = config

    def get_active(self) -> dict[str, Any]:
        active = self._repository.get_active_policy()
        if active is not None:
            return active
        doctors = tuple(getattr(self._config, "authorized_doctors", ()) or ())
        content = {
            "schema_version": 1,
            "policy_name": "proactive-v1",
            "principals": [
                {"actor_id": actor, "projects": [], "strengths": ["explicit"]}
                for actor in doctors
            ],
            "projects": ["*"],
            "source_rules": [],
            "mandate_templates": [],
            "auto_accept_rules": [],
            "data_quality_rules": [],
            "tool_capabilities": {},
            "export_constraints": {"patient_export_allowed": False},
            "clinical_constraints": {"efficacy_human_required": True},
            "assessment_prompt_version": "proactive-assessment-v1",
            "quotas": {},
            "retention": {},
            "rollout_mode": getattr(self._config, "mode", Mode.SHADOW.value),
        }
        try:
            draft = self._repository.insert_policy_draft(
                1, content, "Initial proactive policy", "system"
            )
            return self._repository.activate_policy(draft["policy_version_id"])
        except ProactiveError as error:
            active = self._repository.get_active_policy()
            if active is not None:
                return active
            raise error

    def insert_draft(
        self,
        version: int,
        content: Mapping[str, Any],
        change_summary: str,
        created_by: str,
        *,
        supersedes_id: str | None = None,
    ) -> dict[str, Any]:
        return self._repository.insert_policy_draft(
            version,
            content,
            change_summary,
            created_by,
            supersedes_id=supersedes_id,
        )

    def activate(self, policy_version_id: str) -> dict[str, Any]:
        return self._repository.activate_policy(policy_version_id)


_AUTO_AGGREGATE_SOURCES = frozenset({"his_increment", "data_quality"})


def _is_aggregate_template(template: Any) -> bool:
    """Only plain aggregate-report templates may auto-accept (narrow P4)."""
    if template is None:
        return True
    if not isinstance(template, Mapping):
        return False
    if template.get("efficacy_related"):
        return False
    kind = template.get("task_kind", template.get("kind", "aggregate_report"))
    return kind == "aggregate_report"


class Gate:
    """The only component that derives mandate strength from trusted inputs."""

    def __init__(
        self,
        config: Any = None,
        repository: Any = None,
        *,
        max_trigger_chars: int = 128_000,
    ):
        self._config = config
        self._repository = repository
        self._max_trigger_chars = max_trigger_chars

    def evaluate(
        self,
        trigger: SourceEvent | Mapping[str, Any],
        source: Mapping[str, Any],
        policy: Mapping[str, Any],
        principal: Any,
        now_ms: int,
    ) -> GateResult:
        policy_content = _json_mapping(
            _field(policy, "content_json", _field(policy, "content", policy))
        )
        policy_version = str(_field(policy, "policy_version_id", "") or "")
        source_content = _json_mapping(
            _field(source, "config_json", _field(source, "config", {}))
        )
        body = _json_mapping(_field(trigger, "body_json", _field(trigger, "body", {})))
        evidence = _field(trigger, "evidence_json", _field(trigger, "evidence", ()))
        if isinstance(evidence, str):
            try:
                evidence = json.loads(evidence)
            except (TypeError, ValueError):
                evidence = ()
        source_kind = str(_field(source, "kind", _field(trigger, "kind", "")) or "")
        mode_value = str(_field(source, "mode", Mode.SHADOW.value) or "")
        checks: list[dict[str, Any]] = []
        state: dict[str, Any] = {
            "scope": dict(_EMPTY_SCOPE),
            "strength": Strength.INFERRED,
            "mandate": {},
            "rule_id": None,
            "screening_downgraded": False,
        }

        def result(
            allowed: bool,
            reason: str,
            order: int,
            rule: str,
            *,
            rule_id: str | None = None,
        ) -> GateResult:
            checks.append(
                {
                    "order": order,
                    "rule": rule,
                    "result": "pass" if allowed else "fail",
                    "reason_code": reason,
                }
            )
            return GateResult(
                allowed,
                reason,
                rule_id if rule_id is not None else state["rule_id"],
                state["scope"],
                state["strength"],
                state["mandate"],
                policy_version,
                canonical_json(checks),
                state.get("mode", configured_mode),
            )

        def passed(order: int, rule: str) -> None:
            checks.append(
                {"order": order, "rule": rule, "result": "pass", "reason_code": "ok"}
            )

        config_enabled = getattr(self._config, "enabled", True)
        source_flag = getattr(self._config, f"{source_kind}_enabled", True)
        configured_mode = str(getattr(self._config, "mode", mode_value) or mode_value)
        project_id = str(
            body.get("project_id")
            or _json_mapping(body.get("desired_scope")).get("project_id")
            or _field(principal, "project_id", "")
            or ""
        ).strip()
        projects = policy_content.get("projects", ())
        project_rule = self._project_rule(projects, project_id)
        allowed_projects = self._allowed_projects(source_content, project_id)
        if (
            not config_enabled
            or getattr(self._config, "paused", False)
            or not source_flag
            or not bool(_field(source, "enabled", False))
            or source_content.get("enabled", True) is not True
            or configured_mode not in {item.value for item in Mode}
            or mode_value not in {item.value for item in Mode}
            or not project_id
            or project_id not in allowed_projects
            or project_rule is None
            or project_rule.get("enabled", True) is False
        ):
            return result(False, "disabled", 1, "enabled_mode_project")
        mode = self._least_mode(configured_mode, mode_value)
        state["mode"] = mode
        state["project_rule"] = project_rule
        state["project_id"] = project_id
        passed(1, "enabled_mode_project")

        try:
            self._validate_trigger(trigger, body, evidence, now_ms)
        except ProactiveError:
            return result(False, "invalid_trigger", 2, "trigger_schema")
        state["body"] = body
        state["evidence"] = evidence
        passed(2, "trigger_schema")

        screening = str(
            _field(
                trigger,
                "injection_status",
                _json_mapping(body.get("screening")).get(
                    "status", body.get("injection_status", "unavailable")
                ),
            )
            or "unavailable"
        )
        if mode is Mode.AUTO and screening == "flagged":
            return result(False, "injection", 3, "injection_screening")
        if mode is Mode.AUTO and screening != "clean":
            return result(False, "screening", 3, "injection_screening")
        if screening not in ("clean", "flagged", "unavailable"):
            return result(False, "screening", 3, "injection_screening")
        if screening == "flagged":
            state["strength"] = Strength.INFERRED
            state["screening_downgraded"] = True
        passed(3, "injection_screening")

        actor = _actor_id(principal)
        principal_rule = self._principal_rule(
            policy_content.get("principals", ()), actor
        )
        source_rule = self._source_rule(
            policy_content.get("source_rules", ()), source_kind, project_id
        )
        if source_kind == SourceKind.DOCTOR_REQUEST.value:
            authorized = principal_rule is not None and bool(actor)
        else:
            authorized = source_rule is not None and source_rule.get("reviewed", False)
        if not authorized:
            return result(False, "unauthorized_actor", 4, "actor_authorization")
        state["actor"] = actor
        state["principal_rule"] = principal_rule or {}
        state["source_rule"] = source_rule or {}
        passed(4, "actor_authorization")

        scope = self._scope(
            body,
            project_id,
            project_rule,
            source_content,
            principal_rule or {},
            principal,
        )
        if scope is None or not self._root_visible(
            body, principal_rule or {}, principal
        ):
            return result(False, "scope_denied", 5, "scope")
        state["scope"] = scope
        passed(5, "scope")

        hint = Strength(_field(trigger, "strength_hint", Strength.INFERRED.value))
        mandate_ack = body.get("mandate_ack") is True
        explicit = (
            source_kind == SourceKind.DOCTOR_REQUEST.value
            and hint is Strength.EXPLICIT
            and mandate_ack
            and not state["screening_downgraded"]
            and "explicit"
            in _string_set((principal_rule or {}).get("strengths", ("explicit",)))
        )
        strength = Strength.EXPLICIT if explicit else Strength.INFERRED
        state["strength"] = strength
        allowed_strengths = _string_set(
            source_content.get(
                "allowed_strengths",
                (principal_rule or {}).get(
                    "strengths",
                    (source_rule or {}).get("strengths", ("explicit", "inferred")),
                ),
            )
        )
        if strength.value not in allowed_strengths:
            return result(False, "strength_insufficient", 6, "strength")
        if (
            source_kind == SourceKind.DOCTOR_REQUEST.value
            and strength is not Strength.EXPLICIT
        ):
            return result(False, "strength_insufficient", 6, "strength")
        passed(6, "strength")

        try:
            template = self._mandate_template(
                policy_content.get("mandate_templates", ()),
                body,
                source_content,
                project_id,
                scope,
            )
        except (TypeError, ValueError):
            return result(False, "mandate_hard_deny", 7, "mandate_hard_boundary")
        if self._hard_denied(body, template):
            return result(False, "mandate_hard_deny", 7, "mandate_hard_boundary")
        state["mandate"] = template
        passed(7, "mandate_hard_boundary")

        efficacy = bool(
            body.get("efficacy_related")
            or body.get("clinical_recommendation")
            or template.get("efficacy_related")
        )
        human_confirmed = bool(
            body.get("efficacy_confirmed_by") or body.get("clinical_confirmation_ref")
        )
        if body.get("efficacy_human_required") is False or (
            efficacy and mode is Mode.AUTO and not human_confirmed
        ):
            return result(
                False, "clinical_confirmation_required", 8, "clinical_confirmation"
            )
        template["efficacy_human_required"] = 1
        passed(8, "clinical_confirmation")

        auto_rule = None
        if mode is Mode.AUTO:
            # Enable matrix: auto accepts only matching aggregate rules, and
            # everything else falls back to shadow/manual suggestions instead
            # of being stopped. doctor_request and literature_watch can never
            # auto-accept, but they must not lose the manual path either.
            if source_kind in _AUTO_AGGREGATE_SOURCES:
                auto_rule = self._matching_auto_rule(
                    policy_content.get("auto_accept_rules", ()),
                    source_kind,
                    project_id,
                    scope,
                    body,
                    source_content,
                    strength,
                    now_ms,
                )
            if auto_rule is None or not _is_aggregate_template(
                auto_rule.get("mandate_template")
            ):
                state["mode"] = Mode.SHADOW
                mode = Mode.SHADOW
            else:
                state["rule_id"] = str(auto_rule["rule_id"])
                rule_template = auto_rule.get("mandate_template")
                if isinstance(rule_template, Mapping):
                    template.update(
                        self._safe_template(rule_template, project_id, scope)
                    )
        passed(9, "auto_accept_rule")

        duplicate = self._duplicate_ticket(trigger, body, project_id)
        if duplicate:
            return result(False, "duplicate", 10, "quota_and_duplicate")
        if self._quota_exceeded(
            policy_content.get("quotas", {}),
            _field(principal, "usage", policy_content.get("usage", {})),
            actor,
            project_id,
            auto_rule,
            now_ms,
        ):
            return result(False, "quota", 10, "quota_and_duplicate")
        return result(True, "allowed", 10, "quota_and_duplicate")

    def _validate_trigger(
        self,
        trigger: Any,
        body: Mapping[str, Any],
        evidence: Any,
        now_ms: int,
    ) -> None:
        identities = {
            "external_id": _field(
                trigger, "external_id", _field(trigger, "idempotency_key", "")
            ),
            "thread_key": _field(
                trigger, "thread_key", _field(trigger, "thread_id", "")
            ),
            "kind": _field(trigger, "kind", ""),
            "title": _field(trigger, "title", ""),
        }
        if any(not str(value or "").strip() for value in identities.values()):
            raise ProactiveError("invalid_trigger", "trigger identity is incomplete")
        observed = _field(trigger, "observed_at", None)
        if (
            type(observed) is not int
            or observed < 0
            or observed > int(now_ms) + 300_000
        ):
            raise ProactiveError(
                "invalid_trigger", "trigger observation time is invalid"
            )
        try:
            Strength(_field(trigger, "strength_hint", Strength.INFERRED.value))
        except (TypeError, ValueError) as error:
            raise ProactiveError(
                "invalid_trigger", "trigger strength is invalid"
            ) from error
        if (
            not isinstance(body, Mapping)
            or not isinstance(evidence, (list, tuple))
            or not evidence
        ):
            raise ProactiveError(
                "invalid_trigger", "trigger body or evidence is invalid"
            )
        for item in evidence:
            if not isinstance(item, Mapping) or not any(
                item.get(key) for key in ("id", "ref", "evidence_id", "url", "sha256")
            ):
                raise ProactiveError(
                    "invalid_trigger", "evidence reference is incomplete"
                )
        try:
            size = len(canonical_json({"body": body, "evidence": evidence}))
        except (TypeError, ValueError) as error:
            raise ProactiveError(
                "invalid_trigger", "trigger is not canonical JSON"
            ) from error
        if size > self._max_trigger_chars:
            raise ProactiveError("invalid_trigger", "trigger exceeds the size limit")

    @staticmethod
    def _least_mode(first: str, second: str) -> Mode:
        order = {Mode.SHADOW.value: 0, Mode.MANUAL.value: 1, Mode.AUTO.value: 2}
        return Mode(first if order[first] <= order[second] else second)

    @staticmethod
    def _allowed_projects(source: Mapping[str, Any], project_id: str) -> set[str]:
        if "allowed_projects" in source:
            return _string_set(source.get("allowed_projects"))
        if source.get("project"):
            return {str(source["project"])}
        return set()

    @staticmethod
    def _project_rule(projects: Any, project_id: str) -> dict[str, Any] | None:
        if isinstance(projects, Mapping):
            value = projects.get(project_id, projects.get("*"))
            if isinstance(value, Mapping):
                return {"project_id": project_id, **value}
            return {"project_id": project_id} if value is True else None
        if isinstance(projects, Sequence) and not isinstance(projects, (str, bytes)):
            for item in projects:
                if item == project_id:
                    return {"project_id": project_id}
                if item == "*":
                    return {"project_id": project_id}
                if (
                    isinstance(item, Mapping)
                    and str(item.get("project_id", item.get("id", ""))) == project_id
                ):
                    return dict(item)
                if (
                    isinstance(item, Mapping)
                    and str(item.get("project_id", item.get("id", ""))) == "*"
                ):
                    return {**item, "project_id": project_id}
        return None

    @staticmethod
    def _principal_rule(principals: Any, actor: str) -> dict[str, Any] | None:
        if not actor or not isinstance(principals, Sequence):
            return None
        for item in principals:
            if item == actor:
                return {"actor_id": actor}
            if (
                isinstance(item, Mapping)
                and str(item.get("actor_id", item.get("id", ""))) == actor
                and item.get("enabled", True)
            ):
                return dict(item)
        return None

    @staticmethod
    def _source_rule(rules: Any, kind: str, project_id: str) -> dict[str, Any] | None:
        if not isinstance(rules, Sequence):
            return None
        for item in rules:
            if not isinstance(item, Mapping) or not item.get("enabled", True):
                continue
            if item.get("source_kind", item.get("kind")) != kind:
                continue
            if str(item.get("project_id", project_id)) != project_id:
                continue
            return dict(item)
        return None

    def _scope(
        self,
        body: Mapping[str, Any],
        project_id: str,
        project: Mapping[str, Any],
        source: Mapping[str, Any],
        principal_rule: Mapping[str, Any],
        principal: Any,
    ) -> dict[str, Any] | None:
        allowed: set[str] | None = None
        for values in (
            project.get("department_ids", project.get("allowed_department_ids")),
            source.get("allowed_department_ids", source.get("allowed_dept_ids")),
            principal_rule.get(
                "department_ids", principal_rule.get("allowed_department_ids")
            ),
            _field(principal, "department_ids", None),
        ):
            if values is not None:
                allowed = set(values) if allowed is None else allowed & set(values)
        if allowed is None:
            allowed = set()
        requested = body.get("desired_scope", body.get("scope", {}))
        if not isinstance(requested, Mapping):
            return None
        scope = {
            "project_id": str(requested.get("project_id", project_id)),
            "department_ids": list(requested.get("department_ids", sorted(allowed))),
        }
        # An empty allowed set means "no department restriction", not "nothing
        # is allowed": an unconstrained project accepts the requested scope.
        gate_scope = (
            dict(scope)
            if not allowed
            else {"project_id": project_id, "department_ids": sorted(allowed)}
        )
        return scope if scope_is_subset(scope, gate_scope) else None

    @staticmethod
    def _root_visible(
        body: Mapping[str, Any], principal_rule: Mapping[str, Any], principal: Any
    ) -> bool:
        root = body.get("root_frame_id")
        if not root:
            return True
        allowed = principal_rule.get(
            "root_frame_ids", _field(principal, "root_frame_ids", None)
        )
        projects = principal_rule.get(
            "projects", _field(principal, "allowed_projects", None)
        )
        project_ok = projects is None or body.get("project_id") in _string_set(projects)
        return project_ok and (allowed is None or root in _string_set(allowed))

    @staticmethod
    def _mandate_template(
        templates: Any,
        body: Mapping[str, Any],
        source: Mapping[str, Any],
        project_id: str,
        scope: Mapping[str, Any],
    ) -> dict[str, Any]:
        selected: Mapping[str, Any] = {}
        template_id = body.get("mandate_template", source.get("mandate_template"))
        if isinstance(templates, Sequence):
            for item in templates:
                if not isinstance(item, Mapping):
                    continue
                if template_id is None and item.get("default"):
                    selected = item
                    break
                if (
                    template_id is not None
                    and item.get("template_id", item.get("id")) == template_id
                ):
                    selected = item
                    break
        merged = dict(selected)
        if isinstance(source.get("mandate"), Mapping):
            merged.update(source["mandate"])
        if isinstance(body.get("desired_mandate"), Mapping):
            merged.update(body["desired_mandate"])
        return Gate._safe_template(merged, project_id, scope)

    @staticmethod
    def _safe_template(
        value: Mapping[str, Any], project_id: str, scope: Mapping[str, Any]
    ) -> dict[str, Any]:
        return {
            "scope": dict(scope),
            "project_id": project_id,
            "allowed_tools": list(value.get("allowed_tools", ())),
            "allowed_sources": list(value.get("allowed_sources", ())),
            "max_rows": min(int(value.get("max_rows", 1000)), 10_000),
            "max_turns": min(int(value.get("max_turns", 16)), 64),
            "max_cells": min(int(value.get("max_cells", 8)), 256),
            "max_runtime_s": min(int(value.get("max_runtime_s", 1800)), 86_400),
            "small_cell_threshold": max(int(value.get("small_cell_threshold", 5)), 5),
            "aggregate_only": value.get("aggregate_only", True) is not False,
            "require_plan": value.get("require_plan", True) is not False,
            "require_result_review": value.get("require_result_review", True)
            is not False,
            "read_only": 1,
            "patient_export_allowed": 0,
            "efficacy_human_required": 1,
            "_requested_hard_denied": Gate._hard_denied({}, value),
        }

    @staticmethod
    def _hard_denied(body: Mapping[str, Any], template: Mapping[str, Any]) -> bool:
        if template.get("_requested_hard_denied"):
            return True
        controls: dict[str, Any] = {}
        for value in (template, body.get("desired_mandate"), body.get("controls")):
            if isinstance(value, Mapping):
                controls.update(value)
        if controls.get("read_only") is False:
            return True
        if any(
            controls.get(key) is True or controls.get(key) == 1
            for key in _FORBIDDEN_FLAGS
        ):
            return True
        tools = _string_set(controls.get("allowed_tools", ()))
        return bool(tools & _FORBIDDEN_TOOLS)

    @staticmethod
    def _matching_auto_rule(
        rules: Any,
        source_kind: str,
        project_id: str,
        scope: Mapping[str, Any],
        body: Mapping[str, Any],
        source: Mapping[str, Any],
        strength: Strength,
        now_ms: int,
    ) -> dict[str, Any] | None:
        if not isinstance(rules, Sequence):
            return None
        action = str(body.get("action", body.get("task_kind", source_kind)))
        schedule = str(source.get("schedule", body.get("schedule", "")))
        for item in rules:
            if not isinstance(item, Mapping) or not item.get("enabled", True):
                continue
            if not item.get("rule_id"):
                continue
            expiry = item.get("expires_at")
            if expiry is not None and int(expiry) <= int(now_ms):
                continue
            if not fnmatch.fnmatchcase(source_kind, str(item.get("source_kind", ""))):
                continue
            if not fnmatch.fnmatchcase(project_id, str(item.get("project_id", ""))):
                continue
            if item.get("strength", strength.value) != strength.value:
                continue
            if (
                str(item.get("action", action)) != action
                or str(item.get("schedule", schedule)) != schedule
            ):
                continue
            rule_scope = item.get("scope", scope)
            if not isinstance(rule_scope, Mapping) or not scope_is_subset(
                scope, rule_scope
            ):
                continue
            return dict(item)
        return None

    def _duplicate_ticket(
        self, trigger: Any, body: Mapping[str, Any], project_id: str
    ) -> bool:
        if self._repository is None:
            return False
        thread_id = _field(trigger, "thread_id", None)
        root = body.get("root_frame_id")
        tickets = self._repository.list_tickets(
            project_id=project_id, status="open", limit=200
        )
        return any(
            (thread_id and ticket["thread_id"] == thread_id)
            or (root and ticket["root_frame_id"] == root)
            for ticket in tickets
        )

    def _quota_exceeded(
        self,
        quotas: Any,
        usage: Any,
        actor: str,
        project_id: str,
        auto_rule: Mapping[str, Any] | None,
        now_ms: int,
    ) -> bool:
        if not isinstance(quotas, Mapping):
            quotas = {}
        if not isinstance(usage, Mapping):
            usage = {}
        pairs = (
            ("tickets_per_day", "tickets_today"),
            ("doctor_tickets_per_day", "tickets_today"),
            ("assessments_per_day", "assessments_today"),
            ("llm_tokens_per_day", "llm_tokens_today"),
            ("cells_per_day", "cells_today"),
            ("cost_per_day", "cost_today"),
        )
        for limit_key, usage_key in pairs:
            limit = quotas.get(limit_key)
            if isinstance(limit, (int, float)) and not isinstance(limit, bool):
                if float(usage.get(usage_key, 0)) >= float(limit):
                    return True
        daily_limit = auto_rule.get("max_per_day") if auto_rule else None
        if self._repository is not None and (
            isinstance(quotas.get("tickets_per_day"), int)
            or isinstance(quotas.get("doctor_tickets_per_day"), int)
            or isinstance(daily_limit, int)
        ):
            day = time.strftime("%Y-%m-%d", time.localtime(int(now_ms) / 1000))
            tickets = self._repository.list_tickets(project_id=project_id, limit=200)
            todays = [
                ticket
                for ticket in tickets
                if time.strftime(
                    "%Y-%m-%d", time.localtime(ticket["created_at"] / 1000)
                )
                == day
            ]
            project_limit = quotas.get("tickets_per_day")
            if isinstance(project_limit, int) and len(todays) >= project_limit:
                return True
            doctor_limit = quotas.get("doctor_tickets_per_day")
            if (
                isinstance(doctor_limit, int)
                and sum(ticket["created_by"] == actor for ticket in todays)
                >= doctor_limit
            ):
                return True
            if isinstance(daily_limit, int) and len(todays) >= daily_limit:
                return True
        return False
