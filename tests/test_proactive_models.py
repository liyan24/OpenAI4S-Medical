import math
import re

import pytest

from openai4s.config import ProactiveConfig
from openai4s.proactive.models import (
    Assessment,
    AssignmentStatus,
    DecisionKind,
    EffectKind,
    EffectStatus,
    EndedReason,
    EvalStatus,
    GateResult,
    Mandate,
    Mode,
    ProactiveError,
    ReportKind,
    SourceEvent,
    SourceKind,
    Strength,
    TicketPhase,
    canonical_json,
    new_id,
    scope_is_subset,
    sha256_hex,
)


def test_canonical_json_hash_and_id_are_stable():
    assert canonical_json({"好": 1, "a": [2, 3]}) == '{"a":[2,3],"好":1}'
    assert (
        sha256_hex("abc")
        == "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad"
    )
    value = new_id("tkt")
    assert re.fullmatch(r"tkt-[0-9a-f]{24}", value)
    assert new_id("tkt") != value


def test_closed_enums_and_source_event_strength():
    assert {item.value for item in SourceKind} == {
        "doctor_request",
        "his_increment",
        "literature_watch",
        "data_quality",
    }
    assert {item.value for item in Mode} == {"shadow", "manual", "auto"}
    assert {item.value for item in Strength} == {"explicit", "inferred"}
    assert {item.value for item in EvalStatus} == {
        "queued",
        "running",
        "decided",
        "unavailable",
    }
    assert {item.value for item in DecisionKind} == {
        "accept",
        "stop",
        "ignore",
        "unavailable",
    }
    assert {item.value for item in TicketPhase} == {
        "queued",
        "planning",
        "awaiting_plan",
        "executing",
        "waiting",
        "blocked",
        "ready",
        "stopped",
        "failed",
        "dropped",
    }
    assert {item.value for item in AssignmentStatus} == {"pending", "running", "ended"}
    assert {item.value for item in EndedReason} == {
        "ready",
        "waiting",
        "blocked",
        "failed",
        "dropped",
        "stopped",
        "interrupted",
        "superseded",
    }
    assert {item.value for item in ReportKind} == {
        "progress",
        "waiting",
        "ready",
        "blocked",
        "failed",
        "dropped",
        "attention",
    }
    assert {item.value for item in EffectKind} == {
        "run_assignment",
        "deliver_report",
        "publish_attention",
        "notify_policy",
        "emit_projection",
    }
    assert {item.value for item in EffectStatus} == {
        "waiting",
        "running",
        "done",
        "failed",
    }
    event = SourceEvent("e", "t", "k", "title", {}, [], 1, strength_hint="explicit")
    assert event.strength_hint is Strength.EXPLICIT
    with pytest.raises(ValueError):
        SourceEvent("e", "t", "k", "title", {}, [], 1, strength_hint="unknown")


def test_scope_subset_requires_project_and_department_containment():
    gate = {"project_id": "p1", "department_ids": ["a", "b"]}
    assert scope_is_subset({"project_id": "p1", "department_ids": ["b"]}, gate)
    assert scope_is_subset({"project_id": "p1", "department_ids": []}, gate)
    assert not scope_is_subset({"project_id": "p2", "department_ids": []}, gate)
    assert not scope_is_subset({"project_id": "p1", "department_ids": ["c"]}, gate)
    assert not scope_is_subset({"project_id": "p1", "department_ids": "a"}, gate)


def _assessment(**changes):
    values = {
        "recommendation": "accept",
        "confidence": 0.8,
        "scope": {"project_id": "p1", "department_ids": ["a"]},
        "evidence_refs": ("evidence-1",),
        "gate_scope": {"project_id": "p1", "department_ids": ["a", "b"]},
    }
    values.update(changes)
    return Assessment(**values)


