"""Offline-first ablation evaluation for the three-gate dynamic router.

Offline runs score routing decisions and Skill exposure only. ``--live`` runs
paired, order-randomized executions through the real SessionRunner and scores
confirmed Artifact versions. No synthetic quality score is presented as model
quality; human blind scores are merged separately.
"""

from __future__ import annotations

import argparse
import copy
import dataclasses
import hashlib
import json
import math
import random
import time
from collections.abc import Mapping, Sequence
from contextlib import nullcontext
from pathlib import Path
from typing import Any, Callable

from openai4s.routing.classifier import ExpertStep, RoutePlan, RoutingClassifier
from openai4s.routing.executor import RoutingExecutor
from openai4s.routing.registry import (
    COMMON_SKILLS,
    DEFAULT_MODEL,
    MAIN_AGENT,
    RoutingRegistry,
)

CASES_PATH = Path(__file__).with_name("multilayer_routing_cases.json")
LOCK_PATH = Path(__file__).with_name("multilayer_routing_cases.lock")
SCHEMA_VERSION = 1
BOOTSTRAP_RESAMPLES = 2000
BASELINE_POLICIES = ("fixed_default", "l1_only", "l1_l2", "multi_layer")
POLICIES = (*BASELINE_POLICIES, "adaptive_shadow")
FAMILIES = ("simple", "composite")
ARTIFACT_EXTENSIONS = {
    "cohort": (".csv", ".json", ".xlsx", ".tsv"),
    "analysis": (".csv", ".json", ".xlsx", ".tsv"),
    "figure": (".png", ".jpg", ".jpeg", ".svg", ".pdf"),
    "manuscript": (".docx",),
    "evidence": (".csv", ".json", ".md", ".docx"),
    "code": (".py",),
}
CASE_FIELDS = (
    "id",
    "split",
    "family",
    "task",
    "primary_category",
    "expected_experts",
    "expected_models",
    "required_artifacts",
    "relevant_skills",
    "notes",
)
OFFLINE_METRICS = (
    "category_accuracy",
    "expert_exact_match",
    "expert_recall",
    "model_recall",
    "expert_steps",
    "skill_exposure",
    "irrelevant_skill_exposure",
)
LIVE_METRICS = (
    "task_success",
    "graph_completed",
    "artifact_coverage",
    "quality_overall",
    "quality_correctness",
    "quality_completeness",
    "quality_faithfulness",
    "quality_reproducibility",
    "latency_ms",
    "input_tokens",
    "output_tokens",
    "cost_usd",
    "expert_steps",
)
QUALITY_DIMENSIONS = (
    "overall",
    "correctness",
    "completeness",
    "faithfulness",
    "reproducibility",
)


def _mean(values: Sequence[float]) -> float | None:
    return sum(values) / len(values) if values else None


def canonical_case_payload(cases: Sequence[Mapping[str, Any]]) -> str:
    ordered = []
    for case in sorted(cases, key=lambda row: str(row["id"])):
        ordered.append({key: case[key] for key in CASE_FIELDS})
    return json.dumps(ordered, ensure_ascii=False, separators=(",", ":"))


def cases_sha256(cases: Sequence[Mapping[str, Any]]) -> str:
    return hashlib.sha256(canonical_case_payload(cases).encode("utf-8")).hexdigest()


def verify_case_lock(
    cases: Sequence[Mapping[str, Any]], path: str | Path = LOCK_PATH
) -> None:
    payload = json.loads(Path(path).read_text("utf-8"))
    expected = payload.get("sha256")
    actual = cases_sha256(cases)
    if expected != actual:
        raise ValueError(
            f"routing case lock mismatch: expected {expected}, calculated {actual}"
        )


def _string_list(value: Any, field: str, case_id: str) -> list[str]:
    if not isinstance(value, list) or any(
        not isinstance(item, str) or not item.strip() for item in value
    ):
        raise ValueError(f"case {case_id!r} {field} must be a list of strings")
    if len(value) != len(set(value)):
        raise ValueError(f"case {case_id!r} {field} contains duplicates")
    return list(value)


