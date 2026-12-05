"""Measure sequential versus isolated DAG scheduling without live model calls.

Timed workloads execute the real sequential and DAG RoutingExecutors with
controlled task durations. Fault workloads measure structural refusal only;
no semantic model-quality claim is made.
"""

from __future__ import annotations

import argparse
import hashlib
import io
import json
import math
import zipfile
import random
import tempfile
import threading
import time
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Mapping, Sequence

from openai4s.routing.classifier import ExpertStep, RoutePlan
from openai4s.routing.executor import RoutingExecutor
from openai4s.store import Store

CASES_PATH = Path(__file__).with_name("task_scheduling_cases.json")
SCHEMA_VERSION = 1


def load_cases(path: str | Path = CASES_PATH) -> list[dict[str, Any]]:
    payload = json.loads(Path(path).read_text("utf-8"))
    if payload.get("schema_version") != SCHEMA_VERSION:
        raise ValueError("unsupported scheduling case schema")
    cases = payload.get("cases")
    if not isinstance(cases, list) or not cases:
        raise ValueError("scheduling cases must be a non-empty list")
    ids = set()
    for case in cases:
        if case["id"] in ids:
            raise ValueError(f"duplicate scheduling case id: {case['id']}")
        ids.add(case["id"])
        if case["kind"] not in {"timing", "fault"}:
            raise ValueError(f"unknown scheduling case kind: {case['kind']}")
        step_ids = {step["step_id"] for step in case["steps"]}
        for step in case["steps"]:
            if step["duration_ms"] < 0:
                raise ValueError("step durations cannot be negative")
            if not set(step["depends_on"]) <= step_ids:
                raise ValueError(f"case {case['id']} has an unknown dependency")
    return cases


def _plan(case: Mapping[str, Any], mode: str) -> RoutePlan:
    steps = [
        ExpertStep(
            str(step["expert"]),
            str(step["model"]),
            (),
            str(step["role"]),
            (),
            str(step["step_id"]),
            str(step["step_id"]),
            tuple(str(item) for item in step["depends_on"]),
        )
        for step in case["steps"]
    ]
    if mode == "dag":
        from openai4s.routing.registry import RoutingRegistry
        from openai4s.routing.scheduler import apply_dag_schedule

        steps = apply_dag_schedule(
            steps, RoutingRegistry(environ={}), default_model="k3"
        )
    return RoutePlan(
        str(case["description"]),
        "data_analysis",
        steps[0].expert,
        steps[0].model,
        [],
        "Controlled scheduling evaluation",
        {"l2": {"scheduling": {"mode": mode}}, "l3": {"whitelist": True}},
        steps,
    )


def _critical_duration(case: Mapping[str, Any]) -> float:
    steps = {step["step_id"]: step for step in case["steps"]}
    memo: dict[str, float] = {}
    visiting: set[str] = set()

    def finish(step_id: str) -> float:
        if step_id in memo:
            return memo[step_id]
        if step_id in visiting:
            return 0.0
        visiting.add(step_id)
        step = steps[step_id]
        value = float(step["duration_ms"]) + max(
            (finish(dependency) for dependency in step["depends_on"]),
            default=0.0,
        )
        visiting.remove(step_id)
        memo[step_id] = value
        return value

    return max((finish(step_id) for step_id in steps), default=0.0)


class _Skills:
    @contextmanager
    def temporary_allowed_skills(self, allowed):
        yield


class _Dispatcher:
    def __init__(self, frame_id):
        self.frame_id = frame_id
        self._skill_service = _Skills()

    def __call__(self, method, args):
        assert method == "materialise_artifact"
        return {"version_id": f"{self.frame_id}:local:{args[0]['version_id']}"}


def _minimal_docx(text: str) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr(
            "word/document.xml",
            '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:body><w:p><w:r><w:t>'
            + text
            + "</w:t></w:r></w:p></w:body></w:document>",
        )
    return buffer.getvalue()


