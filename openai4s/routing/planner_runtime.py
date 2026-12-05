"""Sequential execution, bounded replanning and exact Artifact accounting."""

from __future__ import annotations

import copy
import dataclasses
import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Mapping

from openai4s.routing.classifier import ExpertStep, RoutePlan
from openai4s.routing.deployments import bind_plan_deployments
from openai4s.routing.executor import ExecutionGraph, RoutingExecutor
from openai4s.routing.planner import DefaultPlanner

MAX_DEPTH = 2
MAX_RECOVERY_PER_STEP = 2
MAX_RECOVERY_TOTAL = 6
MAX_STEPS = 40


def _notify(sink: Any, event: Mapping[str, Any]) -> None:
    if sink is not None:
        sink(event)


def _revision_snapshot(graph: ExecutionGraph) -> dict[str, Any]:
    value = graph.to_dict()
    value.pop("revisions", None)
    return value


def _revise_plan(
    executor: RoutingExecutor,
    planner: DefaultPlanner,
    plan: RoutePlan,
    graph: ExecutionGraph,
    steps: list[ExpertStep],
    *,
    reason: str,
    completed: Mapping[str, list[dict[str, Any]]],
    skipped: set[str],
) -> tuple[RoutePlan, ExecutionGraph]:
    if (
        not steps
        or len(steps) > MAX_STEPS
        or any(step.depth > MAX_DEPTH for step in steps)
    ):
        raise ValueError("planner revision exceeds depth or step limits")
    ids = [step.step_id for step in steps]
    if len(set(ids)) != len(ids):
        raise ValueError("planner revision contains duplicate step ids")
    previous = _revision_snapshot(graph)
    next_plan = copy.deepcopy(plan)
    next_plan.steps = [planner.route_step(step) for step in steps]
    next_plan.expert = next_plan.steps[0].expert
    next_plan.model = next_plan.steps[0].model
    next_plan.skill_names = list(
        dict.fromkeys(name for step in next_plan.steps for name in step.skill_names)
    )
    l2 = next_plan.gates_json.setdefault("l2", {})
    revision = int(l2.get("plan_revision") or 1) + 1
    l2["plan_revision"] = revision
    l2["steps"] = [step.to_dict() for step in next_plan.steps]
    history = l2.setdefault("planning", {}).setdefault("revisions", [])
    history.append({"revision": revision, "reason": reason[:500]})
    l3 = next_plan.gates_json.setdefault("l3", {})
    l3["skill_names"] = next_plan.skill_names
    l3["by_step"] = [list(step.skill_names) for step in next_plan.steps]
    next_plan = bind_plan_deployments(
        next_plan, executor.store, getattr(executor.runner, "cfg", None)
    )
    next_graph = ExecutionGraph.from_plan(next_plan, graph.frame_id)
    next_graph.created_at = graph.created_at
    next_graph.updated_at = executor.clock_ms()
    next_graph.status = "running"
    next_graph.revisions = [*graph.revisions, previous]
    next_graph.validation = copy.deepcopy(graph.validation)
    next_graph.scheduling = {
        **graph.scheduling,
        "execution_policy": "planner",
        "plan_revision": revision,
        "last_revision_reason": reason[:500],
    }
    for index, step in enumerate(next_plan.steps, start=1):
        if step.step_id in skipped:
            for node_id in executor._step_node_ids(next_graph, index):
                next_graph.set_status(node_id, "skipped")
            for kind in ("expert", "artifact"):
                next_graph.set_status(
                    executor._step_node_id(next_graph, kind, index),
                    "skipped",
                    "Optional step skipped before plan revision",
                )
            continue
        if step.step_id not in completed:
            continue
        records = list(completed[step.step_id])
        for node_id in executor._step_node_ids(next_graph, index):
            next_graph.set_status(node_id, "done")
        expert_id = executor._step_node_id(next_graph, "expert", index)
        next_graph.set_status(expert_id, "done", "Completed before plan revision")
        executor._attach_artifacts(next_graph, step, index, records)
    executor._persist(next_graph)
    executor._record_plan_decision(next_plan, graph.frame_id)
    return next_plan, next_graph