def _validate_case(raw: object, index: int) -> dict[str, Any]:
    if not isinstance(raw, Mapping):
        raise ValueError(f"case {index} must be an object")
    extra = set(raw) - set(CASE_FIELDS)
    missing = set(CASE_FIELDS) - set(raw)
    if extra or missing:
        raise ValueError(
            f"case {index} fields mismatch; missing={sorted(missing)}, "
            f"unsupported={sorted(extra)}"
        )
    case_id = raw["id"]
    if not isinstance(case_id, str) or not case_id.strip():
        raise ValueError(f"case {index}.id must be a non-empty string")
    if raw["split"] not in {"dev", "test"}:
        raise ValueError(f"case {case_id!r} split must be dev or test")
    if raw["family"] not in FAMILIES:
        raise ValueError(f"case {case_id!r} family must be one of {FAMILIES}")
    if not isinstance(raw["task"], str) or not raw["task"].strip():
        raise ValueError(f"case {case_id!r} task must be a non-empty string")
    if not isinstance(raw["primary_category"], str) or not raw["primary_category"]:
        raise ValueError(f"case {case_id!r} primary_category is required")
    expected_experts = _string_list(
        raw["expected_experts"], "expected_experts", case_id
    )
    if not expected_experts:
        raise ValueError(f"case {case_id!r} expected_experts cannot be empty")
    artifacts = _string_list(raw["required_artifacts"], "required_artifacts", case_id)
    unknown = set(artifacts) - set(ARTIFACT_EXTENSIONS)
    if unknown:
        raise ValueError(
            f"case {case_id!r} has unknown Artifact kinds {sorted(unknown)}"
        )
    if not isinstance(raw["notes"], str):
        raise ValueError(f"case {case_id!r} notes must be a string")
    return {
        "id": case_id,
        "split": raw["split"],
        "family": raw["family"],
        "task": raw["task"].strip(),
        "primary_category": raw["primary_category"],
        "expected_experts": expected_experts,
        "expected_models": _string_list(
            raw["expected_models"], "expected_models", case_id
        ),
        "required_artifacts": artifacts,
        "relevant_skills": _string_list(
            raw["relevant_skills"], "relevant_skills", case_id
        ),
        "notes": raw["notes"],
    }


def load_cases(path: str | Path = CASES_PATH) -> list[dict[str, Any]]:
    payload = json.loads(Path(path).read_text("utf-8"))
    raw_cases = payload.get("cases") if isinstance(payload, Mapping) else payload
    schema = (
        payload.get("schema_version", SCHEMA_VERSION)
        if isinstance(payload, Mapping)
        else SCHEMA_VERSION
    )
    if schema != SCHEMA_VERSION:
        raise ValueError(f"unsupported case schema_version {schema!r}")
    if not isinstance(raw_cases, list) or not raw_cases:
        raise ValueError("case file must contain a non-empty cases list")
    cases = [_validate_case(raw, index) for index, raw in enumerate(raw_cases, 1)]
    ids = [case["id"] for case in cases]
    if len(ids) != len(set(ids)):
        raise ValueError("duplicate case id")
    return cases


def parse_policies(value: str) -> list[str]:
    policies = []
    for item in value.split(","):
        policy = item.strip()
        if policy not in POLICIES:
            raise ValueError(
                f"unknown routing policy {policy!r}; choose from {POLICIES}"
            )
        if policy not in policies:
            policies.append(policy)
    if not policies:
        raise ValueError("at least one routing policy is required")
    return policies


