"""Execute a RoutePlan and persist its node/edge state after every step."""

from __future__ import annotations

import dataclasses
import hashlib
import json
import time
import uuid
from contextlib import ExitStack, contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Mapping

from openai4s.routing.classifier import ExpertStep, RoutePlan
from openai4s.routing.deployments import bind_plan_deployments
from openai4s.routing.registry import DECISION_MODEL, DEFAULT_MODEL

NODE_STATUSES = frozenset({"pending", "running", "done", "failed", "skipped"})

_EXPERT_TOOL_GROUPS = {
    "cohort-analyst": ("artifacts", "data", "science", "workflow"),
    "viz-expert": ("artifacts", "workflow"),
    "evidence-retriever": ("artifacts", "science", "workflow"),
    "evidence-steward": ("artifacts", "workflow"),
    "paper-writer": ("artifacts", "workflow"),
    "result-synthesizer": ("artifacts", "workflow"),
    "logic-validator": ("artifacts", "workflow"),
}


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
    scheduling: dict[str, Any] = field(default_factory=dict)
    validation: dict[str, Any] = field(default_factory=dict)
    revisions: list[dict[str, Any]] = field(default_factory=list)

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
            dict(value.get("scheduling") or {}),
            dict(value.get("validation") or {}),
            [dict(item) for item in value.get("revisions") or ()],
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
        if self.scheduling:
            value["scheduling"] = self.scheduling
        if self.validation:
            value["validation"] = self.validation
        if self.revisions:
            value["revisions"] = self.revisions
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
        max_workers: int = 4,
        resource_limits: Mapping[str, int] | None = None,
        planner: Any = None,
    ) -> None:
        if run_message is None and runner is not None:
            run_message = runner.run_message
        if run_message is None:
            raise ValueError("run_message is required")
        self.run_message = run_message
        self.runner = runner
        self.store = store if store is not None else getattr(runner, "store", None)
        self.clock_ms = clock_ms or (lambda: int(time.time() * 1000))
        if max_workers < 1:
            raise ValueError("max_workers must be positive")
        self.max_workers = max_workers
        self.resource_limits = {
            str(key): int(value)
            for key, value in (resource_limits or {}).items()
            if int(value) > 0
        }
        self._step_cache: dict[str, list[dict[str, Any]]] = {}
        self.planner = planner

    def _resource_constraints(self, step: ExpertStep) -> tuple[tuple[str, int], ...]:
        constraints = []
        if "default" in self.resource_limits:
            constraints.append(("default", self.resource_limits["default"]))
        deployment = step.deployment
        if deployment is not None and deployment.profile_id:
            key = f"profile:{deployment.profile_id}"
            if key in self.resource_limits:
                constraints.append((key, self.resource_limits[key]))
        model_key = f"model:{step.model}"
        if model_key in self.resource_limits:
            constraints.append((model_key, self.resource_limits[model_key]))
        provider = deployment.provider if deployment is not None else ""
        provider_key = f"provider:{provider}"
        if provider and provider_key in self.resource_limits:
            constraints.append((provider_key, self.resource_limits[provider_key]))
        return tuple(constraints)

    def _cache_key(
        self,
        plan: RoutePlan,
        step: ExpertStep,
        produced: Mapping[str, list[str]],
    ) -> str:
        identity = {
            "task": plan.task,
            "expert": step.expert,
            "objective": step.objective,
            "model": step.model,
            "profile": (
                step.deployment.frozen_binding if step.deployment is not None else None
            ),
            "skills": step.skill_names,
            "dependencies": {
                dependency: sorted(produced.get(dependency) or [])
                for dependency in step.depends_on
            },
        }
        encoded = json.dumps(identity, ensure_ascii=False, sort_keys=True, default=str)
        return hashlib.sha256(encoded.encode("utf-8")).hexdigest()

    def _cache_get(
        self,
        plan: RoutePlan,
        step: ExpertStep,
        produced: Mapping[str, list[str]],
    ) -> list[dict[str, Any]] | None:
        if not step.cache:
            return None
        records = self._step_cache.get(self._cache_key(plan, step, produced))
        return [dict(record) for record in records] if records is not None else None

    def _cache_put(
        self,
        plan: RoutePlan,
        step: ExpertStep,
        produced: Mapping[str, list[str]],
        records: list[dict[str, Any]],
    ) -> None:
        if step.cache and records:
            self._step_cache[self._cache_key(plan, step, produced)] = [
                dict(record) for record in records
            ]

    def execute(
        self,
        plan: RoutePlan,
        frame_id: str = "",
        project_id: str = "default",
        *,
        plan_mode: bool = False,
        task_mode: str | None = None,
        event_sink: Callable[[Mapping[str, Any]], None] | None = None,
    ) -> ExecutionGraph:
        from openai4s.routing.scheduler import execute_dag, is_dag_plan

        frame_id = frame_id or f"routing-{uuid.uuid4().hex[:12]}"
        plan = bind_plan_deployments(
            plan, self.store, getattr(self.runner, "cfg", None)
        )
        self._record_plan_decision(plan, frame_id)
        if (
            plan.gates_json.get("l2", {}).get("execution_controller")
            == "planner_serial"
        ):
            if self.planner is None:
                raise ValueError("planner execution requires a DefaultPlanner")
            from openai4s.routing.planner_runtime import execute_planner

            return execute_planner(
                self,
                self.planner,
                plan,
                frame_id,
                project_id,
                plan_mode=plan_mode,
                task_mode=task_mode,
                event_sink=event_sink,
            )
        if is_dag_plan(plan):
            graph = execute_dag(
                self,
                plan,
                frame_id,
                project_id,
                plan_mode=plan_mode,
                task_mode=task_mode,
                max_workers=self.max_workers,
                event_sink=event_sink,
            )
            self._record_graph_outcome(graph)
            return graph
        graph = ExecutionGraph.from_plan(plan, frame_id)
        graph.created_at = graph.updated_at = self.clock_ms()
        self._persist(graph)

        def notify(event: Mapping[str, Any]) -> None:
            if event_sink is not None:
                event_sink(event)

        notify({"type": "plan", "step_count": len(plan.steps), "steps": plan.steps})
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
            notify(
                {
                    "type": "step_started",
                    "step": step,
                    "step_index": step_index,
                    "frame_id": frame_id,
                }
            )
            before = self._artifact_heads(frame_id)
            records: list[dict[str, Any]] = []
            execution = self._actual_execution({}, step)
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
                execution = self._actual_execution(result, step)
                graph.node(expert_id).update(execution)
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
                    f"Completed with model {execution['actual_model']}",
                )
                self._attach_artifacts(
                    graph,
                    step,
                    step_index,
                    records,
                    actual_model=execution["actual_model"],
                )
                notify(
                    {
                        "type": "step_finished",
                        "step": step,
                        "step_index": step_index,
                        "status": "done",
                        "artifact_count": len(records),
                        "actual_model": execution["actual_model"],
                        "fallback": bool(result.get("routing_fallback")),
                        "artifacts": [
                            node
                            for node in graph.nodes
                            if node.get("kind") == "artifact"
                            and node.get("step_index") == step_index
                            and node.get("status") == "done"
                        ],
                    }
                )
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
                notify(
                    {
                        "type": "step_finished",
                        "step": step,
                        "step_index": step_index,
                        "status": "failed",
                        "artifact_count": len(records),
                        "actual_model": execution["actual_model"],
                        "fallback": False,
                        "artifacts": [
                            node
                            for node in graph.nodes
                            if node.get("kind") == "artifact"
                            and node.get("step_index") == step_index
                            and node.get("status") == "done"
                        ],
                    }
                )
                graph.status = "failed"
                for remaining_index in range(index + 1, len(plan.steps)):
                    self._skip_step(graph, remaining_index + 1)
                graph.updated_at = self.clock_ms()
                self._persist(graph)
                self._record_graph_outcome(graph)
                return graph
            graph.updated_at = self.clock_ms()
            self._persist(graph)
        graph.status = "done"
        graph.updated_at = self.clock_ms()
        self._persist(graph)
        self._record_graph_outcome(graph)
        return graph

    run = execute

    @contextmanager
    def _skill_scope(self, step: ExpertStep, frame_id: str, project_id: str):
        if self.runner is None or (
            step.expert == "main-agent" and not step.action_type
        ):
            yield
            return
        state = self.runner._state(frame_id, project_id)
        self.runner._ensure_runtime(state)
        service = getattr(state.dispatcher, "_skill_service", None)
        temporary = getattr(service, "temporary_allowed_skills", None)
        if not callable(temporary):
            raise RuntimeError("the session runtime cannot enforce the Skill allowlist")
        with ExitStack() as stack:
            stack.enter_context(temporary(frozenset(step.skill_names)))
            catalog_factory = getattr(state.dispatcher, "tool_catalog", None)
            catalog = catalog_factory() if callable(catalog_factory) else None
            scoped_groups = getattr(catalog, "temporary_active_groups", None)
            if callable(scoped_groups):
                groups = _EXPERT_TOOL_GROUPS.get(step.expert, ("artifacts", "workflow"))
                stack.enter_context(scoped_groups(*groups))
            yield

    def _materialise_dependency(
        self, frame_id: str, project_id: str, version_id: str
    ) -> dict[str, Any]:
        if self.runner is None:
            return {"version_id": version_id}
        metadata = self.store.version_meta(version_id) if self.store is not None else {}
        metadata = metadata if isinstance(metadata, Mapping) else {}
        filename = Path(str(metadata.get("filename") or "artifact")).name
        state = self.runner._state(frame_id, project_id)
        self.runner._ensure_runtime(state)
        dispatcher = getattr(state, "dispatcher", None)
        if not callable(dispatcher):
            raise RuntimeError("the session runtime cannot materialise dependencies")
        from openai4s.routing.dependency_capability import (
            allow_dependency_materialisation,
        )

        with allow_dependency_materialisation(
            project_id=project_id,
            target_frame_id=frame_id,
            source_version_id=version_id,
        ):
            result = dispatcher(
                "materialise_artifact",
                [
                    {
                        "version_id": version_id,
                        "filename": f"dependency-{version_id}-{filename}",
                    }
                ],
            )
        if not isinstance(result, Mapping) or not result.get("version_id"):
            raise RuntimeError(
                "dependency materialisation did not return a local version"
            )
        return {
            **dict(result),
            "materialised_from_version_id": version_id,
        }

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
        def invoke(selected: ExpertStep, text: str) -> dict[str, Any]:
            options: dict[str, Any] = {}
            if selected.deployment is not None:
                options["frozen_binding"] = selected.deployment.frozen_binding
            return dict(
                self.run_message(
                    frame_id,
                    project_id,
                    text,
                    model=selected.model,
                    plan=plan_mode,
                    task_mode=task_mode,
                    routing_observability=True,
                    **options,
                )
            )

        result = invoke(step, prompt)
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
        result = invoke(step, prompt + anti_loop)
        repeated = str(
            result.get("code")
            or result.get("error_code")
            or result.get("stop_reason")
            or ""
        )
        fallback_model = (
            DEFAULT_MODEL
            if step.role == "validation" and step.model == DECISION_MODEL
            else step.fallback_model
        )
        if repeated == "no_progress" and fallback_model:
            fallback_instruction = (
                "\n\n[校验降级] 决策模型已两次触发 no_progress。改用 k3 只做一次最小校验收尾："
                "若 validation_report.json 已存在，读取并确认其结构和已有检查；若不存在，"
                "基于已有依赖生成一次。禁止重复拆解、重复执行分析或外部检索，立即调用 "
                "host.submit_output。不要掩盖报告中的不一致项。"
                if step.role == "validation" and step.model == DECISION_MODEL
                else (
                    f"\n\n[局部降级] 当前模型已两次触发 no_progress。改用 {fallback_model} "
                    "只完成当前步骤，不重新拆解、重复分析或外部检索；保留已有证据和失败记录，"
                    "立即提交当前步骤的结果。"
                )
            )
            fallback_prompt = prompt + anti_loop + fallback_instruction
            fallback_step = dataclasses.replace(
                step, model=fallback_model, deployment=None
            )
            fallback_plan = bind_plan_deployments(
                dataclasses.replace(plan, steps=[fallback_step]),
                self.store,
                getattr(self.runner, "cfg", None),
            )
            fallback_step = fallback_plan.steps[0]
            result = invoke(fallback_step, fallback_prompt)
            return {
                **result,
                "routing_requested_model": step.model,
                "routing_actual_model": str(
                    result.get("routing_actual_model") or fallback_step.model
                ),
                "routing_fallback": True,
            }
        return result

    @staticmethod
    def _actual_execution(
        result: Mapping[str, Any], step: ExpertStep
    ) -> dict[str, Any]:
        deployment = step.deployment
        return {
            "requested_model": (
                deployment.requested_model
                if deployment is not None and deployment.requested_model
                else step.model
            ),
            "actual_model": str(result.get("routing_actual_model") or step.model),
            "actual_provider": str(
                result.get("routing_actual_provider")
                or (deployment.provider if deployment is not None else "")
            ),
            "actual_profile_id": str(
                result.get("routing_model_profile_id")
                or (deployment.profile_id if deployment is not None else "")
            ),
            "actual_profile_revision": int(
                result.get("routing_model_profile_revision")
                or (deployment.revision if deployment is not None else 0)
            ),
        }

    def _step_prompt(
        self, plan: RoutePlan, step: ExpertStep, produced: list[str]
    ) -> str:
        lines = [
            plan.task,
            "",
            f"Routing role: {step.expert} ({step.role}).",
            f"Selected model: {step.model}.",
        ]
        if step.objective:
            lines.append(f"Step objective: {step.objective}")
        if step.action_type:
            lines.append(
                f"Action type: {step.action_type}. Execution channel: {step.execution_channel}."
            )
        profile = getattr(getattr(self, "planner", None), "registry", None)
        expert = profile.get_expert(step.expert) if profile is not None else None
        if expert is not None and expert.system_prompt:
            lines.append("Expert instructions:\n" + expert.system_prompt)
        if step.skill_names:
            lines.append(
                "L3 Skill allowlist: "
                + ", ".join(step.skill_names)
                + ". Do not activate or load any Skill outside this list."
            )
        elif step.action_type:
            lines.append(
                "L3 Skill allowlist: empty. Do not activate or load any Skill; "
                "complete this step with the selected model's own capabilities."
            )
        if step.expert == "cohort-analyst":
            lines.append(
                "Your responsibility ends with the clinical analysis and its source "
                "tables/figures. Do not draft a manuscript or generate DOCX; a later "
                "paper-writer step owns that work. Save the analysis Artifacts and "
                "immediately call host.submit_output. On a retry, reuse the existing "
                "analysis outputs instead of rerunning the analysis or starting new work."
            )
        if step.role == "evidence":
            from openai4s.routing.evidence import claims_template, manifest_template

            lines.append(
                "Load only evidence-constrained-writing. Read every source table before "
                "writing the evidence bundle. Do not run new analysis or invent claims. "
                "Create analysis_manifest.json and claims.json using these contracts. "
                "Every factual statement must have a computable CSV source "
                "filter/operator and an exact artifact version; never bind claims to "
                "Markdown or JSON. For top, value must be the label from target_column "
                "at the requested rank, never its count or metric. Keep each claim atomic: "
                "split independent numeric results into separate claims and do not leave "
                "unbound patient counts, percentages, or parameters in claim text. Keep "
                "claim text exact because the writer must use it verbatim. Limit claims "
                "to important results, methods, and caveats.\n"
                + json.dumps(
                    {
                        "manifest": manifest_template(plan.task),
                        "claims": claims_template(),
                    },
                    ensure_ascii=False,
                )
            )
        elif step.role == "repair":
            lines.append(
                "Use only evidence-constrained-writing. Read the deterministic machine "
                "report and repair only failed claims. Use the original manifest, claims, "
                "source tables, figures, and current DOCX; preserve valid content. If a "
                "claim has an incorrect ledger value/operator/source, correct claims.json "
                "and its manuscript text together from the same exact CSV; for top, value "
                "is the target_column label. Do not alter source data, rewrite freely, "
                "add claims, change analysis parameters, or search externally. Produce a "
                "corrected DOCX plus corrected claims.json when needed, then call "
                "host.submit_output."
            )
        elif step.expert == "paper-writer":
            lines.append(
                "Use only evidence-constrained-writing; no other Skill and no external "
                "literature search. Read analysis_manifest.json and claims.json first, "
                "then the exact source tables and figures. Use each evidence-bound claim "
                "text verbatim; never add a new numeric result, method parameter, citation, "
                "or unsupported conclusion. Generate tables programmatically from source "
                "CSV files and embed the actual figures. Use direct Python/R Cells with "
                "python-docx; do not define dynamic tools. If a builder script already "
                "exists, execute or reuse it directly. Never create or overwrite "
                "analysis_manifest.json or claims.json; they are immutable inputs. "
                "Produce a DOCX manuscript, run "
                "the deterministic evidence checks before submitting, and perform at most "
                "two targeted revision rounds instead of rewriting freely."
            )
        elif step.role == "fusion":
            lines.append(
                "Fuse only the declared dependency Artifact versions. Reconcile "
                "conflicting values explicitly, trace each conclusion to a version_id, "
                "and write a concrete fused result Artifact before submitting."
            )
        elif step.role == "validation":
            lines.append(
                "Perform no external search. The host has already authoritatively "
                "checked source values, exact claim presence, DOCX readability, and "
                "embedded media. Do not repeat, overwrite, or invent outcomes for "
                "those checks. Inspect only cross-artifact logic, causal overreach, "
                "temporal consistency, and citation support. Write a raw "
                "validation_report.json with semantic checks, inconsistencies, "
                "severity, and source version_ids, then submit immediately. The host "
                "will merge it with the deterministic report and generate the final "
                "authoritative conclusion."
            )
        if produced:
            lines.append("Dependency Artifact version ids: " + ", ".join(produced))
            lines.append(
                "These exact versions are already materialised in the current isolated "
                "session. Read their current local files/Artifact metadata directly. "
                "Do not call restore_artifact_version or restore another historical "
                "copy, and do not wait for restore approval. A single list_artifacts "
                "call is sufficient if local filenames are needed."
            )
        cell_budget = 6 if step.expert == "paper-writer" else 2
        lines.append(
            f"Complete this step in at most {cell_budget} Python cells, including "
            "finalization calling host.submit_output. Do not issue incremental "
            "queries or repeat the same tool call or search. "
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
        actual_model: str | None = None,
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
                    "model_id": actual_model or step.model,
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

    @staticmethod
    def _decision_payload(plan: RoutePlan) -> dict[str, Any]:
        route = plan.to_dict()
        route.pop("task", None)
        return {
            "task_sha256": hashlib.sha256(plan.task.encode("utf-8")).hexdigest(),
            "category": plan.category,
            "step_count": len(plan.steps),
            "route": route,
        }

    def _record_plan_decision(self, plan: RoutePlan, frame_id: str) -> None:
        recorder = getattr(self.store, "record_routing_decision", None)
        if callable(recorder):
            recorder(frame_id, self._decision_payload(plan))

    def record_shadow_decision(
        self,
        frame_id: str,
        plan: RoutePlan,
        evaluation: Mapping[str, Any],
    ) -> None:
        recorder = getattr(self.store, "record_routing_decision", None)
        if callable(recorder):
            recorder(
                frame_id,
                {
                    **self._decision_payload(plan),
                    "shadow_evaluation": dict(evaluation),
                },
                policy="shadow",
            )

    def _record_graph_outcome(self, graph: ExecutionGraph) -> None:
        recorder = getattr(self.store, "record_routing_outcome", None)
        if not callable(recorder):
            return
        steps = [
            {
                key: node.get(key)
                for key in (
                    "id",
                    "step_index",
                    "status",
                    "requested_model",
                    "actual_model",
                    "actual_provider",
                    "actual_profile_id",
                    "actual_profile_revision",
                    "duration_ms",
                )
                if node.get(key) is not None
            }
            for node in graph.nodes
            if node.get("kind") == "expert"
        ]
        artifacts = [
            str(node.get("version_id") or node.get("artifact_ref") or "")
            for node in graph.nodes
            if node.get("kind") == "artifact" and node.get("status") == "done"
        ]
        recorder(
            graph.frame_id,
            {
                "status": graph.status,
                "steps": steps,
                "artifact_version_ids": [item for item in artifacts if item],
                "scheduling": graph.scheduling,
                "validation": graph.validation,
            },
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
