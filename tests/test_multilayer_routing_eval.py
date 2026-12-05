from __future__ import annotations

import json
from contextlib import contextmanager
from types import SimpleNamespace

import pytest

from harness.evals import multilayer_routing as ev
from openai4s.routing.classifier import RoutingClassifier
from openai4s.routing.registry import RoutingRegistry
from openai4s.store import Store

pytestmark = pytest.mark.stubbed_backend


def _case(case_id="dev-network-paper-zh"):
    return next(case for case in ev.load_cases() if case["id"] == case_id)


def test_versioned_cases_are_locked_and_split():
    cases = ev.load_cases()

    ev.verify_case_lock(cases)
    assert len(cases) == 16
    assert sum(case["split"] == "dev" for case in cases) == 8
    assert sum(case["split"] == "test" for case in cases) == 8
    assert {case["family"] for case in cases} == {"simple", "composite"}
    with pytest.raises(ValueError, match="lock mismatch"):
        ev.verify_case_lock([*cases[:-1], {**cases[-1], "task": "changed"}])


def test_ablations_disable_only_the_intended_gates():
    case = _case()
    registry = RoutingRegistry(environ={})
    plans = {
        policy: ev.build_plan(case, policy, RoutingClassifier(registry))
        for policy in ev.POLICIES
    }

    assert [step.expert for step in plans["fixed_default"].steps] == ["main-agent"]
    assert plans["fixed_default"].gates_json["l1"]["gate"] == "disabled"
    assert len(plans["l1_only"].steps) == 1
    assert plans["l1_only"].gates_json["l3"]["whitelist"] is False
    assert len(plans["l1_l2"].steps) == 3
    assert all(not step.skill_names for step in plans["l1_l2"].steps)
    assert plans["l1_l2"].gates_json["l3"]["whitelist"] is False
    assert len(plans["multi_layer"].steps) == 3
    assert plans["multi_layer"].gates_json["l3"]["whitelist"] is True
    assert any(step.skill_names for step in plans["multi_layer"].steps)


def test_offline_report_separates_routing_gains_from_exposure_and_cost():
    cases = [case for case in ev.load_cases() if case["split"] == "dev"]

    report = ev.run_offline_evaluation(cases)

    assert report["mode"] == "offline_route"
    assert len(report["runs"]) == 32
    multi = report["aggregates"]["multi_layer"]
    fixed = report["aggregates"]["fixed_default"]
    two_gates = report["aggregates"]["l1_l2"]
    assert multi["expert_recall"]["mean"] == 1.0
    assert multi["model_recall"]["mean"] == 1.0
    assert multi["expert_recall"]["mean"] > fixed["expert_recall"]["mean"]
    assert multi["skill_exposure"]["mean"] < two_gates["skill_exposure"]["mean"]
    assert multi["expert_steps"]["mean"] > fixed["expert_steps"]["mean"]
    assert "quality_overall" not in multi
    comparison = report["comparisons"]["multi_layer__vs__l1_l2"]
    assert comparison["skill_exposure"]["difference"] < 0
    assert comparison["skill_exposure"]["ci95"] == [None, None]


def test_benchmark_keeps_over_decomposition_as_a_negative_result():
    plan = ev.build_plan(
        _case("dev-figure-zh"),
        "multi_layer",
        RoutingClassifier(RoutingRegistry(environ={})),
    )
    metrics = ev._offline_metrics(
        _case("dev-figure-zh"), plan, RoutingRegistry(environ={})
    )

    assert [step.expert for step in plan.steps] == ["cohort-analyst", "viz-expert"]
    assert metrics["expert_exact_match"] == 0.0
    assert metrics["expert_recall"] == 1.0


class _SkillService:
    def __init__(self):
        self.current = None
        self.scoped_frames = []

    @contextmanager
    def temporary_allowed_skills(self, allowed):
        previous = self.current
        self.current = allowed
        try:
            yield
        finally:
            self.current = previous


class _Runner:
    cfg = None

    def __init__(self, store):
        self.store = store
        self.skills = _SkillService()
        self.dispatcher = SimpleNamespace(_skill_service=self.skills)
        self.counter = 0
        self.calls = []

    def _state(self, frame_id, project_id):
        return SimpleNamespace(dispatcher=self.dispatcher)

    def _ensure_runtime(self, state):
        return None

    def run_message(self, frame_id, project_id, text, **kwargs):
        self.counter += 1
        self.calls.append((frame_id, kwargs["model"], self.skills.current))
        if self.skills.current is not None:
            self.skills.scoped_frames.append(frame_id)
        self.store.add_frame_tokens(
            frame_id, input_tokens=10, output_tokens=5, cost_usd=0.001
        )
        model = kwargs["model"]
        if "Routing role: main-agent" in text:
            filename = "answer.docx"
        elif model == "k3":
            filename = "analysis.csv"
        elif model == "azure/mai-image-2.7-flash":
            filename = "network.png"
        else:
            filename = "paper.docx"
        return {
            "status": "completed",
            "artifacts": [
                {
                    "version_id": f"version-{self.counter}",
                    "filename": filename,
                    "content_type": "application/octet-stream",
                }
            ],
        }