def build_plan(
    case: Mapping[str, Any],
    policy: str,
    classifier: RoutingClassifier,
    *,
    use_llm_planner: bool = False,
) -> RoutePlan:
    if policy not in POLICIES:
        raise ValueError(f"unknown routing policy {policy!r}")
    task = str(case["task"])
    if policy == "adaptive_shadow":
        from openai4s.routing.policy import RoutingPolicy

        production = classifier.classify(task, use_llm_planner=use_llm_planner)
        evaluation = RoutingPolicy(classifier).evaluate(production)
        plan = evaluation.plan
        plan.gates_json["evaluation_policy"] = policy
        plan.gates_json["shadow_evaluation"] = evaluation.to_dict()
        return plan
    if policy == "fixed_default":
        step = ExpertStep(MAIN_AGENT, DEFAULT_MODEL, ())
        return RoutePlan(
            task,
            "unrouted",
            MAIN_AGENT,
            DEFAULT_MODEL,
            [],
            "Fixed default-model baseline; no routing gate is active.",
            {
                "evaluation_policy": policy,
                "l1": {"gate": "disabled"},
                "l2": {"gate": "disabled"},
                "l3": {"gate": "skill", "whitelist": False},
            },
            [step],
        )
    full = classifier.classify(task, use_llm_planner=use_llm_planner)
    if policy == "multi_layer":
        full.gates_json["evaluation_policy"] = policy
        return full
    steps = list(full.steps)
    if policy == "l1_only":
        steps = steps[:1]
    steps = [dataclasses.replace(step, skill_names=()) for step in steps]
    gates = copy.deepcopy(full.gates_json)
    gates["evaluation_policy"] = policy
    gates["l2"]["steps"] = [step.to_dict() for step in steps]
    gates["l2"]["auxiliary"] = [step.expert for step in steps[1:]]
    gates["l3"] = {
        "gate": "skill",
        "whitelist": False,
        "skill_names": [],
        "by_step": [[] for _ in steps],
    }
    primary = steps[0]
    return RoutePlan(
        task,
        full.category,
        primary.expert,
        primary.model,
        [],
        full.rationale + f" Ablation policy {policy} disables later gates.",
        gates,
        steps,
    )


def _skill_universe(registry: RoutingRegistry) -> set[str]:
    return set(COMMON_SKILLS).union(
        *(set(profile.skill_names) for profile in registry.list_experts())
    )


def _selected_models(plan: RoutePlan) -> list[str]:
    return list(
        dict.fromkeys(
            model
            for step in plan.steps
            for model in (step.model, *step.supporting_model_ids)
        )
    )


def _offline_metrics(
    case: Mapping[str, Any], plan: RoutePlan, registry: RoutingRegistry
) -> dict[str, float]:
    experts = [step.expert for step in plan.steps]
    models = _selected_models(plan)
    expected_experts = list(case["expected_experts"])
    expected_models = set(case["expected_models"])
    universe = _skill_universe(registry)
    relevant = set(case["relevant_skills"])
    scoped = bool(plan.gates_json.get("l3", {}).get("whitelist"))
    exposures = []
    irrelevant = []
    for step in plan.steps:
        exposed = (
            set(step.skill_names)
            if scoped and step.expert != MAIN_AGENT
            else set(universe)
        )
        exposures.append(float(len(exposed)))
        irrelevant.append(float(len(exposed - relevant)))
    return {
        "category_accuracy": float(plan.category == case["primary_category"]),
        "expert_exact_match": float(experts == expected_experts),
        "expert_recall": len(set(experts) & set(expected_experts))
        / len(expected_experts),
        "model_recall": len(set(models) & expected_models)
        / max(1, len(expected_models)),
        "expert_steps": float(len(plan.steps)),
        "skill_exposure": _mean(exposures) or 0.0,
        "irrelevant_skill_exposure": _mean(irrelevant) or 0.0,
    }


def _metric_summary(
    runs: Sequence[Mapping[str, Any]], metrics: Sequence[str]
) -> dict[str, Any]:
    summary: dict[str, Any] = {"n": len(runs)}
    for metric in metrics:
        values = [
            float(run["metrics"][metric])
            for run in runs
            if isinstance(run.get("metrics"), Mapping)
            and run["metrics"].get(metric) is not None
        ]
        summary[metric] = {"mean": _mean(values), "n": len(values)}
    return summary


