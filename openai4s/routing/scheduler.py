"""Dependency-aware expert planning and isolated parallel DAG execution."""

from __future__ import annotations

import dataclasses
import hashlib
import json
import time
import uuid
from concurrent.futures import FIRST_COMPLETED, Future, ThreadPoolExecutor, wait
from pathlib import Path
from typing import Any, Mapping

from openai4s.routing.classifier import ExpertStep, RoutePlan
from openai4s.routing.executor import ExecutionGraph, RoutingExecutor
from openai4s.routing.registry import DECISION_MODEL, RoutingRegistry

FUSION_EXPERTS = frozenset({"paper-writer", "result-synthesizer"})
VALIDATION_EXPERT = "logic-validator"


def is_dag_plan(plan: RoutePlan) -> bool:
    scheduling = plan.gates_json.get("l2", {}).get("scheduling") or {}
    return scheduling.get("mode") == "dag" and len(plan.steps) > 1


def ensure_step_ids(steps: list[ExpertStep]) -> list[ExpertStep]:
    used: set[str] = set()
    result = []
    for index, step in enumerate(steps, start=1):
        step_id = step.step_id.strip() or f"step-{index}"
        if step_id in used:
            raise ValueError(f"duplicate expert step id: {step_id}")
        used.add(step_id)
        result.append(dataclasses.replace(step, step_id=step_id))
    return result


def dependency_errors(steps: list[ExpertStep]) -> list[str]:
    ids = [step.step_id for step in steps]
    known = set(ids)
    errors = []
    if len(known) != len(ids):
        errors.append("duplicate step ids")
    for step in steps:
        for dependency in step.depends_on:
            if dependency == step.step_id:
                errors.append(f"{step.step_id}: self dependency")
            elif dependency not in known:
                errors.append(f"{step.step_id}: unknown dependency {dependency}")
    remaining = {step.step_id: set(step.depends_on) & known for step in steps}
    resolved: set[str] = set()
    while remaining:
        ready = [step_id for step_id, deps in remaining.items() if deps <= resolved]
        if not ready:
            errors.append("dependency cycle: " + ", ".join(sorted(remaining)))
            break
        for step_id in ready:
            resolved.add(step_id)
            remaining.pop(step_id, None)
    return list(dict.fromkeys(errors))


def dag_shape(steps: list[ExpertStep]) -> dict[str, int]:
    if dependency_errors(steps):
        return {"steps": len(steps), "critical_path_steps": 0, "max_parallel_width": 0}
    remaining = {step.step_id: set(step.depends_on) for step in steps}
    resolved: set[str] = set()
    width = 0
    depth = 0
    while remaining:
        ready = sorted(
            step_id
            for step_id, dependencies in remaining.items()
            if dependencies <= resolved
        )
        width = max(width, len(ready))
        depth += 1
        resolved.update(ready)
        for step_id in ready:
            remaining.pop(step_id, None)
    return {
        "steps": len(steps),
        "critical_path_steps": depth,
        "max_parallel_width": width,
    }


def critical_path_order(
    steps: list[ExpertStep], durations: Mapping[str, float] | None = None
) -> list[ExpertStep]:
    durations = durations or {}
    children = {step.step_id: [] for step in steps}
    for step in steps:
        for dependency in step.depends_on:
            if dependency in children:
                children[dependency].append(step.step_id)
    ranks: dict[str, float] = {}

    def rank(step_id: str) -> float:
        if step_id not in ranks:
            duration = max(0.001, float(durations.get(step_id, 1.0)))
            ranks[step_id] = duration + max(
                (rank(child) for child in children.get(step_id, ())), default=0.0
            )
        return ranks[step_id]

    positions = {step.step_id: index for index, step in enumerate(steps)}
    return sorted(
        steps,
        key=lambda step: (-rank(step.step_id), positions[step.step_id]),
    )


