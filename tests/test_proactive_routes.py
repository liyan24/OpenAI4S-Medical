from types import SimpleNamespace

import pytest

from openai4s.config import Config, ProactiveConfig
from openai4s.proactive.models import Assessment, GateResult, SourceEvent
from openai4s.proactive.service import ProactiveService
from openai4s.server import proactive_routes
from openai4s.server.errors import GatewayError
from openai4s.server.proactive_runtime import ProactiveRuntime
from openai4s.store import Store

pytestmark = pytest.mark.integration


class Handler:
    def __init__(self, body=None):
        self.body = body or {}
        self.headers = {}
        self.responses = []
        self._team_identity = None

    def _body(self):
        return self.body

    def _json(self, payload, status=200):
        self.responses.append((status, payload))


@pytest.fixture
def env(tmp_path):
    store = Store(tmp_path / "routes.db")
    repo = store.proactive
    repo._clock_ms = lambda: 1000
    config = SimpleNamespace(
        enabled=True,
        mode="manual",
        doctor_request_enabled=True,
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
    source = repo.upsert_source(
        "doctor_request",
        "requests",
        {"allowed_projects": ["p1"]},
        enabled=True,
        mode="manual",
    )
    scope = {"project_id": "p1", "department_ids": ["a"]}
    event = SourceEvent(
        "local-user:route",
        "root-route",
        "doctor_request",
        "Route report",
        {
            "request": "Aggregate",
            "project_id": "p1",
            "root_frame_id": "root-route",
            "desired_scope": scope,
            "mandate_ack": True,
            "action": "doctor_request",
        },
        [{"id": "route-evidence"}],
        1000,
        "local-user",
        "explicit",
    )
    created = repo.insert_intake(source["source_id"], [event], {}, "local-user:route")
    evaluation = repo.claim_next_eval("setup", 1000)
    gate = GateResult(
        True,
        "allowed",
        None,
        scope,
        "explicit",
        {
            "allowed_tools": ["his_query"],
            "allowed_sources": ["his"],
            "max_rows": 100,
            "max_turns": 8,
            "max_cells": 4,
            "max_runtime_s": 300,
        },
        policy["policy_version_id"],
    )
    assessment = Assessment("accept", 1, scope, ("route-evidence",), gate_scope=scope)
    repo.finish_eval(
        evaluation["eval_id"], gate, assessment, "accept", reason_code="ok"
    )
    runtime = SimpleNamespace(
        enabled=True,
        service=lambda: ProactiveService(lambda: store, config),
    )
    yield store, runtime, created["evals"][0], created["triggers"][0], policy
    store.close()


def accept_body(policy, trigger, key="accept-route-1"):
    return {
        "expected_policy_version": policy["policy_version_id"],
        "expected_trigger_sha256": trigger["payload_sha256"],
        "mandate_ack": True,
        "idempotency_key": key,
    }


def test_accept_is_idempotent_and_stop_revision_conflict_is_409(env):
    store, runtime, evaluation, trigger, policy = env
    handler = Handler(accept_body(policy, trigger))
    assert proactive_routes.handle(
        handler,
        "POST",
        f"/proactive/evals/{evaluation['eval_id']}/accept",
        {},
        store,
        runtime,
    )
    first_status, first = handler.responses[-1]
    assert first_status == 202
    repeated = Handler(accept_body(policy, trigger))
    proactive_routes.handle(
        repeated,
        "POST",
        f"/proactive/evals/{evaluation['eval_id']}/accept",
        {},
        store,
        runtime,
    )
    assert (
        repeated.responses[-1][1]["ticket"]["ticket_id"] == first["ticket"]["ticket_id"]
    )
    ticket = first["ticket"]
    stale = Handler(
        {
            "expected_revision": ticket["revision"] + 1,
            "reason": "stop",
            "idempotency_key": "stop-stale-1",
        }
    )
    with pytest.raises(GatewayError) as caught:
        proactive_routes.handle(
            stale,
            "POST",
            f"/proactive/tickets/{ticket['ticket_id']}/stop",
            {},
            store,
            runtime,
        )
    assert caught.value.code == 409
    assert caught.value.error_code == "revision_conflict"
    stopped = Handler(
        {
            "expected_revision": ticket["revision"],
            "reason": "stop",
            "idempotency_key": "stop-route-1",
        }
    )
    proactive_routes.handle(
        stopped,
        "POST",
        f"/proactive/tickets/{ticket['ticket_id']}/stop",
        {},
        store,
        runtime,
    )
    assert stopped.responses[-1][0] == 202
    assert stopped.responses[-1][1]["ticket"]["phase"] == "stopped"


def test_write_requires_idempotency_key(env):
    store, runtime, evaluation, trigger, policy = env
    body = accept_body(policy, trigger)
    del body["idempotency_key"]
    with pytest.raises(GatewayError) as caught:
        proactive_routes.handle(
            Handler(body),
            "POST",
            f"/proactive/evals/{evaluation['eval_id']}/accept",
            {},
            store,
            runtime,
        )
    assert caught.value.code == 400
    assert caught.value.error_code == "invalid_idempotency_key"


def test_default_off_routes_are_404(env):
    store, _runtime, _evaluation, _trigger, _policy = env
    with pytest.raises(GatewayError) as caught:
        proactive_routes.handle(Handler(), "GET", "/proactive/tickets", {}, store, None)
    assert caught.value.code == 404
    assert caught.value.error_code == "proactive_disabled"


def test_runtime_is_default_off_and_enabled_composition_recovers_and_closes(tmp_path):
    store = Store(tmp_path / "runtime.db")
    runner = SimpleNamespace(
        store=store,
        run_message=lambda *args, **kwargs: {"status": "failed"},
        hub=SimpleNamespace(emitter=lambda _root: (lambda _event: None)),
    )
    disabled = ProactiveRuntime(
        Config(data_dir=tmp_path, proactive=ProactiveConfig(enabled=False)),
        runner,
        store_provider=lambda: store,
    )
    assert disabled.engine is None
    assert disabled.effects is None
    assert disabled.close()
    enabled = ProactiveRuntime(
        Config(data_dir=tmp_path, proactive=ProactiveConfig(enabled=True)),
        runner,
        store_provider=lambda: store,
        assessment_port=lambda _prompt: "{}",
    )
    try:
        assert enabled.engine is not None
        assert enabled.effects is not None
        assert set(enabled.effects._handlers) == {
            "run_assignment",
            "deliver_report",
            "publish_attention",
            "notify_policy",
            "emit_projection",
        }
        assert enabled.recover()["effects_requeued"] == 0
        assert enabled._worker is not None and enabled._worker.is_alive()
        assert enabled.close()
        assert not enabled._worker.is_alive()
    finally:
        enabled.close()
        store.close()


def test_put_policy_activates_a_new_version(env):
    store, runtime, _eval, _trigger, _policy = env
    handler = Handler(
        {
            "version": 2,
            "content": {"projects": ["*"], "principals": [], "auto_accept_rules": []},
            "change_summary": "wildcard projects",
        }
    )
    handled = proactive_routes.handle(
        handler, "PUT", "/proactive/policies", {}, store, runtime
    )
    assert handled is True
    status, body = handler.responses[-1]
    assert status == 200
    active = store.proactive.get_active_policy()
    assert active["version"] == 2
    assert body["policy_version_id"] == active["policy_version_id"]
