from __future__ import annotations

import pytest

from openai4s.routing.classifier import RoutingClassifier
from openai4s.routing.registry import RoutingRegistry


def test_three_gates_run_in_order_and_skills_are_a_whitelist():
    classifier = RoutingClassifier(RoutingRegistry(environ={}))

    plan = classifier.classify("分析患者队列的纳入排除标准并生成 CONSORT 统计结果")
    graph = plan.to_graph()

    assert list(plan.gates_json) == ["l1", "l2", "l3"]
    assert plan.category == "data_analysis"
    assert plan.expert == "cohort-analyst"
    assert plan.model == "k3"
    assert plan.skill_names == ["tcm-cohort-builder", "tcm-his-schema"]
    assert plan.gates_json["l3"]["whitelist"] is True
    assert set(plan.gates_json["l3"]["by_expert"]["cohort-analyst"]) == set(
        plan.skill_names
    )
    assert "literature-review" not in plan.skill_names
    assert [(edge["from"], edge["to"]) for edge in graph["edges"][:3]] == [
        ("task", "gate:l1"),
        ("gate:l1", "gate:l2"),
        ("gate:l2", "gate:l3"),
    ]


def test_primary_and_auxiliary_experts_keep_separate_skill_allowlists():
    plan = RoutingClassifier(RoutingRegistry(environ={})).classify(
        "分析患者队列的纳入排除标准并绘制森林图",
        use_llm_planner=False,
    )

    assert plan.expert == "cohort-analyst"
    assert [step.expert for step in plan.steps] == ["cohort-analyst", "viz-expert"]
    assert plan.gates_json["l3"]["by_expert"] == {
        "cohort-analyst": ["tcm-cohort-builder", "tcm-his-schema"],
        "viz-expert": ["figure-composer", "tcm-prescription-mining"],
    }
    assert "tcm-paper-writer" not in plan.skill_names


def test_keywords_never_call_the_llm():
    def forbidden(*args, **kwargs):
        raise AssertionError("the LLM must not run for a deterministic category")

    classifier = RoutingClassifier(RoutingRegistry(environ={}), chat_fn=forbidden)
    plan = classifier.classify("Write an IMRaD manuscript draft")

    assert plan.category == "writing"
    assert plan.gates_json["l1"]["llm_called"] is False


@pytest.mark.stubbed_backend
def test_uncertain_task_uses_one_small_tool_free_k3_json_call():
    calls = []

    def fake_chat(messages, cfg, **kwargs):
        calls.append((messages, cfg, kwargs))
        return {"content": '{"category":"vision","auxiliary_categories":[]}'}

    from openai4s.config import LLMConfig

    classifier = RoutingClassifier(
        RoutingRegistry(environ={}),
        chat_fn=fake_chat,
        llm_config=LLMConfig(provider="deepseek", model="not-k3", api_key="fake"),
    )
    plan = classifier.classify("请处理这份材料")

    assert plan.category == "vision"
    assert plan.expert == "vision-expert"
    assert plan.gates_json["l1"]["llm_called"] is True
    assert len(calls) == 1
    _, cfg, kwargs = calls[0]
    assert cfg.model == "k3"
    assert kwargs["tools"] is None
    assert kwargs["max_tokens"] <= 160


def test_coding_falls_back_to_the_k3_main_agent():
    plan = RoutingClassifier(RoutingRegistry(environ={})).classify(
        "Debug this Python function and refactor the code"
    )

    assert plan.category == "coding"
    assert plan.expert == "main-agent"
    assert plan.model == "k3"
    assert plan.skill_names == []
    assert plan.gates_json["l3"]["main_agent_unrestricted"] is True
