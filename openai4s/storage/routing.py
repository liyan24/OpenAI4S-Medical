"""SQLite persistence for dynamic-routing execution graphs and observations."""

from __future__ import annotations

import json
import sqlite3
import uuid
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

ROUTING_OBSERVABILITY_SCHEMA = """
CREATE TABLE IF NOT EXISTS routing_observations (
    observation_id TEXT PRIMARY KEY,
    frame_id       TEXT NOT NULL,
    step_id        TEXT,
    kind           TEXT NOT NULL CHECK(kind IN ('decision','outcome')),
    policy         TEXT NOT NULL CHECK(policy IN ('production','shadow')),
    payload_json   TEXT NOT NULL,
    created_at     INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_routing_observations_frame
    ON routing_observations(frame_id, created_at, observation_id);
CREATE INDEX IF NOT EXISTS ix_routing_observations_policy
    ON routing_observations(policy, kind, created_at, observation_id);
"""


def create_routing_schema(connection: sqlite3.Connection) -> None:
    connection.execute(ROUTING_SCHEMA)


def create_routing_observability_schema(connection: sqlite3.Connection) -> None:
    for statement in ROUTING_OBSERVABILITY_SCHEMA.split(";"):
        if statement.strip():
            connection.execute(statement)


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


class RoutingObservationRepository:
    """Append-only decision and outcome facts for offline policy evaluation."""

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

    def record(
        self,
        frame_id: str,
        kind: str,
        payload: Mapping[str, Any],
        *,
        step_id: str = "",
        policy: str = "production",
    ) -> dict[str, Any]:
        frame_id = str(frame_id or "")
        if not frame_id:
            raise ValueError("routing observation frame_id is required")
        if kind not in {"decision", "outcome"}:
            raise ValueError("routing observation kind must be decision or outcome")
        if policy not in {"production", "shadow"}:
            raise ValueError("routing observation policy must be production or shadow")
        row = {
            "observation_id": f"ro-{uuid.uuid4().hex}",
            "frame_id": frame_id,
            "step_id": str(step_id or "") or None,
            "kind": kind,
            "policy": policy,
            "payload": dict(payload),
            "created_at": self._clock_ms(),
        }
        encoded = json.dumps(row["payload"], ensure_ascii=False, default=str)
        with self._lock:
            self._connection.execute(
                "INSERT INTO routing_observations("
                "observation_id,frame_id,step_id,kind,policy,payload_json,created_at"
                ") VALUES(?,?,?,?,?,?,?)",
                (
                    row["observation_id"],
                    frame_id,
                    row["step_id"],
                    kind,
                    policy,
                    encoded,
                    row["created_at"],
                ),
            )
            self._connection.commit()
        return row

    def list(
        self,
        *,
        frame_id: str = "",
        kind: str = "",
        policy: str = "",
        limit: int = 1000,
    ) -> list[dict[str, Any]]:
        limit = max(1, min(int(limit), 10_000))
        predicates = []
        params: list[Any] = []
        for column, value in (
            ("frame_id", frame_id),
            ("kind", kind),
            ("policy", policy),
        ):
            if value:
                predicates.append(f"{column}=?")
                params.append(value)
        where = " WHERE " + " AND ".join(predicates) if predicates else ""
        params.append(limit)
        with self._lock:
            rows = self._connection.execute(
                "SELECT observation_id,frame_id,step_id,kind,policy,payload_json,created_at "
                f"FROM routing_observations{where} "
                "ORDER BY created_at,rowid LIMIT ?",
                tuple(params),
            ).fetchall()
        return [
            {
                "observation_id": row["observation_id"],
                "frame_id": row["frame_id"],
                "step_id": row["step_id"],
                "kind": row["kind"],
                "policy": row["policy"],
                "payload": json.loads(row["payload_json"]),
                "created_at": row["created_at"],
            }
            for row in rows
        ]


__all__ = [
    "ROUTING_OBSERVABILITY_SCHEMA",
    "ROUTING_SCHEMA",
    "RoutingGraphRepository",
    "RoutingObservationRepository",
    "create_routing_observability_schema",
    "create_routing_schema",
]
