"""Offline contracts for the HIS / TCM-graph read-only connectors.

Everything here is mocked or confined to tmp-path SQLite files: no PostgreSQL,
no Neo4j, no network. PG is exercised through a fake ``_pg_connect`` seam, the
Neo4j driver through a fake ``neo4j`` module in ``sys.modules``.
"""

from __future__ import annotations

import importlib.util
import sqlite3
import sys
import types
from types import SimpleNamespace

import pytest

from openai4s.config import HisConfig
from openai4s.host.his import MAX_LIMIT, HisService, validate_sql
from openai4s.host.tcm_graph import TcmGraphService, validate_cypher
from openai4s.sdk.host import build_host
from openai4s.tools.his import HisQueryTool, HisSchemaTool, TcmGraphQueryTool
from openai4s.tools.registry import get_tool


@pytest.fixture
def his_db(tmp_path):
    path = tmp_path / "platform.db"
    conn = sqlite3.connect(path)
    conn.execute("CREATE TABLE dept (dept_id TEXT, name TEXT, enabled INTEGER)")
    conn.execute("INSERT INTO dept VALUES ('013', '乳腺科', 1)")
    conn.execute("INSERT INTO dept VALUES ('001', '肿瘤科', 1)")
    conn.execute(
        "CREATE TABLE visit (visit_key TEXT, chief_complaint TEXT, raw_json TEXT)"
    )
    conn.execute("INSERT INTO visit VALUES ('v1', '乳癖', '{\"secret\": true}')")
    conn.execute("CREATE TABLE hospital_account (username TEXT, password TEXT)")
    conn.commit()
    conn.close()
    return path


def _service(db_path, *, pg_port: int = 1) -> HisService:
    cfg = HisConfig(sqlite_path=str(db_path), pg_host="127.0.0.1", pg_port=pg_port)
    return HisService(config=lambda: cfg, secret=lambda _scope, _name: "")


def _graph_service() -> TcmGraphService:
    cfg = HisConfig()
    return TcmGraphService(config=lambda: cfg, secret=lambda _scope, _name: "")


# --- SQL validation ---------------------------------------------------------


def test_select_and_cte_pass_validation():
    assert validate_sql("SELECT dept_id, name FROM dept") == (
        "SELECT dept_id, name FROM dept",
        None,
    )
    sql, error = validate_sql("WITH d AS (SELECT dept_id FROM dept) SELECT * FROM d")
    assert error is None and sql.startswith("WITH")


def test_trailing_semicolon_is_stripped_but_inner_semicolons_are_refused():
    sql, error = validate_sql("SELECT * FROM dept;")
    assert error is None and sql == "SELECT * FROM dept"
    _sql, error = validate_sql("SELECT 1; SELECT 2")
    assert error and "multiple statements" in error


@pytest.mark.parametrize(
    "sql",
    [
        "DELETE FROM dept",
        "UPDATE dept SET name = 'x'",
        "INSERT INTO dept VALUES ('x')",
        "DROP TABLE dept",
        "SELECT * FROM dept INTO other",
        "SELECT * FROM dept FOR UPDATE",
    ],
)
def test_write_statements_are_refused(sql):
    _sql, error = validate_sql(sql)
    assert error is not None


def test_non_whitelist_table_is_refused():
    _sql, error = validate_sql("SELECT username, password FROM hospital_account")
    assert error and "whitelist" in error


def test_raw_json_column_is_refused():
    _sql, error = validate_sql("SELECT raw_json FROM visit")
    assert error and "raw_json" in error


# --- SQLite execution (real stdlib sqlite3 over a tmp file) ------------------


def test_select_runs_against_sqlite_fallback_with_marked_source(his_db):
    service = _service(his_db)
    result = service.query({"sql": "SELECT dept_id, name FROM dept"})
    assert result["source"] == "sqlite"
    assert result["columns"] == ["dept_id", "name"]
    assert result["rows"] == [["013", "乳腺科"], ["001", "肿瘤科"]]
    assert result["rowcount"] == 2
    assert result["truncated"] is False