def _case_metric_means(
    runs: Sequence[Mapping[str, Any]], policy: str, metric: str
) -> dict[str, float]:
    grouped: dict[str, list[float]] = {}
    for run in runs:
        if run.get("policy") != policy:
            continue
        value = (run.get("metrics") or {}).get(metric)
        if value is not None:
            grouped.setdefault(str(run["case_id"]), []).append(float(value))
    return {case_id: _mean(values) for case_id, values in grouped.items() if values}


def bootstrap_mean_ci(
    values: Sequence[float], *, seed: int, resamples: int = BOOTSTRAP_RESAMPLES
) -> tuple[float | None, float | None]:
    if len(values) < 2 or resamples < 1:
        return None, None
    rng = random.Random(seed)
    estimates = []
    for _ in range(resamples):
        estimates.append(_mean([rng.choice(values) for _ in values]) or 0.0)
    estimates.sort()
    return (
        estimates[int(0.025 * (len(estimates) - 1))],
        estimates[int(0.975 * (len(estimates) - 1))],
    )


def _comparisons(
    runs: Sequence[Mapping[str, Any]],
    policies: Sequence[str],
    metrics: Sequence[str],
    *,
    mode: str,
    seed: int,
    resamples: int,
) -> dict[str, Any]:
    if "multi_layer" not in policies:
        return {}
    comparisons = {}
    for baseline in policies:
        if baseline == "multi_layer":
            continue
        by_metric = {}
        for metric in metrics:
            treatment = _case_metric_means(runs, "multi_layer", metric)
            control = _case_metric_means(runs, baseline, metric)
            common = sorted(set(treatment) & set(control))
            treatment_values = [treatment[case_id] for case_id in common]
            control_values = [control[case_id] for case_id in common]
            differences = [treatment[case_id] - control[case_id] for case_id in common]
            treatment_mean = _mean(treatment_values)
            control_mean = _mean(control_values)
            difference = _mean(differences)
            ci = (
                bootstrap_mean_ci(differences, seed=seed, resamples=resamples)
                if mode == "paired_execution"
                else (None, None)
            )
            by_metric[metric] = {
                "n_cases": len(common),
                "treatment_mean": treatment_mean,
                "baseline_mean": control_mean,
                "difference": difference,
                "relative_change": (
                    difference / abs(control_mean)
                    if difference is not None and control_mean not in (None, 0)
                    else None
                ),
                "ci95": list(ci),
            }
        comparisons[f"multi_layer__vs__{baseline}"] = by_metric
    return comparisons


def _report(
    cases: Sequence[Mapping[str, Any]],
    runs: Sequence[Mapping[str, Any]],
    policies: Sequence[str],
    *,
    mode: str,
    seed: int,
    resamples: int = BOOTSTRAP_RESAMPLES,
) -> dict[str, Any]:
    metrics = OFFLINE_METRICS if mode == "offline_route" else LIVE_METRICS
    aggregates = {
        policy: _metric_summary(
            [run for run in runs if run.get("policy") == policy], metrics
        )
        for policy in policies
    }
    by_family = {
        family: {
            policy: _metric_summary(
                [
                    run
                    for run in runs
                    if run.get("policy") == policy and run.get("family") == family
                ],
                metrics,
            )
            for policy in policies
        }
        for family in FAMILIES
    }
    return {
        "schema_version": SCHEMA_VERSION,
        "mode": mode,
        "seed": seed,
        "policies": list(policies),
        "case_count": len(cases),
        "cases": [dict(case) for case in cases],
        "runs": [dict(run) for run in runs],
        "aggregates": aggregates,
        "by_family": by_family,
        "comparisons": _comparisons(
            runs, policies, metrics, mode=mode, seed=seed, resamples=resamples
        ),
        "limitations": (
            [
                "Offline results measure routing-policy conformance and potential Skill exposure, not generated Artifact quality.",
                "Expected labels describe the intended architecture; they are not independent evidence that a model is clinically correct.",
                "Development-set differences are descriptive and have no inferential confidence interval.",
            ]
            if mode == "offline_route"
            else [
                "task_success requires both a completed graph and every declared Artifact kind; it does not prove scientific correctness.",
                "quality metrics remain absent until independent blind review scores are merged.",
                "Bootstrap resamples cases, not repeated runs; repeats only reduce within-case model variance.",
                "Frame cost covers metered expert turns. Direct planner/classifier token counts are included when returned, but their monetary cost is not estimated without provider pricing.",
            ]
        ),
    }


