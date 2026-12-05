from __future__ import annotations

from types import SimpleNamespace

import pytest

from openai4s.config import Config, LLMConfig
from openai4s.routing.classifier import ExpertStep, RoutePlan, RoutingClassifier
from openai4s.routing.policy import RoutingPolicy
from openai4s.routing.registry import ModelProfile, RoutingRegistry
from openai4s.server.routing_routes import RoutingRuntime
from openai4s.store import Store

pytestmark = pytest.mark.stubbed_backend


def test_assessment_is_multi_label_and_calibrates_ambiguity():
    classifier = RoutingClassifier(RoutingRegistry(environ={}))
    policy = RoutingPolicy(classifier)

    composite = policy.assess("分析患者队列，检索文献并撰写论文")
    simple = policy.assess("绘制森林图")
    unknown = policy.assess("处理这个事情")

    assert set(composite.intents) >= {"data_analysis", "literature", "writing"}
    assert composite.complexity == "composite"
    assert composite.requires_external_retrieval is True
    assert composite.data_sensitivity == "clinical"
    assert simple.complexity == "simple"
    assert simple.confidence > composite.confidence
    assert unknown.confidence == 0.0


def test_low_confidence_shadow_falls_back_without_more_model_calls():
    calls = []

    def classify_only(messages, cfg, **kwargs):
        calls.append(messages)
        return {"content": '{"category":"coding","auxiliary_categories":[]}'}

    classifier = RoutingClassifier(RoutingRegistry(environ={}), chat_fn=classify_only)
    production = classifier.classify("处理这个事情", use_llm_planner=False)
    evaluation = RoutingPolicy(classifier).evaluate(production)

    assert evaluation.selected_candidate == "conservative"
    assert [step.expert for step in evaluation.plan.steps] == ["main-agent"]
    assert len(calls) == 1


def test_shadow_can_choose_a_cheaper_high_quality_registered_model():
    registry = RoutingRegistry(environ={})
    registry.register_model(
        ModelProfile(
            "cheap-text-model",
            "test",
            "Cheap capable text model",
            ("coding", "data analysis"),
            quality_prior=0.95,
            cost_weight=0.1,
            latency_weight=0.1,
        )
    )
    classifier = RoutingClassifier(registry)
    policy = RoutingPolicy(classifier)
    production = classifier.classify("Write a Python script for data analysis")

    evaluation = policy.evaluate(production)

    assert evaluation.selected_candidate == "adaptive"
    assert evaluation.plan.steps[0].model == "cheap-text-model"
    assert evaluation.plan.steps[0].deployment is None


def test_simple_shadow_candidate_avoids_unnecessary_auxiliary_step():
    classifier = RoutingClassifier(RoutingRegistry(environ={}))
    production = classifier.classify("Create a forest plot for the patient cohort")
    evaluation = RoutingPolicy(classifier).evaluate(production)

    assert len(production.steps) == 2
    assert evaluation.selected_candidate == "adaptive"
    assert len(evaluation.plan.steps) == 1
    assert evaluation.plan.steps[0].expert == "viz-expert"


def test_runtime_records_shadow_without_changing_production_plan(tmp_path):
    store = Store(tmp_path / "routing.db")
    try:
        step = ExpertStep("main-agent", "k3", (), objective="Write code")
        production = RoutePlan(
            "Write code",
            "coding",
            "main-agent",
            "k3",
            [],
            "test",
            {"l2": {"steps": [step.to_dict()]}, "l3": {"whitelist": True}},
            [step],
        )
        calls = []

        def run_message(frame_id, project_id, text, **kwargs):
            calls.append(kwargs)
            return {"status": "completed"}

        runner = SimpleNamespace(
            store=store,
            cfg=Config(
                data_dir=tmp_path,
                llm=LLMConfig(provider="deepseek", api_key="test-key"),
            ),
            run_message=run_message,
        )
        runtime = RoutingRuntime(runner)
        graph = runtime.execute_existing(
            "Write code", "frame-shadow", plan=production, policy="production"
        )

        assert graph.status == "done"
        assert len(calls) == 1
        shadow = store.list_routing_observations(policy="shadow", kind="decision")
        assert len(shadow) == 1
        assert shadow[0]["payload"]["shadow_evaluation"]["mode"] == "shadow"
        production_decisions = store.list_routing_observations(
            policy="production", kind="decision"
        )
        assert len(production_decisions) == 1
    finally:
        store.close()


def test_adaptive_policy_executes_the_selected_plan_for_real(tmp_path):
    from tests.test_routing_scheduler import _Runner

    class VizRunner(_Runner):
        def run_message(self, frame_id, project_id, text, **kwargs):
            if "Routing role: viz-expert" not in text:
                return super().run_message(frame_id, project_id, text, **kwargs)
            with self.lock:
                self.calls.append((frame_id, "viz-expert", text))
                version = f"version-{next(self.counter)}"
            return {
                "status": "completed",
                "artifacts": [{"version_id": version, "filename": "figure.png"}],
            }

    store = Store(tmp_path / "adaptive-live.db")
    runner = VizRunner(store)
    try:
        runtime = RoutingRuntime(runner)
        plan = runtime.classifier.classify(
            "Create a forest plot for the patient cohort"
        )
        graph = runtime.execute_existing(
            "Create a forest plot for the patient cohort",
            "frame-adaptive-live",
            plan=plan,
            policy="adaptive",
        )

        assert len(plan.steps) == 2
        assert graph.status == "done"
        assert graph.scheduling["execution_policy"] == "adaptive"
        assert len(graph.route["steps"]) == 1
        assert graph.route["steps"][0]["expert"] == "viz-expert"
        assert [call[1] for call in runner.calls] == ["viz-expert"]
        assert graph.node("artifact:viz-expert")["artifact_ref"]
        assert (
            store.get_routing_graph("frame-adaptive-live")["scheduling"][
                "execution_policy"
            ]
            == "adaptive"
        )
    finally:
        store.close()


def test_invalid_execution_policy_is_rejected_before_execution(tmp_path):
    store = Store(tmp_path / "invalid-policy.db")
    runner = SimpleNamespace(
        store=store,
        cfg=Config(data_dir=tmp_path, llm=LLMConfig(provider="deepseek")),
        run_message=lambda *args, **kwargs: {"status": "completed"},
    )
    try:
        runtime = RoutingRuntime(runner)
        step = ExpertStep("main-agent", "k3", ())
        plan = RoutePlan(
            "task",
            "coding",
            "main-agent",
            "k3",
            [],
            "test",
            {"l2": {"steps": [step.to_dict()]}, "l3": {"whitelist": True}},
            [step],
        )
        with pytest.raises(ValueError, match="production or adaptive"):
            runtime.execute_existing(
                "task", "frame-invalid", plan=plan, policy="shadow"
            )
        assert store.get_routing_graph("frame-invalid") is None
    finally:
        store.close()


def test_parallel_benefit_applies_only_to_multi_step_dags():
    classifier = RoutingClassifier(RoutingRegistry(environ={}))
    plan = classifier.classify(
        "分析乳腺科处方关联规则并检索相关文献，撰写论文。",
        use_llm_planner=False,
        schedule="auto",
    )
    evaluation = RoutingPolicy(classifier).evaluate(plan)
    scores = {
        row["candidate"]: row["score"]
        for row in evaluation.candidates
        if "score" in row
    }

    assert evaluation.selected_candidate == "production"
    assert evaluation.plan.gates_json["l2"]["scheduling"]["mode"] == "dag"
    assert scores["production"] > scores["conservative"]
    assert evaluation.plan.gates_json["l2"]["scheduling"]["max_parallel_width"] > 1
