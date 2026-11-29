from __future__ import annotations

import json

import pytest

from openai4s.config import LLMConfig
from openai4s.routing.classifier import RoutingClassifier
from openai4s.routing.executor import RoutingExecutor
from openai4s.routing.registry import IMAGE_MODEL, TEXT_MODEL, RoutingRegistry

pytestmark = pytest.mark.stubbed_backend

COMPOUND_TASK = "构建乳腺科用药共现网络，用社会网络分析找关键节点和关键边并撰写论文"


def _planner_payload():
    return {
        "steps": [
            {
                "expert": "cohort-analyst",
                "model": "k3",
                "skill_names": ["tcm-cohort-builder"],
                "role": "primary",
                "objective": "Build the breast-department medication co-occurrence network.",
            },
            {
                "expert": "cohort-analyst",
                "model": TEXT_MODEL,
                "skill_names": ["text-features"],
                "role": "auxiliary",
                "objective": "Find key nodes and edges with social network analysis.",
            },
            {
                "expert": "viz-expert",
                "model": IMAGE_MODEL,
                "skill_names": ["figure-composer"],
                "role": "auxiliary",
                "objective": "Draw the network and highlight key nodes and edges.",
            },
            {
                "expert": "paper-writer",
                "model": TEXT_MODEL,
                "skill_names": ["tcm-paper-writer"],
                "role": "auxiliary",
                "objective": "Write the paper from the network results and figure.",
            },
        ]
    }


def _classifier(response, calls):
    def fake_chat(messages, cfg, **kwargs):
        calls.append((messages, cfg, kwargs))
        if isinstance(response, Exception):
            raise response
        return {"content": json.dumps(response)}

    return RoutingClassifier(
        RoutingRegistry(environ={}),
        chat_fn=fake_chat,
        llm_config=LLMConfig(provider="deepseek", model="not-k3", api_key="fake"),
    )


def test_composite_task_uses_k3_planner_and_arbitrary_steps():
    calls = []
    plan = _classifier(_planner_payload(), calls).classify(COMPOUND_TASK)

    assert [step.expert for step in plan.steps] == [
        "cohort-analyst",
        "cohort-analyst",
        "viz-expert",
        "paper-writer",
    ]
    assert [step.model for step in plan.steps] == [
        "k3",
        TEXT_MODEL,
        IMAGE_MODEL,
        TEXT_MODEL,
    ]
    assert plan.steps[1].objective.startswith("Find key nodes")
    assert plan.gates_json["l2"]["planning"]["method"] == "llm"
    assert len(calls) == 1
    _, cfg, kwargs = calls[0]
    assert cfg.model == "k3"
    assert kwargs["tools"] is None
    assert kwargs["max_tokens"] <= 768
    graph = plan.to_graph()
    assert graph["nodes"][4]["id"] == "planner:k3"
    assert "expert:cohort-analyst:2" in graph["statuses"]
    assert "model:k3" in graph["statuses"]


def test_planner_models_and_skills_are_validated_against_catalog():
    payload = _planner_payload()
    payload["steps"] = [
        {
            "expert": "cohort-analyst",
            "model": "not-in-catalog",
            "skill_names": ["tcm-cohort-builder", "figure-style", "not-a-skill"],
            "role": "primary",
            "objective": "Analyze the network.",
        },
        {
            "expert": "unknown-expert",
            "model": "k3",
            "skill_names": [],
            "role": "auxiliary",
            "objective": "Discard this step.",
        },
        payload["steps"][2],
        payload["steps"][3],
    ]
    plan = _classifier(payload, []).classify(COMPOUND_TASK)

    assert [step.expert for step in plan.steps] == [
        "cohort-analyst",
        "viz-expert",
        "paper-writer",
    ]
    assert plan.steps[0].model == "k3"
    assert plan.steps[0].skill_names == ("tcm-cohort-builder", "figure-style")
    rejected = plan.gates_json["l2"]["planning"]["rejected"]
    assert {item["field"] for item in rejected} == {"expert", "model", "skill"}
    for step in plan.steps:
        assert RoutingRegistry(environ={}).get_model(step.model) is not None


def test_planning_timeout_uses_deterministic_decomposition():
    plan = _classifier(TimeoutError("offline timeout"), []).classify(COMPOUND_TASK)

    assert [step.expert for step in plan.steps] == [
        "cohort-analyst",
        "viz-expert",
        "paper-writer",
    ]
    planning = plan.gates_json["l2"]["planning"]
    assert planning["method"] == "deterministic_fallback"
    assert planning["fallback_reason"] == "TimeoutError"


