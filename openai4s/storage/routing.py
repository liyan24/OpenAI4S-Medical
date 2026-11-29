"""SQLite persistence for dynamic-routing execution graphs."""

from __future__ import annotations

import json
import sqlite3
from typing import Any, Callable, Mapping

ROUTING_SCHEMA = """
CREATE TABLE IF NOT EXISTS routing_graphs (
    frame_id    TEXT PRIMARY KEY,
    graph_json  TEXT NOT NULL,
    status      TEXT NOT NULL CHECK(status IN (
                    'pending','running','done','failed','skipped')),
    created_at  INTEGER NOT NULL,
    updated_at  INTEGER NOT NULL
);
"""


def create_routing_schema(connection: sqlite3.Connection) -> None:
    connection.execute(ROUTING_SCHEMA)


class RoutingGraphRepository:
    """Store complete graph snapshots; the constructor performs no DDL."""

    def __init__(
        self,
        connection: sqlite3.Connection,
        lock: Any,
        *,
        clock_ms: Callable[[], int],
    ) -> None:
        self._connection = connection
        self._lock = lock
        self._clock_ms = clock_ms

    def save(self, graph: Mapping[str, Any] | Any) -> dict[str, Any]:
        value = graph.to_dict() if hasattr(graph, "to_dict") else dict(graph)
        frame_id = str(value.get("frame_id") or "")
        if not frame_id:
            raise ValueError("routing graph frame_id is required")
        status = str(value.get("status") or "pending")
        if status not in {"pending", "running", "done", "failed", "skipped"}:
            raise ValueError(f"unsupported routing graph status: {status}")
        now = self._clock_ms()
        created_at = int(value.get("created_at") or now)
        value["created_at"] = created_at
        value["updated_at"] = now
        payload = json.dumps(value, ensure_ascii=False, default=str)
        with self._lock:
            self._connection.execute(
                "INSERT INTO routing_graphs(frame_id,graph_json,status,created_at,updated_at)"
                " VALUES(?,?,?,?,?) ON CONFLICT(frame_id) DO UPDATE SET "
                "graph_json=excluded.graph_json,status=excluded.status,"
                "updated_at=excluded.updated_at",
                (frame_id, payload, status, created_at, now),
            )
            self._connection.commit()
        return self.get(frame_id)

    def get(self, frame_id: str) -> dict[str, Any] | None:
        with self._lock:
            row = self._connection.execute(
                "SELECT frame_id,graph_json,status,created_at,updated_at "
                "FROM routing_graphs WHERE frame_id=?",
                (frame_id,),
            ).fetchone()
        if row is None:
            return None
        value = json.loads(row["graph_json"])
        value.update(
            {
                "frame_id": row["frame_id"],
                "status": row["status"],
                "created_at": row["created_at"],
                "updated_at": row["updated_at"],
            }
        )
        return value


__all__ = ["ROUTING_SCHEMA", "RoutingGraphRepository", "create_routing_schema"]
