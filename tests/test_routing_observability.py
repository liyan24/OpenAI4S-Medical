from __future__ import annotations

import sqlite3

import pytest

from openai4s.routing.classifier import RoutingClassifier
from openai4s.routing.executor import RoutingExecutor
from openai4s.routing.registry import RoutingRegistry
from openai4s.store import Store

pytestmark = pytest.mark.stubbed_backend


def test_decision_and_outcome_are_append_only_and_agent_invisible(tmp_path):
    store = Store(tmp_path / "routing.db")
    try:
        plan = RoutingClassifier(RoutingRegistry(environ={})).classify(
            "Create a statistical chart"
        )
        executor = RoutingExecutor(
            lambda *args, **kwargs: {
                "status": "completed",
                "routing_actual_provider": "test-provider",
                "artifacts": [{"version_id": "version-figure-1"}],
            },
            store,
        )
        graph = executor.execute(plan, "frame-routing")
        executor.record_shadow_decision(
            "frame-routing",
            plan,
            {"score": 0.75, "reason": "offline candidate"},
        )

        decisions = store.list_routing_observations(kind="decision")
        outcomes = store.list_routing_observations(kind="outcome")
        assert [row["policy"] for row in decisions] == ["production", "shadow"]
        assert len(outcomes) == 1
        decision = decisions[0]["payload"]
        assert decision["task_sha256"]
        assert "task" not in decision["route"]
        assert decision["route"]["steps"][0]["model"]
        assert outcomes[0]["payload"]["status"] == graph.status
        assert outcomes[0]["payload"]["artifact_version_ids"] == ["version-figure-1"]
        assert outcomes[0]["payload"]["steps"][0]["actual_provider"] == "test-provider"
        with pytest.raises(Exception):
            store.query("SELECT * FROM routing_observations")
    finally:
        store.close()


def test_schema_38_upgrades_to_routing_observations(tmp_path):
    path = tmp_path / "upgrade.db"
    store = Store(path)
    store.close()
    connection = sqlite3.connect(path)
    connection.execute("DROP TABLE routing_observations")
    connection.execute("DELETE FROM schema_migrations WHERE version=39")
    connection.execute("PRAGMA user_version=38")
    connection.commit()
    connection.close()

    upgraded = Store(path)
    try:
        assert upgraded.schema_state()["version"] == 39
        upgraded.record_routing_decision("frame-upgrade", {"route": {}})
        rows = upgraded.list_routing_observations(frame_id="frame-upgrade")
        assert len(rows) == 1
        assert rows[0]["kind"] == "decision"
    finally:
        upgraded.close()
