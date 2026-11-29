"""Narrow P4: only aggregate sources may auto-accept, and they get a Ticket."""

from types import SimpleNamespace

import pytest

from openai4s.proactive.assessor import Assessor
from openai4s.proactive.evals import EvalService
from openai4s.proactive.models import SourceEvent
from openai4s.proactive.policy import Gate
from openai4s.store import Store

pytestmark = pytest.mark.integration


def _env(tmp_path, source_kind):
    store = Store(tmp_path / f"{source_kind}.db")
    repo = store.proactive
    repo._clock_ms = lambda: 1000
    config = SimpleNamespace(
        enabled=True,
        mode="auto",
        authorized_doctors=("operator",),
        max_assignment_turns=32,
        max_assignment_wall_time_s=1800,
    )
    rule = {
        "rule_id": "weekly-dept",
        "source_kind": source_kind,
        "project_id": "default",
        "mandate_template": {"task_kind": "aggregate_report"},
        "strength": "inferred",
        "enabled": True,
    }
    content = {
        "principals": [{"actor_id": "operator", "strengths": ["explicit"]}],
        "projects": ["*"],
        "source_rules": [
            {
                "source_kind": source_kind,
                "project_id": "default",
                "reviewed": True,
                "strengths": ["inferred"],
            }
        ],
        "auto_accept_rules": [rule],
        "mandate_templates": [],
        "quotas": {},
    }
    policy = repo.activate_policy(
        repo.insert_policy_draft(1, content, "seed", "admin")["policy_version_id"]
    )
    source = repo.upsert_source(
        source_kind,
        "watch",
        {"allowed_projects": ["default"], "allowed_strengths": ["inferred"]},
        enabled=True,
        mode="auto",
    )
    event = SourceEvent(
        f"{source_kind}:batch-1",
        "watch-thread",
        source_kind,
        "Aggregate report",
        {
            "project_id": "default",
            "desired_scope": {"project_id": "default", "department_ids": []},
            "mandate_ack": True,
        },
        [{"id": "e1"}],
        1000,
        "operator",
        "inferred",
        injection_status="clean",
    )
    repo.insert_intake(source["source_id"], [event], {}, f"{source_kind}:batch-1")
    payload = (
        '{"schema_version":1,"recommendation":"accept","task_kind":"aggregate_report",'
        '"title":"Aggregate report","objective":"Aggregate",'
        '"scope":{"project_id":"default","department_ids":[]},'
        '"requires_human":false,"efficacy_related":false,"confidence":0.9,'
        '"rationale":"aggregate only","evidence_refs":["e1"]}'
    )
    assessor = Assessor(
        lambda _p: payload, provider="fake", model="fake", timeout_s=1, max_tokens=128
    )
    calls = []

    def hook(**kwargs):
        calls.append(kwargs)

    evals = EvalService(
        repo,
        Gate(config, repo),
        assessor,
        owner_instance_id="auto-test",
        auto_ticket_hook=hook,
    )
    return store, repo, evals, calls, policy


def test_auto_his_increment_creates_ticket_with_policy_mandate(tmp_path):
    store, repo, evals, calls, _policy = _env(tmp_path, "his_increment")
    decision = evals.run_once(1000)
    assert decision["kind"] == "accept"
    assert len(calls) == 1
    assert calls[0]["gate"].rule_id == "weekly-dept"
    store.close()


def test_auto_literature_falls_back_to_shadow_suggestions(tmp_path):
    store, _repo, evals, calls, _policy = _env(tmp_path, "literature_watch")
    decision = evals.run_once(1000)
    assert decision["kind"] == "accept"
    assert decision["mode"] == "shadow"
    assert decision["would_accept"] == 1
    assert calls == []
    store.close()


def test_auto_doctor_request_falls_back_to_shadow_suggestions(tmp_path):
    store, repo, evals, calls, _policy = _env(tmp_path, "doctor_request")
    # doctor_request is explicit by nature; the narrow boundary must reject it
    # at the auto-rule step, not let it execute.
    event = repo._one("SELECT * FROM proactive_triggers")
    repo._conn.execute(
        "UPDATE proactive_triggers SET strength_hint='explicit' WHERE trigger_id=?",
        (event["trigger_id"],),
    )
    repo._conn.execute(
        "UPDATE proactive_sources SET config_json=? WHERE kind='doctor_request'",
        (
            '{"allowed_projects":["default"],"allowed_strengths":["explicit","inferred"]}',
        ),
    )
    repo._conn.commit()
    decision = evals.run_once(1000)
    assert decision["kind"] == "accept"
    assert decision["mode"] == "shadow"
    assert decision["would_accept"] == 1
    assert calls == []
    store.close()


def test_auto_data_quality_also_creates_ticket(tmp_path):
    store, repo, evals, calls, _policy = _env(tmp_path, "data_quality")
    decision = evals.run_once(1000)
    assert decision["kind"] == "accept"
    assert len(calls) == 1
    store.close()