def duration_estimates(
    executor: RoutingExecutor, steps: list[ExpertStep]
) -> dict[str, float]:
    reader = getattr(executor.store, "list_routing_observations", None)
    if not callable(reader):
        return {}
    totals: dict[str, list[float]] = {}
    for observation in reader(kind="outcome", policy="production", limit=10_000):
        for step in (observation.get("payload") or {}).get("steps") or []:
            duration = step.get("duration_ms")
            model = str(step.get("actual_model") or step.get("requested_model") or "")
            if model and isinstance(duration, (int, float)) and duration >= 0:
                totals.setdefault(model, []).append(float(duration) / 1000.0)
    estimates = {}
    for step in steps:
        values = totals.get(step.model) or []
        if values:
            estimates[step.step_id] = sum(values) / len(values)
    return estimates


def apply_dag_schedule(
    steps: list[ExpertStep],
    registry: RoutingRegistry,
    *,
    default_model: str,
) -> list[ExpertStep]:
    """Infer conservative dependencies and append explicit fusion/validation."""

    steps = ensure_step_ids(steps)
    scheduled: list[ExpertStep] = []
    analysis_ids: list[str] = []
    for step in steps:
        explicit = tuple(step.depends_on)
        if explicit:
            dependencies = explicit
        elif step.expert == "viz-expert":
            dependencies = tuple(analysis_ids)
        elif step.expert in FUSION_EXPERTS:
            dependencies = tuple(previous.step_id for previous in scheduled)
        else:
            dependencies = ()
        role = "fusion" if step.expert in FUSION_EXPERTS else step.role
        scheduled.append(dataclasses.replace(step, depends_on=dependencies, role=role))
        if step.expert in {"cohort-analyst", "vision-expert", "main-agent"}:
            analysis_ids.append(step.step_id)

    if not any(step.expert in FUSION_EXPERTS for step in scheduled):
        terminal = _terminal_step_ids(scheduled)
        scheduled.append(
            ExpertStep(
                "result-synthesizer",
                DECISION_MODEL,
                (),
                "fusion",
                (),
                "Fuse the dependency artifacts, reconcile disagreements, and state the evidence for each conclusion.",
                "result-fusion",
                tuple(terminal),
            )
        )

    fusion_index = next(
        index for index, step in enumerate(scheduled) if step.expert in FUSION_EXPERTS
    )
    fusion = scheduled[fusion_index]
    existing_evidence = next(
        (step for step in scheduled if step.expert == "evidence-steward"), None
    )
    evidence_id = existing_evidence.step_id if existing_evidence else "evidence-bundle"
    if existing_evidence is None:
        profile = registry.get_expert("evidence-steward")
        evidence = ExpertStep(
            "evidence-steward",
            default_model,
            profile.skill_names if profile is not None else (),
            "evidence",
            (),
            "Build analysis_manifest.json and claims.json from the exact source artifacts. No new analysis, unsupported claims, or uncited references.",
            evidence_id,
            tuple(fusion.depends_on),
        )
        scheduled.insert(fusion_index, evidence)
        fusion_index += 1
        fusion = scheduled[fusion_index]
    scheduled[fusion_index] = dataclasses.replace(
        fusion,
        depends_on=tuple(dict.fromkeys([*fusion.depends_on, evidence_id])),
    )

    existing_validation = next(
        (step for step in scheduled if step.expert == VALIDATION_EXPERT), None
    )
    if existing_validation is not None:
        scheduled = [
            dataclasses.replace(
                step,
                depends_on=tuple(
                    dependency
                    for dependency in step.depends_on
                    if dependency != existing_validation.step_id
                ),
            )
            for step in scheduled
            if step.expert != VALIDATION_EXPERT
        ]
    fusion_ids = [step.step_id for step in scheduled if step.expert in FUSION_EXPERTS]
    terminal = _terminal_step_ids(scheduled)
    evidence_step = next(step for step in scheduled if step.step_id == evidence_id)
    evidence_source_ids = tuple(evidence_step.depends_on)
    validation_dependencies = tuple(
        dict.fromkeys([*(terminal or fusion_ids), *evidence_source_ids, evidence_id])
    )
    if existing_validation is None:
        existing_validation = ExpertStep(
            VALIDATION_EXPERT,
            DECISION_MODEL,
            (),
            "validation",
            (),
            "Check cross-artifact numerical, temporal, citation, and conclusion consistency. Write validation_report.json listing every check, inconsistency, severity, and source version_id; do not hide contradictions.",
            "logic-validation",
        )
    scheduled.append(
        dataclasses.replace(
            existing_validation,
            role="validation",
            depends_on=validation_dependencies,
        )
    )
    fusion_step = scheduled[fusion_index]
    if fusion_step.expert == "paper-writer":
        for round_index in (1, 2):
            previous_validation = scheduled[-1]
            repair = ExpertStep(
                "paper-writer",
                fusion_step.model,
                fusion_step.skill_names,
                "repair",
                fusion_step.supporting_model_ids,
                "Repair only statements that failed the deterministic evidence report; preserve valid text, tables, figures, and citations. Do not add new claims or rewrite freely.",
                f"paper-repair-{round_index}",
                tuple(
                    dict.fromkeys(
                        [
                            previous_validation.step_id,
                            fusion_step.step_id,
                            evidence_id,
                            *evidence_source_ids,
                        ]
                    )
                ),
            )
            scheduled.append(repair)
            scheduled.append(
                dataclasses.replace(
                    previous_validation,
                    step_id=f"logic-validation-{round_index + 1}",
                    depends_on=tuple(
                        dict.fromkeys([repair.step_id, *validation_dependencies])
                    ),
                )
            )
    return scheduled


