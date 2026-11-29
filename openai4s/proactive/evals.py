"""Single-eval Gate → Assessment → Decision orchestration."""

from __future__ import annotations

import json
import time
from typing import Any, Callable

from openai4s.proactive.assessor import Assessor
from openai4s.proactive.models import (
    DecisionKind,
    EvalStatus,
    GateResult,
    Mode,
    ProactiveError,
    Strength,
)
from openai4s.proactive.policy import Gate


class EvalService:
    def __init__(
        self,
        repository: Any,
        gate: Gate,
        assessor: Assessor,
        *,
        owner_instance_id: str = "proactive",
        lease_ms: int = 60_000,
        max_assessment_attempts: int = 3,
        clock_ms: Callable[[], int] | None = None,
        auto_ticket_hook: Callable[..., Any] | None = None,
    ):
        self._repository = repository
        self._gate = gate
        self._assessor = assessor
        self._owner = owner_instance_id
        self._lease_ms = lease_ms
        self._max_assessment_attempts = max_assessment_attempts
        self._clock_ms = clock_ms or (lambda: int(time.time() * 1000))
        self._auto_ticket_hook = auto_ticket_hook

    def run_once(self, now_ms: int) -> dict[str, Any] | None:
        self._repository.requeue_expired_evals(int(now_ms))
        evaluation = self._repository.claim_next_eval(self._owner, self._lease_ms)
        if evaluation is None:
            return None
        return self.decide(evaluation["eval_id"])

    def decide(self, eval_id: str, *, decided_by: str = "assessor") -> dict[str, Any]:
        evaluation = self._repository.get_eval(eval_id)
        if evaluation is None:
            raise ProactiveError("not_found", f"eval not found: {eval_id}")
        if evaluation["status"] != EvalStatus.RUNNING.value:
            existing = self._repository._one(
                "SELECT * FROM proactive_decisions WHERE eval_id=?", (eval_id,)
            )
            if existing is not None:
                return existing
            raise ProactiveError("state_conflict", "eval is not running")
        trigger = self._repository._one(
            "SELECT * FROM proactive_triggers WHERE trigger_id=?",
            (evaluation["trigger_id"],),
        )
        source = self._repository.get_source(trigger["source_id"]) if trigger else None
        policy = self._repository._one(
            "SELECT * FROM proactive_policy_versions WHERE policy_version_id=?",
            (evaluation["policy_version_id"],),
        )
        if trigger is None or source is None or policy is None:
            gate = self._unavailable_gate(evaluation, "policy_unavailable")
            return self._repository.finish_eval(
                eval_id,
                gate,
                None,
                DecisionKind.UNAVAILABLE,
                reason_code="policy_unavailable",
                decided_by="gate",
                expected_revision=evaluation["revision"],
                error_code="policy_unavailable",
            )
        gate = self._gate.evaluate(
            trigger, source, policy, self._principal(trigger), int(self._clock_ms())
        )
        if not gate.allowed:
            kind = self._gate_decision(gate.reason_code)
            return self._repository.finish_eval(
                eval_id,
                gate,
                None,
                kind,
                reason_code=gate.reason_code,
                decided_by="gate",
                reason={"rule_id": gate.rule_id},
                expected_revision=evaluation["revision"],
                error_code=(
                    gate.reason_code if kind is DecisionKind.UNAVAILABLE else None
                ),
            )
        if evaluation["assessment_attempts"] > self._max_assessment_attempts:
            return self._finish_unavailable(
                evaluation, gate, "assessment_attempts_exceeded"
            )
        try:
            outcome = self._assessor.assess_detailed(trigger, gate, policy)
            assessment = outcome["assessment"]
            audit = outcome["audit"]
        except Exception:
            return self._finish_unavailable(evaluation, gate, "assessment_unavailable")
        recommendation = DecisionKind(assessment.recommendation)
        if recommendation is DecisionKind.UNAVAILABLE:
            return self._finish_unavailable(
                evaluation,
                gate,
                audit.get("error_code")
                or assessment.reason_code
                or "assessment_unavailable",
                assessment=assessment,
                audit=audit,
            )
        if (
            recommendation is DecisionKind.ACCEPT
            and gate.mode == Mode.AUTO
            and not gate.rule_id
        ):
            return self._repository.finish_eval(
                eval_id,
                gate,
                assessment,
                DecisionKind.STOP,
                reason_code="no_auto_rule",
                decided_by=decided_by,
                expected_revision=evaluation["revision"],
                assessor_provider=audit.get("provider"),
                assessor_model=audit.get("model"),
            )
        if gate.mode is not None and evaluation["mode"] != gate.mode.value:
            # The enable matrix may downgrade an auto-mode trigger to shadow;
            # the Decision must record that fallback (would_accept suggestion)
            # rather than a bare auto accept with no rule behind it. finish_eval
            # re-reads the row, so the mode has to change on disk, not just here.
            with self._repository._lock, self._repository._transaction():
                self._repository._conn.execute(
                    "UPDATE proactive_evals SET mode=? WHERE eval_id=?",
                    (gate.mode.value, eval_id),
                )
            evaluation = {**evaluation, "mode": gate.mode.value}
        decision = self._repository.finish_eval(
            eval_id,
            gate,
            assessment,
            recommendation,
            reason_code=assessment.reason_code or recommendation.value,
            decided_by=decided_by,
            reason={
                "rule_id": gate.rule_id,
                "assessment_input_sha256": audit.get("input_sha256"),
                "assessment_output_sha256": audit.get("output_sha256"),
                "prompt_version": audit.get("prompt_version"),
                "usage": audit.get("usage", {}),
                "latency_ms": audit.get("latency_ms"),
            },
            expected_revision=evaluation["revision"],
            assessor_provider=audit.get("provider"),
            assessor_model=audit.get("model"),
        )
        if (
            recommendation is DecisionKind.ACCEPT
            and evaluation["mode"] == Mode.AUTO.value
            and gate.rule_id
            and self._auto_ticket_hook is not None
        ):
            self._auto_ticket_hook(
                decision=decision, gate=gate, trigger=trigger, evaluation=evaluation
            )
        return decision

    def _finish_unavailable(
        self,
        evaluation: dict[str, Any],
        gate: GateResult,
        error_code: str,
        *,
        assessment: Any = None,
        audit: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        audit = audit or {}
        return self._repository.finish_eval(
            evaluation["eval_id"],
            gate,
            assessment,
            DecisionKind.UNAVAILABLE,
            reason_code=error_code,
            decided_by="assessor",
            reason={
                "assessment_input_sha256": audit.get("input_sha256"),
                "assessment_output_sha256": audit.get("output_sha256"),
                "prompt_version": audit.get("prompt_version"),
            },
            expected_revision=evaluation["revision"],
            assessor_provider=audit.get("provider"),
            assessor_model=audit.get("model"),
            error_code=error_code,
        )

    @staticmethod
    def _gate_decision(reason: str) -> DecisionKind:
        if reason in ("disabled", "duplicate"):
            return DecisionKind.IGNORE
        if reason in ("screening", "quota"):
            return DecisionKind.UNAVAILABLE
        return DecisionKind.STOP

    @staticmethod
    def _principal(trigger: dict[str, Any]) -> dict[str, Any]:
        return {
            "actor_id": trigger.get("actor_id"),
            "project_id": json.loads(trigger["body_json"]).get("project_id"),
        }

    @staticmethod
    def _unavailable_gate(evaluation: dict[str, Any], reason: str) -> GateResult:
        return GateResult(
            False,
            reason,
            None,
            {"project_id": "", "department_ids": []},
            Strength.INFERRED,
            {},
            evaluation["policy_version_id"],
        )