def run_offline_evaluation(
    cases: Sequence[Mapping[str, Any]],
    *,
    policies: Sequence[str] = BASELINE_POLICIES,
    registry: RoutingRegistry | None = None,
    seed: int = 20261129,
) -> dict[str, Any]:
    registry = registry or RoutingRegistry(environ={})
    runs = []
    for case in cases:
        for policy in policies:
            classifier = RoutingClassifier(registry)
            plan = build_plan(case, policy, classifier, use_llm_planner=False)
            runs.append(
                {
                    "case_id": case["id"],
                    "family": case["family"],
                    "policy": policy,
                    "plan": plan.to_dict(),
                    "metrics": _offline_metrics(case, plan, registry),
                }
            )
    return _report(cases, runs, policies, mode="offline_route", seed=seed)


class _AblationExecutor(RoutingExecutor):
    def __init__(
        self, *args: Any, enforce_skill_allowlist: bool, **kwargs: Any
    ) -> None:
        super().__init__(*args, **kwargs)
        self._enforce_skill_allowlist = enforce_skill_allowlist

    def _skill_scope(self, step: ExpertStep, frame_id: str, project_id: str):
        if not self._enforce_skill_allowlist:
            return nullcontext()
        return super()._skill_scope(step, frame_id, project_id)


def _usage_counts(usage: Any) -> tuple[int, int]:
    if not isinstance(usage, Mapping):
        return 0, 0

    def number(*names: str) -> int:
        for name in names:
            value = usage.get(name)
            if type(value) is int and value >= 0:
                return value
        return 0

    return number("input_tokens", "prompt_tokens"), number(
        "output_tokens", "completion_tokens"
    )


def _artifact_coverage(
    case: Mapping[str, Any], graph: Any
) -> tuple[float, dict[str, bool]]:
    nodes = [
        node
        for node in graph.nodes
        if node.get("kind") == "artifact"
        and node.get("status") == "done"
        and node.get("version_id")
    ]
    found = {}
    for kind in case["required_artifacts"]:
        extensions = ARTIFACT_EXTENSIONS[kind]
        found[kind] = any(
            str(node.get("filename") or "").casefold().endswith(extensions)
            for node in nodes
        )
    coverage = _mean([float(value) for value in found.values()])
    return coverage if coverage is not None else 1.0, found


def _review_id(run_id: str, seed: int) -> str:
    return hashlib.sha256(f"{seed}:{run_id}".encode("utf-8")).hexdigest()[:16]