def _required_output_error(step: ExpertStep, records: list[dict[str, Any]]) -> str:
    filenames = {str(record.get("filename") or "").casefold() for record in records}
    if step.output_artifacts:
        missing = sorted(
            name for name in step.output_artifacts if name.casefold() not in filenames
        )
        return "required output is missing: " + ", ".join(missing) if missing else ""
    if step.role == "evidence":
        required = {"analysis_manifest.json", "claims.json"}
        missing = sorted(required - filenames)
        return "evidence bundle is missing: " + ", ".join(missing) if missing else ""
    if step.expert == "paper-writer" and not any(
        filename.endswith(".docx") for filename in filenames
    ):
        return "paper writing did not produce a DOCX manuscript"
    if step.role == "validation" and "validation_report.json" not in filenames:
        return "validation did not produce validation_report.json"
    return ""


def classify_failure(
    result: Mapping[str, Any] | None = None, error: BaseException | None = None
) -> str:
    result = result or {}
    code = str(
        result.get("code")
        or result.get("error_code")
        or result.get("stop_reason")
        or ""
    )
    if code:
        return {
            "no_progress": "no_progress",
            "cancelled": "cancelled",
            "permission_denied": "permission_denied",
        }.get(code, "execution_failed")
    if isinstance(error, TimeoutError):
        return "timeout"
    if isinstance(error, PermissionError):
        return "permission_denied"
    if isinstance(error, FileNotFoundError):
        return "missing_artifact"
    if isinstance(error, (ValueError, KeyError)):
        return "invalid_contract"
    if isinstance(error, RuntimeError) and "required" in str(error).casefold():
        return "output_contract"
    return "execution_error" if error is not None else ""


def _terminal_step_ids(steps: list[ExpertStep]) -> list[str]:
    depended = {dependency for step in steps for dependency in step.depends_on}
    return [step.step_id for step in steps if step.step_id not in depended]


@dataclasses.dataclass
class _StepOutcome:
    step: ExpertStep
    step_index: int
    frame_id: str
    records: list[dict[str, Any]]
    duration_ms: float
    error: Exception | None = None
    actual_model: str = ""
    fallback: bool = False
    execution: dict[str, Any] = dataclasses.field(default_factory=dict)
    failure_kind: str = ""
    cache_hit: bool = False


