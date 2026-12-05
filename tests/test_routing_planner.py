from __future__ import annotations

import base64
import json
from types import SimpleNamespace

import pytest

from openai4s.llm.images import generate_image, image_type
from openai4s.routing.executor import RoutingExecutor
from openai4s.routing.planner import DefaultPlanner
from openai4s.routing.registry import RoutingRegistry

pytestmark = pytest.mark.stubbed_backend


def reply(value):
    return {"content": json.dumps(value)}


def step(action="explanation", step_id="step-1", **extra):
    return {
        "step_id": step_id,
        "title": action,
        "objective": action,
        "action_type": action,
        **extra,
    }


def planner_for(*responses):
    remaining = iter(responses)
    return DefaultPlanner(
        RoutingRegistry(environ={}),
        chat_fn=lambda *args, **kwargs: reply(next(remaining)),
    )


def test_default_planner_routes_ordered_channels():
    planner = planner_for(
        {"steps": [step("data_analysis"), step("statistical_chart", "step-2")]}
    )
    plan = planner.plan("分析并生成统计图")

    assert [item.action_type for item in plan.steps] == [
        "data_analysis",
        "statistical_chart",
    ]
    assert plan.steps[0].depends_on == ()
    assert plan.steps[1].depends_on == (plan.steps[0].step_id,)
    assert plan.steps[1].execution_channel == "python_r"
    assert plan.steps[1].model == "k3"
    assert plan.gates_json["l2"]["execution_controller"] == "planner_serial"


def test_planner_uses_explicit_image_capability_not_image_category():
    planner = planner_for({"steps": [step("diagram")]})
    plan = planner.plan("生成研究框架图")
    assert plan.steps[0].execution_channel == "image_generation"
    assert "no configured image_generation model" in plan.steps[0].routing_reason


def test_document_plan_appends_evidence_and_validation():
    planner = planner_for({"steps": [step("document")]})
    plan = planner.plan("撰写 Word 论文")
    assert any(item.expert == "evidence-steward" for item in plan.steps)
    assert plan.steps[-1].role == "validation"


def test_failed_step_is_replanned_without_losing_failure_revision():
    calls = []

    def run_message(*args, **kwargs):
        calls.append(kwargs["model"])
        if len(calls) == 1:
            raise RuntimeError("transient failure")
        return {"status": "completed"}

    planner = planner_for(
        {"steps": [step()]},
        {"action": "retry", "reason": "transient"},
    )
    original = planner.plan("解释结果")
    graph = RoutingExecutor(run_message, planner=planner).execute(
        original, "frame-planner"
    )

    assert graph.status == "done"
    failed_experts = [
        node for node in graph.revisions[0]["nodes"] if node["kind"] == "expert"
    ]
    assert failed_experts[0]["status"] == "failed"
    assert graph.scheduling["plan_revision"] == 2
    assert graph.scheduling["recovery_attempts"] == 1
    assert graph.route["steps"][0]["attempt"] == 1


def test_decompose_replaces_only_the_current_node():
    planner = planner_for(
        {"steps": [step("decompose"), step("explanation", "step-2")]},
        {"steps": [step("explanation", "a"), step("explanation", "b")]},
    )
    plan = planner.plan("先分解再解释")
    graph = RoutingExecutor(
        lambda *args, **kwargs: {"status": "completed"}, planner=planner
    ).execute(plan, "frame-decompose")

    assert graph.status == "done"
    assert len(graph.route["steps"]) == 3
    assert graph.route["steps"][0]["depth"] == 1
    assert graph.route["steps"][0]["action_type"] == "explanation"
    assert graph.route["steps"][2]["depends_on"] == ["step-1.2"]


def test_permission_failure_does_not_replan():
    planner = planner_for({"steps": [step()]})
    plan = planner.plan("解释结果")

    def denied(*args, **kwargs):
        raise PermissionError("denied")

    graph = RoutingExecutor(denied, planner=planner).execute(plan, "frame-denied")
    assert graph.status == "failed"
    assert graph.revisions == []


def test_image_generation_accepts_only_real_base64_images():
    payload = base64.b64encode(b"\x89PNG\r\n\x1a\n" + b"payload").decode()
    requests = []

    def post(url, body, headers, timeout):
        requests.append((url, body))
        return {"data": [{"b64_json": payload}]}

    class Config:
        base_url = "https://images.example/v1"
        provider = "openai"
        api_key = ""
        timeout_s = 1

    raw, content_type, extension = generate_image(
        "abstract framework", Config(), model="image-model", post_json=post
    )
    assert raw.startswith(b"\x89PNG")
    assert content_type == "image/png"
    assert extension == ".png"
    assert requests[0][0].endswith("/images/generations")
    with pytest.raises(Exception):
        image_type(b"not an image")


