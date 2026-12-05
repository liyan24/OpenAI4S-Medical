from __future__ import annotations

import dataclasses
import threading
import time

import pytest

from openai4s.routing.classifier import ExpertStep, RoutePlan, RoutingClassifier
from openai4s.routing.executor import RoutingExecutor
from openai4s.routing.registry import DECISION_MODEL, RoutingRegistry
from openai4s.routing.scheduler import critical_path_order, is_dag_plan
from openai4s.store import Store
from tests.test_routing_scheduler import _four_step_plan, _plan, _Runner

pytestmark = pytest.mark.stubbed_backend


@pytest.fixture(autouse=True)
def _machine_checks_pass(monkeypatch):
    from openai4s.routing import evidence

    monkeypatch.setattr(
        evidence,
        "evaluate_graph_evidence",
        lambda store, graph: {"passed": True, "checks": [], "failure_count": 0},
    )


def test_auto_preserves_validation_but_avoids_dag_without_parallel_width():
    plan = RoutingClassifier(RoutingRegistry(environ={})).classify(
        "分析患者数据并撰写论文", use_llm_planner=False, schedule="auto"
    )

    assert plan.gates_json["l2"]["scheduling"]["mode"] == "sequential"
    assert plan.gates_json["l2"]["scheduling"]["reason"] == "no_parallel_width"
    assert any(step.role == "validation" for step in plan.steps)
    assert is_dag_plan(plan) is False


def test_auto_uses_dag_for_independent_research_branches():
    plan = RoutingClassifier(RoutingRegistry(environ={})).classify(
        "分析患者数据，检索文献并撰写论文", use_llm_planner=False, schedule="auto"
    )

    assert plan.gates_json["l2"]["scheduling"]["mode"] == "dag"
    assert plan.gates_json["l2"]["scheduling"]["max_parallel_width"] >= 2
    assert is_dag_plan(plan) is True


def test_critical_path_prioritises_the_longest_remaining_branch():
    steps = [
        ExpertStep("main-agent", "k3", (), step_id="short"),
        ExpertStep("main-agent", "k3", (), step_id="root"),
        ExpertStep("main-agent", "k3", (), step_id="finish", depends_on=("root",)),
    ]

    ordered = critical_path_order(steps, {"short": 1.0, "root": 1.0, "finish": 10.0})

    assert [step.step_id for step in ordered] == ["root", "finish", "short"]


def _two_k3_roots_plan():
    return _plan(
        [
            ExpertStep("cohort-analyst", "k3", (), objective="analysis-a", step_id="a"),
            ExpertStep("cohort-analyst", "k3", (), objective="analysis-b", step_id="b"),
            ExpertStep(
                "paper-writer",
                "deepseek/deepseek-v4.1-flash",
                (),
                "fusion",
                objective="paper",
                step_id="paper",
                depends_on=("a", "b"),
            ),
            ExpertStep(
                "logic-validator",
                DECISION_MODEL,
                (),
                "validation",
                objective="validation",
                step_id="validation",
                depends_on=("paper",),
            ),
        ]
    )


class _ConcurrencyRunner(_Runner):
    def __init__(self, store):
        super().__init__(store)
        self.active_models = {}
        self.max_active_models = {}

    def run_message(self, frame_id, project_id, text, **kwargs):
        model = kwargs["model"]
        with self.lock:
            self.active_models[model] = self.active_models.get(model, 0) + 1
            self.max_active_models[model] = max(
                self.max_active_models.get(model, 0), self.active_models[model]
            )
        try:
            time.sleep(0.03)
            return super().run_message(frame_id, project_id, text, **kwargs)
        finally:
            with self.lock:
                self.active_models[model] -= 1


def test_model_resource_limit_is_enforced(tmp_path):
    store = Store(tmp_path / "limits.db")
    runner = _ConcurrencyRunner(store)
    try:
        graph = RoutingExecutor(
            runner=runner,
            store=store,
            max_workers=4,
            resource_limits={"model:k3": 1},
        ).execute(_two_k3_roots_plan(), "frame-limits")

        assert graph.status == "done"
        assert runner.max_active_models["k3"] == 1
        assert graph.scheduling["resource_limits"] == {"model:k3": 1}
        assert graph.scheduling["critical_path_order"]
    finally:
        store.close()


def test_explicit_idempotent_step_uses_cache_on_replay(tmp_path):
    store = Store(tmp_path / "cache.db")
    runner = _Runner(store)
    executor = RoutingExecutor(runner=runner, store=store)
    plan = _four_step_plan()
    plan.steps[0] = dataclasses.replace(plan.steps[0], cache=True)
    try:
        first = executor.execute(plan, "frame-cache-1")
        calls_after_first = len(runner.calls)
        second = executor.execute(plan, "frame-cache-2")

        assert first.status == second.status == "done"
        assert second.node("expert:cohort-analyst")["cache_hit"] is True
        assert second.node("artifact:cohort-analyst")["version_id"].startswith(
            "local-version-0"
        )
        assert len(runner.calls) < calls_after_first * 2
    finally:
        store.close()


def test_output_contract_failure_has_a_stable_failure_kind(tmp_path):
    store = Store(tmp_path / "contract.db")
    runner = _Runner(store)
    plan = _four_step_plan()
    plan.steps[0] = dataclasses.replace(
        plan.steps[0], output_artifacts=("required.csv",)
    )
    try:
        graph = RoutingExecutor(runner=runner, store=store).execute(
            plan, "frame-contract"
        )

        assert graph.status == "failed"
        assert graph.node("expert:cohort-analyst")["failure_kind"] == "output_contract"
    finally:
        store.close()


def test_repeated_no_progress_uses_the_declared_local_fallback_model():
    step = ExpertStep("main-agent", "unproductive-model", (), fallback_model="k3")
    plan = RoutePlan(
        "finish one step",
        "coding",
        "main-agent",
        "unproductive-model",
        [],
        "fallback test",
        {"l2": {"steps": [step.to_dict()]}, "l3": {"whitelist": True}},
        [step],
    )
    models = []

    def run_message(frame_id, project_id, text, **kwargs):
        model = kwargs["model"]
        models.append(model)
        if model == "unproductive-model":
            return {"status": "failed", "code": "no_progress"}
        return {"status": "completed", "routing_actual_model": model}

    graph = RoutingExecutor(run_message).execute(plan, "frame-fallback")

    assert models == ["unproductive-model", "unproductive-model", "k3"]
    assert graph.status == "done"
    assert graph.node("expert:main-agent")["actual_model"] == "k3"
