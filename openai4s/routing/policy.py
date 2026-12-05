"""Offline, uncertainty-aware routing candidates evaluated in shadow mode."""

from __future__ import annotations

import copy
import dataclasses
import math
from dataclasses import dataclass, field
from typing import Any, Mapping

from openai4s.routing.classifier import (
    CATEGORY_ORDER,
    COMMON_SKILLS,
    ExpertStep,
    RoutePlan,
    RoutingClassifier,
)
from openai4s.routing.registry import (
    DEFAULT_MODEL,
    MAIN_AGENT,
    ModelProfile,
    RoutingRegistry,
)


@dataclass(frozen=True)
class TaskAssessment:
    intents: tuple[str, ...]
    complexity: str
    confidence: float
    estimated_steps: int
    requires_vision: bool
    requires_external_retrieval: bool
    data_sensitivity: str
    matches: dict[str, int] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "intents": list(self.intents),
            "complexity": self.complexity,
            "confidence": self.confidence,
            "estimated_steps": self.estimated_steps,
            "requires_vision": self.requires_vision,
            "requires_external_retrieval": self.requires_external_retrieval,
            "data_sensitivity": self.data_sensitivity,
            "matches": self.matches,
        }


@dataclass(frozen=True)
class ShadowEvaluation:
    plan: RoutePlan
    selected_candidate: str
    assessment: TaskAssessment
    candidates: tuple[dict[str, Any], ...]

    def to_dict(self) -> dict[str, Any]:
        return {
            "mode": "shadow",
            "selected_candidate": self.selected_candidate,
            "assessment": self.assessment.to_dict(),
            "candidates": [dict(candidate) for candidate in self.candidates],
        }


