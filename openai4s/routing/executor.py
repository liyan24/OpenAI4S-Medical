"""Execute a RoutePlan and persist its node/edge state after every step."""

from __future__ import annotations

import time
import uuid
from contextlib import nullcontext
from dataclasses import dataclass, field
from typing import Any, Callable, Mapping

from openai4s.routing.classifier import ExpertStep, RoutePlan

NODE_STATUSES = frozenset({"pending", "running", "done", "failed", "skipped"})


@dataclass
class ExecutionGraph:
    frame_id: str
    nodes: list[dict[str, Any]]
    edges: list[dict[str, str]]
    status: str = "pending"
    statuses: dict[str, str] = field(default_factory=dict)
    route: dict[str, Any] = field(default_factory=dict)
    created_at: int | None = None
    updated_at: int | None = None

    def __post_init__(self) -> None:
        if not self.statuses:
            self.statuses = {
                str(node["id"]): str(node.get("status") or "pending")
                for node in self.nodes
            }

    @classmethod
    def from_plan(cls, plan: RoutePlan, frame_id: str = "") -> "ExecutionGraph":
        value = plan.to_graph(frame_id=frame_id)
        return cls(
            frame_id=frame_id,
            nodes=value["nodes"],
            edges=value["edges"],
            status=value["status"],
            statuses=value["statuses"],
            route=value["route"],
        )

    @classmethod
    def from_dict(cls, value: Mapping[str, Any]) -> "ExecutionGraph":
        return cls(
            str(value.get("frame_id") or ""),
            [dict(node) for node in value.get("nodes", ())],
            [dict(edge) for edge in value.get("edges", ())],
            str(value.get("status") or "pending"),
            {
                str(key): str(status)
                for key, status in (value.get("statuses") or {}).items()
            },
            dict(value.get("route") or {}),
            value.get("created_at"),
            value.get("updated_at"),
        )

    def to_dict(self) -> dict[str, Any]:
        value = {
            "frame_id": self.frame_id,
            "status": self.status,
            "nodes": self.nodes,
            "edges": self.edges,
            "statuses": self.statuses,
            "route": self.route,
        }
        if self.created_at is not None:
            value["created_at"] = self.created_at
        if self.updated_at is not None:
            value["updated_at"] = self.updated_at
        return value

    def set_status(self, node_id: str, status: str, detail: str | None = None) -> None:
        if status not in NODE_STATUSES:
            raise ValueError(f"unsupported graph node status: {status}")
        self.statuses[node_id] = status
        for node in self.nodes:
            if node.get("id") == node_id:
                node["status"] = status
                if detail is not None:
                    node["detail"] = detail
                return
        raise KeyError(node_id)

    def node(self, node_id: str) -> dict[str, Any]:
        for node in self.nodes:
            if node.get("id") == node_id:
                return node
        raise KeyError(node_id)


