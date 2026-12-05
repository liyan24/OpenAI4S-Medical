"""Default-model task planning and validated, per-step resource routing."""

from __future__ import annotations

import dataclasses
import json
from typing import Any, Callable, Mapping

from openai4s.routing.classifier import ExpertStep, RoutePlan, _json_object
from openai4s.routing.deployments import ModelDeploymentRef
from openai4s.routing.registry import DEFAULT_MODEL, MAIN_AGENT, RoutingRegistry

ACTION_TYPES = frozenset(
    {
        "data_analysis",
        "statistical_chart",
        "diagram",
        "explanation",
        "document",
        "decompose",
        "literature",
        "validation",
    }
)
_ACTION_EXPERTS = {
    "data_analysis": "cohort-analyst",
    "statistical_chart": "viz-expert",
    "document": "paper-writer",
    "literature": "evidence-retriever",
    "validation": "logic-validator",
}
_CATEGORY = {
    "data_analysis": "data_analysis",
    "statistical_chart": "visualization",
    "diagram": "visualization",
    "document": "writing",
    "literature": "literature",
    "validation": "writing",
    "explanation": "writing",
    "decompose": "coding",
}


def _capabilities(model: Any) -> set[str]:
    return set(model.capabilities or model.default_capabilities())


class DefaultPlanner:
    def __init__(
        self,
        registry: RoutingRegistry,
        *,
        llm_config: Any = None,
        chat_fn: Callable[..., Mapping[str, Any]] | None = None,
        default_model: str = DEFAULT_MODEL,
        deployment: ModelDeploymentRef | None = None,
    ) -> None:
        self.registry = registry
        self.llm_config = llm_config
        self.chat_fn = chat_fn
        self.default_model = default_model or DEFAULT_MODEL
        self.deployment = deployment

    def plan(self, task: str) -> RoutePlan:
        planning: dict[str, Any] = {
            "gate": "planner_first",
            "model": self.default_model,
            "method": "llm",
            "llm_called": True,
            "rejected": [],
        }
        if self.deployment is not None:
            planning["deployment"] = self.deployment.to_dict()
        try:
            value = self._request(self._initial_prompt(task), max_tokens=3000)
            steps = self._steps(value.get("steps"), task=task)
            if not steps:
                raise ValueError("planner returned no steps")
        except Exception as error:  # noqa: BLE001 - a visible conservative fallback
            planning.update(
                {
                    "method": "deterministic_fallback",
                    "fallback_reason": type(error).__name__,
                }
            )
            return self._fallback(task, planning)
        return self._route_plan(task, steps, planning)

    def decompose(self, plan: RoutePlan, step: ExpertStep) -> list[ExpertStep]:
        prompt = (
            "Decompose exactly one research step into smaller ordered steps. Return only JSON "
            'with {"steps":[{"step_id":"...","title":"...","objective":"...",'
            '"action_type":"data_analysis|statistical_chart|diagram|explanation|document|decompose",'
            '"required":true,"expected_artifacts":[]}]}. Do not repeat completed work.\n\n'
            f"Original task:\n{plan.task}\n\nStep {step.step_id}:\n{step.objective or step.title}"
        )
        value = self._request(prompt, max_tokens=1800)
        children = self._steps(value.get("steps"), task=plan.task, depth=step.depth + 1)
        if not children or any(child.action_type == "decompose" for child in children):
            raise ValueError(
                "decomposition must produce executable non-decompose steps"
            )
        return children

    def recovery(
        self,
        plan: RoutePlan,
        step: ExpertStep,
        failure: Mapping[str, Any],
        remaining: list[ExpertStep],
    ) -> dict[str, Any]:
        catalog = self._catalog()
        prompt = (
            "A planned research step failed. Choose one bounded recovery without hiding the "
            "failure or repeating completed work. Return only JSON: "
            '{"action":"retry|replace_route|replace_step|decompose|skip_optional|abort",'
            '"reason":"short reason","step":{"title":"...","objective":"...",'
            '"action_type":"data_analysis|statistical_chart|diagram|explanation|document|decompose",'
            '"required":true,"expected_artifacts":[]},"steps":[]}. '
            "skip_optional is invalid for a required step. decompose uses steps. "
            "Statistical charts require Python/R; only diagram may use image_generation. "
            "Never request patient-level data or bypass a permission/security refusal.\n\n"
            f"Original task:\n{plan.task}\n\nFailed step:\n"
            + json.dumps(step.to_dict(), ensure_ascii=False)
            + "\nFailure (sanitised):\n"
            + json.dumps(dict(failure), ensure_ascii=False)
            + "\nRemaining objectives:\n"
            + json.dumps([item.objective for item in remaining], ensure_ascii=False)
            + "\nCatalog:\n"
            + json.dumps(catalog, ensure_ascii=False)
        )
        value = self._request(prompt, max_tokens=1800)
        action = str(value.get("action") or "")
        if action not in {
            "retry",
            "replace_route",
            "replace_step",
            "decompose",
            "skip_optional",
            "abort",
        }:
            raise ValueError("invalid recovery action")
        if action == "skip_optional" and step.required:
            raise ValueError("a required step cannot be skipped")
        result = {"action": action, "reason": str(value.get("reason") or "")[:500]}
        if action == "decompose":
            children = self._steps(
                value.get("steps"), task=plan.task, depth=step.depth + 1
            )
            if not children:
                raise ValueError("recovery decomposition returned no steps")
            result["steps"] = children
        elif action in {"replace_route", "replace_step"}:
            raw = value.get("step")
            if not isinstance(raw, Mapping):
                raise ValueError("replacement step is required")
            replacement = self._steps([raw], task=plan.task, depth=step.depth)[0]
            result["step"] = dataclasses.replace(
                replacement,
                step_id=step.step_id,
                required=step.required,
                attempt=step.attempt + 1,
            )
        return result

    def route_step(self, step: ExpertStep) -> ExpertStep:
        action = step.action_type if step.action_type in ACTION_TYPES else "explanation"
        preferred = _ACTION_EXPERTS.get(action)
        profile = self.registry.get_expert(preferred) if preferred else None
        if profile is None and action not in {"diagram", "decompose"}:
            matches = self.registry.experts_for_category(action)
            profile = matches[0] if matches else None
        expert = profile.id if profile is not None else MAIN_AGENT
        skills = ()
        if profile is not None:
            skills = tuple(
                name for name in profile.skill_names if self.registry.has_skill(name)
            )
        channel = "agent"
        required_capability = "text_generation"
        if action == "statistical_chart":
            channel = "python_r"
            required_capability = "code"
        elif action == "diagram":
            channel = "image_generation"
            required_capability = "image_generation"
            expert = MAIN_AGENT
            profile = None
            skills = ()
        elif action == "decompose":
            channel = "planner"
            required_capability = "planner"
        if action == "decompose":
            model = self.default_model
        else:
            candidates = [
                item
                for item in self.registry.list_models()
                if item.available and required_capability in _capabilities(item)
            ]
            preferred_model = (
                profile.model_id if profile is not None else self.default_model
            )
            model = next(
                (item.id for item in candidates if item.id == preferred_model),
                candidates[0].id if candidates else self.default_model,
            )
        reason = f"action={action}; channel={channel}; " + (
            "catalog expert and enabled Skills"
            if profile is not None
            else "main-agent fallback"
        )
        if not skills and profile is not None:
            reason += "; no enabled Skill, using model capability"
        if channel == "image_generation" and not any(
            item.available and "image_generation" in _capabilities(item)
            for item in self.registry.list_models()
        ):
            reason += "; no configured image_generation model"
        return dataclasses.replace(
            step,
            expert=expert,
            model=model,
            skill_names=skills,
            action_type=action,
            execution_channel=channel,
            routing_reason=reason,
            fallback_model=(
                self.default_model
                if model != self.default_model and channel == "agent"
                else ""
            ),
        )

    def _route_plan(
        self, task: str, steps: list[ExpertStep], planning: dict[str, Any]
    ) -> RoutePlan:
        routed = [self.route_step(step) for step in steps]
        if any(step.action_type == "document" for step in routed):
            if not any(step.expert == "evidence-steward" for step in routed):
                document_index = next(
                    index
                    for index, step in enumerate(routed)
                    if step.action_type == "document"
                )
                previous = routed[document_index - 1].step_id if document_index else ""
                profile = self.registry.get_expert("evidence-steward")
                evidence = self.route_step(
                    ExpertStep(
                        "evidence-steward",
                        self.default_model,
                        tuple(profile.skill_names if profile else ()),
                        "evidence",
                        objective="Build analysis_manifest.json and claims.json from the exact analysis Artifacts.",
                        step_id="evidence-bundle",
                        depends_on=(previous,) if previous else (),
                        title="证据清单与声明账本",
                        action_type="explanation",
                        expected_artifacts=("analysis_manifest.json", "claims.json"),
                    )
                )
                evidence = dataclasses.replace(
                    evidence,
                    expert="evidence-steward",
                    skill_names=tuple(
                        name
                        for name in (profile.skill_names if profile else ())
                        if self.registry.has_skill(name)
                    ),
                )
                routed.insert(document_index, evidence)
                routed[document_index + 1] = dataclasses.replace(
                    routed[document_index + 1], depends_on=(evidence.step_id,)
                )
            if not any(step.role == "validation" for step in routed):
                validation = self.route_step(
                    ExpertStep(
                        MAIN_AGENT,
                        self.default_model,
                        (),
                        role="validation",
                        objective="Check cross-Artifact logic and write validation_report.json.",
                        step_id="logic-validation",
                        depends_on=(routed[-1].step_id,),
                        title="最终证据与逻辑校验",
                        action_type="validation",
                        expected_artifacts=("validation_report.json",),
                    )
                )
                routed.append(validation)
        primary = routed[0]
        return RoutePlan(
            task,
            _CATEGORY.get(primary.action_type, "coding"),
            primary.expert,
            primary.model,
            list(dict.fromkeys(name for step in routed for name in step.skill_names)),
            "Default-model JSON planning followed by validated per-step model, expert and Skill routing.",
            {
                "l1": {
                    "gate": "action_type",
                    "category": _CATEGORY.get(primary.action_type, "coding"),
                    "method": "planner",
                    "model": self.default_model,
                    "action_types": [step.action_type for step in routed],
                },
                "l2": {
                    "gate": "planner_expert",
                    "primary": primary.expert,
                    "steps": [step.to_dict() for step in routed],
                    "planning": planning,
                    "plan_revision": 1,
                    "execution_controller": "planner_serial",
                    "scheduling": {"mode": "sequential", "requested": "planner"},
                },
                "l3": {
                    "gate": "skill",
                    "whitelist": True,
                    "skill_names": list(
                        dict.fromkeys(
                            name for step in routed for name in step.skill_names
                        )
                    ),
                    "by_step": [list(step.skill_names) for step in routed],
                    "empty_skill_fallback": True,
                },
            },
            routed,
        )

    def _steps(self, raw: Any, *, task: str, depth: int = 0) -> list[ExpertStep]:
        if not isinstance(raw, list):
            raise ValueError("planner steps must be a list")
        steps = []
        for index, item in enumerate(raw[:40], start=1):
            if not isinstance(item, Mapping):
                continue
            action = str(item.get("action_type") or "explanation")
            if action not in ACTION_TYPES:
                action = "explanation"
            step_id = str(item.get("step_id") or f"step-{index}").strip()
            steps.append(
                ExpertStep(
                    MAIN_AGENT,
                    self.default_model,
                    (),
                    "validation" if action == "validation" else "primary",
                    objective=str(
                        item.get("objective") or item.get("title") or task
                    ).strip(),
                    step_id=step_id,
                    depends_on=(steps[-1].step_id,) if steps else (),
                    required=bool(item.get("required", True)),
                    title=str(item.get("title") or f"Step {index}").strip(),
                    action_type=action,
                    expected_artifacts=tuple(
                        str(name) for name in item.get("expected_artifacts") or ()
                    )[:30],
                    depth=depth,
                )
            )
        return steps

    def _fallback(self, task: str, planning: dict[str, Any]) -> RoutePlan:
        from openai4s.routing.classifier import RoutingClassifier

        base = RoutingClassifier(
            self.registry, default_model=self.default_model
        ).classify(task, use_llm_planner=False, schedule="sequential")
        action_by_expert = {
            "cohort-analyst": "data_analysis",
            "viz-expert": "statistical_chart",
            "paper-writer": "document",
            "evidence-retriever": "literature",
            "logic-validator": "validation",
        }
        steps = []
        for step in base.steps:
            action = action_by_expert.get(step.expert, "explanation")
            steps.append(
                self.route_step(
                    dataclasses.replace(
                        step,
                        action_type=action,
                        depends_on=(steps[-1].step_id,) if steps else (),
                    )
                )
            )
        return self._route_plan(task, steps, planning)

    def _catalog(self) -> dict[str, Any]:
        return {
            "models": [item.to_dict() for item in self.registry.list_models()],
            "experts": [item.to_dict() for item in self.registry.list_experts()],
            "action_types": sorted(ACTION_TYPES),
            "rules": {
                "statistical_chart": "Python/R Cell with a text/code model",
                "diagram": "image_generation model only",
                "explanation": "text_generation model",
                "decompose": "default planner",
            },
        }

    def _initial_prompt(self, task: str) -> str:
        return (
            "You are the default task planner. Decompose the user request into the smallest "
            "sufficient ordered sequence, before selecting resources. Return only JSON with "
            '{"steps":[{"step_id":"step-1","title":"short title","objective":"specific outcome",'
            '"action_type":"data_analysis|statistical_chart|diagram|explanation|document|decompose|literature|validation",'
            '"required":true,"expected_artifacts":[]}]}. Use decompose only when another '
            "planning pass is genuinely needed. Statistical charts use statistical_chart, not "
            "diagram; diagram is for generated schematic/framework images. document means a "
            "DOCX manuscript. Declare only real required output filenames. Preserve clinical "
            "privacy, reproducibility, and evidence validation requirements.\n\nCatalog:\n"
            + json.dumps(self._catalog(), ensure_ascii=False)
            + "\n\nUser request:\n"
            + task
        )

    def _request(self, prompt: str, *, max_tokens: int) -> dict[str, Any]:
        chat_fn = self.chat_fn
        if chat_fn is None:
            from openai4s.llm import chat

            chat_fn = chat
        cfg = self.llm_config
        if cfg is None:
            from openai4s.config import get_config

            cfg = get_config().llm
        if self.deployment is not None and self.deployment.model:
            cfg = dataclasses.replace(cfg, model=self.deployment.model)
        else:
            cfg = dataclasses.replace(cfg, model=self.default_model)
        cfg = dataclasses.replace(cfg, timeout_s=min(float(cfg.timeout_s), 60.0))
        response = chat_fn(
            [{"role": "user", "content": prompt}],
            cfg,
            max_tokens=max_tokens,
            temperature=0,
            tools=None,
        )
        content = response.get("content", "") if isinstance(response, Mapping) else ""
        if not content and isinstance(response, Mapping):
            message = response.get("message") or {}
            content = message.get("content", "") if isinstance(message, Mapping) else ""
        try:
            return _json_object(str(content))
        except (TypeError, ValueError):
            repair = chat_fn(
                [
                    {
                        "role": "user",
                        "content": "Convert the following planner answer into one valid JSON object. "
                        "Return JSON only, without markdown or commentary.\n\n"
                        + str(content),
                    }
                ],
                cfg,
                max_tokens=max_tokens,
                temperature=0,
                tools=None,
            )
            repaired = repair.get("content", "") if isinstance(repair, Mapping) else ""
            return _json_object(str(repaired))


__all__ = ["ACTION_TYPES", "DefaultPlanner"]
