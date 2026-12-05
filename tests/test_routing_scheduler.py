from __future__ import annotations

import hashlib
import itertools
import json
import threading
import time
from contextlib import contextmanager
from types import SimpleNamespace

import pytest

from openai4s.routing.classifier import ExpertStep, RoutePlan, RoutingClassifier
from openai4s.routing.executor import RoutingExecutor
from openai4s.routing.registry import DECISION_MODEL, RoutingRegistry
from openai4s.routing.scheduler import apply_dag_schedule, dag_shape
from openai4s.store import Store

pytestmark = pytest.mark.stubbed_backend


@pytest.fixture(autouse=True)
def _machine_checks_pass(monkeypatch):
    from openai4s.routing import evidence

    monkeypatch.setattr(
        evidence,
        "evaluate_graph_evidence",
        lambda store, graph: {
            "passed": True,
            "checks": [],
            "failure_count": 0,
        },
    )


def _plan(steps, task="composite research task"):
    return RoutePlan(
        task,
        "data_analysis",
        steps[0].expert,
        steps[0].model,
        [],
        "DAG test plan",
        {
            "l2": {
                "scheduling": {"mode": "dag"},
                "steps": [step.to_dict() for step in steps],
            },
            "l3": {"whitelist": True},
        },
        list(steps),
    )