def run_execution_evaluation(
    cases: Sequence[Mapping[str, Any]],
    runner: Any,
    *,
    policies: Sequence[str] = BASELINE_POLICIES,
    repeats: int = 1,
    seed: int = 20261129,
    use_llm_planner: bool = True,
    chat_fn: Callable[..., Mapping[str, Any]] | None = None,
    bootstrap_resamples: int = BOOTSTRAP_RESAMPLES,
) -> tuple[dict[str, Any], dict[str, Any]]:
    if repeats < 1:
        raise ValueError("repeats must be at least one")
    store = runner.store
    runs = []
    review_items = []
    rng = random.Random(seed)
    for repeat in range(1, repeats + 1):
        for case in cases:
            ordered = list(policies)
            rng.shuffle(ordered)
            for policy in ordered:
                run_id = f"{case['id']}-r{repeat}-{policy}"
                review_id = _review_id(run_id, seed)
                planner_input = 0
                planner_output = 0

                def metered_chat(*args: Any, **kwargs: Any) -> Mapping[str, Any]:
                    nonlocal planner_input, planner_output
                    if chat_fn is None:
                        from openai4s.llm import chat

                        actual_chat = chat
                    else:
                        actual_chat = chat_fn
                    response = actual_chat(*args, **kwargs)
                    if isinstance(response, Mapping):
                        input_tokens, output_tokens = _usage_counts(
                            response.get("usage")
                        )
                        planner_input += input_tokens
                        planner_output += output_tokens
                    return response

                registry = RoutingRegistry(settings=store)
                classifier = RoutingClassifier(
                    registry,
                    chat_fn=metered_chat,
                    llm_config=getattr(getattr(runner, "cfg", None), "llm", None),
                )
                frame_id = ""
                started = time.perf_counter()
                graph = None
                error_type = ""
                try:
                    plan = build_plan(
                        case,
                        policy,
                        classifier,
                        use_llm_planner=use_llm_planner,
                    )
                    frame_id = store.new_frame(
                        kind="turn",
                        project_id="default",
                        name=f"Routing eval {case['id']} r{repeat}",
                        model=plan.model,
                        status="ready",
                    )
                    executor = _AblationExecutor(
                        runner=runner,
                        store=store,
                        enforce_skill_allowlist=policy == "multi_layer",
                    )
                    graph = executor.execute(plan, frame_id, "default")
                except (
                    Exception
                ) as error:  # noqa: BLE001 - one arm must not stop a paired experiment
                    error_type = type(error).__name__
                latency_ms = (time.perf_counter() - started) * 1000
                coverage = 0.0
                artifact_found = {kind: False for kind in case["required_artifacts"]}
                artifacts = []
                if graph is not None:
                    coverage, artifact_found = _artifact_coverage(case, graph)
                    artifacts = [
                        {
                            "version_id": node.get("version_id"),
                            "filename": node.get("filename"),
                            "content_type": node.get("content_type"),
                        }
                        for node in graph.nodes
                        if node.get("kind") == "artifact"
                        and node.get("status") == "done"
                        and node.get("version_id")
                    ]
                completed = graph is not None and graph.status == "done"
                frame = store.get_frame(frame_id) if frame_id else None
                frame = frame if isinstance(frame, Mapping) else {}
                expert_input = int(frame.get("input_tokens") or 0)
                expert_output = int(frame.get("output_tokens") or 0)
                input_tokens = expert_input + planner_input
                output_tokens = expert_output + planner_output
                cost = float(frame.get("cost_usd") or 0.0)
                metrics = {
                    "task_success": float(completed and coverage == 1.0),
                    "graph_completed": float(completed),
                    "artifact_coverage": coverage,
                    "latency_ms": latency_ms,
                    "input_tokens": input_tokens if input_tokens else None,
                    "output_tokens": output_tokens if output_tokens else None,
                    "cost_usd": cost if cost > 0 else None,
                    "expert_steps": (
                        float(
                            sum(
                                1
                                for node in graph.nodes
                                if node.get("kind") == "expert"
                                and node.get("status") in {"done", "failed"}
                            )
                        )
                        if graph is not None
                        else 0.0
                    ),
                }
                runs.append(
                    {
                        "run_id": run_id,
                        "review_id": review_id,
                        "case_id": case["id"],
                        "family": case["family"],
                        "repeat": repeat,
                        "policy": policy,
                        "frame_id": frame_id or None,
                        "graph_status": graph.status if graph is not None else "failed",
                        "selected_experts": [
                            str(node.get("expert_id"))
                            for node in (graph.nodes if graph is not None else [])
                            if node.get("kind") == "expert"
                        ],
                        "selected_models": [
                            str(node.get("model_id"))
                            for node in (graph.nodes if graph is not None else [])
                            if node.get("kind") == "model"
                        ],
                        "selected_skills": [
                            str(node.get("skill_name"))
                            for node in (graph.nodes if graph is not None else [])
                            if node.get("kind") == "skill"
                        ],
                        "artifact_found": artifact_found,
                        "artifacts": artifacts,
                        "planner_input_tokens": planner_input,
                        "planner_output_tokens": planner_output,
                        "error_type": error_type or None,
                        "metrics": metrics,
                    }
                )
                review_items.append(
                    {
                        "review_id": review_id,
                        "case_id": case["id"],
                        "task": case["task"],
                        "artifacts": artifacts,
                    }
                )
    rng.shuffle(review_items)
    report = _report(
        cases,
        runs,
        policies,
        mode="paired_execution",
        seed=seed,
        resamples=bootstrap_resamples,
    )
    blind_review = {
        "schema_version": SCHEMA_VERSION,
        "instructions": "Score each item without consulting the main report or routing graph. Use exact Artifact versions; two independent reviewers are recommended.",
        "scale": "1 (poor) to 5 (excellent)",
        "dimensions": {
            "overall": "Overall fitness for the requested research task.",
            "correctness": "Methods and numerical claims are correct and supported by the artifacts.",
            "completeness": "Every requested analysis and deliverable is present.",
            "faithfulness": "No unsupported result, citation, or clinical claim is introduced.",
            "reproducibility": "Inputs, parameters, code, and outputs allow the analysis to be repeated.",
        },
        "items": review_items,
    }
    return report, blind_review


