from __future__ import annotations

import copy
from types import SimpleNamespace

import pytest

from openai4s.routing.classifier import RoutingClassifier
from openai4s.routing.executor import RoutingExecutor
from openai4s.routing.registry import RoutingRegistry
from openai4s.storage.migrations import SCHEMA_VERSION
from openai4s.store import Store

pytestmark = pytest.mark.stubbed_backend


class RecordingStore:
    def __init__(self):
        self.graphs = []

    def save_routing_graph(self, graph):
        snapshot = copy.deepcopy(graph)
        self.graphs.append(snapshot)
        return snapshot


def test_graph_statuses_advance_and_artifact_refs_are_exact_versions():
    store = RecordingStore()
    calls = []

    def fake_run(frame_id, project_id, text, **kwargs):
        calls.append(kwargs)
        return {
            "status": "completed",
            "artifact_refs": [{"version_id": "version-cohort-1"}],
        }

    plan = RoutingClassifier(RoutingRegistry(environ={})).classify(
        "Build a patient cohort with inclusion and exclusion criteria"
    )
    graph = RoutingExecutor(fake_run, store).execute(plan, "frame-routing")

    assert graph.status == "done"
    assert calls[0]["model"] == "k3"
    assert graph.node("expert:cohort-analyst")["status"] == "done"
    assert graph.node("model:k3")["status"] == "done"
    assert graph.node("skill:cohort-analyst:tcm-cohort-builder")["status"] == "done"
    artifact = graph.node("artifact:cohort-analyst")
    assert artifact["artifact_ref"] == "version-cohort-1"
    assert artifact["status"] == "done"
    assert any(
        snapshot["nodes"][4]["status"] == "running"
        for snapshot in store.graphs
        if len(snapshot["nodes"]) > 4
    )
    assert store.graphs[-1]["status"] == "done"


def test_different_tasks_execute_with_different_models():
    selected = []

    def fake_run(frame_id, project_id, text, **kwargs):
        selected.append(kwargs["model"])
        return {"status": "completed"}

    classifier = RoutingClassifier(RoutingRegistry(environ={}))
    executor = RoutingExecutor(fake_run)
    for task in (
        "Build a patient cohort with inclusion and exclusion criteria",
        "Create a forest plot and statistical chart",
        "Write an IMRaD manuscript draft",
    ):
        graph = executor.execute(classifier.classify(task), "frame-routing")
        assert graph.status == "done"

    assert selected == [
        "k3",
        "azure/mai-image-2.7-flash",
        "deepseek/deepseek-v4.1-flash",
    ]


def test_failed_primary_step_skips_auxiliary_step():
    def fake_run(frame_id, project_id, text, **kwargs):
        raise RuntimeError("offline failure")

    plan = RoutingClassifier(RoutingRegistry(environ={})).classify(
        "分析患者队列的纳入排除标准并绘制森林图",
        use_llm_planner=False,
    )
    graph = RoutingExecutor(fake_run).execute(plan, "frame-routing")

    assert graph.status == "failed"
    assert graph.node("expert:cohort-analyst")["status"] == "failed"
    assert graph.node("expert:viz-expert")["status"] == "skipped"
    assert graph.node("model:azure/mai-image-2.7-flash")["status"] == "skipped"


def test_graph_persists_through_schema_37_repository(tmp_path):
    store = Store(tmp_path / "routing.db")
    try:
        plan = RoutingClassifier(RoutingRegistry(environ={})).classify(
            "Create a statistical chart"
        )
        graph = RoutingExecutor(
            lambda *args, **kwargs: {
                "status": "completed",
                "artifacts": [{"version_id": "version-figure-1"}],
            },
            store,
        ).execute(plan, "frame-routing")
        stored = store.get_routing_graph("frame-routing")

        assert SCHEMA_VERSION == 39
        assert store.schema_state()["version"] == 39
        assert stored["status"] == "done"
        assert stored["nodes"] == graph.nodes
        assert stored["edges"] == graph.edges
        assert stored["created_at"] > 0
        with pytest.raises(Exception):
            store.query("SELECT * FROM routing_graphs")
    finally:
        store.close()


def test_host_skill_scope_is_applied_per_step_and_restored():
    class SkillService:
        def __init__(self):
            self.current = None
            self.events = []

        def temporary_allowed_skills(self, allowed):
            service = self

            class Scope:
                def __enter__(self):
                    service.current = allowed
                    service.events.append(("start", allowed))

                def __exit__(self, *args):
                    service.events.append(("restore", service.current))
                    service.current = None

            return Scope()

    class Runner:
        def __init__(self):
            self.store = RecordingStore()
            self.skills = SkillService()
            self.dispatcher = SimpleNamespace(_skill_service=self.skills)

        def _state(self, frame_id, project_id):
            return SimpleNamespace(dispatcher=self.dispatcher)

        def _ensure_runtime(self, state):
            return None

        def run_message(self, *args, **kwargs):
            assert self.skills.current == frozenset(
                {"figure-composer", "tcm-prescription-mining"}
            )
            return {"status": "completed"}

    runner = Runner()
    plan = RoutingClassifier(RoutingRegistry(environ={})).classify(
        "Create a statistical chart"
    )
    graph = RoutingExecutor(runner=runner).execute(plan, "frame-routing")

    assert graph.status == "done"
    assert runner.skills.current is None
    assert runner.skills.events == [
        ("start", frozenset({"figure-composer", "tcm-prescription-mining"})),
        ("restore", frozenset({"figure-composer", "tcm-prescription-mining"})),
    ]


def test_no_progress_gets_one_anti_loop_retry_then_completes():
    calls = []

    def fake_run(frame_id, project_id, text, **kwargs):
        calls.append(text)
        if len(calls) == 1:
            return {"status": "failed", "code": "no_progress"}
        return {"status": "completed"}

    plan = RoutingClassifier(RoutingRegistry(environ={})).classify(
        "构建乳腺科用药共现网络并撰写论文"
    )
    graph = RoutingExecutor(fake_run).execute(plan, "frame-retry")
    assert graph.status == "done"
    assert len(calls) == 4
    assert "Do not draft a manuscript or generate DOCX" in calls[0]
    assert "immediately call host.submit_output" in calls[0]
    assert "反循环约束" in calls[1]
    assert "reuse the existing" in calls[1]


def test_two_no_progress_results_are_an_honest_failure():
    def fake_run(frame_id, project_id, text, **kwargs):
        return {"status": "failed", "code": "no_progress"}

    plan = RoutingClassifier(RoutingRegistry(environ={})).classify(
        "构建乳腺科用药共现网络并撰写论文"
    )
    graph = RoutingExecutor(fake_run).execute(plan, "frame-retry-fail")
    assert graph.status == "failed"