class RoutingPolicy:
    def __init__(
        self,
        classifier: RoutingClassifier,
        *,
        store: Any = None,
        confidence_floor: float = 0.45,
    ) -> None:
        self.classifier = classifier
        self.registry: RoutingRegistry = classifier.registry
        self.store = store
        self.confidence_floor = float(confidence_floor)

    def assess(self, task: str) -> TaskAssessment:
        raw = self.classifier.keyword_scores(task)
        matches = {
            category: len(raw.get(category) or ()) for category in CATEGORY_ORDER
        }
        intents = tuple(category for category in CATEGORY_ORDER if matches[category])
        ranked = sorted((count for count in matches.values() if count), reverse=True)
        if not ranked:
            confidence = 0.0
        else:
            top = ranked[0]
            second = ranked[1] if len(ranked) > 1 else 0
            coverage = min(1.0, top / 3.0)
            separation = 1.0 if not second else max(0.25, 1.0 - second / top)
            confidence = 0.55 * coverage + 0.45 * separation
        composite = len(intents) >= 3 or (
            len(intents) >= 2
            and any(intent in {"literature", "writing"} for intent in intents)
        )
        return TaskAssessment(
            intents=intents,
            complexity="composite" if composite else "simple",
            confidence=round(confidence, 6),
            estimated_steps=max(1, len(intents)),
            requires_vision="vision" in intents,
            requires_external_retrieval="literature" in intents,
            data_sensitivity=(
                "clinical"
                if matches["data_analysis"] or "患者" in str(task).casefold()
                else "general"
            ),
            matches=matches,
        )

    def evaluate(self, production: RoutePlan) -> ShadowEvaluation:
        assessment = self.assess(production.task)
        history = self._history()
        candidates = [("production", production)]
        adaptive = self._adaptive_plan(production, assessment, history)
        if adaptive.to_dict() != production.to_dict():
            candidates.append(("adaptive", adaptive))
        conservative = self._conservative_plan(production)
        if conservative.to_dict() != production.to_dict():
            candidates.append(("conservative", conservative))
        scored = []
        for name, plan in candidates:
            score = self._plan_score(plan, assessment, history)
            scored.append(
                {
                    "candidate": name,
                    "score": score,
                    "steps": len(plan.steps),
                    "models": list(dict.fromkeys(step.model for step in plan.steps)),
                    "skill_count": sum(len(step.skill_names) for step in plan.steps),
                }
            )
        selected_name, selected_plan = max(
            candidates, key=lambda item: self._plan_score(item[1], assessment, history)
        )
        reason = "highest_cost_quality_score"
        if assessment.confidence < self.confidence_floor:
            selected_name, selected_plan = "conservative", conservative
            reason = "low_confidence_conservative_fallback"
        for candidate in scored:
            candidate["selected"] = candidate["candidate"] == selected_name
        return ShadowEvaluation(
            plan=selected_plan,
            selected_candidate=selected_name,
            assessment=assessment,
            candidates=(
                *scored,
                {"candidate": "selection_reason", "reason": reason},
            ),
        )

    def _conservative_plan(self, production: RoutePlan) -> RoutePlan:
        step = ExpertStep(MAIN_AGENT, DEFAULT_MODEL, (), objective=production.task)
        gates = copy.deepcopy(production.gates_json)
        gates.setdefault("l2", {})["steps"] = [step.to_dict()]
        gates.setdefault("l3", {}).update(
            {"skill_names": [], "by_step": [[]], "whitelist": True}
        )
        return dataclasses.replace(
            production,
            expert=MAIN_AGENT,
            model=DEFAULT_MODEL,
            skill_names=[],
            steps=[step],
            gates_json=gates,
        )

    def _adaptive_plan(
        self,
        production: RoutePlan,
        assessment: TaskAssessment,
        history: Mapping[str, dict[str, float]],
    ) -> RoutePlan:
        if assessment.complexity == "simple":
            intent = self._simple_intent(production)
            steps = [self.classifier._step_for(intent, "primary")]
        else:
            intents = assessment.intents or (production.category,)
            steps = [
                self.classifier._step_for(
                    intent if intent in CATEGORY_ORDER else "coding",
                    "primary" if index == 0 else "auxiliary",
                )
                for index, intent in enumerate(intents)
            ]
        scheduling = production.gates_json.get("l2", {}).get("scheduling") or {}
        if scheduling.get("mode") == "dag" and len(steps) > 1:
            from openai4s.routing.scheduler import apply_dag_schedule

            steps = apply_dag_schedule(
                steps, self.registry, default_model=self.classifier.default_model
            )
        steps = [self._best_step(step, history) for step in steps]
        steps = [self._minimal_skill_scope(step, assessment) for step in steps]
        gates = copy.deepcopy(production.gates_json)
        gates.setdefault("l2", {})["steps"] = [step.to_dict() for step in steps]
        gates.setdefault("l3", {}).update(
            {
                "whitelist": True,
                "skill_names": list(
                    dict.fromkeys(name for step in steps for name in step.skill_names)
                ),
                "by_step": [list(step.skill_names) for step in steps],
            }
        )
        primary = steps[0]
        return dataclasses.replace(
            production,
            expert=primary.expert,
            model=primary.model,
            skill_names=list(
                dict.fromkeys(name for step in steps for name in step.skill_names)
            ),
            steps=steps,
            gates_json=gates,
        )

    @staticmethod
    def _simple_intent(production: RoutePlan) -> str:
        text = production.task.casefold()
        cues = (
            ("vision", ("胸片", "病理切片", "影像报告", "x光", "mri", "ct")),
            ("writing", ("论文", "撰写", "写作", "manuscript", "imrad")),
            ("literature", ("文献", "检索", "综述", "literature", "pubmed")),
            (
                "visualization",
                (
                    "绘图",
                    "绘制",
                    "画图",
                    "可视化",
                    "网络图",
                    "森林图",
                    "plot",
                    "chart",
                    "heatmap",
                ),
            ),
            ("coding", ("代码", "脚本", "调试", "code", "script", "debug")),
        )
        for intent, phrases in cues:
            if any(phrase in text for phrase in phrases):
                return intent
        return (
            production.category if production.category in CATEGORY_ORDER else "coding"
        )

    def _best_step(
        self, step: ExpertStep, history: Mapping[str, dict[str, float]]
    ) -> ExpertStep:
        models = [model for model in self.registry.list_models() if model.available]
        if step.expert == "vision-expert":
            eligible = [model for model in models if model.category == "image"]
        elif step.expert == "evidence-retriever":
            eligible = [model for model in models if model.category == "embedding"]
        elif step.expert == "viz-expert":
            eligible = [
                model for model in models if model.category in {"text", "image"}
            ]
        else:
            eligible = [model for model in models if model.category == "text"]
        if not eligible:
            return dataclasses.replace(step, deployment=None)
        selected = max(
            eligible,
            key=lambda model: self._model_score(step, model, history.get(model.id)),
        )
        return dataclasses.replace(
            step,
            model=selected.id,
            deployment=None,
            fallback_model=(DEFAULT_MODEL if selected.id != DEFAULT_MODEL else ""),
        )

    def _minimal_skill_scope(
        self, step: ExpertStep, assessment: TaskAssessment
    ) -> ExpertStep:
        profile = self.registry.get_expert(step.expert)
        declared = set(profile.skill_names) if profile is not None else set()
        intents = set(assessment.intents)
        common_intents = {
            "figure-composer": "visualization",
            "figure-style": "visualization",
            "literature-review": "literature",
            "paper-narrative": "writing",
            "text-features": "data_analysis",
        }
        skills = tuple(
            name
            for name in step.skill_names
            if name in declared
            or name not in COMMON_SKILLS
            or common_intents.get(name) in intents
        )
        return dataclasses.replace(step, skill_names=skills)

    def _model_score(
        self,
        step: ExpertStep,
        model: ModelProfile,
        history: Mapping[str, float] | None,
    ) -> float:
        profile = self.registry.get_expert(step.expert)
        capability = (
            1.0
            if profile is not None and profile.model_id == model.id
            else 0.55 if model.category == "text" else 0.4
        )
        success = history.get("success_rate", 0.5) if history else 0.5
        latency = history.get("latency_s", 0.0) if history else 0.0
        return (
            0.4 * model.quality_prior
            + 0.2 * success
            + 0.15 * capability
            + 0.1 * (1.0 if model.id == step.model else 0.5)
            - 0.08 * model.cost_weight
            - 0.03 * model.latency_weight
            - 0.03 * min(1.0, latency / 60.0)
        )

    def _plan_score(
        self,
        plan: RoutePlan,
        assessment: TaskAssessment,
        history: Mapping[str, dict[str, float]],
    ) -> float:
        scores = []
        for step in plan.steps:
            model = self.registry.get_model(step.model)
            if model is None:
                scores.append(-1.0)
            else:
                scores.append(self._model_score(step, model, history.get(step.model)))
        base = sum(scores) / len(scores) if scores else -1.0
        confidence = assessment.confidence if plan.steps else 0.0
        decomposition_penalty = 0.012 * max(
            0, len(plan.steps) - assessment.estimated_steps
        )
        step_cost = 0.008 * max(0, len(plan.steps) - 1)
        scheduling = plan.gates_json.get("l2", {}).get("scheduling") or {}
        parallel_width = int(scheduling.get("max_parallel_width") or 1)
        parallel_benefit = (
            min(0.14, 0.14 * (parallel_width - 1))
            if scheduling.get("mode") == "dag"
            and len(plan.steps) > 1
            and parallel_width > 1
            else 0.0
        )
        return (
            base
            + 0.08 * confidence
            + parallel_benefit
            - decomposition_penalty
            - step_cost
        )

    def _history(self) -> dict[str, dict[str, float]]:
        reader = getattr(self.store, "list_routing_observations", None)
        if not callable(reader):
            return {}
        observations = reader(kind="outcome", policy="production", limit=10_000)
        totals: dict[str, dict[str, float]] = {}
        for observation in observations:
            payload = observation.get("payload") or {}
            for step in payload.get("steps") or []:
                model = str(
                    step.get("actual_model") or step.get("requested_model") or ""
                )
                if not model:
                    continue
                row = totals.setdefault(
                    model,
                    {"total": 0.0, "success": 0.0, "latency_total": 0.0, "timed": 0.0},
                )
                row["total"] += 1
                row["success"] += 1.0 if step.get("status") == "done" else 0.0
                duration = step.get("duration_ms")
                if isinstance(duration, (int, float)) and math.isfinite(duration):
                    row["latency_total"] += float(duration) / 1000.0
                    row["timed"] += 1
        return {
            model: {
                "success_rate": (row["success"] + 1.0) / (row["total"] + 2.0),
                "latency_s": (
                    row["latency_total"] / row["timed"] if row["timed"] else 0.0
                ),
                "observations": row["total"],
            }
            for model, row in totals.items()
        }


__all__ = ["RoutingPolicy", "ShadowEvaluation", "TaskAssessment"]