def _four_step_plan():
    return _plan(
        [
            ExpertStep(
                "cohort-analyst",
                "k3",
                ("tcm-cohort-builder",),
                objective="analysis",
                step_id="analysis",
            ),
            ExpertStep(
                "evidence-retriever",
                "baai/bge-m3",
                ("literature-review",),
                objective="literature",
                step_id="literature",
            ),
            ExpertStep(
                "paper-writer",
                "deepseek/deepseek-v4.1-flash",
                (),
                "fusion",
                objective="paper",
                step_id="paper",
                depends_on=("analysis", "literature"),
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


def test_classifier_builds_parallel_dag_fusion_and_validation_roundtrip():
    plan = RoutingClassifier(RoutingRegistry(environ={})).classify(
        "分析乳腺科患者数据并检索文献，绘制网络图并撰写论文",
        use_llm_planner=False,
        schedule="dag",
    )

    assert [step.expert for step in plan.steps] == [
        "cohort-analyst",
        "evidence-retriever",
        "viz-expert",
        "evidence-steward",
        "paper-writer",
        "logic-validator",
        "paper-writer",
        "logic-validator",
        "paper-writer",
        "logic-validator",
    ]
    assert plan.steps[0].depends_on == ()
    assert plan.steps[1].depends_on == ()
    assert plan.steps[2].depends_on == ("step-1",)
    assert plan.steps[3].role == "evidence"
    assert plan.steps[4].role == "fusion"
    assert plan.steps[4].depends_on == (
        "step-1",
        "step-2",
        "step-3",
        "evidence-bundle",
    )
    assert plan.steps[5].role == "validation"
    assert plan.steps[5].model == DECISION_MODEL
    assert dag_shape(plan.steps) == {
        "steps": 10,
        "critical_path_steps": 9,
        "max_parallel_width": 2,
    }
    restored = RoutePlan.from_dict(plan.to_dict())
    assert restored.to_dict() == plan.to_dict()
    graph = plan.to_graph()
    assert any(edge["label"] == "depends_on" for edge in graph["edges"])
    assert not any(edge["label"] == "then" for edge in graph["edges"])


def test_cycle_is_rejected_without_calling_a_model():
    plan = _plan(
        [
            ExpertStep("cohort-analyst", "k3", (), step_id="a", depends_on=("b",)),
            ExpertStep(
                "evidence-retriever", "baai/bge-m3", (), step_id="b", depends_on=("a",)
            ),
        ]
    )

    def forbidden(*args, **kwargs):
        raise AssertionError("cyclic plans must not execute")

    graph = RoutingExecutor(forbidden).execute(plan, "cycle")

    assert graph.status == "failed"
    assert graph.validation["structural_passed"] is False
    assert any("cycle" in error for error in graph.validation["dependency_errors"])
    assert all(
        node["status"] == "skipped" for node in graph.nodes if node["kind"] == "expert"
    )


class _Skills:
    def __init__(self):
        self.current = None

    @contextmanager
    def temporary_allowed_skills(self, allowed):
        self.current = allowed
        try:
            yield
        finally:
            self.current = None


class _Dispatcher:
    def __init__(self, frame_id, *, fail=False):
        self.frame_id = frame_id
        self.fail = fail
        self._skill_service = _Skills()

    def __call__(self, method, args):
        assert method == "materialise_artifact"
        if self.fail:
            raise RuntimeError("injected materialisation refusal")
        source = args[0]["version_id"]
        return {"version_id": f"local-{source}-at-{self.frame_id}"}


class _Runner:
    def __init__(self, store, *, missing=(), fail=(), materialise_fail=False):
        self.store = store
        self.missing = set(missing)
        self.fail = set(fail)
        self.materialise_fail = materialise_fail
        self.counter = itertools.count()
        self.lock = threading.Lock()
        self.active = 0
        self.max_active = 0
        self.calls = []
        self.states = {}
        self.planner_versions = []
        self.skills = _Skills()
        self.events = []
        self.hub = SimpleNamespace(emitter=lambda frame_id: self.events.append)

    def _state(self, frame_id, project_id):
        with self.lock:
            if frame_id not in self.states:
                self.states[frame_id] = SimpleNamespace(
                    dispatcher=_Dispatcher(frame_id, fail=self.materialise_fail),
                    branch_id=frame_id,
                    messages=[],
                )
            return self.states[frame_id]

    def _seed_messages(self, state):
        return None

    def _ensure_runtime(self, state):
        return None

    def _planner_artifact(self, frame_id, filename, value):
        if not isinstance(value, bytes):
            value = json.dumps(value).encode() if isinstance(value, (dict, list)) else str(value).encode()
        path = self.store.db_path.parent / f"planner-{next(self.counter)}-{filename}"
        path.write_bytes(value)
        record = self.store.record_cell_artifact(
            path=str(path),
            filename=filename,
            content_type="application/octet-stream",
            size_bytes=len(value),
            checksum=hashlib.sha256(value).hexdigest(),
            producing_cell_id=None,
            frame_id=frame_id,
            root_frame_id=frame_id,
            project_id="default",
            snapshot_path=str(path),
        )
        self.planner_versions.append(record["version_id"])
        return record

    def _planner_evidence(self, frame_id):
        source = self.planner_versions[0] if self.planner_versions else ""
        manifest = self._planner_artifact(
            frame_id,
            "analysis_manifest.json",
            {"schema_version": 1, "sources": [{"filename": "analysis.csv", "version_id": source}]},
        )
        claims = self._planner_artifact(
            frame_id, "claims.json", {"schema_version": 1, "claims": []}
        )
        return {"status": "completed", "artifacts": [manifest, claims]}

    def _validation_result(self, frame_id):
        payload = json.dumps(
            {
                "checks": [
                    {
                        "check_id": "semantic_review",
                        "status": "pass",
                        "detail": "offline semantic review",
                    }
                ]
            }
        ).encode("utf-8")
        path = self.store.db_path.parent / f"model-validation-{next(self.counter)}.json"
        path.write_bytes(payload)
        record = self.store.record_cell_artifact(
            path=str(path),
            filename="validation_report.json",
            content_type="application/json",
            size_bytes=len(payload),
            checksum=hashlib.sha256(payload).hexdigest(),
            producing_cell_id=None,
            frame_id=frame_id,
            root_frame_id=frame_id,
            project_id="default",
            snapshot_path=str(path),
        )
        return {"status": "completed", "artifacts": [record]}

    def run_message(self, frame_id, project_id, text, **kwargs):
        expert = next(
            line.split(": ", 1)[1].split(" (", 1)[0]
            for line in text.splitlines()
            if line.startswith("Routing role: ")
        )
        with self.lock:
            self.active += 1
            self.max_active = max(self.max_active, self.active)
            self.calls.append((frame_id, expert, text))
        try:
            time.sleep(
                0.08 if expert in {"cohort-analyst", "evidence-retriever"} else 0.01
            )
            if expert in self.fail:
                raise RuntimeError("injected branch failure")
            if expert in self.missing:
                return {"status": "completed"}
            if expert == "evidence-steward":
                if "Action type:" in text:
                    return self._planner_evidence(frame_id)
                version = next(self.counter)
                return {
                    "status": "completed",
                    "artifacts": [
                        {
                            "version_id": f"version-{version}-manifest",
                            "filename": "analysis_manifest.json",
                        },
                        {
                            "version_id": f"version-{version}-claims",
                            "filename": "claims.json",
                        },
                    ],
                }
            if expert == "logic-validator":
                return self._validation_result(frame_id)
            filenames = {
                "cohort-analyst": "analysis.csv",
                "evidence-retriever": "evidence.json",
                "paper-writer": "paper.docx",
            }
            if "Action type:" in text:
                record = self._planner_artifact(
                    frame_id, filenames[expert], f"offline {expert} output"
                )
                return {"status": "completed", "artifacts": [record]}
            version = f"version-{next(self.counter)}"
            return {
                "status": "completed",
                "artifacts": [{"version_id": version, "filename": filenames[expert]}],
            }
        finally:
            with self.lock:
                self.active -= 1


def _execute_with_store(tmp_path, runner_factory=_Runner):
    store = Store(tmp_path / "dag.db")
    runner = runner_factory(store)
    root = store.new_frame(kind="turn", project_id="default", name="root", model="k3")
    graph = RoutingExecutor(runner=runner, store=store, max_workers=4).execute(
        _four_step_plan(), root
    )
    return store, runner, graph


def test_parallel_steps_use_isolated_sessions_and_exact_dependency_artifacts(tmp_path):
    store, runner, graph = _execute_with_store(tmp_path)
    try:
        assert graph.status == "done"
        assert graph.validation["structural_passed"] is True
        assert graph.validation["semantic_artifact_confirmed"] is True
        assert runner.max_active >= 2
        assert graph.scheduling["max_parallel_observed"] >= 2
        frames = [
            node["execution_frame_id"]
            for node in graph.nodes
            if node["kind"] == "expert"
        ]
        assert len(set(frames)) == 4
        paper_call = next(call for call in runner.calls if call[1] == "paper-writer")
        paper_dependencies = {
            line
            for line in paper_call[2].splitlines()
            if line.startswith("Dependency Artifact")
        }
        assert len(paper_dependencies) == 1
        assert "version-0" in paper_call[2]
        assert "version-1" in paper_call[2]
        assert "already materialised in the current isolated" in paper_call[2]
        assert "Do not call restore_artifact_version" in paper_call[2]
        paper_node = graph.node("expert:paper-writer")
        assert paper_node["materialised_inputs"] == {
            "version-0": paper_node["materialised_inputs"]["version-0"],
            "version-1": paper_node["materialised_inputs"]["version-1"],
        }
        assert paper_node["materialised_inputs"]["version-0"].startswith(
            "local-version-0"
        )
        validation_call = next(
            call for call in runner.calls if call[1] == "logic-validator"
        )
        assert "validation_report.json" in validation_call[2]
        stored = store.get_routing_graph(graph.frame_id)
        assert stored["validation"] == graph.validation
        assert stored["scheduling"]["isolated_step_sessions"] is True
    finally:
        store.close()


def test_failed_branch_skips_dependents_but_not_independent_work(tmp_path):
    store, runner, graph = _execute_with_store(
        tmp_path, lambda store: _Runner(store, fail={"cohort-analyst"})
    )
    try:
        assert graph.status == "failed"
        statuses = {
            node["expert_id"]: node["status"]
            for node in graph.nodes
            if node["kind"] == "expert"
        }
        assert statuses == {
            "cohort-analyst": "failed",
            "evidence-retriever": "done",
            "paper-writer": "skipped",
            "logic-validator": "skipped",
        }
        assert graph.validation["fusion_inputs_confirmed"] is False
    finally:
        store.close()


def test_fusion_refuses_missing_dependency_artifacts(tmp_path):
    store, runner, graph = _execute_with_store(
        tmp_path, lambda store: _Runner(store, missing={"evidence-retriever"})
    )
    try:
        assert graph.status == "failed"
        assert graph.validation["fusion_inputs_confirmed"] is False
        assert graph.validation["missing_dependency_artifacts"] == {
            "paper": ["literature"]
        }
        statuses = {
            node["expert_id"]: node["status"]
            for node in graph.nodes
            if node["kind"] == "expert"
        }
        assert statuses["paper-writer"] == "failed"
        assert statuses["logic-validator"] == "skipped"
        assert not any(call[1] == "paper-writer" for call in runner.calls)
    finally:
        store.close()


def test_confirmed_validation_artifact_is_required_for_dag_success(tmp_path):
    store, runner, graph = _execute_with_store(
        tmp_path, lambda store: _Runner(store, missing={"logic-validator"})
    )
    try:
        assert graph.status == "failed"
        assert graph.validation["structural_passed"] is False
        assert graph.validation["semantic_artifact_confirmed"] is False
    finally:
        store.close()


def test_existing_planner_validation_is_moved_after_fusion_without_self_cycle():
    steps = [
        ExpertStep("cohort-analyst", "k3", (), step_id="analysis"),
        ExpertStep("logic-validator", DECISION_MODEL, (), step_id="validator"),
    ]

    scheduled = apply_dag_schedule(
        steps, RoutingRegistry(environ={}), default_model="k3"
    )

    assert [step.expert for step in scheduled] == [
        "cohort-analyst",
        "evidence-steward",
        "result-synthesizer",
        "logic-validator",
    ]
    assert scheduled[-1].step_id == "validator"
    assert scheduled[-1].depends_on == (
        "result-fusion",
        "analysis",
        "evidence-bundle",
    )


def test_materialisation_failure_blocks_only_the_dependent_branch(tmp_path):
    store, runner, graph = _execute_with_store(
        tmp_path, lambda store: _Runner(store, materialise_fail=True)
    )
    try:
        assert graph.status == "failed"
        assert graph.validation["dependency_materialisation_errors"] == {
            "paper": "RuntimeError"
        }
        statuses = {
            node["expert_id"]: node["status"]
            for node in graph.nodes
            if node["kind"] == "expert"
        }
        assert statuses["cohort-analyst"] == "done"
        assert statuses["evidence-retriever"] == "done"
        assert statuses["paper-writer"] == "failed"
        assert statuses["logic-validator"] == "skipped"
        assert not any(call[1] == "paper-writer" for call in runner.calls)
    finally:
        store.close()


def test_dependency_materialisation_copies_real_bytes_and_lineage(tmp_path):
    import hashlib
    from pathlib import Path

    from openai4s.config import Config
    from openai4s.host.data import HostDataService

    cfg = Config(data_dir=tmp_path / "data")
    cfg.ensure_dirs()
    store = Store(cfg.db_path)
    try:
        source_frame = store.new_frame(kind="turn", project_id="default")
        target_frame = store.new_frame(kind="turn", project_id="default")
        payload = b"node,degree\nherb-a,12\n"
        version_id = "v-source-evidence"
        versions = cfg.data_dir / "artifact-versions"
        versions.mkdir(parents=True, exist_ok=True)
        snapshot = versions / f"{version_id}__evidence.csv"
        snapshot.write_bytes(payload)
        source = store.record_cell_artifact(
            path=str(snapshot),
            filename="evidence.csv",
            content_type="text/csv",
            size_bytes=len(payload),
            checksum=hashlib.sha256(payload).hexdigest(),
            producing_cell_id=None,
            frame_id=source_frame,
            root_frame_id=source_frame,
            project_id="default",
            snapshot_path=str(snapshot),
        )
        workspace = tmp_path / "target-workspace"
        workspace.mkdir()

        def resolve(path, must_exist=False):
            target = (workspace / path).resolve()
            if must_exist and not target.exists():
                raise FileNotFoundError(target)
            return target

        service = HostDataService(
            store=store,
            config=cfg,
            frame_id=lambda: target_frame,
            resolve_path=resolve,
        )

        class Dispatcher:
            def __call__(self, method, args):
                assert method == "materialise_artifact"
                return service.materialise_artifact(args[0])

        class Runner:
            def _state(self, frame_id, project_id):
                assert frame_id == target_frame
                return SimpleNamespace(dispatcher=Dispatcher())

            def _ensure_runtime(self, state):
                return None

            def run_message(self, *args, **kwargs):
                raise AssertionError("materialisation must not call a model")

        executor = RoutingExecutor(runner=Runner(), store=store)
        brought = executor._materialise_dependency(
            target_frame, "default", source["version_id"]
        )

        local_id = brought["version_id"]
        assert local_id != source["version_id"]
        local = store.version_meta(local_id)
        assert Path(local["snapshot_path"]).read_bytes() == payload
        assert Path(local["snapshot_path"]).stat().st_ino != snapshot.stat().st_ino
        assert [row["version_id"] for row in store.lineage_inputs(local_id)] == [
            source["version_id"]
        ]
        copied = list(workspace.glob("dependency-*-evidence.csv"))
        assert len(copied) == 1
        assert copied[0].read_bytes() == payload
    finally:
        store.close()


def test_composite_request_detection_covers_the_reported_paper_task():
    from openai4s.server.routing_routes import should_route_request

    assert should_route_request(
        "我要写一篇论文，主要通过聚类分析的方法来观察乳腺科中的高频药物聚类及症状聚类，通过频次分析、聚类及网络分析等方法挖掘可用结论，最终形成word版本的论文供我下载。"
    )
    assert should_route_request("检索文献并撰写综述论文")
    assert should_route_request(
        "统计多次就诊患者的症候转移 Top10，最终形成一份调查报告并提供 Word 版本"
    )
    assert should_route_request(
        "通过关联规则挖掘乳腺科处方中的药-药和证-药规则，并形成论文"
    )
    assert not should_route_request("你好，请介绍系统功能")


def test_routed_first_turn_preserves_history_download_links_and_terminal_event(
    tmp_path,
):
    from openai4s.server.routing_routes import RoutingRuntime

    store = Store(tmp_path / "first-turn.db")
    runner = _Runner(store)
    root = store.new_frame(kind="turn", project_id="default", name="root", model="k3")
    try:
        runtime = RoutingRuntime(runner, store=store)
        result = runtime.run_message("分析患者数据并撰写论文", root, "default")

        assert result["status"] == "completed"
        assert result["graph"]["status"] == "done"
        assert result["artifacts"]
        messages = store.list_messages(root)
        assert messages[0]["role"] == "user"
        assert all(message["role"] == "assistant" for message in messages[1:])
        step_messages = [
            message
            for message in messages
            if '"routing_step"' in str(message.get("metadata") or "")
        ]
        assert step_messages
        assert all(
            '"model_id"' in str(message["metadata"]) for message in step_messages
        )
        assert any("目标：" in message["content"] for message in step_messages)
        assert "Dependency Artifact" not in messages[-1]["content"]
        assert result["artifacts"][0]["artifact_url"] in messages[-1]["content"]
        assert store.get_frame(root)["status"] == "done"
        streamed = "".join(
            str(event.get("chunk") or "")
            for event in runner.events
            if event.get("type") == "text_chunk"
        )
        assert "默认 Planner 已生成" in streamed
        assert "正在执行步骤" in streamed
        assert "数据分析" in streamed
        assert "论文写作" in streamed
        assert "逻辑校验" in streamed
        assert "Routing role:" not in streamed
        assert "L3 Skill allowlist:" not in streamed
        assert "Complete this step" not in streamed
        internal = [
            node["execution_frame_id"]
            for node in result["graph"]["nodes"]
            if node["kind"] == "expert" and node.get("execution_frame_id")
        ]
        assert not internal
        assert store.get_frame(root)["kind"] == "turn"
        assert [row["frame_id"] for row in store.browse_frames()] == [root]
        assert runner.events[-1] == {
            "type": "frame_update",
            "frame_id": root,
            "status": "completed",
        }
        with pytest.raises(Exception, match="already exists"):
            runtime.execute_existing(_four_step_plan().task, root)
    finally:
        store.close()


def test_schema_38_hides_existing_internal_sessions_without_deleting_audit(tmp_path):
    import sqlite3

    path = tmp_path / "migration.db"
    store = Store(path)
    project_id = store.create_project(name="visible project")["project_id"]
    root = store.new_frame(kind="turn", project_id=project_id, name="visible")
    internal = store.new_frame(
        kind="turn", project_id=project_id, name="internal prompt"
    )
    store.save_routing_graph(
        {
            "frame_id": root,
            "status": "done",
            "nodes": [
                {
                    "id": "expert:test",
                    "kind": "expert",
                    "status": "done",
                    "execution_frame_id": internal,
                }
            ],
            "edges": [],
        }
    )
    store.close()
    connection = sqlite3.connect(path)
    connection.execute("PRAGMA user_version = 37")
    connection.execute("DELETE FROM schema_migrations WHERE version>=38")
    connection.commit()
    connection.close()

    migrated = Store(path)
    try:
        assert migrated.schema_state()["version"] == 39
        assert migrated.get_frame(internal)["kind"] == "routing_step"
        assert [
            row["frame_id"] for row in migrated.browse_frames(project_id=project_id)
        ] == [root]
        assert [
            row["frame_id"]
            for row in migrated.search_frames("internal", project_id=project_id)
        ] == []
        assert migrated.get_frame(internal) is not None
        projects = migrated.list_projects()
        assert (
            next(row for row in projects if row["project_id"] == project_id)[
                "conversation_count"
            ]
            == 1
        )
    finally:
        migrated.close()


def test_decision_no_progress_uses_one_k3_fallback_and_marks_actual_model(tmp_path):
    class FallbackRunner(_Runner):
        decision_attempts = 0

        def run_message(self, frame_id, project_id, text, **kwargs):
            model = kwargs["model"]
            self.calls.append(
                (frame_id, "validation" if "logic-validator" in text else "other", text)
            )
            if model == DECISION_MODEL:
                self.decision_attempts += 1
                return {"status": "failed", "code": "no_progress"}
            if "logic-validator" in text:
                return self._validation_result(frame_id)
            return super().run_message(frame_id, project_id, text, **kwargs)

    store = Store(tmp_path / "fallback.db")
    runner = FallbackRunner(store)
    root = store.new_frame(kind="turn", project_id="default", model="k3")
    try:
        graph = RoutingExecutor(runner=runner, store=store).execute(
            _four_step_plan(), root
        )

        assert graph.status == "done"
        assert graph.validation["structural_passed"] is True
        assert runner.decision_attempts == 2
        assert any("校验降级" in call[2] for call in runner.calls)
        expert = graph.node("expert:logic-validator")
        assert expert["actual_model"] == "k3"
        assert expert["requested_model"] == DECISION_MODEL
        assert graph.node("model:azure/decision-1.1")["status"] == "failed"
        assert graph.node("model:k3:fallback:4")["status"] == "done"
        artifact = graph.node("artifact:logic-validator")
        assert artifact["model_id"] == "k3"
        assert artifact["version_id"] in graph.validation["semantic_artifact_ids"]
        assert artifact["authority"] == "host_deterministic+model_semantic"
    finally:
        store.close()


def test_child_artifact_event_projects_image_into_the_same_root_session(tmp_path):
    from openai4s.server.routing_routes import RoutingRuntime

    class Hub:
        def __init__(self):
            self.events = []
            self.observers = []

        def emitter(self, frame_id):
            def emit(event):
                self.events.append(event)
                for observer in tuple(self.observers):
                    observer(frame_id, event)

            return emit

        def add_event_observer(self, observer):
            self.observers.append(observer)

        def remove_event_observer(self, observer):
            self.observers.remove(observer)

    class Runner(_Runner):
        def __init__(self, store):
            super().__init__(store)
            self.hub = Hub()

        def run_message(self, frame_id, project_id, text, **kwargs):
            result = super().run_message(frame_id, project_id, text, **kwargs)
            if "Routing role: cohort-analyst" in text:
                result["artifacts"][0]["filename"] = "analysis.png"
                self.hub.emitter(frame_id)(
                    {
                        "type": "artifact_created",
                        "root_frame_id": frame_id,
                        "artifact": {
                            "id": "analysis-image",
                            "root_frame_id": frame_id,
                            "version_id": "v-analysis-image",
                            "filename": "analysis.png",
                            "content_type": "image/png",
                        },
                    }
                )
                self.hub.emitter(frame_id)(
                    {
                        "type": "frame_update",
                        "frame_id": frame_id,
                        "status": "completed",
                    }
                )
            return result

    store = Store(tmp_path / "projection.db")
    runner = Runner(store)
    root = store.new_frame(kind="turn", project_id="default", model="k3")
    try:
        runtime = RoutingRuntime(runner, store=store)
        result = runtime.run_message("分析患者数据并撰写论文", root, "default")

        assert result["status"] == "completed"
        projected = [
            event
            for event in runner.hub.events
            if event.get("type") == "artifact_created"
            and event.get("routing_source_frame_id")
        ]
        assert projected
        assert all(event["root_frame_id"] == root for event in projected)
        assert all(event["artifact"]["root_frame_id"] == root for event in projected)
        assert not any(
            event.get("type") == "frame_update" and event.get("routing_source_frame_id")
            for event in runner.hub.events
        )
        messages = store.list_messages(root)
        assert any("![analysis.png]" in message["content"] for message in messages)
        assert runner.hub.observers == []
    finally:
        store.close()


def _paper_plan_for_repair():
    return RoutingClassifier(RoutingRegistry(environ={})).classify(
        "分析患者数据并撰写论文", use_llm_planner=False, schedule="dag"
    )


def test_one_failed_machine_report_triggers_exactly_one_repair(tmp_path, monkeypatch):
    from openai4s.routing import evidence

    outcomes = iter((False, True))
    calls = []

    def check(store, graph):
        passed = next(outcomes)
        calls.append(passed)
        return {"passed": passed, "checks": [], "failure_count": int(not passed)}

    monkeypatch.setattr(evidence, "evaluate_graph_evidence", check)
    store = Store(tmp_path / "repair-once.db")
    runner = _Runner(store)
    root = store.new_frame(kind="turn", project_id="default", model="k3")
    try:
        graph = RoutingExecutor(runner=runner, store=store).execute(
            _paper_plan_for_repair(), root
        )
        statuses = {
            node["step_id"]: node["status"]
            for node in graph.nodes
            if node["kind"] == "expert"
        }
        assert graph.status == "done"
        assert statuses["paper-repair-1"] == "done"
        assert statuses["logic-validation-2"] == "done"
        assert statuses["paper-repair-2"] == "skipped"
        assert statuses["logic-validation-3"] == "skipped"
        assert calls == [False, True]
        assert graph.validation["machine_passed"] is True
    finally:
        store.close()


def test_two_failed_repairs_stop_honestly_after_two_rounds(tmp_path, monkeypatch):
    from openai4s.routing import evidence

    calls = []

    def check(store, graph):
        calls.append(False)
        return {"passed": False, "checks": [], "failure_count": 1}

    monkeypatch.setattr(evidence, "evaluate_graph_evidence", check)
    store = Store(tmp_path / "repair-twice.db")
    runner = _Runner(store)
    root = store.new_frame(kind="turn", project_id="default", model="k3")
    try:
        graph = RoutingExecutor(runner=runner, store=store).execute(
            _paper_plan_for_repair(), root
        )
        statuses = {
            node["step_id"]: node["status"]
            for node in graph.nodes
            if node["kind"] == "expert"
        }
        assert graph.status == "failed"
        assert statuses["paper-repair-1"] == "done"
        assert statuses["paper-repair-2"] == "done"
        assert statuses["logic-validation-3"] == "done"
        assert len(calls) == 3
        assert graph.validation["machine_passed"] is False
    finally:
        store.close()