def load_quality_scores(path: str | Path) -> list[dict[str, Any]]:
    payload = json.loads(Path(path).read_text("utf-8"))
    if isinstance(payload, Mapping):
        payload = [
            {"review_id": review_id, "reviewer_id": "reviewer-1", "scores": scores}
            for review_id, scores in payload.items()
        ]
    if not isinstance(payload, list):
        raise ValueError("quality scores must be an object or a list")
    records = []
    for index, raw in enumerate(payload, 1):
        if not isinstance(raw, Mapping):
            raise ValueError(f"score row {index} must be an object")
        review_id = str(raw.get("review_id") or "")
        reviewer_id = str(raw.get("reviewer_id") or "reviewer-1")
        scores = raw.get("scores", raw)
        if not review_id or not isinstance(scores, Mapping):
            raise ValueError(f"score row {index} requires review_id and scores")
        normalized = {}
        for dimension in QUALITY_DIMENSIONS:
            value = scores.get(dimension)
            if value is None:
                continue
            if isinstance(value, bool) or not isinstance(value, (int, float)):
                raise ValueError(f"score row {index} {dimension} must be numeric")
            if not math.isfinite(float(value)) or not 1 <= float(value) <= 5:
                raise ValueError(f"score row {index} {dimension} must be in [1, 5]")
            normalized[dimension] = float(value)
        if "overall" not in normalized:
            raise ValueError(f"score row {index} requires an overall score")
        records.append(
            {"review_id": review_id, "reviewer_id": reviewer_id, "scores": normalized}
        )
    return records


def attach_quality_scores(
    report: Mapping[str, Any], scores: Sequence[Mapping[str, Any]]
) -> dict[str, Any]:
    if report.get("mode") != "paired_execution":
        raise ValueError(
            "quality scores can only be attached to a live execution report"
        )
    grouped: dict[str, list[Mapping[str, Any]]] = {}
    for score in scores:
        grouped.setdefault(str(score["review_id"]), []).append(score["scores"])
    known = {str(run.get("review_id")) for run in report.get("runs", [])}
    unknown = set(grouped) - known
    if unknown:
        raise ValueError(f"scores contain unknown review ids: {sorted(unknown)}")
    runs = copy.deepcopy(report["runs"])
    for run in runs:
        raters = grouped.get(str(run["review_id"]), [])
        if not raters:
            continue
        for dimension in QUALITY_DIMENSIONS:
            values = [float(rater[dimension]) for rater in raters if dimension in rater]
            run["metrics"][f"quality_{dimension}"] = _mean(values)
        overall = [float(rater["overall"]) for rater in raters]
        run["metrics"]["quality_rater_count"] = float(len(raters))
        run["metrics"]["quality_overall_range"] = max(overall) - min(overall)
    return _report(
        report["cases"],
        runs,
        report["policies"],
        mode="paired_execution",
        seed=int(report["seed"]),
    )


