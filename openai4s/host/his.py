"""Read-only connector for the hospital HIS relational database.

Primary source is PostgreSQL (via the optional ``psycopg`` driver from the
``science`` extra); when the driver is missing or the connection fails, the
service falls back to the read-only SQLite export and marks each result with
the ``source`` that actually answered. Both paths share the same guardrails:

- only single ``SELECT``/``WITH`` statements;
- only the whitelisted clinical tables;
- ``raw_json`` columns are never selected or returned (privacy);
- rows are bounded (default 1000; hard ceiling 10000 on the tool path, where
  rows enter the model context, and ``KERNEL_MAX_LIMIT`` on the kernel RPC
  path, where they stay in kernel memory) and queries time out.

The soft-fail contract applies throughout: any failure returns the single-key
``{"error": message}`` dict instead of raising. The module itself is
stdlib-only; ``psycopg`` is imported lazily at connect time.
"""

from __future__ import annotations

import re
import sqlite3
import time
from typing import Any, Callable
from urllib.request import pathname2url

from openai4s.config import HisConfig

#: The clinical tables an agent query may touch. Everything else in the HIS
#: database (accounts, audit, billing, …) stays invisible to the connector.
ALLOWED_TABLES = frozenset(
    {
        "dept",
        "patient",
        "visit",
        "diagnosis",
        "syndrome",
        "symptom",
        "prescription",
        "prescription_herb",
        "lab_report",
        "exam_report",
        "wm_drug",
        "terminology",
    }
)

#: Columns that hold un-normalized source payloads and are never exposed,
#: whether named explicitly or reached through ``SELECT *``.
BLOCKED_COLUMNS = frozenset({"raw_json"})

DEFAULT_LIMIT = 1000
MAX_LIMIT = 10000
# Kernel-side ceiling for `host.his.query`: rows returned over the host-RPC
# channel stay in kernel memory as a DataFrame and never enter the model
# context, so the tool-path ceiling would only block legitimate record-level
# mining (clustering, networks). Bounded by the kernel wire frame: 300k
# short rows of text stay well under protocol.MAX_FRAME_BYTES (~20 MB).
KERNEL_MAX_LIMIT = 300_000
QUERY_TIMEOUT_S = 30.0
CONNECT_TIMEOUT_S = 5

_SELECT_HEAD_RE = re.compile(r"^\s*(?:select|with)\b", re.IGNORECASE)
_TABLE_REF_RE = re.compile(r"\b(?:from|join)\s+([A-Za-z_][A-Za-z0-9_]*)", re.IGNORECASE)
_CTE_NAME_RE = re.compile(
    r"(?:\bwith(?:\s+recursive)?|,)\s*([A-Za-z_][A-Za-z0-9_]*)\s+as\s*\(",
    re.IGNORECASE,
)
_LIMIT_RE = re.compile(r"\blimit\b", re.IGNORECASE)
_WRITE_THROUGH_SELECT_RE = re.compile(
    r"\binto\b|\bfor\s+(?:update|share)\b", re.IGNORECASE
)


def validate_sql(sql: str) -> tuple[str | None, str | None]:
    """Guard one candidate statement. Returns ``(clean_sql, error_message)``.

    ``clean_sql`` is the statement with one optional trailing semicolon
    removed, ready to execute; ``error_message`` is None exactly when the
    statement passed every check.
    """
    text = str(sql or "").strip()
    if not text:
        return None, "his_query: empty SQL statement"
    if not _SELECT_HEAD_RE.match(text):
        return None, "his_query: only read-only SELECT/WITH statements are allowed"
    if text.endswith(";"):
        text = text[:-1].rstrip()
    if ";" in text:
        return None, "his_query: multiple statements are not allowed"
    if _WRITE_THROUGH_SELECT_RE.search(text):
        return None, "his_query: SELECT ... INTO / FOR UPDATE is not read-only"
    blocked = sorted(c for c in BLOCKED_COLUMNS if re.search(rf"\b{c}\b", text, re.I))
    if blocked:
        return None, (
            "his_query: columns holding raw source payloads are never exposed: "
            + ", ".join(blocked)
        )
    cte_names = {name.lower() for name in _CTE_NAME_RE.findall(text)}
    for ref in _TABLE_REF_RE.findall(text):
        name = ref.lower()
        if name not in ALLOWED_TABLES and name not in cte_names:
            allowed = ", ".join(sorted(ALLOWED_TABLES))
            return None, (
                f"his_query: table {ref!r} is not in the read-only whitelist "
                f"({allowed})"
            )
    return text, None