class _Runner:
    def __init__(self, store: Store, case: Mapping[str, Any], duration_scale: float):
        self.store = store
        self.steps = {step["step_id"]: step for step in case["steps"]}
        self.duration_scale = duration_scale
        self.states = {}
        self.lock = threading.Lock()
        self.active = 0
        self.max_active = 0
        self.calls = []

    def _state(self, frame_id, project_id):
        with self.lock:
            if frame_id not in self.states:
                self.states[frame_id] = SimpleNamespace(
                    dispatcher=_Dispatcher(frame_id)
                )
            return self.states[frame_id]

    def _ensure_runtime(self, state):
        return None

    def _record(self, frame_id, objective, filename, payload):
        digest = hashlib.sha256(
            frame_id.encode() + objective.encode() + payload
        ).hexdigest()[:16]
        path = self.store.db_path.parent / f"{digest}-{Path(filename).name}"
        path.write_bytes(payload)
        record = self.store.record_cell_artifact(
            path=str(path),
            filename=filename,
            content_type="application/octet-stream",
            size_bytes=len(payload),
            checksum=hashlib.sha256(payload).hexdigest(),
            producing_cell_id=None,
            frame_id=frame_id,
            root_frame_id=frame_id,
            project_id="default",
            snapshot_path=str(path),
        )
        return {
            "version_id": record["version_id"],
            "filename": filename,
        }

    def run_message(self, frame_id, project_id, text, **kwargs):
        objective = next(
            line.split(": ", 1)[1]
            for line in text.splitlines()
            if line.startswith("Step objective: ")
        )
        step = self.steps.get(
            objective, {"duration_ms": 0, "artifact": True}
        )
        with self.lock:
            self.active += 1
            self.max_active = max(self.max_active, self.active)
            self.calls.append(objective)
        try:
            time.sleep(float(step["duration_ms"]) * self.duration_scale / 1000)
            if not step["artifact"]:
                return {"status": "completed"}
            if "Routing role: evidence-steward" in text:
                source = f"{next(iter(self.steps))}.csv"
                manifest = {
                    "schema_version": 1,
                    "sources": [{"filename": source}],
                    "analysis": {"parameters": {}},
                    "figures": [],
                    "limitations": ["synthetic scheduler workload"],
                }
                claims = {
                    "claims": [
                        {
                            "claim_id": "rows",
                            "text": "来源记录数为 1。",
                            "value": 1,
                            "evidence": {
                                "filename": source,
                                "operator": "row_count",
                            },
                        }
                    ]
                }
                artifacts = [
                    self._record(
                        frame_id,
                        objective,
                        "analysis_manifest.json",
                        json.dumps(manifest).encode("utf-8"),
                    ),
                    self._record(
                        frame_id,
                        objective,
                        "claims.json",
                        json.dumps(claims).encode("utf-8"),
                    ),
                ]
            elif (
                "Routing role: paper-writer" in text
                or "Routing role: result-synthesizer" in text
            ):
                artifacts = [
                    self._record(
                        frame_id,
                        objective,
                        "paper.docx",
                        _minimal_docx("来源记录数为 1。"),
                    )
                ]
            elif "Routing role: logic-validator" in text:
                artifacts = [
                    self._record(
                        frame_id,
                        objective,
                        "validation_report.json",
                        b'{"status":"checked"}',
                    )
                ]
            else:
                artifacts = [
                    self._record(
                        frame_id,
                        objective,
                        f"{objective}.csv",
                        b"x\n1\n",
                    )
                ]
            return {"status": "completed", "artifacts": artifacts}
        finally:
            with self.lock:
                self.active -= 1


def _run_variant(
    case: Mapping[str, Any], mode: str, *, duration_scale: float, max_workers: int
) -> dict[str, Any]:
    with tempfile.TemporaryDirectory(prefix="routing-scheduling-eval-") as directory:
        store = Store(Path(directory) / "evaluation.db")
        try:
            runner = _Runner(store, case, duration_scale)
            root = store.new_frame(
                kind="turn",
                project_id="default",
                name=f"Scheduling evaluation {case['id']}",
                model="k3",
            )
            started = time.perf_counter()
            graph = RoutingExecutor(
                runner=runner, store=store, max_workers=max_workers
            ).execute(_plan(case, mode), root)
            elapsed = (time.perf_counter() - started) * 1000
            return {
                "mode": mode,
                "status": graph.status,
                "elapsed_ms": elapsed,
                "model_steps": len(runner.calls),
                "max_parallel_observed": runner.max_active,
                "validation": graph.validation,
                "execution_frame_ids": [
                    node.get("execution_frame_id")
                    for node in graph.nodes
                    if node["kind"] == "expert"
                ],
            }
        finally:
            store.close()


def _mean(values: Sequence[float]) -> float:
    return sum(values) / len(values)