class RoutingExecutor:
    def __init__(
        self,
        run_message: Callable[..., Mapping[str, Any]] | None = None,
        store: Any = None,
        *,
        runner: Any = None,
        clock_ms: Callable[[], int] | None = None,
    ) -> None:
        if run_message is None and runner is not None:
            run_message = runner.run_message
        if run_message is None:
            raise ValueError("run_message is required")
        self.run_message = run_message
        self.runner = runner
        self.store = store if store is not None else getattr(runner, "store", None)
        self.clock_ms = clock_ms or (lambda: int(time.time() * 1000))

    def execute(
        self,
        plan: RoutePlan,
        frame_id: str = "",
        project_id: str = "default",
        *,
        plan_mode: bool = False,
        task_mode: str | None = None,
    ) -> ExecutionGraph:
        frame_id = frame_id or f"routing-{uuid.uuid4().hex[:12]}"
        graph = ExecutionGraph.from_plan(plan, frame_id)
        graph.created_at = graph.updated_at = self.clock_ms()
        self._persist(graph)
        produced: list[str] = []
        for index, step in enumerate(plan.steps):
            step_index = index + 1
            node_ids = self._step_node_ids(graph, step_index)
            expert_id = self._step_node_id(graph, "expert", step_index)
            artifact_id = self._step_node_id(graph, "artifact", step_index)
            graph.status = "running"
            for node_id in node_ids:
                graph.set_status(node_id, "running")
            graph.set_status(expert_id, "running", f"Executing {step.role} expert step")
            graph.updated_at = self.clock_ms()
            self._persist(graph)
            before = self._artifact_heads(frame_id)
            records: list[dict[str, Any]] = []
            try:
                prompt = self._step_prompt(plan, step, produced)
                with self._skill_scope(step, frame_id, project_id):
                    result = self._run_step_with_anti_loop_retry(
                        plan,
                        step,
                        frame_id,
                        project_id,
                        plan_mode,
                        task_mode,
                        prompt,
                    )
                records = self._artifact_records(result, frame_id, before)
                status = str(result.get("status") or "completed")
                if status not in {"completed", "done", "success"}:
                    raise RuntimeError(f"expert step ended with status {status}")
                refs = [str(record["version_id"]) for record in records]
                produced.extend(ref for ref in refs if ref not in produced)
                for node_id in node_ids:
                    graph.set_status(node_id, "done")
                graph.set_status(
                    expert_id,
                    "done",
                    f"Completed with model {step.model}",
                )
                self._attach_artifacts(graph, step, step_index, records)
            except Exception as error:  # noqa: BLE001 - graph records the failed step
                known = [str(record["version_id"]) for record in records]
                records.extend(self._new_artifact_records(frame_id, before, known))
                records = self._hydrate_artifacts(records)
                for node_id in node_ids:
                    graph.set_status(node_id, "failed")
                graph.set_status(
                    expert_id,
                    "failed",
                    f"{type(error).__name__} during expert execution",
                )
                if records:
                    self._attach_artifacts(graph, step, step_index, records)
                    produced.extend(
                        str(record["version_id"])
                        for record in records
                        if str(record["version_id"]) not in produced
                    )
                else:
                    graph.set_status(
                        artifact_id,
                        "failed",
                        "Step produced no confirmed outputs",
                    )
                graph.status = "failed"
                for remaining_index in range(index + 1, len(plan.steps)):
                    self._skip_step(graph, remaining_index + 1)
                graph.updated_at = self.clock_ms()
                self._persist(graph)
                return graph
            graph.updated_at = self.clock_ms()
            self._persist(graph)
        graph.status = "done"
        graph.updated_at = self.clock_ms()
        self._persist(graph)
        return graph

    run = execute

    def _skill_scope(self, step: ExpertStep, frame_id: str, project_id: str):
        if self.runner is None or step.expert == "main-agent":
            return nullcontext()
        state = self.runner._state(frame_id, project_id)
        self.runner._ensure_runtime(state)
        service = getattr(state.dispatcher, "_skill_service", None)
        temporary = getattr(service, "temporary_allowed_skills", None)
        if not callable(temporary):
            raise RuntimeError("the session runtime cannot enforce the Skill allowlist")
        return temporary(frozenset(step.skill_names))

    @staticmethod
    def _step_node_ids(graph: ExecutionGraph, step_index: int) -> list[str]:
        return [
            str(node["id"])
            for node in graph.nodes
            if node.get("step_index") == step_index
            and node.get("kind") in {"model", "skill"}
        ]

    @staticmethod
    def _step_node_id(graph: ExecutionGraph, kind: str, step_index: int) -> str:
        for node in graph.nodes:
            if node.get("step_index") == step_index and node.get("kind") == kind:
                return str(node["id"])
        raise KeyError(f"{kind} node for step {step_index}")

    def _run_step_with_anti_loop_retry(
        self,
        plan: RoutePlan,
        step: ExpertStep,
        frame_id: str,
        project_id: str,
        plan_mode: bool,
        task_mode: str | None,
        prompt: str,
    ) -> dict[str, Any]:
        result = self.run_message(
            frame_id,
            project_id,
            prompt,
            model=step.model,
            plan=plan_mode,
            task_mode=task_mode,
        )
        code = str(
            result.get("code")
            or result.get("error_code")
            or result.get("stop_reason")
            or ""
        )
        if code != "no_progress":
            return result
        # The no-progress circuit means the model repeated itself (typically
        # skill-load refusal plus repeated search). Give exactly one bounded
        # retry with an explicit anti-loop instruction instead of failing the
        # whole pipeline; a second no_progress is still an honest failure.
        anti_loop = (
            "\n\n[反循环约束] 如果某个 Skill 加载失败、网络受限或检索无结果，"
            "禁止重复同一动作、重复加载或重复检索。直接采用该 Skill 的方法论手工执行，"
            "用已有数据和证据完成当前步骤并立即提交，不要再次尝试相同调用。"
        )
        return self.run_message(
            frame_id,
            project_id,
            prompt + anti_loop,
            model=step.model,
            plan=plan_mode,
            task_mode=task_mode,
        )

    @staticmethod
    def _step_prompt(plan: RoutePlan, step: ExpertStep, produced: list[str]) -> str:
        lines = [
            plan.task,
            "",
            f"Routing role: {step.expert} ({step.role}).",
            f"Selected model: {step.model}.",
        ]
        if step.objective:
            lines.append(f"Step objective: {step.objective}")
        if step.skill_names:
            lines.append(
                "L3 Skill allowlist: "
                + ", ".join(step.skill_names)
                + ". Do not activate or load any Skill outside this list."
            )
        if step.expert == "paper-writer":
            lines.append(
                "Activate no Skills and perform no external literature search. "
                "Use only the artifacts produced by the previous steps and the "
                "IMRaD structure to write the manuscript, then call host.submit_output "
                "immediately; do not load skills, search, or review repeatedly."
            )
        if produced:
            lines.append("Prior expert Artifact version ids: " + ", ".join(produced))
        lines.append(
            "Complete this step in at most 2 Python cells: one analysis cell and one "
            "finalization cell calling host.submit_output. Do not issue incremental "
            "queries or repeated cells, and do not repeat the same tool call or search. "
            "If a call fails or returns no results, proceed with available data and "
            "finish immediately with host.submit_output instead of retrying."
        )
        return "\n".join(lines)

    def _skip_step(self, graph: ExecutionGraph, step_index: int) -> None:
        expert_id = self._step_node_id(graph, "expert", step_index)
        artifact_id = self._step_node_id(graph, "artifact", step_index)
        graph.set_status(expert_id, "skipped", "Skipped after an earlier failure")
        graph.set_status(artifact_id, "skipped", "Step did not run")
        for node_id in self._step_node_ids(graph, step_index):
            graph.set_status(node_id, "skipped")

    @staticmethod
    def _attach_artifacts(
        graph: ExecutionGraph,
        step: ExpertStep,
        step_index: int,
        records: list[dict[str, Any]],
    ) -> None:
        node_id = RoutingExecutor._step_node_id(graph, "artifact", step_index)
        if not records:
            graph.set_status(node_id, "skipped", "No Artifact versions were produced")
            return
        from openai4s.server.urls import artifact_version_url

        def populate(node: dict[str, Any], record: Mapping[str, Any]) -> None:
            version_id = str(record["version_id"])
            filename = record.get("filename")
            node.update(
                {
                    "label": str(filename or f"Artifact version {version_id}"),
                    "status": "done",
                    "detail": f"Confirmed output of {step.expert}",
                    "filename": str(filename) if filename is not None else None,
                    "content_type": record.get("content_type"),
                    "version_id": version_id,
                    "artifact_ref": version_id,
                    "artifact_url": artifact_version_url(version_id),
                    "model_id": step.model,
                    "expert_id": step.expert,
                    "skill_name": list(step.skill_names),
                    "step_index": step_index,
                }
            )

        placeholder = graph.node(node_id)
        populate(placeholder, records[0])
        expert_id = RoutingExecutor._step_node_id(graph, "expert", step_index)
        for index, record in enumerate(records[1:], start=2):
            new_id = f"{node_id}:{index}"
            node = {
                "id": new_id,
                "kind": "artifact",
                "label": "",
                "status": "done",
                "detail": "",
            }
            populate(node, record)
            graph.nodes.append(node)
            graph.statuses[new_id] = "done"
            graph.edges.append(
                {"from": expert_id, "to": new_id, "label": "also produces"}
            )

    def _persist(self, graph: ExecutionGraph) -> None:
        if self.store is None:
            return
        saver = getattr(self.store, "save_routing_graph", None)
        if callable(saver):
            saved = saver(graph.to_dict())
        else:
            saved = self.store.routing.save(graph.to_dict())
        if isinstance(saved, Mapping):
            graph.created_at = saved.get("created_at", graph.created_at)
            graph.updated_at = saved.get("updated_at", graph.updated_at)

    def _artifact_heads(self, frame_id: str) -> dict[str, str | None]:
        if self.store is None or not hasattr(self.store, "list_artifacts"):
            return {}
        rows = self.store.list_artifacts({"root_frame_id": frame_id}) or []
        return {
            str(row.get("artifact_id") or row.get("id")): row.get("latest_version_id")
            for row in rows
            if row.get("artifact_id") or row.get("id")
        }

    def _artifact_records(
        self,
        result: Mapping[str, Any],
        frame_id: str,
        before: dict[str, str | None],
    ) -> list[dict[str, Any]]:
        records = self._result_artifact_records(result)
        known = [str(record["version_id"]) for record in records]
        records.extend(self._new_artifact_records(frame_id, before, known))
        return self._hydrate_artifacts(records)

    def _hydrate_artifacts(self, records: list[dict[str, Any]]) -> list[dict[str, Any]]:
        merged: dict[str, dict[str, Any]] = {}
        for record in records:
            version_id = str(record["version_id"])
            target = merged.setdefault(version_id, {"version_id": version_id})
            target.update(
                {
                    key: value
                    for key, value in record.items()
                    if value is not None and key != "version_id"
                }
            )
        reader = getattr(self.store, "version_meta", None)
        if not callable(reader):
            return list(merged.values())
        hydrated = []
        for version_id, record in merged.items():
            stored = reader(version_id) or {}
            hydrated.append({**stored, **record, "version_id": version_id})
        return hydrated

    def _new_artifact_records(
        self, frame_id: str, before: dict[str, str | None], existing: list[str]
    ) -> list[dict[str, Any]]:
        if self.store is None or not hasattr(self.store, "list_artifacts"):
            return []
        known = set(existing)
        rows = self.store.list_artifacts({"root_frame_id": frame_id}) or []
        records = []
        for row in rows:
            artifact_id = str(row.get("artifact_id") or row.get("id") or "")
            version = row.get("latest_version_id")
            if (
                artifact_id
                and version
                and before.get(artifact_id) != version
                and str(version) not in known
            ):
                records.append({**dict(row), "version_id": str(version)})
        return records

    def _new_artifact_refs(
        self, frame_id: str, before: dict[str, str | None], existing: list[str]
    ) -> list[str]:
        return [
            str(record["version_id"])
            for record in self._new_artifact_records(frame_id, before, existing)
        ]

    @staticmethod
    def _result_artifact_records(result: Mapping[str, Any]) -> list[dict[str, Any]]:
        records: list[dict[str, Any]] = []
        for key in ("artifact_refs", "artifacts", "artifact_versions"):
            values = result.get(key) or ()
            if isinstance(values, (str, Mapping)):
                values = (values,)
            for value in values:
                if isinstance(value, str):
                    records.append({"version_id": value})
                elif isinstance(value, Mapping):
                    version = value.get("version_id") or value.get("latest_version_id")
                    if version:
                        records.append({**dict(value), "version_id": str(version)})
        return records

    @staticmethod
    def _result_artifact_refs(result: Mapping[str, Any]) -> list[str]:
        return list(
            dict.fromkeys(
                str(record["version_id"])
                for record in RoutingExecutor._result_artifact_records(result)
            )
        )


__all__ = ["ExecutionGraph", "NODE_STATUSES", "RoutingExecutor"]