def _run_image_step(
    executor: RoutingExecutor,
    planner: DefaultPlanner,
    plan: RoutePlan,
    step: ExpertStep,
    frame_id: str,
    project_id: str,
) -> dict[str, Any]:
    profile = planner.registry.get_model(step.model)
    capabilities = (
        set(profile.capabilities or profile.default_capabilities())
        if profile
        else set()
    )
    if "image_generation" not in capabilities:
        raise RuntimeError("no_configured_image_generation_model")
    if executor.runner is None:
        raise RuntimeError("image generation requires a session runner")
    state = executor.runner._state(frame_id, project_id)
    executor.runner._ensure_runtime(state)
    state.model = step.model
    state.frozen_model_binding = (
        step.deployment.frozen_binding if step.deployment is not None else None
    )
    cfg = executor.runner._llm_cfg(state)
    from openai4s.llm.images import generate_image

    payload, content_type, extension = generate_image(
        "Create a clear scientific schematic. "
        + (step.objective or step.title)
        + "\nUse only abstract concepts supplied here; do not add patient data or quantitative claims.",
        cfg,
        model=(
            step.deployment.model
            if step.deployment and step.deployment.model
            else step.model
        ),
    )
    state.workspace.mkdir(parents=True, exist_ok=True)
    path = (
        state.workspace
        / f"diagram-{step.step_id}-attempt-{step.attempt + 1}{extension}"
    )
    path.write_bytes(payload)
    record = executor.store.record_cell_artifact(
        path=str(path),
        filename=path.name,
        content_type=content_type,
        size_bytes=len(payload),
        checksum=__import__("hashlib").sha256(payload).hexdigest(),
        producing_cell_id=None,
        frame_id=frame_id,
        root_frame_id=frame_id,
        project_id=project_id,
        snapshot_path=str(path),
    )
    return {
        "status": "completed",
        "artifact_refs": [record],
        "routing_actual_model": step.model,
        "routing_actual_provider": (
            step.deployment.provider if step.deployment else cfg.provider
        ),
        "routing_model_profile_id": (
            step.deployment.profile_id if step.deployment else ""
        ),
        "routing_model_profile_revision": (
            step.deployment.revision if step.deployment else 0
        ),
    }


def _failure_facts(error: BaseException) -> dict[str, Any]:
    text = str(error).casefold()
    code = "execution_failed"
    if isinstance(error, PermissionError) or any(
        token in text for token in ("permission", "privacy", "security", "approval")
    ):
        code = "permission_or_policy_refused"
    elif isinstance(error, TimeoutError):
        code = "timeout"
    elif "no_configured_image_generation_model" in text:
        code = "no_configured_image_generation_model"
    elif "missing_required_artifacts" in text:
        code = "missing_required_artifacts"
    elif "deterministic_evidence_validation_failed" in text:
        code = "deterministic_evidence_validation_failed"
    from openai4s.llm.models import llm_failure_code

    result_code = getattr(error, "routing_result_code", "")
    public_code = (
        result_code
        if result_code in {
            "llm_request_burst",
            "llm_rate_limited",
            "llm_upstream_overloaded",
            "llm_deadline_exceeded",
            "llm_response_too_large",
            "llm_stream_timeout",
            "llm_stream_interrupted",
            "max_turns",
            "no_progress",
        }
        else llm_failure_code(error) or "internal_error"
    )
    public_message = "internal error"
    if public_code == "llm_request_burst":
        public_message = "突发流量保护：模型服务暂时拒绝请求；这不是 API Key 配置问题。"
    elif public_code == "max_turns":
        public_message = "达到模型回合上限；已保留完成的工作和任务网络。"
    elif public_code == "no_progress":
        public_message = "模型重复动作已达到限制；已保留完成的工作和任务网络。"
    return {
        "type": type(error).__name__,
        "code": code,
        "public_code": public_code,
        "public_message": public_message,
        "output_committed": getattr(error, "output_committed", False) is True,
    }


def _expected_missing(step: ExpertStep, records: list[dict[str, Any]]) -> list[str]:
    filenames = {str(record.get("filename") or "").casefold() for record in records}
    missing = [
        name for name in step.expected_artifacts if name.casefold() not in filenames
    ]
    if step.action_type == "document" and not any(
        name.endswith(".docx") for name in filenames
    ):
        missing.append("DOCX manuscript")
    return missing