def test_limit_bounds_rows_and_marks_truncation(his_db):
    service = _service(his_db)
    result = service.query({"sql": "SELECT dept_id FROM dept", "limit": 1})
    assert result["rowcount"] == 1
    assert result["truncated"] is True


def test_limit_is_capped_at_the_hard_ceiling(his_db):
    service = _service(his_db)
    # limit > MAX_LIMIT must clamp rather than propagate; 2 rows either way.
    result = service.query({"sql": "SELECT dept_id FROM dept", "limit": MAX_LIMIT + 1})
    assert result["rowcount"] == 2
    assert result["truncated"] is False


def test_kernel_channel_raises_the_ceiling(his_db):
    from openai4s.host.his import KERNEL_MAX_LIMIT

    service = _service(his_db)
    # Kernel RPC (host.his.query) keeps rows in kernel memory, so limits past
    # the tool cap are honoured up to KERNEL_MAX_LIMIT instead of clamping.
    result = service.query(
        {"sql": "SELECT dept_id FROM dept", "limit": MAX_LIMIT + 1},
        cap=KERNEL_MAX_LIMIT,
    )
    assert result["rowcount"] == 2
    assert result["truncated"] is False
    over = service.query(
        {"sql": "SELECT dept_id FROM dept", "limit": KERNEL_MAX_LIMIT + 1},
        cap=KERNEL_MAX_LIMIT,
    )
    assert over["rowcount"] == 2
    assert over["truncated"] is False


def test_explicit_limit_clause_is_respected(his_db):
    service = _service(his_db)
    result = service.query({"sql": "SELECT dept_id FROM dept LIMIT 1"})
    assert result["rows"] == [["013"]]
    assert result["truncated"] is False


def test_select_star_never_returns_raw_json(his_db):
    service = _service(his_db)
    result = service.query({"sql": "SELECT * FROM visit"})
    assert result["columns"] == ["visit_key", "chief_complaint"]
    assert result["rows"] == [["v1", "乳癖"]]


def test_both_sources_failing_returns_the_single_key_error(tmp_path):
    service = _service(tmp_path / "missing.db")
    result = service.query({"sql": "SELECT dept_id FROM dept"})
    assert list(result) == ["error"]


def test_schema_lists_whitelist_tables_without_raw_json(his_db):
    service = _service(his_db)
    result = service.schema()
    assert result["source"] == "sqlite"
    assert [c["name"] for c in result["tables"]["dept"]] == [
        "dept_id",
        "name",
        "enabled",
    ]
    visit_columns = [c["name"] for c in result["tables"]["visit"]]
    assert "raw_json" not in visit_columns
    assert "hospital_account" not in result["tables"]


# --- PostgreSQL seam ---------------------------------------------------------


class _FakePgCursor:
    def __init__(self, columns, rows):
        self.description = [SimpleNamespace(name=name) for name in columns]
        self._rows = list(rows)

    def fetchmany(self, size):
        return self._rows[:size]

    def fetchall(self):
        return list(self._rows)


class _FakePgConn:
    def __init__(self, columns, rows):
        self._cursor = _FakePgCursor(columns, rows)
        self.closed = False
        self.statements = []

    def execute(self, statement, params=None):
        self.statements.append(statement)
        return self._cursor

    def close(self):
        self.closed = True


def test_postgres_primary_source(his_db, monkeypatch):
    service = _service(his_db)
    conn = _FakePgConn(("dept_id", "name"), [("013", "乳腺科")])
    monkeypatch.setattr(HisService, "_pg_connect", lambda self: conn)
    result = service.query({"sql": "SELECT dept_id, name FROM dept"})
    assert result["source"] == "postgres"
    assert result["rows"] == [["013", "乳腺科"]]
    assert conn.closed is True