def test_real_profiles_custom_expert_and_explicit_image_binding():
    from openai4s.routing.classifier import ExpertStep
    from openai4s.routing.registry import validate_planner_config

    class Settings:
        def get_setting(self, name, default="{}"):
            if name == "routing.planner_config":
                return json.dumps(
                    {
                        "models": {
                            "image-profile": {"capabilities": ["image_generation"]}
                        },
                        "experts": {
                            "medical-explainer": {
                                "model_id": "text-profile",
                                "skill_names": [],
                                "capabilities": ["explanation"],
                            }
                        },
                    }
                )
            if name == "routing.model_profiles":
                return "{}"
            return default

    registry = RoutingRegistry(
        settings=Settings(),
        model_profiles=[
            {"id": "text-profile", "provider": "chatgpt", "model": "text-model"},
            {"id": "image-profile", "provider": "chatgpt", "model": "image-model"},
        ],
        specialists=[
            {
                "name": "medical-explainer",
                "description": "Medical explanation",
                "system_prompt": "Explain cautiously.",
                "capabilities": ["explanation"],
            }
        ],
        skills=[],
    )
    planner = DefaultPlanner(registry)
    explanation = planner.route_step(
        ExpertStep("main-agent", "k3", (), action_type="explanation")
    )
    diagram = planner.route_step(
        ExpertStep("main-agent", "k3", (), action_type="diagram")
    )

    assert explanation.expert == "medical-explainer"
    assert explanation.model == "text-profile"
    assert explanation.skill_names == ()
    assert (
        registry.get_expert("medical-explainer").system_prompt == "Explain cautiously."
    )
    assert "system_prompt" not in registry.get_expert("medical-explainer").to_dict()
    assert diagram.model == "image-profile"
    assert diagram.execution_channel == "image_generation"
    with pytest.raises(ValueError, match="unknown model"):
        validate_planner_config(
            registry, {"models": {"missing": {"capabilities": ["code"]}}, "experts": {}}
        )


def test_revision_preserves_text_only_completion_and_optional_skip():
    planner = planner_for(
        {"steps": [step(), step("explanation", "step-2")]},
        {"action": "retry", "reason": "retry second"},
    )
    calls = []

    def run_message(*args, **kwargs):
        calls.append(kwargs["text"] if "text" in kwargs else args[2])
        if len(calls) == 2:
            raise RuntimeError("second step failed")
        return {"status": "completed"}

    plan = planner.plan("两步解释")
    graph = RoutingExecutor(run_message, planner=planner).execute(
        plan, "frame-text-revision"
    )
    assert graph.status == "done"
    assert len(calls) == 3
    assert graph.nodes[4]["status"] == "done"


def test_optional_skip_survives_a_later_revision():
    planner = planner_for(
        {"steps": [step(required=False), step("explanation", "step-2")]},
        {"action": "skip_optional", "reason": "not needed"},
        {"action": "retry", "reason": "retry second"},
    )
    calls = 0

    def run_message(*args, **kwargs):
        nonlocal calls
        calls += 1
        if calls in {1, 2}:
            raise RuntimeError("failed")
        return {"status": "completed"}

    plan = planner.plan("可选步骤和必需解释")
    graph = RoutingExecutor(run_message, planner=planner).execute(
        plan, "frame-optional-revision"
    )
    assert graph.status == "done"
    assert calls == 3
    assert graph.route["steps"][0]["required"] is False
    assert (
        next(node for node in graph.nodes if node.get("step_id") == "step-1")["status"]
        == "skipped"
    )



def test_document_requires_an_actual_docx_not_only_a_builder_script():
    from openai4s.routing.classifier import ExpertStep
    from openai4s.routing.planner_runtime import _expected_missing

    step = ExpertStep("paper-writer", "k3", (), action_type="document")
    assert _expected_missing(step, [{"filename": "build_manuscript.py"}]) == [
        "DOCX manuscript"
    ]
    assert _expected_missing(step, [{"filename": "manuscript.docx"}]) == []



def test_sequential_steps_use_isolated_internal_sessions():
    class Store:
        def __init__(self):
            self.frames = []
            self.graph = None

        def new_frame(self, **kwargs):
            self.frames.append(kwargs)
            return f"child-{len(self.frames)}"

        def save_routing_graph(self, graph):
            self.graph = graph
            return graph

    class Skills:
        def temporary_allowed_skills(self, allowed):
            class Scope:
                def __enter__(self):
                    return None

                def __exit__(self, *args):
                    return None

            return Scope()

    class Runner:
        cfg = None

        def __init__(self, store):
            from types import SimpleNamespace

            self.store = store
            self.dispatcher = SimpleNamespace(_skill_service=Skills())

        def _state(self, frame_id, project_id):
            from types import SimpleNamespace

            return SimpleNamespace(dispatcher=self.dispatcher)

        def _ensure_runtime(self, state):
            return None

        def run_message(self, *args, **kwargs):
            return {"status": "completed"}

    planner = planner_for(
        {"steps": [step(), step("explanation", "step-2")]}
    )
    store = Store()
    events = []
    graph = RoutingExecutor(runner=Runner(store), store=store, planner=planner).execute(
        planner.plan("两个顺序解释步骤"),
        "root-frame",
        event_sink=lambda event: events.append(event),
    )
    children = [event["frame_id"] for event in events if event["type"] == "step_started"]
    assert graph.status == "done"
    assert children == ["child-1", "child-2"]
    assert [frame["kind"] for frame in store.frames] == ["routing_step", "routing_step"]



def test_evidence_manifest_rejects_unconfirmed_source_versions(tmp_path):
    from openai4s.routing.planner_runtime import _validate_evidence_sources

    path = tmp_path / "manifest.json"
    path.write_text(json.dumps({"sources": [{"version_id": "v-real"}]}))

    class Store:
        def version_meta(self, version_id):
            return {"snapshot_path": str(path)}

    records = [{"filename": "analysis_manifest.json", "version_id": "manifest-1"}]
    _validate_evidence_sources(SimpleNamespace(store=Store()), records, ["v-real"])

    path.write_text(json.dumps({"sources": [{"version_id": "v-local-cohort-summary"}]}))
    with pytest.raises(RuntimeError, match="invalid_evidence_source_version"):
        _validate_evidence_sources(SimpleNamespace(store=Store()), records, ["v-real"])
