from __future__ import annotations

from types import SimpleNamespace

from openai4s.routing.dependency_capability import (
    allow_dependency_materialisation,
    capability_allows,
)
from openai4s.routing.executor import RoutingExecutor


def test_dependency_capability_is_exact_and_expires_after_one_scope():
    args = [{"version_id": "v-source"}]
    assert not capability_allows("materialise_artifact", args, "target", "project")
    with allow_dependency_materialisation(
        project_id="project", target_frame_id="target", source_version_id="v-source"
    ):
        assert capability_allows("materialise_artifact", args, "target", "project")
        assert not capability_allows(
            "materialise_artifact", [{"version_id": "v-other"}], "target", "project"
        )
        assert not capability_allows("materialise_artifact", args, "other", "project")
        assert not capability_allows("materialise_artifact", args, "target", "other")
        assert not capability_allows("artifact_path", args, "target", "project")
    assert not capability_allows("materialise_artifact", args, "target", "project")


def test_executor_activates_the_capability_only_during_the_dispatch_call():
    observed = []

    def dispatcher(method, args):
        observed.append(capability_allows(method, args, "target", "project"))
        return {"version_id": "v-local"}

    runner = SimpleNamespace(
        _state=lambda frame_id, project_id: SimpleNamespace(dispatcher=dispatcher),
        _ensure_runtime=lambda state: None,
        run_message=lambda *args, **kwargs: {},
    )
    store = SimpleNamespace(version_meta=lambda version_id: {"filename": "input.csv"})
    executor = RoutingExecutor(runner=runner, store=store)

    result = executor._materialise_dependency("target", "project", "v-source")

    assert result["version_id"] == "v-local"
    assert observed == [True]
    assert not capability_allows(
        "materialise_artifact", [{"version_id": "v-source"}], "target", "project"
    )