def test_postgres_failure_falls_back_to_sqlite(his_db, monkeypatch):
    service = _service(his_db)

    def _down(self):
        raise RuntimeError("connection refused")

    monkeypatch.setattr(HisService, "_pg_connect", _down)
    result = service.query({"sql": "SELECT name FROM dept WHERE dept_id = '013'"})
    assert result["source"] == "sqlite"
    assert result["rows"] == [["乳腺科"]]


def test_missing_psycopg_driver_falls_back_to_sqlite(his_db, monkeypatch):
    # ``import psycopg`` raises ImportError when sys.modules pins it to None.
    monkeypatch.setitem(sys.modules, "psycopg", None)
    service = _service(his_db)
    result = service.query({"sql": "SELECT dept_id FROM dept"})
    assert result["source"] == "sqlite"


def test_postgres_schema_uses_information_schema(his_db, monkeypatch):
    service = _service(his_db)
    conn = _FakePgConn(
        ("table_name", "column_name", "data_type"),
        [("dept", "dept_id", "text"), ("dept", "name", "text")],
    )
    monkeypatch.setattr(HisService, "_pg_connect", lambda self: conn)
    result = service.schema()
    assert result["source"] == "postgres"
    assert result["tables"]["dept"] == [
        {"name": "dept_id", "type": "text"},
        {"name": "name", "type": "text"},
    ]


# --- Cypher validation -------------------------------------------------------


@pytest.mark.parametrize(
    "cypher",
    [
        "CREATE (n:Herb {name: 'x'})",
        "MATCH (n) MERGE (n)-[:x]->(m)",
        "MATCH (n) DETACH DELETE n",
        "MATCH (n) DELETE n",
        "MATCH (n) SET n.name = 'x'",
        "MATCH (n) DROP n",
        "MATCH (n) REMOVE n.name RETURN n",
        "CALL dbms.listConfig()",
        "CALL apoc.help('x')",
    ],
)
def test_cypher_write_keywords_are_refused(cypher):
    _text, error = validate_cypher(cypher)
    assert error is not None


def test_cypher_reads_pass_validation():
    text, error = validate_cypher("MATCH (p:Patient)-[:就诊]->(v:Visit) RETURN v")
    assert error is None and text.startswith("MATCH")


# --- Neo4j driver seam --------------------------------------------------------


class _FakeRecord(list):
    def values(self):
        return list(self)


class _FakeResult:
    def __init__(self, keys, records):
        self._keys = list(keys)
        self._records = list(records)

    def keys(self):
        return list(self._keys)

    def __iter__(self):
        return iter(self._records)


class _FakeTx:
    def __init__(self, handler):
        self._handler = handler

    def run(self, statement):
        return self._handler(statement)


class _FakeSession:
    def __init__(self, handler):
        self._handler = handler

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def execute_read(self, fn):
        return fn(_FakeTx(self._handler))


class _FakeDriver:
    def __init__(self, handler):
        self._handler = handler
        self.closed = False

    def session(self):
        return _FakeSession(self._handler)

    def close(self):
        self.closed = True


def _install_fake_neo4j(monkeypatch, handler):
    drivers = []

    def _driver(uri, auth):
        driver = _FakeDriver(handler)
        drivers.append(driver)
        return driver

    module = types.ModuleType("neo4j")
    module.GraphDatabase = SimpleNamespace(driver=_driver)
    monkeypatch.setitem(sys.modules, "neo4j", module)
    return drivers


def test_cypher_read_runs_in_read_transaction_with_appended_limit(monkeypatch):
    seen = []

    def handler(statement):
        seen.append(statement)
        return _FakeResult(["name"], [_FakeRecord(["桂枝"]), _FakeRecord(["白芍"])])

    _install_fake_neo4j(monkeypatch, handler)
    service = _graph_service()
    result = service.cypher({"cypher": "MATCH (h:Herb) RETURN h.name AS name"})
    assert result["columns"] == ["name"]
    assert result["rows"] == [["桂枝"], ["白芍"]]
    assert result["rowcount"] == 2
    assert result["truncated"] is False
    assert "LIMIT 1000" in seen[0]


