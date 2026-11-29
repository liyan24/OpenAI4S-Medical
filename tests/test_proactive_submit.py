"""Doctor request push entry: request → Eval → Decision → accepted Ticket."""

from types import SimpleNamespace

import pytest

from openai4s.proactive.assessor import Assessor
from openai4s.proactive.engine import ProactiveEngine
from openai4s.proactive.evals import EvalService
from openai4s.proactive.policy import Gate
from openai4s.proactive.service import ProactiveService
from openai4s.store import Store

pytestmark = pytest.mark.integration


@pytest.fixture
def env(tmp_path):
    store = Store(tmp_path / "submit.db")
    repo = store.proactive
    repo._clock_ms = lambda: 1000
    config = SimpleNamespace(
        enabled=True,
        mode="manual",
        doctor_request_enabled=True,
        authorized_doctors=("local-user",),
        max_assignment_turns=32,
        max_assignment_wall_time_s=1800,
    )
    content = {
        "principals": [
            {"actor_id": "local-user", "strengths": ["explicit"], "projects": ["p1"]}
        ],
        "projects": [{"project_id": "p1", "department_ids": ["a"]}],
        "source_rules": [],
        "mandate_templates": [],
        "auto_accept_rules": [],
        "quotas": {},
    }
    policy = repo.activate_policy(
        repo.insert_policy_draft(1, content, "seed", "admin")["policy_version_id"]
    )
    assessment_payload = (
        '{"schema_version":1,"recommendation":"accept","task_kind":"aggregate_report",'
        '"title":"Cohort report","objective":"Aggregate cohort",'
        '"scope":{"project_id":"p1","department_ids":["a"]},'
        '"requires_human":false,"efficacy_related":false,"confidence":0.9,'
        '"rationale":"aggregate only","evidence_refs":["local-user:route"]}'
    )
    assessor = Assessor(
        lambda _prompt: assessment_payload,
        provider="fake",
        model="fake",
        timeout_s=1,
        max_tokens=128,
    )
    evals = EvalService(
        repo, Gate(config, repo), assessor, owner_instance_id="submit-test"
    )
    engine = ProactiveEngine(
        config,
        services={"evals": evals},
        repository=repo,
        owner_instance_id="submit-test",
    )
    service = ProactiveService(
        lambda: store,
        config,
        engine=engine,
        root_frame_factory=lambda title, project, actor: store.new_frame(
            parent_id=None, project_id=project, kind="turn", name=title, status="ready"
        ),
    )
    yield store, service, policy
    engine.close()
    store.close()


def test_submit_request_then_accept_creates_one_ticket(env):
    store, service, policy = env
    result = service.submit_request(
        "local-user",
        {
            "request_id": "route",
            "title": "Cohort report",
            "request": "Aggregate the cohort by syndrome",
            "project_id": "p1",
            "root_frame_id": "root-route",
            "desired_scope": {"project_id": "p1", "department_ids": ["a"]},
            "mandate_ack": True,
        },
    )
    assert result["policy_version"] == policy["policy_version_id"]
    decision = store.proactive._one("SELECT * FROM proactive_decisions")
    assert decision["kind"] == "accept"
    trigger = store.proactive._one("SELECT * FROM proactive_triggers")
    accepted = service.accept(
        decision["decision_id"],
        policy["policy_version_id"],
        trigger["payload_sha256"],
        True,
        "local-user",
        "accept-route-1",
    )
    ticket = accepted["ticket"]
    assert ticket["title"] == "Cohort report"
    assert store.proactive.latest_assignment(ticket["ticket_id"]) is not None
    # A second accept of the same Decision returns the same Ticket, never a duplicate.
    again = service.accept(
        decision["decision_id"],
        policy["policy_version_id"],
        trigger["payload_sha256"],
        True,
        "local-user",
        "accept-route-1",
    )
    assert again["ticket"]["ticket_id"] == ticket["ticket_id"]


def test_submit_request_requires_mandate_ack(env):
    _store, service, _policy = env
    with pytest.raises(Exception) as error:
        service.submit_request(
            "local-user",
            {
                "request_id": "route-2",
                "title": "Cohort report",
                "request": "Aggregate",
                "project_id": "p1",
                "desired_scope": {"project_id": "p1", "department_ids": ["a"]},
                "mandate_ack": False,
            },
        )
    assert "mandate_ack" in str(error.value)


def test_identical_resubmission_is_idempotent_not_conflict(env):
    store, service, _policy = env
    body = {
        "request_id": "route",
        "title": "Cohort report",
        "request": "Aggregate the cohort by syndrome",
        "project_id": "p1",
        "root_frame_id": "root-route",
        "desired_scope": {"project_id": "p1", "department_ids": ["a"]},
        "mandate_ack": True,
    }
    service.submit_request("local-user", body)
    # The observation clock advances between submissions; the event's stable
    # content is unchanged, so the second call must not conflict.
    store.proactive._clock_ms = lambda: 2000
    service.submit_request("local-user", body)
    assert (
        store.proactive._one("SELECT COUNT(*) AS n FROM proactive_triggers")["n"] == 1
    )
    assert store.proactive._one("SELECT COUNT(*) AS n FROM proactive_evals")["n"] == 1
    assert (
        store.proactive._one("SELECT COUNT(*) AS n FROM proactive_decisions")["n"] == 1
    )


def test_policy_service_seed_allows_wildcard_project(tmp_path):
    from openai4s.proactive.models import SourceEvent
    from openai4s.proactive.policy import PolicyService

    store = Store(tmp_path / "seed.db")
    repo = store.proactive
    config = SimpleNamespace(
        enabled=True, mode="manual", authorized_doctors=("operator",)
    )
    policy = PolicyService(repo, config).get_active()
    source = repo.upsert_source(
        "doctor_request",
        "requests",
        {"allowed_projects": ["default"]},
        enabled=True,
        mode="manual",
    )
    event = SourceEvent(
        "operator:req",
        "thr-seed",
        "doctor_request",
        "Seeded report",
        {
            "project_id": "default",
            "desired_scope": {"project_id": "default", "department_ids": []},
            "mandate_ack": True,
        },
        [{"id": "e1"}],
        1000,
        "operator",
        "explicit",
    )
    result = Gate(config, repo).evaluate(event, source, policy, "operator", 1000)
    assert result.allowed, result.checks_json
    store.close()
