from __future__ import annotations

import pytest

from openai4s.config import Config, LLMConfig
from openai4s.routing.classifier import ExpertStep, RoutePlan
from openai4s.routing.deployments import resolve_deployment
from openai4s.routing.executor import RoutingExecutor
from openai4s.server.gateway import SessionRunner

pytestmark = pytest.mark.stubbed_backend


class _Hub:
    def emitter(self, root_frame_id):
        return lambda event: None

    def broadcast(self, root_frame_id, event):
        return None


def _profile(profile_id: str, model: str, provider: str) -> dict:
    configuration = {"provider": provider, "base_url": "", "model": model}
    return {
        "id": profile_id,
        "name": profile_id,
        **configuration,
        "api_key": "test-key",
        "revision": 1,
        "revisions": [{"revision": 1, "created_at": 1, **configuration}],
    }


def _plan(model: str) -> RoutePlan:
    step = ExpertStep("main-agent", model, (), objective="route one task")
    return RoutePlan(
        "route one task",
        "coding",
        "main-agent",
        model,
        [],
        "deployment contract",
        {"l2": {"steps": [step.to_dict()]}, "l3": {"whitelist": True}},
        [step],
    )


def test_routing_binding_wins_over_another_active_profile(tmp_path):
    runner = SessionRunner(
        Config(
            data_dir=tmp_path,
            llm=LLMConfig(provider="deepseek", api_key="test-key"),
            max_turns=1,
        ),
        _Hub(),
        start_idle_sweeper=False,
    )
    try:
        active = _profile("profile-active", "active-model", "deepseek")
        selected = _profile("profile-selected", "selected-model", "chatgpt")
        runner.store.set_model_profiles([active, selected])
        runner.store.set_setting("active_model_profile", active["id"])
        frame_id = runner.store.new_frame(kind="routing_step", project_id="default")
        seen = {}

        def dispatch(frame_id, project_id, text, **kwargs):
            seen.update(kwargs)
            state = runner._state(frame_id, project_id)
            state.frozen_model_binding = kwargs["frozen_binding"]
            state.model = kwargs["model"]
            actual = runner._llm_cfg(state)
            return {
                "status": "completed",
                "routing_actual_model": actual.model,
                "routing_actual_provider": actual.provider,
                "routing_model_profile_id": kwargs["frozen_binding"][0],
                "routing_model_profile_revision": kwargs["frozen_binding"][1],
            }

        graph = RoutingExecutor(dispatch, runner.store, runner=runner).execute(
            _plan("selected-model"), frame_id
        )

        assert seen["frozen_binding"] == ("profile-selected", 1)
        assert seen["routing_observability"] is True
        expert = graph.node("expert:main-agent")
        assert expert["requested_model"] == "selected-model"
        assert expert["actual_model"] == "selected-model"
        assert expert["actual_provider"] == "chatgpt"
        assert expert["actual_profile_id"] == "profile-selected"
        assert expert["actual_profile_revision"] == 1
        restored = RoutePlan.from_dict(graph.route)
        assert restored.steps[0].deployment.frozen_binding == ("profile-selected", 1)
    finally:
        runner.close()


def test_global_deployment_does_not_adopt_the_active_profile():
    deployment = resolve_deployment(
        "custom-global-model",
        [_profile("profile-active", "active-model", "deepseek")],
        active_profile_id="profile-active",
        default_provider="deepseek",
    )

    assert deployment.frozen_binding == ("", 0)
    assert deployment.provider == "deepseek"
    assert deployment.model == "custom-global-model"


def test_real_run_message_reports_the_frozen_routing_deployment(tmp_path, monkeypatch):
    from openai4s.agent.models import ModelReply
    from openai4s.server import gateway as gateway_mod
    from tests.test_structured_finalize import _call, _prose_arguments

    runner = SessionRunner(
        Config(
            data_dir=tmp_path,
            llm=LLMConfig(provider="deepseek", api_key="test-key"),
            max_turns=1,
        ),
        _Hub(),
        start_idle_sweeper=False,
    )
    try:
        active = _profile("profile-active", "active-model", "deepseek")
        selected = _profile("profile-selected", "selected-model", "chatgpt")
        runner.store.set_model_profiles([active, selected])
        runner.store.set_setting("active_model_profile", active["id"])
        frame_id = runner.store.new_frame(
            kind="routing_step", project_id="default", name="routing test"
        )

        class FinalizeModel:
            def __init__(self, *args, **kwargs):
                pass

            def complete(self, messages, on_delta):
                return ModelReply(content="", tool_calls=(_call(_prose_arguments()),))

        monkeypatch.setattr(gateway_mod, "ChatModel", FinalizeModel)
        result = runner.run_message(
            frame_id,
            "default",
            "Route this task",
            model="selected-model",
            frozen_binding=("profile-selected", 1),
            routing_observability=True,
        )

        assert result["status"] == "completed"
        assert result["routing_actual_model"] == "selected-model"
        assert result["routing_actual_provider"] == "chatgpt"
        assert result["routing_model_profile_id"] == "profile-selected"
        assert result["routing_model_profile_revision"] == 1
    finally:
        runner.close()


def test_unconfigured_model_falls_back_to_global_model_without_hiding_request():
    deployment = resolve_deployment(
        "azure/mai-image-2.7-flash",
        [],
        default_provider="chatgpt",
        default_model="k3",
    )

    assert deployment.frozen_binding == ("", 0)
    assert deployment.provider == "chatgpt"
    assert deployment.model == "k3"
    assert deployment.requested_model == "azure/mai-image-2.7-flash"
    assert deployment.to_dict()["requested_model"] == "azure/mai-image-2.7-flash"