def test_cypher_existing_limit_is_not_doubled(monkeypatch):
    seen = []
    _install_fake_neo4j(
        monkeypatch,
        lambda statement: seen.append(statement) or _FakeResult(["n"], []),
    )
    service = _graph_service()
    service.cypher({"cypher": "MATCH (n) RETURN n LIMIT 5"})
    assert seen[0].count("LIMIT") == 1


def test_cypher_write_is_refused_before_any_driver_work(monkeypatch):
    seen = []
    _install_fake_neo4j(
        monkeypatch,
        lambda statement: seen.append(statement) or _FakeResult([], []),
    )
    service = _graph_service()
    result = service.cypher({"cypher": "MATCH (n) DETACH DELETE n"})
    assert list(result) == ["error"]
    assert seen == []


def test_cypher_limit_truncates_and_reports(monkeypatch):
    records = [_FakeRecord([index]) for index in range(5)]
    _install_fake_neo4j(monkeypatch, lambda statement: _FakeResult(["n"], records))
    service = _graph_service()
    result = service.cypher({"cypher": "MATCH (n) RETURN n", "limit": 2})
    assert result["rowcount"] == 2
    assert result["truncated"] is True


def test_missing_neo4j_driver_soft_fails(monkeypatch):
    monkeypatch.setitem(sys.modules, "neo4j", None)
    service = _graph_service()
    result = service.cypher({"cypher": "MATCH (n) RETURN n"})
    assert list(result) == ["error"]


def test_driver_failure_resets_the_cached_driver(monkeypatch):
    def _boom(statement):
        raise RuntimeError("bolt connection lost")

    drivers = _install_fake_neo4j(monkeypatch, _boom)
    service = _graph_service()
    assert list(service.cypher({"cypher": "MATCH (n) RETURN n"})) == ["error"]
    assert drivers[0].closed is True
    # The next call builds a fresh driver instead of reusing the broken one.
    assert list(service.cypher({"cypher": "MATCH (n) RETURN n"})) == ["error"]
    assert len(drivers) == 2


def test_graph_schema_lists_labels_relationships_and_properties(monkeypatch):
    def handler(statement):
        if "db.labels" in statement:
            return _FakeResult(
                ["label"], [_FakeRecord(["Patient"]), _FakeRecord(["Herb"])]
            )
        if "db.relationshipTypes" in statement:
            return _FakeResult(["relationshipType"], [_FakeRecord(["就诊"])])
        return _FakeResult(["keys"], [_FakeRecord([["name", "gender"]])])

    _install_fake_neo4j(monkeypatch, handler)
    service = _graph_service()
    result = service.schema()
    assert result["labels"] == ["Herb", "Patient"]
    assert result["relationship_types"] == ["就诊"]
    assert result["properties"]["Patient"] == ["gender", "name"]


# --- tools + SDK wiring --------------------------------------------------------


def test_tools_are_registered_read_only_and_approval_free():
    for name in ("his_schema", "his_query", "tcm_graph_query"):
        tool = get_tool(name)
        assert tool is not None, name
        assert tool.read_only is True
        assert tool.requires_approval is False
        assert tool.screen_untrusted_output is True
    assert get_tool("his_query").host_method == "his_query"
    assert get_tool("tcm_graph_query").host_method == "tcm_cypher"


class _StubRuntime:
    def __init__(self):
        self.calls = []

    def invoke(self, method, *args):
        self.calls.append((method, args))
        return {"method": method}


def test_his_tools_forward_through_the_context():
    runtime = _StubRuntime()
    assert HisSchemaTool().execute(runtime, {}) == {"method": "his_schema"}
    HisQueryTool().execute(runtime, {"sql": "SELECT 1", "limit": 5})
    assert runtime.calls[-1] == ("his_query", ({"sql": "SELECT 1", "limit": 5},))


