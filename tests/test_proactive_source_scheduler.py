import json
from types import SimpleNamespace

import pytest

from openai4s.config import Config, ProactiveConfig
from openai4s.proactive.engine import ProactiveEngine
from openai4s.proactive.intake import IntakeService
from openai4s.proactive.models import SourceBatch
from openai4s.proactive.scheduler import (
    SourceScheduler,
    deterministic_jitter,
    poll_delay_s,
)
from openai4s.proactive.sources.base import SourceError
from openai4s.server.proactive_runtime import ProactiveRuntime
from openai4s.store import Store

pytestmark = [pytest.mark.integration, pytest.mark.stubbed_backend]

NOW = 10_000_000


class FakeContext:
    def his_query(self, spec):
        raise AssertionError("unexpected HIS call")

    def science_search(self, database, query, **kwargs):
        raise AssertionError("unexpected science call")

    def screen(self, value, source):
        return {"status": "clean"}

    def clock_ms(self):
        return NOW


class FakeEvals:
    def __init__(self):
        self.calls = []

    def run_once(self, now_ms):
        self.calls.append(now_ms)


class FakeSource:
    def __init__(self, kind="his_increment", error=None):
        self.kind = kind
        self.error = error
        self.calls = []
        self.closed = False

    def validate_config(self, config):
        return dict(config)

    def poll(self, ctx, cursor, now_ms):
        self.calls.append((dict(cursor), now_ms))
        if self.error is not None:
            raise self.error
        return SourceBatch(
            (),
            {"polls": len(self.calls)},
            f"{self.kind}:{len(self.calls)}",
        )

    def close(self):
        self.closed = True


@pytest.fixture
def repo(tmp_path):
    store = Store(tmp_path / "scheduler.db")
    repo = store.proactive
    repo._clock_ms = lambda: NOW
    policy = repo.insert_policy_draft(1, {"projects": ["default"]}, "seed", "admin")
    repo.activate_policy(policy["policy_version_id"])
    yield repo
    store.close()


def config(**changes):
    values = {
        "his_increment_interval_s": 300,
        "literature_interval_s": 21600,
        "data_quality_interval_s": 3600,
    }
    values.update(changes)
    return SimpleNamespace(**values)


def add_source(repo, kind="his_increment", *, enabled=True, next_poll_at=None):
    return repo.upsert_source(
        kind,
        "default",
        {"enabled": enabled, "allowed_projects": ["default"]},
        source_id=f"src-{kind}",
        enabled=enabled,
        mode="shadow",
        next_poll_at=next_poll_at,
    )


def make_scheduler(repo, sources):
    evals = FakeEvals()
    scheduler = SourceScheduler(
        repo,
        {source.kind: source for source in sources},
        FakeContext(),
        evals,
        config(),
        intake=IntakeService(repo, clock_ms=lambda: NOW),
        clock_ms=lambda: NOW,
    )
    return scheduler, evals


def test_next_poll_uses_bounded_deterministic_jitter(repo):
    row = add_source(repo)
    source = FakeSource()
    scheduler, evals = make_scheduler(repo, [source])
    first = scheduler.poll_once(row["source_id"], NOW)
    jitter = deterministic_jitter(row["source_id"])
    expected = NOW + round(300 * (1 + jitter)) * 1000
    assert -0.1 <= jitter <= 0.1
    assert deterministic_jitter(row["source_id"]) == jitter
    assert first["source"]["next_poll_at"] == expected
    assert first["source"]["last_success_at"] == NOW
    assert first["source"]["consecutive_errors"] == 0
    assert evals.calls == [NOW]
    assert scheduler.due_sources(NOW) == []
    assert poll_delay_s("same", 300) == poll_delay_s("same", 300)


