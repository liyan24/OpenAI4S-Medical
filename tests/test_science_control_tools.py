"""Control-plane and in-kernel surfaces for scientific database search."""

from __future__ import annotations

import pytest

from openai4s.sdk.host import _Host
from openai4s.tools.catalog import SessionToolCatalog
from openai4s.tools.registry import get_tool
from openai4s.tools.science import ScienceListDatabasesTool, ScienceSearchTool


def test_science_tools_are_two_flat_schema_checked_registry_entries():
    catalog = ScienceListDatabasesTool()
    search = ScienceSearchTool()

    assert get_tool("science_list_dbs") == catalog
    assert get_tool("science_search") == search
    assert catalog.requires_approval is False
    assert search.needs_network is True
    assert search.read_only is False
    assert search.writes_files is True
    assert search.derived_write_path is True
    assert search.side_effect_class == "workspace_write"
    assert search.screen_untrusted_output is True
    assert search.permission_target({"database": "openalex"}) == "openalex"
    assert search.resource_keys({"database": "openalex"}) == (
        "network:science/openalex",
    )
    assert search.validation_error(
        {"database": "openalex", "query": "insulin", "filters": {"url": "x"}}
    )


def test_science_schema_exposes_only_remaining_databases_and_filters():
    parameters = ScienceSearchTool.parameters

    assert parameters["properties"]["database"]["enum"] == [
        "arxiv",
        "openalex",
        "pubmed",
        "clinicaltrials",
    ]
    assert set(parameters["properties"]["filters"]["properties"]) == {
        "year_from",
        "year_to",
        "work_type",
    }
    search = ScienceSearchTool()
    assert (
        search.validation_error(
            {
                "database": "openalex",
                "query": "scientific agents",
                "filters": {"year_from": 2020, "work_type": "article"},
            }
        )
        is None
    )
    for database in ("string", "bindingdb", "uniprot", "clinvar"):
        assert search.validation_error({"database": database, "query": "x"})


def test_science_catalog_executes_without_network():
    result = ScienceListDatabasesTool().execute(None, {"domain": "chemistry"})

    assert {item["id"] for item in result["databases"]} == {"openalex"}
    assert result["databases"][0]["filters"] == ["year_from", "year_to", "work_type"]


@pytest.mark.parametrize("query", ["STRING", "BindingDB"])
def test_removed_connector_names_do_not_activate_science_tools(query):
    catalog = SessionToolCatalog()

    result = catalog.search_capabilities(query)
    specs = catalog.specs_for([{"role": "user", "content": query}])

    assert "science" not in {group["id"] for group in result["matched_groups"]}
    assert {"science_search", "science_list_dbs"}.isdisjoint(
        {spec.name for spec in specs}
    )


@pytest.mark.parametrize("database", ["string", "bindingdb"])
def test_removed_connector_returns_unknown_database_soft_error(database):
    result = ScienceSearchTool().execute(None, {"database": database, "query": "x"})

    assert set(result) == {"error"}
    assert "unknown scientific database" in result["error"]


def test_host_science_sdk_encodes_only_top_level_wire_fields():
    calls = []

    def host_call(method, args):
        calls.append((method, args))
        return {"ok": True}

    host = _Host(host_call)
    assert host.science.list_databases("literature") == {"ok": True}
    assert host.science.search(
        "openalex",
        "protein language model",
        limit=7,
        cursor="next",
        filters={"year_from": 2024},
    ) == {"ok": True}

    assert calls == [
        ("science_list_dbs", [{"domain": "literature"}]),
        (
            "science_search",
            [
                {
                    "database": "openalex",
                    "query": "protein language model",
                    "limit": 7,
                    "cursor": "next",
                    "filters": {"year_from": 2024},
                    "timeout": 30.0,
                }
            ],
        ),
    ]
