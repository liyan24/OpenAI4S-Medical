"""Read-only connector for the Neo4j TCM (Traditional Chinese Medicine) knowledge graph.

The graph mirrors the HIS clinical model: Patient/Visit/Dept/Doctor,
DiseaseTCM/DiseaseWM/Syndrome/Symptom entities, and Herb/Formula prescription
structure, linked by Chinese-named relationships (就诊, 属于科室, 接诊医生,
诊断为, 辨证为, 表现为, 开出, 包含, 下一次就诊).

Every agent query runs inside a read-only transaction after a keyword guard
refuses writes (CREATE/MERGE/DELETE/SET/DROP/DETACH/…, plus ``dbms``/``apoc``
procedures). Results are bounded by ``limit`` (default 1000, ceiling 10000).
The soft-fail contract applies throughout: any failure — including a missing
``neo4j`` driver — returns ``{"error": message}``. The module is stdlib-only;
the driver import happens lazily at connect time.
"""

from __future__ import annotations

import re
from typing import Any, Callable

from openai4s.config import HisConfig

DEFAULT_LIMIT = 1000
MAX_LIMIT = 10000

#: Write/admin vocabulary refused with whole-word matching. Cypher reads use
#: MATCH/OPTIONAL MATCH/WITH/UNWIND/RETURN; anything from this set turns a
#: "query" into a mutation or an administrative call.
_WRITE_RE = re.compile(
    r"\b(create|merge|delete|detach|set|drop|remove|load|dbms|apoc)\b",
    re.IGNORECASE,
)
_LIMIT_RE = re.compile(r"\blimit\b", re.IGNORECASE)
#: Only identifier-shaped labels are ever interpolated into a schema probe.
_LABEL_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


def validate_cypher(cypher: str) -> tuple[str | None, str | None]:
    """Guard one candidate query. Returns ``(clean_cypher, error_message)``."""
    text = str(cypher or "").strip()
    if not text:
        return None, "tcm_cypher: empty Cypher statement"
    if text.endswith(";"):
        text = text[:-1].rstrip()
    if ";" in text:
        return None, "tcm_cypher: multiple statements are not allowed"
    match = _WRITE_RE.search(text)
    if match:
        return None, (
            f"tcm_cypher: {match.group(1).upper()} is not a read-only operation"
        )
    return text, None


def _bounded_limit(value: Any) -> int:
    if value in (None, ""):
        return DEFAULT_LIMIT
    try:
        limit = int(value)
    except (TypeError, ValueError):
        return DEFAULT_LIMIT
    return max(1, min(limit, MAX_LIMIT))


def _apply_limit(cypher: str, limit: int) -> str:
    if _LIMIT_RE.search(cypher):
        return cypher
    return f"{cypher}\nLIMIT {int(limit)}"


def _jsonable(value: Any) -> Any:
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    if isinstance(value, dict):
        return {str(key): _jsonable(item) for key, item in value.items()}
    if hasattr(value, "items") and not isinstance(value, (str, bytes)):
        # Neo4j Node/Relationship entities are Mapping-like.
        try:
            return {str(key): _jsonable(item) for key, item in value.items()}
        except Exception:  # noqa: BLE001 - fall through to the string form
            pass
    if isinstance(value, (list, tuple)):
        return [_jsonable(item) for item in value]
    return str(value)


class TcmGraphService:
    """Guarded read-only Cypher over the TCM knowledge graph."""

    def __init__(
        self,
        config: Callable[[], HisConfig],
        secret: Callable[[str, str], str] | None = None,
    ) -> None:
        self._config = config
        self._secret = secret or (lambda _scope, _name: "")
        self._driver_instance: Any = None

    def _driver(self) -> Any:
        if self._driver_instance is None:
            from neo4j import GraphDatabase

            cfg = self._config()
            auth = (cfg.neo4j_user, self._secret("neo4j", "password"))
            self._driver_instance = GraphDatabase.driver(cfg.neo4j_uri, auth=auth)
        return self._driver_instance

    def close(self) -> None:
        driver, self._driver_instance = self._driver_instance, None
        if driver is not None:
            try:
                driver.close()
            except Exception:  # noqa: BLE001 - close is best-effort
                pass

    def cypher(self, spec: dict) -> dict:
        text = str((spec or {}).get("cypher") or "")
        limit = _bounded_limit((spec or {}).get("limit"))
        statement, error = validate_cypher(text)
        if error is not None or statement is None:
            return {"error": error or "tcm_cypher: invalid Cypher statement"}
        statement = _apply_limit(statement, limit)
        try:
            return self._run(statement, limit)
        except Exception as exc:  # noqa: BLE001 - soft-fail contract
            self.close()  # a broken driver must not poison the next call
            return {"error": f"tcm_cypher: {type(exc).__name__}: {exc}"}

    def schema(self) -> dict:
        try:
            return self._schema()
        except Exception as exc:  # noqa: BLE001 - soft-fail contract
            self.close()
            return {"error": f"tcm_schema: {type(exc).__name__}: {exc}"}

    def _run(self, statement: str, limit: int) -> dict:
        def work(tx: Any) -> tuple[list, list, bool]:
            result = tx.run(statement)
            columns = [str(key) for key in result.keys()]
            rows: list[list] = []
            truncated = False
            for index, record in enumerate(result):
                if index >= limit:
                    truncated = True
                    break
                rows.append([_jsonable(value) for value in record.values()])
            return columns, rows, truncated

        with self._driver().session() as session:
            columns, rows, truncated = session.execute_read(work)
        return {
            "columns": columns,
            "rows": rows,
            "rowcount": len(rows),
            "truncated": truncated,
        }

    def _schema(self) -> dict:
        def fetch(session: Any, statement: str) -> list:
            return session.execute_read(lambda tx: list(tx.run(statement)))

        with self._driver().session() as session:
            labels = sorted(
                str(record[0]) for record in fetch(session, "CALL db.labels()")
            )
            relationship_types = sorted(
                str(record[0])
                for record in fetch(session, "CALL db.relationshipTypes()")
            )
            properties: dict[str, list[str]] = {}
            for label in labels:
                if not _LABEL_RE.fullmatch(label):
                    continue
                rows = fetch(
                    session,
                    f"MATCH (n:{label}) RETURN keys(n) AS keys LIMIT 25",
                )
                properties[label] = sorted(
                    {str(key) for record in rows for key in (record[0] or [])}
                )
        return {
            "labels": labels,
            "relationship_types": relationship_types,
            "properties": properties,
        }


__all__ = [
    "DEFAULT_LIMIT",
    "MAX_LIMIT",
    "TcmGraphService",
    "validate_cypher",
]