def test_paired_execution_uses_real_graphs_artifacts_usage_and_blind_ids(tmp_path):
    store = Store(tmp_path / "evaluation.db")
    runner = _Runner(store)
    try:
        report, blind = ev.run_execution_evaluation(
            [_case()],
            runner,
            repeats=2,
            use_llm_planner=False,
            bootstrap_resamples=100,
        )
    finally:
        store.close()

    assert len(report["runs"]) == 8
    assert len(blind["items"]) == 8
    assert all("policy" not in item for item in blind["items"])
    assert all("model_id" not in item for item in blind["items"])
    for policy in ("l1_l2", "multi_layer"):
        assert report["aggregates"][policy]["task_success"]["mean"] == 1.0
        assert report["aggregates"][policy]["artifact_coverage"]["mean"] == 1.0
    assert report["aggregates"]["fixed_default"]["task_success"]["mean"] == 0.0
    assert report["aggregates"]["multi_layer"]["input_tokens"]["mean"] == 30
    assert report["aggregates"]["multi_layer"]["cost_usd"]["mean"] == pytest.approx(
        0.003
    )
    comparison = report["comparisons"]["multi_layer__vs__fixed_default"]
    assert comparison["task_success"]["difference"] == 1.0
    assert comparison["task_success"]["n_cases"] == 1
    assert comparison["task_success"]["ci95"] == [None, None]

    multi_frames = {
        run["frame_id"] for run in report["runs"] if run["policy"] == "multi_layer"
    }
    ablated_frames = {
        run["frame_id"] for run in report["runs"] if run["policy"] == "l1_l2"
    }
    assert multi_frames <= set(runner.skills.scoped_frames)
    assert not ablated_frames & set(runner.skills.scoped_frames)


def test_blind_scores_are_merged_without_rerunning_and_bootstrap_is_paired(tmp_path):
    store = Store(tmp_path / "evaluation.db")
    runner = _Runner(store)
    try:
        report, _ = ev.run_execution_evaluation(
            [_case()], runner, use_llm_planner=False, bootstrap_resamples=100
        )
    finally:
        store.close()
    selected = [
        run
        for run in report["runs"]
        if run["policy"] in {"fixed_default", "multi_layer"}
    ]
    score_path = tmp_path / "scores.json"
    score_path.write_text(
        json.dumps(
            [
                {
                    "review_id": run["review_id"],
                    "reviewer_id": reviewer,
                    "scores": {
                        "overall": 4.5 if run["policy"] == "multi_layer" else 3.5,
                        "correctness": 5,
                        "completeness": 4,
                        "faithfulness": 4,
                        "reproducibility": 4,
                    },
                }
                for run in selected
                for reviewer in ("r1", "r2")
            ]
        ),
        encoding="utf-8",
    )

    scored = ev.attach_quality_scores(report, ev.load_quality_scores(score_path))

    assert scored["aggregates"]["multi_layer"]["quality_overall"]["mean"] == 4.5
    comparison = scored["comparisons"]["multi_layer__vs__fixed_default"]
    assert comparison["quality_overall"]["difference"] == 1.0
    assert comparison["quality_overall"]["n_cases"] == 1
    assert ev.bootstrap_mean_ci([1.0], seed=7) == (None, None)
    assert ev.bootstrap_mean_ci(
        [0.0, 1.0] * 5, seed=7, resamples=100
    ) == ev.bootstrap_mean_ci([0.0, 1.0] * 5, seed=7, resamples=100)


def test_adaptive_shadow_is_an_optional_over_decomposition_ablation():
    case = _case("dev-figure-zh")
    plan = ev.build_plan(
        case,
        "adaptive_shadow",
        RoutingClassifier(RoutingRegistry(environ={})),
    )

    assert [step.expert for step in plan.steps] == ["viz-expert"]
    shadow = plan.gates_json["shadow_evaluation"]
    assert shadow["mode"] == "shadow"
    assert shadow["selected_candidate"] == "adaptive"
    assert plan.gates_json["evaluation_policy"] == "adaptive_shadow"

    report = ev.run_offline_evaluation(
        [case], policies=("multi_layer", "adaptive_shadow")
    )
    assert len(report["runs"]) == 2
    assert (
        report["aggregates"]["adaptive_shadow"]["expert_steps"]["mean"]
        < report["aggregates"]["multi_layer"]["expert_steps"]["mean"]
    )