def test_error_backoff_attention_dedup_and_source_isolation(repo):
    failed = add_source(repo, "his_increment", next_poll_at=NOW)
    healthy = add_source(repo, "data_quality", next_poll_at=NOW)
    broken = FakeSource(
        "his_increment", SourceError("his_unavailable", True, "offline")
    )
    working = FakeSource("data_quality")
    scheduler, evals = make_scheduler(repo, [broken, working])
    results = scheduler.poll_due(NOW)
    assert len(results) == 2
    assert repo.get_source(healthy["source_id"])["consecutive_errors"] == 0
    assert repo.get_source(healthy["source_id"])["cursor_json"] == '{"polls":1}'
    assert evals.calls == [NOW]
    previous_delay = 0
    for error_count in (1, 2, 3, 4):
        row = repo.get_source(failed["source_id"])
        assert row["consecutive_errors"] == error_count
        delay = row["next_poll_at"] - NOW
        assert delay > previous_delay
        previous_delay = delay
        if error_count < 4:
            result = scheduler.poll_once(failed["source_id"], NOW)
            assert result["source"]["consecutive_errors"] == error_count + 1
    attentions = scheduler.source_attentions()
    assert len(attentions) == 1
    assert attentions[0]["kind"] == "source_error"
    assert attentions[0]["error_code"] == "his_unavailable"
    restarted, _ = make_scheduler(repo, [broken, working])
    assert restarted.source_attentions()[0]["dedup_key"] == attentions[0]["dedup_key"]
    assert repo._many("SELECT * FROM proactive_tickets") == []
    assert repo._many("SELECT * FROM proactive_effects") == []
    scheduler.close()
    assert broken.closed and working.closed


def test_restart_marks_overdue_once_without_catchup_storm(repo):
    row = add_source(repo, next_poll_at=NOW - 300 * 1000 * 20)
    source = FakeSource()
    engine = ProactiveEngine(
        SimpleNamespace(
            enabled=True, max_assessment_attempts=3, max_recovery_attempts=2
        ),
        repository=repo,
        clock_ms=lambda: NOW,
    )
    try:
        assert engine.recover()["sources_due"] == 1
        assert repo.get_source(row["source_id"])["next_poll_at"] == NOW
        scheduler, _ = make_scheduler(repo, [source])
        due = scheduler.poll_due(NOW)
        assert len(due) == 1
        assert len(source.calls) == 1
        assert scheduler.poll_due(NOW) == []
        assert repo.get_source(row["source_id"])["next_poll_at"] > NOW
    finally:
        engine.close()


def test_configuration_switches_seed_only_enabled_shadow_sources(tmp_path):
    store = Store(tmp_path / "runtime-sources.db")
    proactive = ProactiveConfig(
        enabled=True,
        mode="auto",
        his_increment_enabled=True,
        literature_watch_enabled=False,
        data_quality_enabled=False,
    )
    cfg = Config(data_dir=tmp_path, proactive=proactive)
    runner = SimpleNamespace(
        store=store,
        run_message=lambda *args, **kwargs: {"status": "failed"},
        hub=SimpleNamespace(emitter=lambda _root: (lambda _event: None)),
    )
    instances = {
        "his_increment": FakeSource("his_increment"),
        "literature_watch": FakeSource("literature_watch"),
        "data_quality": FakeSource("data_quality"),
    }
    runtime = ProactiveRuntime(
        cfg,
        runner,
        store_provider=lambda: store,
        assessment_port=lambda _prompt: "{}",
        source_context=FakeContext(),
        source_instances=instances,
        clock_ms=lambda: NOW,
    )
    try:
        rows = {row["kind"]: row for row in store.proactive.list_sources()}
        assert rows["his_increment"]["enabled"] == 1
        assert rows["literature_watch"]["enabled"] == 0
        assert rows["data_quality"]["enabled"] == 0
        assert all(row["mode"] == "shadow" for row in rows.values())
        assert runtime.scheduler is not None
        assert [row["kind"] for row in runtime.scheduler.due_sources(NOW)] == [
            "his_increment"
        ]
    finally:
        runtime.close()
        store.close()
