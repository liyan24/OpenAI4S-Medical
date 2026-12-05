from __future__ import annotations

import pytest

from harness.evals import task_scheduling as ev

pytestmark = pytest.mark.stubbed_backend


def test_versioned_workloads_have_expected_critical_paths():
    cases = {case["id"]: case for case in ev.load_cases()}

    assert len(cases) == 6
    assert ev._critical_duration(cases["parallel-literature"]) == 240
    assert ev._critical_duration(cases["clinical-mixed"]) == 400
    assert ev._critical_duration(cases["wide-literature"]) == 220
    assert ev._critical_duration(cases["pure-chain"]) == 340


def test_real_scheduler_benchmark_measures_speedup_and_structural_faults():
    report = ev.run_scheduling_evaluation(
        ev.load_cases(), repeats=1, duration_scale=1.0
    )

    timing = {row["case_id"]: row for row in report["timing"]}
    assert report["summary"]["all_timing_runs_successful"] is True
    assert timing["parallel-literature"]["theoretical_speedup"] == 1.5
    assert timing["parallel-literature"]["dag_max_parallel_observed"] == 2
    assert timing["parallel-literature"]["speedup"] > 0
    assert timing["wide-literature"]["dag_max_parallel_observed"] == 4
    assert timing["wide-literature"]["isolated_step_sessions"] is True
    assert timing["pure-chain"]["theoretical_speedup"] == 1.0
    assert timing["pure-chain"]["dag_max_parallel_observed"] == 1
    assert report["summary"]["sequential_fault_detection_rate"] == 0.0
    assert report["summary"]["dag_fault_detection_rate"] == 1.0
    assert report["summary"]["cyclic_dag_model_calls"] == 0
    missing = next(
        row for row in report["faults"] if row["case_id"] == "missing-evidence"
    )
    assert missing["dag_validation"]["fusion_inputs_confirmed"] is False