def test_each_artifact_has_concrete_version_and_producer_fields():
    calls = []

    def fake_run(frame_id, project_id, text, **kwargs):
        model = kwargs["model"]
        calls.append((model, text))
        if len(calls) == 1:
            return {
                "status": "completed",
                "artifacts": [
                    {
                        "version_id": "version-network-csv",
                        "filename": "medication_network.csv",
                        "content_type": "text/csv",
                    },
                    {
                        "version_id": "version-network-json",
                        "filename": "network_metrics.json",
                        "content_type": "application/json",
                    },
                ],
            }
        if model == IMAGE_MODEL:
            return {
                "status": "completed",
                "artifact_refs": [
                    {
                        "version_id": "version-network-png",
                        "filename": "key_network.png",
                        "content_type": "image/png",
                    }
                ],
            }
        return {
            "status": "completed",
            "artifact_versions": [
                {
                    "version_id": "version-paper-md",
                    "filename": "breast_medication_paper.md",
                    "content_type": "text/markdown",
                }
            ],
        }

    payload = _planner_payload()
    payload["steps"].pop(1)
    plan = _classifier(payload, []).classify(COMPOUND_TASK)
    graph = RoutingExecutor(fake_run).execute(plan, "frame-multistep")

    assert graph.status == "done"
    assert [model for model, _ in calls] == ["k3", IMAGE_MODEL, TEXT_MODEL]
    artifacts = [node for node in graph.nodes if node["kind"] == "artifact"]
    assert len(artifacts) == 4
    by_version = {node["version_id"]: node for node in artifacts}
    assert by_version["version-network-csv"]["filename"] == "medication_network.csv"
    assert by_version["version-network-json"]["content_type"] == "application/json"
    assert by_version["version-network-png"]["model_id"] == IMAGE_MODEL
    assert by_version["version-network-png"]["expert_id"] == "viz-expert"
    assert by_version["version-network-png"]["skill_name"] == ["figure-composer"]
    assert by_version["version-paper-md"]["model_id"] == TEXT_MODEL
    for node in artifacts:
        assert node["artifact_ref"] == node["version_id"]
        assert node["artifact_url"].endswith("/" + node["version_id"])
        assert node["status"] == "done"
        assert "Step objective:" in calls[node["step_index"] - 1][1]


def test_failed_step_keeps_artifacts_and_skips_later_steps():
    def fake_run(frame_id, project_id, text, **kwargs):
        if kwargs["model"] == "k3":
            return {
                "status": "completed",
                "artifacts": [
                    {"version_id": "version-analysis", "filename": "analysis.json"}
                ],
            }
        if kwargs["model"] == IMAGE_MODEL:
            return {
                "status": "failed",
                "artifacts": [
                    {
                        "version_id": "version-partial-figure",
                        "filename": "partial.png",
                        "content_type": "image/png",
                    }
                ],
            }
        raise AssertionError("the writing step must be skipped")

    payload = _planner_payload()
    payload["steps"].pop(1)
    plan = _classifier(payload, []).classify(COMPOUND_TASK)
    graph = RoutingExecutor(fake_run).execute(plan, "frame-failure")

    assert graph.status == "failed"
    assert graph.node("expert:cohort-analyst")["status"] == "done"
    assert graph.node("expert:viz-expert")["status"] == "failed"
    assert graph.node("expert:paper-writer")["status"] == "skipped"
    assert graph.node("artifact:paper-writer")["status"] == "skipped"
    partial = graph.node("artifact:viz-expert")
    assert partial["status"] == "done"
    assert partial["filename"] == "partial.png"
    assert partial["version_id"] == "version-partial-figure"
    assert partial["model_id"] == IMAGE_MODEL


def test_non_composite_task_keeps_single_expert_behavior_without_planner():
    def forbidden(*args, **kwargs):
        raise AssertionError("a non-composite task must not invoke the planner")

    classifier = RoutingClassifier(RoutingRegistry(environ={}), chat_fn=forbidden)
    plan = classifier.classify("Write an IMRaD manuscript draft")

    assert plan.category == "writing"
    assert plan.expert == "paper-writer"
    assert len(plan.steps) == 1
    assert "planning" not in plan.gates_json["l2"]
    assert plan.gates_json["l1"]["llm_called"] is False