@pytest.mark.parametrize(
    "changes",
    [
        {"recommendation": "approve"},
        {"confidence": -0.1},
        {"confidence": 1.1},
        {"confidence": math.nan},
        {"confidence": True},
        {"scope": {"project_id": "p2", "department_ids": []}},
        {"scope": {"project_id": "p1", "department_ids": ["c"]}},
        {"evidence_refs": ()},
        {"evidence_refs": ("",)},
    ],
)
def test_invalid_assessment_fails_closed(changes):
    assert _assessment(**changes).recommendation is DecisionKind.UNAVAILABLE


def test_valid_assessment_preserves_recommendation_and_normalizes_confidence():
    value = _assessment(confidence=1)
    assert value.recommendation is DecisionKind.ACCEPT
    assert value.confidence == 1.0


def _mandate(**changes):
    values = {
        "decision_id": "dec-1",
        "policy_version_id": "pol-1",
        "authorized_by": "doctor-1",
        "authorization_kind": "human",
        "authorization_ref": "approval-1",
        "strength": "explicit",
        "project_id": "p1",
        "scope": {"project_id": "p1", "department_ids": []},
        "allowed_tools": ("his_query",),
        "allowed_sources": ("his",),
        "max_rows": 100,
        "max_turns": 8,
        "max_cells": 4,
        "max_runtime_s": 300,
    }
    values.update(changes)
    return Mandate(**values)


def test_mandate_hash_excludes_identity_and_creation_time():
    first = _mandate(mandate_id="mnd-a", created_at=1)
    second = _mandate(mandate_id="mnd-b", created_at=999)
    assert first.mandate_sha256 == second.mandate_sha256
    assert len(first.mandate_sha256) == 64
    assert _mandate(max_rows=101).mandate_sha256 != first.mandate_sha256
    with pytest.raises(ValueError, match="does not match"):
        _mandate(mandate_sha256="0" * 64)


@pytest.mark.parametrize(
    "changes",
    [
        {"read_only": 0},
        {"patient_export_allowed": 1},
        {"efficacy_human_required": 0},
        {"small_cell_threshold": 4},
        {"max_rows": 0},
        {"max_rows": 10001},
        {"max_turns": 65},
        {"max_cells": -1},
        {"max_cells": 257},
        {"max_runtime_s": 0},
        {"max_runtime_s": 86401},
        {"require_plan": 1},
        {"require_result_review": 0},
        {"authorization_kind": "model"},
    ],
)
def test_mandate_invariants_are_enforced(changes):
    with pytest.raises(ValueError):
        _mandate(**changes)


def test_gate_and_domain_error_contracts():
    gate = GateResult(True, "ok", "rule", {"project_id": "p"}, "inferred", {}, "pol")
    assert gate.strength is Strength.INFERRED
    error = ProactiveError("busy", "try later", retryable=True)
    assert (error.code, error.message, error.retryable) == ("busy", "try later", True)
    assert str(error) == "[busy] try later"


def test_proactive_config_defaults_and_strict_environment(monkeypatch):
    config = ProactiveConfig()
    assert config.enabled is False
    assert config.mode == "shadow"
    assert config.human_reserved_slots == 1
    assert config.authorized_doctors == ()
    assert config.source_config_json == "{}"
    monkeypatch.setenv("OPENAI4S_PROACTIVE_ENABLED", "flase")
    with pytest.raises(ValueError, match="OPENAI4S_PROACTIVE_ENABLED"):
        ProactiveConfig()
    monkeypatch.setenv("OPENAI4S_PROACTIVE_ENABLED", "1")
    monkeypatch.setenv("OPENAI4S_PROACTIVE_WORKER_SLOTS", "9")
    with pytest.raises(ValueError, match="WORKER_SLOTS"):
        ProactiveConfig()
    monkeypatch.setenv("OPENAI4S_PROACTIVE_WORKER_SLOTS", "2")
    monkeypatch.setenv("OPENAI4S_PROACTIVE_SOURCES_JSON", "[]")
    with pytest.raises(ValueError, match="JSON object"):
        ProactiveConfig()