def test_tcm_graph_tool_action_routing():
    runtime = _StubRuntime()
    tool = TcmGraphQueryTool()
    assert tool.execute(runtime, {"action": "schema"}) == {"method": "tcm_schema"}
    tool.execute(runtime, {"cypher": "MATCH (n) RETURN n", "limit": 3})
    assert runtime.calls[-1] == (
        "tcm_cypher",
        ({"cypher": "MATCH (n) RETURN n", "limit": 3},),
    )
    assert list(tool.execute(runtime, {})) == ["error"]
    assert list(tool.execute(runtime, {"action": "write"})) == ["error"]


def test_host_sdk_namespaces_route_and_shape_results():
    calls = []

    def fake_call(method, args):
        calls.append((method, args))
        if method.endswith("schema"):
            return {"ok": True, "method": method}
        return {"columns": ["a"], "rows": [[1], [2]], "rowcount": 2, "truncated": False}

    host = build_host(fake_call, mode="repl")
    assert host.his.schema()["method"] == "his_schema"
    assert host.tcm.schema()["method"] == "tcm_schema"
    frame = host.his.query("SELECT 1", limit=7)
    graph = host.tcm.cypher("MATCH (n) RETURN n", limit=9)
    assert calls[-2] == ("his_query_kernel", [{"sql": "SELECT 1", "limit": 7}])
    assert calls[-1] == ("tcm_cypher", [{"cypher": "MATCH (n) RETURN n", "limit": 9}])
    if importlib.util.find_spec("pandas") is not None:
        assert list(frame.columns) == ["a"] and len(frame) == 2
        assert len(graph) == 2
    else:
        assert frame["rows"] == [[1], [2]]
        assert graph["columns"] == ["a"]


def test_dispatcher_routes_his_and_tcm_methods(his_db, monkeypatch):
    from openai4s.config import Config
    from openai4s.host_dispatch import HostDispatcher

    monkeypatch.setenv("OPENAI4S_HIS_SQLITE_PATH", str(his_db))
    monkeypatch.setattr(
        HisService,
        "_pg_connect",
        lambda self: (_ for _ in ()).throw(RuntimeError("pg down")),
    )
    dispatcher = HostDispatcher(Config())
    result = dispatcher(
        "his_query", [{"sql": "SELECT name FROM dept ORDER BY dept_id"}]
    )
    assert result["source"] == "sqlite"
    assert result["rows"] == [["肿瘤科"], ["乳腺科"]]
    schema = dispatcher("his_schema", [])
    assert "dept" in schema["tables"]
    tcm = dispatcher("tcm_cypher", [{"cypher": "MATCH (n) CREATE (x)"}])
    assert "error" in tcm


def test_dispatcher_kernel_channel_uses_kernel_cap(his_db, monkeypatch):
    from openai4s.config import Config
    from openai4s.host.his import KERNEL_MAX_LIMIT, MAX_LIMIT
    from openai4s.host_dispatch import HostDispatcher

    monkeypatch.setenv("OPENAI4S_HIS_SQLITE_PATH", str(his_db))
    monkeypatch.setattr(
        HisService,
        "_pg_connect",
        lambda self: (_ for _ in ()).throw(RuntimeError("pg down")),
    )
    dispatcher = HostDispatcher(Config())
    # The kernel-only method exists beside the tool path and honours limits
    # past the tool ceiling (clamped at KERNEL_MAX_LIMIT instead).
    result = dispatcher(
        "his_query_kernel",
        [{"sql": "SELECT name FROM dept", "limit": MAX_LIMIT + 1}],
    )
    assert result["rowcount"] == 2
    assert result["source"] == "sqlite"
    assert MAX_LIMIT < KERNEL_MAX_LIMIT