def run_scheduling_evaluation(
    cases: Sequence[Mapping[str, Any]],
    *,
    repeats: int = 5,
    max_workers: int = 4,
    duration_scale: float = 1.0,
    seed: int = 20261129,
) -> dict[str, Any]:
    if repeats < 1 or not 0 < duration_scale <= 1:
        raise ValueError("repeats must be positive and duration_scale must be in (0, 1]")
    rng = random.Random(seed)
    timing = []
    faults = []
    for case in cases:
        if case["kind"] == "fault":
            sequential = _run_variant(
                case, "sequential", duration_scale=duration_scale, max_workers=max_workers
            )
            dag = _run_variant(
                case, "dag", duration_scale=duration_scale, max_workers=max_workers
            )
            faults.append(
                {
                    "case_id": case["id"],
                    "sequential_status": sequential["status"],
                    "dag_status": dag["status"],
                    "sequential_model_steps": sequential["model_steps"],
                    "dag_model_steps": dag["model_steps"],
                    "sequential_detected": sequential["status"] == "failed",
                    "dag_detected": dag["status"] == "failed",
                    "dag_validation": dag["validation"],
                }
            )
            continue
        # Warm the lazy Artifact URL import in both paths before measuring.
        for mode in ("sequential", "dag"):
            _run_variant(
                case, mode, duration_scale=duration_scale, max_workers=max_workers
            )
        rows = []
        for _ in range(repeats):
            modes = ["sequential", "dag"]
            rng.shuffle(modes)
            outcome = {"sequential": None, "dag": None}
            for mode in modes:
                outcome[mode] = _run_variant(
                    case, mode, duration_scale=duration_scale, max_workers=max_workers
                )
            rows.append(outcome)
        sequential_times = [row["sequential"]["elapsed_ms"] for row in rows]
        dag_times = [row["dag"]["elapsed_ms"] for row in rows]
        sequential_mean = _mean(sequential_times)
        dag_mean = _mean(dag_times)
        theoretical = (
            sum(float(step["duration_ms"]) for step in case["steps"])
            / _critical_duration(case)
        )
        timing.append(
            {
                "case_id": case["id"],
                "repeats": repeats,
                "sequential_mean_ms": sequential_mean,
                "dag_mean_ms": dag_mean,
                "sequential_min_ms": min(sequential_times),
                "dag_min_ms": min(dag_times),
                "speedup": sequential_mean / dag_mean,
                "latency_reduction": 1 - dag_mean / sequential_mean,
                "theoretical_speedup": theoretical,
                "sequential_success": all(
                    row["sequential"]["status"] == "done" for row in rows
                ),
                "dag_success": all(row["dag"]["status"] == "done" for row in rows),
                "dag_max_parallel_observed": max(
                    row["dag"]["max_parallel_observed"] for row in rows
                ),
                "isolated_step_sessions": all(
                    len(set(row["dag"]["execution_frame_ids"]))
                    == len(row["dag"]["execution_frame_ids"])
                    and all(row["dag"]["execution_frame_ids"])
                    for row in rows
                ),
                "raw": rows,
            }
        )
    speedups = [row["speedup"] for row in timing]
    return {
        "schema_version": SCHEMA_VERSION,
        "mode": "controlled_scheduler_execution",
        "repeats": repeats,
        "duration_scale": duration_scale,
        "max_workers": max_workers,
        "case_count": len(cases),
        "timing": timing,
        "faults": faults,
        "summary": {
            "timing_cases": len(timing),
            "fault_cases": len(faults),
            "geometric_mean_speedup": math.exp(_mean([math.log(value) for value in speedups])) if speedups else None,
            "mean_latency_reduction": _mean([row["latency_reduction"] for row in timing]) if timing else None,
            "all_timing_runs_successful": all(
                row["sequential_success"] and row["dag_success"] for row in timing
            ),
            "sequential_fault_detection_rate": _mean([float(row["sequential_detected"]) for row in faults]) if faults else None,
            "dag_fault_detection_rate": _mean([float(row["dag_detected"]) for row in faults]) if faults else None,
            "cyclic_dag_model_calls": next(
                (row["dag_model_steps"] for row in faults if row["case_id"] == "cyclic-dependency"),
                None,
            ),
        },
        "limitations": [
            "Durations are controlled engineering workloads, not provider latency estimates.",
            "Structural fault detection does not measure semantic contradiction detection by a live model.",
            "Timing comparisons include real graph persistence and isolated session creation overhead.",
        ],
    }


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cases", type=Path, default=CASES_PATH)
    parser.add_argument("--repeat", type=int, default=5)
    parser.add_argument("--max-workers", type=int, default=4)
    parser.add_argument("--duration-scale", type=float, default=1.0)
    parser.add_argument("--seed", type=int, default=20261129)
    parser.add_argument("--output", type=Path, default=Path("task-scheduling-report.json"))
    args = parser.parse_args(argv)
    try:
        report = run_scheduling_evaluation(
            load_cases(args.cases),
            repeats=args.repeat,
            max_workers=args.max_workers,
            duration_scale=args.duration_scale,
            seed=args.seed,
        )
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(
            json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
        print(json.dumps(report["summary"], ensure_ascii=False, indent=2))
        return 0
    except (OSError, ValueError) as error:
        parser.error(str(error))
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
