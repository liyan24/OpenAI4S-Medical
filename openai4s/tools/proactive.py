"""Native controls for doctor-visible proactive research work orders."""

from __future__ import annotations

import re

from openai4s.tools.base import Tool
from openai4s.tools.contexts import ControlToolContext
from openai4s.tools.taxonomy import RUNTIME_MUTATION


class ProactiveStatusTool(Tool):
    name = "proactive_status"
    host_method = "proactive_status"
    description = "查看当前医生可见的主动科研建议、工单和 Attention"
    parameters = {
        "properties": {
            "ticket_id": {"type": "string", "maxLength": 80},
            "root_frame_id": {"type": "string", "maxLength": 80},
            "status": {
                "type": "string",
                "enum": ["open", "ended", "waiting", "attention", "suggested"],
            },
            "limit": {"type": "integer", "minimum": 1, "maximum": 50, "default": 20},
            "cursor": {"type": "string", "maxLength": 2000},
        },
        "required": [],
    }
    requires_approval = False
    screen_untrusted_output = True
    output_limit = 50_000
    resource_key_prefix = "proactive"
    resource_target_key = "ticket_id"

    def execute(self, runtime: ControlToolContext, arguments: dict) -> dict:
        return runtime.invoke(self.host_method, dict(arguments))


class ProactiveAcceptTool(Tool):
    name = "proactive_accept"
    host_method = "proactive_accept"
    description = "接受一条主动科研建议并确认其 Mandate，创建科研工单"
    parameters = {
        "properties": {
            "decision_id": {"type": "string", "minLength": 1, "maxLength": 80},
            "expected_policy_version": {
                "type": "string",
                "minLength": 1,
                "maxLength": 80,
            },
            "expected_trigger_sha256": {
                "type": "string",
                "minLength": 64,
                "maxLength": 64,
            },
            "mandate_ack": {"type": "boolean", "enum": [True]},
            "idempotency_key": {"type": "string", "minLength": 8, "maxLength": 128},
        },
        "required": [
            "decision_id",
            "expected_policy_version",
            "expected_trigger_sha256",
            "mandate_ack",
            "idempotency_key",
        ],
    }
    read_only = False
    requires_approval = True
    side_effect_class = RUNTIME_MUTATION
    permission_target_key = "decision_id"
    resource_key_prefix = "proactive"
    resource_target_key = "decision_id"
    screen_untrusted_output = True
    output_limit = 20_000

    def native_precheck(self, arguments: dict) -> str | None:
        digest = arguments.get("expected_trigger_sha256")
        if not isinstance(digest, str) or re.fullmatch(r"[0-9a-f]{64}", digest) is None:
            return "expected_trigger_sha256 must be 64 lowercase hexadecimal characters"
        return None

    def execute(self, runtime: ControlToolContext, arguments: dict) -> dict:
        return runtime.invoke(self.host_method, dict(arguments))


class ProactiveStopTool(Tool):
    name = "proactive_stop"
    host_method = "proactive_stop"
    description = "停止一个当前医生有权控制的主动科研工单"
    parameters = {
        "properties": {
            "ticket_id": {"type": "string", "minLength": 1, "maxLength": 80},
            "expected_revision": {"type": "integer", "minimum": 0},
            "reason": {"type": "string", "minLength": 1, "maxLength": 500},
            "idempotency_key": {"type": "string", "minLength": 8, "maxLength": 128},
        },
        "required": ["ticket_id", "expected_revision", "reason", "idempotency_key"],
    }
    read_only = False
    requires_approval = True
    side_effect_class = RUNTIME_MUTATION
    permission_target_key = "ticket_id"
    resource_key_prefix = "proactive"
    resource_target_key = "ticket_id"
    screen_untrusted_output = True
    output_limit = 20_000

    def execute(self, runtime: ControlToolContext, arguments: dict) -> dict:
        return runtime.invoke(self.host_method, dict(arguments))


__all__ = ["ProactiveAcceptTool", "ProactiveStatusTool", "ProactiveStopTool"]