def _canonicalise_validation(
    executor: RoutingExecutor,
    outcome: _StepOutcome,
    machine_report: Mapping[str, Any],
    project_id: str,
) -> str:
    from openai4s.routing.evidence import canonical_validation_report

    raw = next(
        record
        for record in outcome.records
        if str(record.get("filename") or "").casefold() == "validation_report.json"
    )
    raw_version = str(raw["version_id"])
    metadata = executor.store.version_meta(raw_version) or {}
    snapshot = str(metadata.get("snapshot_path") or "")
    if snapshot and Path(snapshot).is_file():
        raw_bytes = Path(snapshot).read_bytes()
    else:
        resolved = executor.store.resolve_artifact_path(raw_version)
        if not resolved:
            raise FileNotFoundError(raw_version)
        raw_bytes = Path(resolved).read_bytes()
    semantic = json.loads(raw_bytes.decode("utf-8"))
    if not isinstance(semantic, Mapping):
        raise ValueError("semantic validation report must be a JSON object")
    report = canonical_validation_report(machine_report, semantic)
    report["raw_semantic_report_version_id"] = raw_version
    report["semantic_model"] = outcome.actual_model or outcome.step.model
    payload = json.dumps(report, ensure_ascii=False, indent=2).encode("utf-8")
    snapshots = executor.store.db_path.parent / "artifact-versions"
    snapshots.mkdir(parents=True, exist_ok=True)
    path = snapshots / f"host-validation-{uuid.uuid4().hex}.json"
    path.write_bytes(payload)
    record = executor.store.record_cell_artifact(
        path=str(path),
        filename="validation_report.json",
        content_type="application/json",
        size_bytes=len(payload),
        checksum=hashlib.sha256(payload).hexdigest(),
        producing_cell_id=None,
        frame_id=outcome.frame_id,
        root_frame_id=outcome.frame_id,
        project_id=project_id,
        snapshot_path=str(path),
    )
    record["host_canonical"] = True
    record["raw_semantic_report_version_id"] = raw_version
    outcome.records = [
        existing
        for existing in outcome.records
        if str(existing.get("filename") or "").casefold() != "validation_report.json"
    ] + [record]
    return str(record["version_id"])