def _validate_evidence_sources(
    executor: RoutingExecutor,
    records: list[dict[str, Any]],
    produced: list[str],
) -> None:
    manifest = next(
        (
            record
            for record in records
            if str(record.get("filename") or "").casefold() == "analysis_manifest.json"
        ),
        None,
    )
    if manifest is None:
        return
    metadata = executor.store.version_meta(str(manifest["version_id"])) or {}
    snapshot = str(metadata.get("snapshot_path") or "")
    if snapshot and Path(snapshot).is_file():
        raw = Path(snapshot).read_bytes()
    else:
        resolved = executor.store.resolve_artifact_path(str(manifest["version_id"]))
        if not resolved:
            raise RuntimeError("invalid_evidence_source_version")
        raw = Path(resolved).read_bytes()
    value = json.loads(raw.decode("utf-8"))
    sources = value.get("sources") if isinstance(value, Mapping) else None
    allowed = set(produced)
    if not isinstance(sources, list) or any(
        not isinstance(source, Mapping)
        or str(source.get("version_id") or "") not in allowed
        for source in sources
    ):
        raise RuntimeError("invalid_evidence_source_version")


def execute_planner(
    executor: RoutingExecutor,
    planner: DefaultPlanner,
    plan: RoutePlan,
    frame_id: str,
    project_id: str,
    *,
    plan_mode: bool = False,
    task_mode: str | None = None,
    event_sink: Any = None,
) -> ExecutionGraph:
    graph = ExecutionGraph.from_plan(plan, frame_id)
    graph.created_at = graph.updated_at = executor.clock_ms()
    graph.scheduling.update(
        {"execution_policy": "planner", "plan_revision": 1, "max_parallel_observed": 1}
    )
    executor._persist(graph)
    _notify(
        event_sink, {"type": "plan", "step_count": len(plan.steps), "steps": plan.steps}
    )
    produced: list[str] = []
    completed: dict[str, list[dict[str, Any]]] = {}
    skipped: set[str] = set()
    recoveries: dict[str, int] = {}
    recovery_total = 0
    machine_reports: dict[str, Any] = {}
    index = 0
    while index < len(plan.steps):
        step = plan.steps[index]
        step_index = index + 1
        if step.action_type == "decompose":
            try:
                children = planner.decompose(plan, step)
                for child_index, child in enumerate(children):
                    children[child_index] = dataclasses.replace(
                        child,
                        step_id=f"{step.step_id}.{child_index + 1}",
                        depends_on=(
                            step.depends_on
                            if child_index == 0
                            else (children[child_index - 1].step_id,)
                        ),
                    )
                following = plan.steps[index + 1 :]
                if following:
                    following[0] = dataclasses.replace(
                        following[0], depends_on=(children[-1].step_id,)
                    )
                plan, graph = _revise_plan(
                    executor,
                    planner,
                    plan,
                    graph,
                    [*plan.steps[:index], *children, *following],
                    reason=f"Decompose {step.step_id}",
                    completed=completed,
                    skipped=skipped,
                )
                _notify(
                    event_sink,
                    {
                        "type": "plan_updated",
                        "step_count": len(plan.steps),
                        "steps": plan.steps,
                        "reason": "decompose",
                    },
                )
                continue
            except Exception as error:  # noqa: BLE001 - handled as a failed step below
                failure: Any = error
        else:
            failure = None
        step_frame_id = frame_id
        new_frame = getattr(executor.store, "new_frame", None)
        if failure is None and callable(new_frame):
            try:
                step_frame_id = str(
                    new_frame(
                        kind="routing_step",
                        project_id=project_id,
                        name=f"{plan.task[:60]} · {step.step_id}",
                        model=step.model,
                        status="ready",
                    )
                )
                for version_id in produced:
                    executor._materialise_dependency(
                        step_frame_id, project_id, version_id
                    )
            except Exception as error:  # noqa: BLE001 - recovery sees a safe failure
                failure = error
        node_ids = executor._step_node_ids(graph, step_index)
        expert_id = executor._step_node_id(graph, "expert", step_index)
        artifact_id = executor._step_node_id(graph, "artifact", step_index)
        graph.status = "running"
        for node_id in [*node_ids, expert_id]:
            graph.set_status(node_id, "running")
        graph.updated_at = executor.clock_ms()
        executor._persist(graph)
        _notify(
            event_sink,
            {
                "type": "step_started",
                "step": step,
                "step_index": step_index,
                "frame_id": step_frame_id,
            },
        )
        before = executor._artifact_heads(step_frame_id)
        records: list[dict[str, Any]] = []
        execution = executor._actual_execution({}, step)
        if failure is None:
            try:
                prompt = executor._step_prompt(plan, step, produced)
                if step.execution_channel == "image_generation":
                    result = _run_image_step(
                        executor, planner, plan, step, step_frame_id, project_id
                    )
                else:
                    with executor._skill_scope(step, step_frame_id, project_id):
                        result = executor._run_step_with_anti_loop_retry(
                            plan,
                            step,
                            step_frame_id,
                            project_id,
                            plan_mode,
                            task_mode,
                            prompt,
                        )
                execution = executor._actual_execution(result, step)
                graph.node(expert_id).update(execution)
                records = executor._artifact_records(result, step_frame_id, before)
                if str(result.get("status") or "completed") not in {
                    "completed",
                    "done",
                    "success",
                }:
                    error = RuntimeError("expert step returned a failed status")
                    error.routing_result_code = str(
                        result.get("code")
                        or result.get("stop_reason")
                        or "expert_step_failed"
                    )
                    error.output_committed = result.get("output_committed") is True
                    raise error
                missing = _expected_missing(step, records)
                if missing:
                    raise RuntimeError(
                        "missing_required_artifacts: " + ", ".join(missing)
                    )
                if step.role == "evidence":
                    _validate_evidence_sources(executor, records, produced)
                if step.role == "validation":
                    from openai4s.routing.evidence import evaluate_graph_evidence
                    from openai4s.routing.scheduler import _canonicalise_validation

                    machine_report = evaluate_graph_evidence(executor.store, graph)
                    outcome = SimpleNamespace(
                        step=step,
                        records=records,
                        actual_model=execution["actual_model"],
                        frame_id=step_frame_id,
                    )
                    _canonicalise_validation(
                        executor, outcome, machine_report, project_id
                    )
                    records = outcome.records
                    machine_reports[step.step_id] = machine_report
                    if not machine_report.get("passed"):
                        raise RuntimeError("deterministic_evidence_validation_failed")
                refs = [str(record["version_id"]) for record in records]
                produced.extend(ref for ref in refs if ref not in produced)
                completed[step.step_id] = records
                for node_id in node_ids:
                    graph.set_status(node_id, "done")
                graph.set_status(
                    expert_id,
                    "done",
                    f"Completed with model {execution['actual_model']}",
                )
                executor._attach_artifacts(
                    graph,
                    step,
                    step_index,
                    records,
                    actual_model=execution["actual_model"],
                )
                if step.role == "evidence":
                    graph.validation["evidence_bundle"] = {
                        "manifest_version_id": next(
                            str(record["version_id"])
                            for record in records
                            if str(record.get("filename") or "").casefold()
                            == "analysis_manifest.json"
                        ),
                        "claims_version_id": next(
                            str(record["version_id"])
                            for record in records
                            if str(record.get("filename") or "").casefold()
                            == "claims.json"
                        ),
                    }
                _notify(
                    event_sink,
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
                    },
                )
                graph.updated_at = executor.clock_ms()
                executor._persist(graph)
                index += 1
                continue
            except (
                Exception
            ) as error:  # noqa: BLE001 - every failure reaches bounded recovery
                failure = error
        failure_facts = _failure_facts(failure)
        code = failure_facts["code"]
        graph.validation.update(
            {
                "failure_code": failure_facts["public_code"],
                "failure_message": failure_facts["public_message"],
                "output_committed": failure_facts["output_committed"],
            }
        )
        for node_id in node_ids:
            graph.set_status(node_id, "failed")
        graph.set_status(
            expert_id, "failed", f"{failure_facts['type']}: {code}"
        )
        known = [str(record["version_id"]) for record in records]
        records.extend(executor._new_artifact_records(step_frame_id, before, known))
        records = executor._hydrate_artifacts(records)
        if records:
            executor._attach_artifacts(graph, step, step_index, records)
        else:
            graph.set_status(
                artifact_id, "failed", "Step produced no confirmed outputs"
            )
        _notify(
            event_sink,
            {
                "type": "step_finished",
                "step": step,
                "step_index": step_index,
                "status": "failed",
                "artifact_count": len(records),
                "actual_model": execution["actual_model"],
                "fallback": False,
                "artifacts": [],
            },
        )
        graph.updated_at = executor.clock_ms()
        executor._persist(graph)
        attempts = recoveries.get(step.step_id, 0)
        forbidden = code == "permission_or_policy_refused"
        if (
            forbidden
            or attempts >= MAX_RECOVERY_PER_STEP
            or recovery_total >= MAX_RECOVERY_TOTAL
        ):
            graph.status = "failed"
            for remaining in range(index + 1, len(plan.steps)):
                executor._skip_step(graph, remaining + 1)
            break
        recoveries[step.step_id] = attempts + 1
        recovery_total += 1
        try:
            recovery = planner.recovery(
                plan,
                step,
                failure_facts,
                plan.steps[index + 1 :],
            )
            action = recovery["action"]
            if action == "abort":
                raise ValueError("planner aborted the required path")
            if action == "skip_optional":
                skipped.add(step.step_id)
                for node_id in [*node_ids, expert_id]:
                    graph.set_status(
                        node_id,
                        "skipped",
                        str(recovery.get("reason") or "optional step"),
                    )
                graph.set_status(
                    artifact_id, "skipped", "Optional step skipped by planner"
                )
                index += 1
                executor._persist(graph)
                continue
            if action == "retry":
                replacement = dataclasses.replace(step, attempt=step.attempt + 1)
                next_steps = [
                    *plan.steps[:index],
                    replacement,
                    *plan.steps[index + 1 :],
                ]
            elif action in {"replace_route", "replace_step"}:
                next_steps = [
                    *plan.steps[:index],
                    recovery["step"],
                    *plan.steps[index + 1 :],
                ]
            else:
                children = list(recovery["steps"])
                for child_index, child in enumerate(children):
                    children[child_index] = dataclasses.replace(
                        child,
                        step_id=f"{step.step_id}.r{attempts + 1}.{child_index + 1}",
                        depends_on=(
                            step.depends_on
                            if child_index == 0
                            else (children[child_index - 1].step_id,)
                        ),
                    )
                following = plan.steps[index + 1 :]
                if following:
                    following[0] = dataclasses.replace(
                        following[0], depends_on=(children[-1].step_id,)
                    )
                next_steps = [*plan.steps[:index], *children, *following]
            plan, graph = _revise_plan(
                executor,
                planner,
                plan,
                graph,
                next_steps,
                reason=f"{action}: {recovery.get('reason') or code}",
                completed=completed,
                skipped=skipped,
            )
            _notify(
                event_sink,
                {
                    "type": "plan_updated",
                    "step_count": len(plan.steps),
                    "steps": plan.steps,
                    "reason": recovery.get("reason") or action,
                },
            )
            continue
        except (
            Exception
        ) as recovery_error:  # noqa: BLE001 - no silent infinite recovery
            graph.status = "failed"
            graph.validation["recovery_error"] = type(recovery_error).__name__
            for remaining in range(index + 1, len(plan.steps)):
                executor._skip_step(graph, remaining + 1)
            break
    if graph.status != "failed":
        graph.validation = {
            "structural_passed": True,
            "failed_steps": [],
            "machine_passed": all(
                report.get("passed") for report in machine_reports.values()
            ),
            "machine_reports": machine_reports,
            "recovery_attempts": recovery_total,
        }
        graph.status = "done"
    graph.scheduling.update({"recovery_attempts": recovery_total, "mode": "sequential"})
    graph.updated_at = executor.clock_ms()
    executor._persist(graph)
    executor._record_graph_outcome(graph)
    return graph


__all__ = ["execute_planner"]