def _bounded_limit(value: Any, cap: int = MAX_LIMIT) -> int:
    if value in (None, ""):
        return DEFAULT_LIMIT
    try:
        limit = int(value)
    except (TypeError, ValueError):
        return DEFAULT_LIMIT
    return max(1, min(limit, cap))


def _apply_limit(sql: str, limit: int) -> str:
    if _LIMIT_RE.search(sql):
        return sql
    # One extra row so the caller can tell "exactly limit rows existed" from
    # "the limit cut the result"; _result trims it back to `limit`.
    return f"SELECT * FROM ({sql}) AS _his_bounded LIMIT {int(limit) + 1}"


def _jsonable(value: Any) -> Any:
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    if isinstance(value, (list, tuple)):
        return [_jsonable(item) for item in value]
    if isinstance(value, dict):
        return {str(key): _jsonable(item) for key, item in value.items()}
    return str(value)


def _jsonable_row(row: Any) -> list:
    return [_jsonable(value) for value in row]


class HisService:
    """Guarded read-only SQL over the HIS database, PG first, SQLite fallback."""

    def __init__(
        self,
        config: Callable[[], HisConfig],
        secret: Callable[[str, str], str] | None = None,
    ) -> None:
        self._config = config
        # (scope, name) -> plaintext password via the Store's secret broker.
        self._secret = secret or (lambda _scope, _name: "")

    # --- public surface --------------------------------------------------
    def query(self, spec: dict, cap: int = MAX_LIMIT) -> dict:
        spec = spec or {}
        sql = str(spec.get("sql") or "")
        sqlite_sql = str(spec.get("sqlite_sql") or sql)
        limit = _bounded_limit(spec.get("limit"), cap)
        statement, error = validate_sql(sql)
        if error is not None or statement is None:
            return {"error": error or "his_query: invalid SQL statement"}
        sqlite_statement, sqlite_error = validate_sql(sqlite_sql)
        if sqlite_error is not None or sqlite_statement is None:
            return {"error": sqlite_error or "his_query: invalid SQLite statement"}
        statement = _apply_limit(statement, limit)
        sqlite_statement = _apply_limit(sqlite_statement, limit)
        pg_error: Exception | None = None
        try:
            return self._run_postgres(statement, limit)
        except Exception as exc:  # noqa: BLE001 - fall back, then report both
            pg_error = exc
        if spec.get("allow_sqlite_fallback", True) is False:
            return {
                "error": (
                    "his_query failed on postgres: "
                    f"{type(pg_error).__name__}: {pg_error}"
                )
            }
        try:
            return self._run_sqlite(sqlite_statement, limit)
        except Exception as exc:  # noqa: BLE001 - normalize to the soft failure
            return {
                "error": (
                    "his_query failed on both sources: "
                    f"postgres: {type(pg_error).__name__}: {pg_error}; "
                    f"sqlite: {type(exc).__name__}: {exc}"
                )
            }

    def schema(self) -> dict:
        try:
            return self._schema_postgres()
        except Exception:  # noqa: BLE001 - the fallback source answers instead
            pass
        try:
            return self._schema_sqlite()
        except Exception as exc:  # noqa: BLE001 - soft-fail contract
            return {"error": f"his_schema: {type(exc).__name__}: {exc}"}

    # --- backends ---------------------------------------------------------
    def _pg_connect(self) -> Any:
        """One short-timeout PG connection. Import is lazy: science extra only."""
        import psycopg

        cfg = self._config()
        return psycopg.connect(
            host=cfg.pg_host,
            port=cfg.pg_port,
            dbname=cfg.pg_database,
            user=cfg.pg_user,
            password=self._secret("his", "pg_password") or None,
            connect_timeout=CONNECT_TIMEOUT_S,
            options=(
                f"-c statement_timeout={int(QUERY_TIMEOUT_S * 1000)} "
                "-c default_transaction_read_only=on"
            ),
        )

    def _run_postgres(self, statement: str, limit: int) -> dict:
        conn = self._pg_connect()
        try:
            cursor = conn.execute(statement)
            columns = [desc.name for desc in cursor.description or ()]
            rows = [_jsonable_row(row) for row in cursor.fetchmany(limit + 1)]
        finally:
            conn.close()
        return self._result(columns, rows, limit, "postgres")

    def _sqlite_connect(self) -> sqlite3.Connection:
        cfg = self._config()
        path = str(cfg.sqlite_path or "").strip()
        if not path:
            raise RuntimeError("his sqlite fallback is not configured")
        uri = f"file:{pathname2url(path)}?mode=ro"
        return sqlite3.connect(uri, uri=True, timeout=CONNECT_TIMEOUT_S)

    def _run_sqlite(self, statement: str, limit: int) -> dict:
        deadline = time.monotonic() + QUERY_TIMEOUT_S
        conn = self._sqlite_connect()
        try:
            conn.set_progress_handler(
                lambda: 0 if time.monotonic() < deadline else 1, 1000
            )
            cursor = conn.execute(statement)
            columns = [desc[0] for desc in cursor.description or ()]
            rows = [_jsonable_row(row) for row in cursor.fetchmany(limit + 1)]
        finally:
            conn.close()
        return self._result(columns, rows, limit, "sqlite")

    def _schema_postgres(self) -> dict:
        conn = self._pg_connect()
        try:
            cursor = conn.execute(
                "SELECT table_name, column_name, data_type "
                "FROM information_schema.columns "
                "WHERE table_schema = 'public' AND table_name = ANY(%s) "
                "ORDER BY table_name, ordinal_position",
                (sorted(ALLOWED_TABLES),),
            )
            rows = cursor.fetchall()
        finally:
            conn.close()
        return self._schema_result(
            (
                (str(table), str(column), str(data_type))
                for table, column, data_type in rows
            ),
            "postgres",
        )

    def _schema_sqlite(self) -> dict:
        conn = self._sqlite_connect()
        try:
            tables: dict[str, list[dict]] = {}
            for table in sorted(ALLOWED_TABLES):
                columns = [
                    {"name": str(row[1]), "type": str(row[2] or "")}
                    for row in conn.execute(f'PRAGMA table_info("{table}")')
                    if str(row[1]).lower() not in BLOCKED_COLUMNS
                ]
                if columns:
                    tables[table] = columns
        finally:
            conn.close()
        return {"source": "sqlite", "tables": tables}

    # --- shared shaping ----------------------------------------------------
    @staticmethod
    def _schema_result(rows: Any, source: str) -> dict:
        tables: dict[str, list[dict]] = {}
        for table, column, data_type in rows:
            if column.lower() in BLOCKED_COLUMNS:
                continue
            tables.setdefault(table, []).append({"name": column, "type": data_type})
        return {"source": source, "tables": tables}

    @staticmethod
    def _result(columns: list, rows: list, limit: int, source: str) -> dict:
        keep = [
            index
            for index, name in enumerate(columns)
            if str(name).lower() not in BLOCKED_COLUMNS
        ]
        if len(keep) != len(columns):
            columns = [columns[index] for index in keep]
            rows = [[row[index] for index in keep] for row in rows]
        truncated = len(rows) > limit
        rows = rows[:limit]
        return {
            "columns": columns,
            "rows": rows,
            "rowcount": len(rows),
            "truncated": truncated,
            "source": source,
        }


__all__ = [
    "ALLOWED_TABLES",
    "BLOCKED_COLUMNS",
    "DEFAULT_LIMIT",
    "KERNEL_MAX_LIMIT",
    "MAX_LIMIT",
    "HisService",
    "validate_sql",
]