def execute_dag(
    executor: RoutingExecutor,
    plan: RoutePlan,
    frame_id: str,
    project_id: str,
    *,
    plan_mode: bool = False,
    task_mode: str | None = None,
    max_workers: int = 4,
    event_sink: Any = None,
) -> ExecutionGraph:
    if max_workers < 1:
        raise ValueError("max_workers must be positive")
    frame_id = frame_id or f"routing-{uuid.uuid4().hex[:12]}"
    steps = ensure_step_ids(plan.steps)
    graph = ExecutionGraph.from_plan(plan, frame_id)
    graph.created_at = graph.updated_at = executor.clock_ms()
    graph.scheduling = {
        **dag_shape(steps),
        "mode": "dag",
        "priority": "critical_path",
        "configured_max_workers": max_workers,
        "resource_limits": executor.resource_limits,
        "isolated_step_sessions": True,
    }
    errors = dependency_errors(steps)
    if errors:
        graph.status = "failed"
        graph.validation = {"structural_passed": False, "dependency_errors": errors}
        for index in range(1, len(steps) + 1):
            executor._skip_step(graph, index)
        executor._persist(graph)
        return graph

    ordered_steps = critical_path_order(steps, duration_estimates(executor, steps))
    graph.scheduling["critical_path_order"] = [step.step_id for step in ordered_steps]
    executor._persist(graph)
    step_indices = {step.step_id: index for index, step in enumerate(steps, 1)}
    states = {step.step_id: "pending" for step in steps}
    produced = {step.step_id: [] for step in steps}
    prepared_inputs = {step.step_id: [] for step in steps}
    missing_inputs: dict[str, list[str]] = {}
    materialisation_errors: dict[str, str] = {}
    machine_reports: dict[str, dict[str, Any]] = {}
    futures: dict[
        Future[_StepOutcome], tuple[ExpertStep, tuple[tuple[str, int], ...]]
    ] = {}
    active_resources: dict[str, int] = {}
    max_observed = 0
    started = time.perf_counter()

    def persist() -> None:
        graph.updated_at = executor.clock_ms()
        executor._persist(graph)

    def notify(event: Mapping[str, Any]) -> None:
        if event_sink is not None:
            event_sink(event)

    notify({"type": "plan", "step_count": len(steps), "steps": steps})

    def set_running(step: ExpertStep, step_frame_id: str) -> None:
        index = step_indices[step.step_id]
        expert_node = graph.node(executor._step_node_id(graph, "expert", index))
        expert_node["execution_frame_id"] = step_frame_id
        expert_node["depends_on"] = list(step.depends_on)
        for node_id in executor._step_node_ids(graph, index):
            graph.set_status(node_id, "running")
        graph.set_status(
            str(expert_node["id"]), "running", f"Executing {step.role} expert step"
        )
        states[step.step_id] = "running"
        graph.status = "running"
        persist()
        notify(
            {
                "type": "step_started",
                "step": step,
                "step_index": index,
                "frame_id": step_frame_id,
            }
        )

    def finish(outcome: _StepOutcome) -> None:
        step = outcome.step
        index = outcome.step_index
        canonical_version = ""
        if not outcome.error and step.role == "validation":
            try:
                canonical_version = _canonicalise_validation(
                    executor,
                    outcome,
                    machine_reports[step.step_id],
                    project_id,
                )
            except Exception as error:  # noqa: BLE001 - invalid reports fail honestly
                outcome.error = error
        if outcome.error and not outcome.failure_kind:
            outcome.failure_kind = classify_failure(error=outcome.error)
        node_ids = executor._step_node_ids(graph, index)
        expert_id = executor._step_node_id(graph, "expert", index)
        artifact_id = executor._step_node_id(graph, "artifact", index)
        status = "failed" if outcome.error else "done"
        for node_id in node_ids:
            graph.set_status(node_id, status)
        detail = (
            f"{type(outcome.error).__name__} during expert execution"
            if outcome.error
            else f"Completed with model {outcome.actual_model or step.model}"
        )
        expert_node = graph.node(expert_id)
        expert_node.update(outcome.execution)
        if outcome.failure_kind:
            expert_node["failure_kind"] = outcome.failure_kind
        if outcome.cache_hit:
            expert_node["cache_hit"] = True
        if outcome.fallback:
            for node in graph.nodes:
                if (
                    node.get("kind") == "model"
                    and node.get("step_index") == index
                    and node.get("model_id") == step.model
                ):
                    graph.set_status(
                        str(node["id"]),
                        "failed",
                        "The decision model ended with no_progress; k3 fallback was used",
                    )
            fallback_id = f"model:{outcome.actual_model}:fallback:{index}"
            graph.nodes.append(
                {
                    "id": fallback_id,
                    "kind": "model",
                    "label": outcome.actual_model,
                    "status": "done",
                    "detail": "Fallback after decision-model no_progress",
                    "model_id": outcome.actual_model,
                    "step_index": index,
                }
            )
            graph.statuses[fallback_id] = "done"
            graph.edges.append(
                {"from": expert_id, "to": fallback_id, "label": "fallback"}
            )
            expert_node["requested_model"] = step.model
            expert_node["actual_model"] = outcome.actual_model
            if not outcome.error:
                detail = f"Completed with model {outcome.actual_model} after {step.model} no_progress"
        graph.set_status(expert_id, status, detail)
        expert_node["duration_ms"] = outcome.duration_ms
        expert_node["execution_frame_id"] = outcome.frame_id
        if outcome.records:
            executor._attach_artifacts(
                graph,
                step,
                index,
                outcome.records,
                actual_model=outcome.actual_model or step.model,
            )
            if canonical_version:
                for node in graph.nodes:
                    if node.get("version_id") == canonical_version:
                        node["authority"] = "host_deterministic+model_semantic"
                        node["detail"] = (
                            "Host-canonical report; deterministic model duplicates are suppressed"
                        )
            produced[step.step_id] = list(
                dict.fromkeys(str(record["version_id"]) for record in outcome.records)
            )
        elif outcome.error:
            graph.set_status(
                artifact_id, "failed", "Step produced no confirmed outputs"
            )
        states[step.step_id] = status
        persist()
        notify(
            {
                "type": "step_finished",
                "step": step,
                "step_index": index,
                "status": status,
                "artifact_count": len(outcome.records),
                "actual_model": outcome.actual_model or step.model,
                "fallback": outcome.fallback,
                "artifacts": [
                    node
                    for node in graph.nodes
                    if node.get("kind") == "artifact"
                    and node.get("step_index") == index
                    and node.get("status") == "done"
                ],
            }
        )

    def fail_without_execution(step: ExpertStep, missing: list[str]) -> None:
        index = step_indices[step.step_id]
        missing_inputs[step.step_id] = missing
        for node_id in executor._step_node_ids(graph, index):
            graph.set_status(node_id, "failed")
        graph.set_status(
            executor._step_node_id(graph, "expert", index),
            "failed",
            "Dependency steps produced no confirmed Artifact versions: "
            + ", ".join(missing),
        )
        graph.set_status(
            executor._step_node_id(graph, "artifact", index),
            "failed",
            "Fusion or validation refused missing dependency artifacts",
        )
        states[step.step_id] = "failed"
        persist()

    def prepare_inputs(step: ExpertStep, step_frame_id: str) -> bool:
        index = step_indices[step.step_id]
        local_versions = []
        version_map = {}
        try:
            for dependency in step.depends_on:
                for source_version in produced[dependency]:
                    brought = executor._materialise_dependency(
                        step_frame_id, project_id, source_version
                    )
                    local_version = str(brought["version_id"])
                    local_versions.append(local_version)
                    version_map[source_version] = local_version
        except (
            Exception
        ) as error:  # noqa: BLE001 - branch records a preparation failure
            materialisation_errors[step.step_id] = type(error).__name__
            for node_id in executor._step_node_ids(graph, index):
                graph.set_status(node_id, "failed")
            graph.set_status(
                executor._step_node_id(graph, "expert", index),
                "failed",
                f"{type(error).__name__} while materialising dependency artifacts",
            )
            graph.set_status(
                executor._step_node_id(graph, "artifact", index),
                "failed",
                "Dependency materialisation failed before model execution",
            )
            states[step.step_id] = "failed"
            persist()
            return False
        prepared_inputs[step.step_id] = list(dict.fromkeys(local_versions))
        expert_node = graph.node(executor._step_node_id(graph, "expert", index))
        expert_node["materialised_inputs"] = version_map
        persist()
        return True

    def run_step(step: ExpertStep, step_frame_id: str) -> _StepOutcome:
        index = step_indices[step.step_id]
        before = executor._artifact_heads(step_frame_id)
        records: list[dict[str, Any]] = []
        step_started = time.perf_counter()
        failure: Exception | None = None
        actual_model = step.model
        fallback = False
        execution = executor._actual_execution({}, step)
        cached = executor._cache_get(plan, step, produced)
        if cached is not None:
            try:
                materialised = []
                for record in cached:
                    version_id = str(record.get("version_id") or "")
                    if not version_id:
                        raise ValueError("cached Artifact record has no version_id")
                    local = executor._materialise_dependency(
                        step_frame_id, project_id, version_id
                    )
                    materialised.append(
                        {
                            **record,
                            **local,
                            "version_id": str(local["version_id"]),
                        }
                    )
            except Exception as error:
                return _StepOutcome(
                    step,
                    index,
                    step_frame_id,
                    [],
                    (time.perf_counter() - step_started) * 1000,
                    error,
                    execution=execution,
                    failure_kind="cache_materialisation",
                )
            return _StepOutcome(
                step,
                index,
                step_frame_id,
                materialised,
                (time.perf_counter() - step_started) * 1000,
                execution=execution,
                cache_hit=True,
            )
        result: Mapping[str, Any] | None = None
        try:
            prompt = executor._step_prompt(plan, step, prepared_inputs[step.step_id])
            if step.role in {"validation", "repair"} and machine_reports:
                machine_report = machine_reports.get(step.step_id)
                if machine_report is None:
                    machine_report = list(machine_reports.values())[-1]
                prompt += (
                    "\n\nDeterministic host evidence report (authoritative for these "
                    "checks; do not alter or invent outcomes):\n"
                    + json.dumps(machine_report, ensure_ascii=False, default=str)
                )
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
            actual_model = str(execution["actual_model"])
            fallback = bool(result.get("routing_fallback"))
            records = executor._artifact_records(result, step_frame_id, before)
            status = str(result.get("status") or "completed")
            if status not in {"completed", "done", "success"}:
                raise RuntimeError(f"expert step ended with status {status}")
            required_error = _required_output_error(step, records)
            if required_error:
                raise RuntimeError(required_error)
            executor._cache_put(plan, step, produced, records)
        except Exception as error:  # noqa: BLE001 - outcome records the failed branch
            failure = error
            known = [str(record["version_id"]) for record in records]
            records.extend(executor._new_artifact_records(step_frame_id, before, known))
            records = executor._hydrate_artifacts(records)
        return _StepOutcome(
            step,
            index,
            step_frame_id,
            records,
            (time.perf_counter() - step_started) * 1000,
            failure,
            actual_model,
            fallback,
            execution,
            classify_failure(result, failure),
        )

    with ThreadPoolExecutor(max_workers=max_workers) as pool:
        while (
            not all(state in {"done", "failed", "skipped"} for state in states.values())
            or futures
        ):
            for step in ordered_steps:
                state = states[step.step_id]
                if state != "pending":
                    continue
                dependencies = [states[dependency] for dependency in step.depends_on]
                if any(status in {"failed", "skipped"} for status in dependencies):
                    executor._skip_step(graph, step_indices[step.step_id])
                    states[step.step_id] = "skipped"
                    persist()
                    continue
                if not all(status == "done" for status in dependencies):
                    continue
                if step.role == "repair" and machine_reports:
                    latest_report = list(machine_reports.values())[-1]
                    if latest_report.get("passed") is True:
                        executor._skip_step(graph, step_indices[step.step_id])
                        graph.set_status(
                            executor._step_node_id(
                                graph, "expert", step_indices[step.step_id]
                            ),
                            "skipped",
                            "Skipped because the latest deterministic evidence checks passed",
                        )
                        states[step.step_id] = "skipped"
                        persist()
                        continue
                missing = [
                    dependency
                    for dependency in step.depends_on
                    if not produced[dependency]
                ]
                if (
                    step.role in {"evidence", "fusion", "repair", "validation"}
                    and missing
                ):
                    fail_without_execution(step, missing)
                    continue
                if len(futures) >= max_workers:
                    continue
                constraints = executor._resource_constraints(step)
                if any(
                    active_resources.get(key, 0) >= limit for key, limit in constraints
                ):
                    continue
                if step.role == "validation":
                    from openai4s.routing.evidence import evaluate_graph_evidence

                    try:
                        machine_reports[step.step_id] = evaluate_graph_evidence(
                            executor.store, graph
                        )
                    except (
                        Exception
                    ) as error:  # noqa: BLE001 - failed evidence remains visible
                        machine_reports[step.step_id] = {
                            "passed": False,
                            "checks": [],
                            "failure_count": 1,
                            "error_type": type(error).__name__,
                        }
                new_frame = getattr(executor.store, "new_frame", None)
                step_frame_id = (
                    str(
                        new_frame(
                            kind="routing_step",
                            project_id=project_id,
                            name=f"{plan.task[:60]} · {step.step_id}",
                            model=step.model,
                            status="ready",
                        )
                    )
                    if callable(new_frame)
                    else frame_id
                )
                set_running(step, step_frame_id)
                if not prepare_inputs(step, step_frame_id):
                    continue
                future = pool.submit(run_step, step, step_frame_id)
                futures[future] = (step, constraints)
                for key, _limit in constraints:
                    active_resources[key] = active_resources.get(key, 0) + 1
                max_observed = max(max_observed, len(futures))
            if futures:
                completed, _ = wait(tuple(futures), return_when=FIRST_COMPLETED)
                for future in completed:
                    _step, constraints = futures.pop(future)
                    for key, _limit in constraints:
                        active_resources[key] = max(0, active_resources.get(key, 0) - 1)
                    finish(future.result())
                continue
            if not all(
                state in {"done", "failed", "skipped"} for state in states.values()
            ):
                raise RuntimeError("DAG scheduler stalled with no runnable expert step")

    validation_steps = [step for step in steps if step.role == "validation"]
    semantic_artifacts = [
        version for step in validation_steps for version in produced[step.step_id]
    ]
    fusion_steps = [step for step in steps if step.role in {"fusion", "repair"}]
    fusion_inputs_confirmed = all(
        (
            states[step.step_id] == "skipped"
            and step.role == "repair"
            and bool(machine_reports)
            and list(machine_reports.values())[-1].get("passed") is True
        )
        or all(produced[dependency] for dependency in step.depends_on)
        for step in fusion_steps
    )
    machine_passed = bool(machine_reports) and (
        list(machine_reports.values())[-1].get("passed") is True
    )
    structural_passed = (
        not errors
        and not missing_inputs
        and not materialisation_errors
        and machine_passed
        and fusion_inputs_confirmed
        and not any(
            step.required and states[step.step_id] == "failed" for step in steps
        )
        and bool(semantic_artifacts)
    )
    graph.validation = {
        "structural_passed": structural_passed,
        "dependency_errors": errors,
        "missing_dependency_artifacts": missing_inputs,
        "dependency_materialisation_errors": materialisation_errors,
        "failed_steps": sorted(
            step_id for step_id, state in states.items() if state == "failed"
        ),
        "skipped_steps": sorted(
            step_id for step_id, state in states.items() if state == "skipped"
        ),
        "fusion_inputs_confirmed": fusion_inputs_confirmed,
        "semantic_artifact_confirmed": bool(semantic_artifacts),
        "semantic_artifact_ids": semantic_artifacts,
        "machine_passed": machine_passed,
        "machine_reports": machine_reports,
        "note": "A confirmed validator Artifact proves that validation ran; its contents, not graph.status, state any contradictions. Machine reports are authoritative for deterministic checks.",
    }
    graph.scheduling.update(
        {
            "max_parallel_observed": max_observed,
            "elapsed_ms": (time.perf_counter() - started) * 1000,
        }
    )
    graph.status = "done" if structural_passed else "failed"
    persist()
    return graph


__all__ = [
    "FUSION_EXPERTS",
    "VALIDATION_EXPERT",
    "apply_dag_schedule",
    "classify_failure",
    "critical_path_order",
    "dag_shape",
    "dependency_errors",
    "duration_estimates",
    "ensure_step_ids",
    "execute_dag",
    "is_dag_plan",
]