def _write_json(path: Path, payload: Mapping[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--live",
        action="store_true",
        help="execute real model turns; otherwise score plans offline",
    )
    parser.add_argument("--split", choices=("dev", "test"), default="dev")
    parser.add_argument(
        "--confirm-test",
        action="store_true",
        help="confirm one final evaluation of the frozen test split",
    )
    parser.add_argument(
        "--repeat", type=int, default=1, help="paired repetitions per case in live mode"
    )
    parser.add_argument("--policies", default=",".join(BASELINE_POLICIES))
    parser.add_argument("--seed", type=int, default=20261129)
    parser.add_argument("--cases", type=Path, default=CASES_PATH)
    parser.add_argument(
        "--output", type=Path, default=Path("multilayer-routing-report.json")
    )
    parser.add_argument(
        "--data-dir", type=Path, help="isolated live evaluation data directory"
    )
    parser.add_argument(
        "--deterministic-planner",
        action="store_true",
        help="disable live planner calls for an execution ablation",
    )
    parser.add_argument(
        "--scores", type=Path, help="blind human quality scores to merge"
    )
    parser.add_argument(
        "--report",
        type=Path,
        help="existing live report to rescore without new model calls",
    )
    parser.add_argument("--bootstrap-resamples", type=int, default=BOOTSTRAP_RESAMPLES)
    args = parser.parse_args(argv)
    try:
        if args.split == "test" and not args.confirm_test and not args.report:
            parser.error(
                "--split test requires --confirm-test; do not tune on the test split"
            )
        if args.report:
            if not args.scores:
                parser.error("--report requires --scores")
            report = attach_quality_scores(
                json.loads(args.report.read_text("utf-8")),
                load_quality_scores(args.scores),
            )
            _write_json(args.output, report)
        else:
            policies = parse_policies(args.policies)
            cases = load_cases(args.cases)
            if args.cases.resolve() == CASES_PATH.resolve():
                verify_case_lock(cases)
            cases = [case for case in cases if case["split"] == args.split]
            if not cases:
                raise ValueError(f"no cases in split {args.split!r}")
            if not args.live:
                if args.scores:
                    parser.error("quality scores require a live report")
                report = run_offline_evaluation(
                    cases, policies=policies, seed=args.seed
                )
                _write_json(args.output, report)
            else:
                import dataclasses as dc

                from openai4s.config import get_config
                from openai4s.server.gateway import build_session_runner

                data_dir = args.data_dir or args.output.parent / "routing-eval-data"
                cfg = dc.replace(get_config(initialize_dirs=False), data_dir=data_dir)
                runner = build_session_runner(cfg)
                try:
                    runner.store.seed_default_permission_rules()
                    report, blind_review = run_execution_evaluation(
                        cases,
                        runner,
                        policies=policies,
                        repeats=args.repeat,
                        seed=args.seed,
                        use_llm_planner=not args.deterministic_planner,
                        bootstrap_resamples=args.bootstrap_resamples,
                    )
                finally:
                    runner.close()
                _write_json(args.output, report)
                _write_json(args.output.with_suffix(".blind.json"), blind_review)
        print(
            json.dumps(
                {
                    "mode": report["mode"],
                    "cases": report["case_count"],
                    "runs": len(report["runs"]),
                    "output": str(args.output),
                    "aggregates": report["aggregates"],
                },
                ensure_ascii=False,
                indent=2,
            )
        )
        return 0
    except (OSError, ValueError, KeyError) as error:
        parser.error(str(error))
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
