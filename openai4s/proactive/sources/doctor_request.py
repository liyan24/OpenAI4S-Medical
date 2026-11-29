"""Authenticated, explicitly acknowledged doctor requests as a push source."""

from __future__ import annotations

import time
from collections.abc import Mapping
from typing import Any, Callable

from openai4s.proactive.models import (
    ProactiveError,
    SourceBatch,
    SourceEvent,
    SourceKind,
    Strength,
    sha256_hex,
)
from openai4s.proactive.sources.base import SourceContext


class DoctorRequestSource:
    kind = SourceKind.DOCTOR_REQUEST.value

    def __init__(
        self,
        config: Mapping[str, Any] | None = None,
        *,
        clock_ms: Callable[[], int] | None = None,
    ):
        self._config = self.validate_config(config or {})
        self._clock_ms = clock_ms or (lambda: int(time.time() * 1000))

    def validate_config(self, config: Mapping[str, Any]) -> Mapping[str, Any]:
        if not isinstance(config, Mapping):
            raise ProactiveError(
                "invalid_source_config", "source config must be an object"
            )
        projects = config.get("allowed_projects", ())
        if not isinstance(projects, (list, tuple)) or any(
            not isinstance(item, str) or not item.strip() for item in projects
        ):
            raise ProactiveError(
                "invalid_source_config", "allowed_projects must be strings"
            )
        max_chars = config.get("max_request_chars", 32_000)
        if type(max_chars) is not int or not 1 <= max_chars <= 32_000:
            raise ProactiveError(
                "invalid_source_config", "max_request_chars must be in [1, 32000]"
            )
        mode = config.get("default_mode", "manual")
        if mode not in ("shadow", "manual", "auto"):
            raise ProactiveError("invalid_source_config", "default_mode is invalid")
        ttl = config.get("request_ttl_s", 86_400)
        if type(ttl) is not int or ttl < 1:
            raise ProactiveError(
                "invalid_source_config", "request_ttl_s must be positive"
            )
        return {
            "enabled": config.get("enabled", False) is True,
            "allowed_projects": tuple(projects),
            "require_plan": config.get("require_plan", True) is not False,
            "max_request_chars": max_chars,
            "default_mode": mode,
            "request_ttl_s": ttl,
        }

    def from_request(self, actor: str, request: Mapping[str, Any]) -> SourceEvent:
        actor = str(actor or "").strip()
        if not actor:
            raise ProactiveError(
                "unauthorized_actor", "an authenticated actor is required"
            )
        if not isinstance(request, Mapping):
            raise ProactiveError("invalid_trigger", "doctor request must be an object")
        values: dict[str, str] = {}
        for name in ("request_id", "title", "request", "project_id"):
            value = request.get(name)
            if not isinstance(value, str) or not value.strip():
                raise ProactiveError("invalid_trigger", f"{name} must be non-empty")
            values[name] = value.strip()
        if len(values["request"]) > self._config["max_request_chars"]:
            raise ProactiveError(
                "invalid_trigger", "doctor request exceeds max_request_chars"
            )
        if request.get("mandate_ack") is not True:
            raise ProactiveError(
                "mandate_ack_required", "mandate_ack must be explicitly true"
            )
        expected = request.get("expected_policy_version")
        if not isinstance(expected, str) or not expected.strip():
            raise ProactiveError(
                "policy_version_required", "expected_policy_version is required"
            )
        scope = request.get("desired_scope")
        if (
            not isinstance(scope, Mapping)
            or scope.get("project_id") != values["project_id"]
        ):
            raise ProactiveError("scope_denied", "desired_scope must match project_id")
        departments = scope.get("department_ids", ())
        if not isinstance(departments, (list, tuple)) or any(
            not isinstance(item, str) or not item for item in departments
        ):
            raise ProactiveError("invalid_trigger", "department_ids must be strings")
        root = request.get("root_frame_id")
        if root is not None and (not isinstance(root, str) or not root.strip()):
            raise ProactiveError(
                "invalid_trigger", "root_frame_id must be a non-empty string"
            )
        external_id = f"{actor}:{values['request_id']}"
        body = {
            "request_id": values["request_id"],
            "request": values["request"],
            "project_id": values["project_id"],
            "root_frame_id": root.strip() if isinstance(root, str) else None,
            "desired_scope": {
                "project_id": values["project_id"],
                "department_ids": list(departments),
            },
            "expected_policy_version": expected.strip(),
            "mandate_ack": True,
            "action": "doctor_request",
        }
        return SourceEvent(
            external_id=external_id,
            thread_key=(
                root.strip()
                if isinstance(root, str)
                else f"doctor:{actor}:{values['request_id']}"
            ),
            kind=self.kind,
            title=values["title"],
            body=body,
            evidence=(
                {
                    "kind": "doctor_request",
                    "id": external_id,
                    "sha256": sha256_hex(values["request"]),
                },
            ),
            observed_at=int(self._clock_ms()),
            actor_id=actor,
            strength_hint=Strength.EXPLICIT,
        )

    def poll(
        self, ctx: SourceContext, cursor: Mapping[str, Any], now_ms: int
    ) -> SourceBatch:
        return SourceBatch((), dict(cursor), "doctor_request:empty")

    def close(self) -> None:
        return None
