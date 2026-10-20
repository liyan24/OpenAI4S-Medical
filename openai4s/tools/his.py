"""Read-only control tools for the HIS database and the TCM knowledge graph.

The guardrails live host-side in [`openai4s.host.his`](../host/his.py) and
[`openai4s.host.tcm_graph`](../host/tcm_graph.py); these classes only declare
the schema and policy metadata and forward through the dispatcher envelope.
Both data sources sit on the deployment's private container network rather
than the public Internet, so — like the MCP tools — they screen their
untrusted output without claiming Internet egress.
"""

from __future__ import annotations

from typing import Any

from openai4s.host.his import ALLOWED_TABLES
from openai4s.tools.base import Tool
from openai4s.tools.contexts import ControlToolContext

_HIS_TABLES = ", ".join(sorted(ALLOWED_TABLES))


class HisSchemaTool(Tool):
    """List the whitelisted HIS clinical tables and their columns."""

    name = "his_schema"
    host_method = "his_schema"
    description = (
        "List the queryable hospital HIS clinical tables and their columns "
        f"({_HIS_TABLES}). raw_json payload columns are never exposed."
    )
    parameters = {"properties": {}, "required": []}
    requires_approval = False
    screen_untrusted_output = True
    resource_key_prefix = "database"
    resource_target_default = "his_schema"

    def execute(self, runtime: ControlToolContext, arguments: dict) -> dict:
        del arguments
        return runtime.invoke(self.host_method)


class HisQueryTool(Tool):
    """Run one guarded read-only SQL statement against the HIS database."""

    name = "his_query"
    host_method = "his_query"
    description = (
        "Run one bounded read-only SQL query against the hospital HIS clinical "
        "database (PostgreSQL first, automatic read-only SQLite fallback; the "
        "result's `source` field says which answered). Only a single SELECT or "
        "WITH statement over these whitelisted tables is allowed: "
        f"{_HIS_TABLES}. Multi-statement SQL, writes, and raw_json columns are "
        "refused. Write portable SQL that both PostgreSQL and SQLite accept "
        "(e.g. LIMIT instead of TOP, || or CONCAT-safe expressions). Rows are "
        "capped by limit (default 1000, hard ceiling 10000); queries without "
        "LIMIT are wrapped automatically."
    )
    parameters = {
        "properties": {
            "sql": {
                "type": "string",
                "minLength": 1,
                "maxLength": 100000,
                "description": "One read-only SELECT or WITH statement over the whitelisted HIS tables.",
            },
            "limit": {
                "type": "integer",
                "minimum": 1,
                "maximum": 10000,
                "description": "Maximum rows returned (default 1000, capped at 10000).",
            },
        },
        "required": ["sql"],
    }
    requires_approval = False
    screen_untrusted_output = True
    output_limit = 100_000
    resource_key_prefix = "database"
    resource_target_default = "his_query"

    def execute(self, runtime: ControlToolContext, arguments: dict) -> Any:
        return runtime.invoke(self.host_method, dict(arguments))


class TcmGraphQueryTool(Tool):
    """Inspect or query the Neo4j TCM knowledge graph, read-only."""

    name = "tcm_graph_query"
    host_method = "tcm_cypher"
    description = (
        "Query the TCM knowledge graph (Neo4j) with a read-only Cypher "
        "statement, or inspect its schema with action='schema'. "
        "Nodes: Patient{patient_key,gender,birth_year}, "
        "Visit{visit_key,visit_time,visit_seq,dept_id}, Dept{dept_id,name}, "
        "Doctor{doctor_key}, DiseaseTCM{name}, DiseaseWM{name}, Syndrome{name}, "
        "Symptom{name,category}, Herb{name}, Formula{rx_key,name,match_score}. "
        "Relationships (Chinese names): (Patient)-[:就诊]->(Visit), "
        "(Visit)-[:属于科室]->(Dept), (Visit)-[:接诊医生]->(Doctor), "
        "(Visit)-[:诊断为{certainty}]->(DiseaseTCM|DiseaseWM), "
        "(Visit)-[:辨证为{source,is_stage}]->(Syndrome), "
        "(Visit)-[:表现为{source}]->(Symptom), (Visit)-[:开出]->(Formula), "
        "(Formula)-[:包含{processing,dose_value,dose_unit}]->(Herb), "
        "(Visit)-[:下一次就诊]->(Visit). "
        "Write/admin keywords (CREATE, MERGE, DELETE, SET, DROP, DETACH, dbms, "
        "apoc, …) are refused; rows are capped by limit (default 1000, ceiling "
        "10000) and a LIMIT is appended when the query lacks one."
    )
    parameters = {
        "properties": {
            "action": {
                "type": "string",
                "enum": ["query", "schema"],
                "description": "'query' (default) runs cypher; 'schema' lists labels, relationship types, and sampled properties.",
            },
            "cypher": {
                "type": "string",
                "minLength": 1,
                "maxLength": 100000,
                "description": "One read-only Cypher statement (required for action='query').",
            },
            "limit": {
                "type": "integer",
                "minimum": 1,
                "maximum": 10000,
                "description": "Maximum rows returned (default 1000, capped at 10000).",
            },
        },
        "required": [],
    }
    requires_approval = False
    screen_untrusted_output = True
    output_limit = 100_000
    resource_key_prefix = "database"
    resource_target_default = "tcm_graph"

    def execute(self, runtime: ControlToolContext, arguments: dict) -> Any:
        spec = dict(arguments)
        action = str(spec.pop("action", None) or "query").strip().lower()
        if action == "schema":
            return runtime.invoke("tcm_schema")
        if action != "query":
            return {"error": f"tcm_graph_query: unknown action {action!r}"}
        if not str(spec.get("cypher") or "").strip():
            return {"error": "tcm_graph_query: 'cypher' is required for action 'query'"}
        return runtime.invoke("tcm_cypher", spec)


__all__ = ["HisQueryTool", "HisSchemaTool", "TcmGraphQueryTool"]
