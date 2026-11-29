"""Deployment-wide input paths disabled by the medical deployment."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from openai4s.config import Config, RoadmapFeatureFlags
from openai4s.host_dispatch import build_dispatcher
from openai4s.server import gateway as gateway_mod
from openai4s.tools import REGISTRY
from openai4s.tools.catalog import SessionToolCatalog
from openai4s.tools.registry import get_tool
from openai4s.tools.science import ScienceListDatabasesTool, ScienceSearchTool

_DISABLED_TOOLS = {
    "science_import_dataset",
    "project_list_dir",
    "project_glob",
    "project_grep",
    "project_read_file",
    "project_import_file",
}


class _Hub:
    def emitter(self, _root_frame_id):
        return lambda _event: None

    def broadcast(self, _root_frame_id, _event):
        return None


def test_disabled_dataset_and_project_tools_are_not_registered_or_grouped():
    names = {tool.name for tool in REGISTRY}

    assert names.isdisjoint(_DISABLED_TOOLS)
    assert all(get_tool(name) is None for name in _DISABLED_TOOLS)
    groups = SessionToolCatalog().group_metadata()
    core = next(group for group in groups if group["id"] == "core")
    science = next(group for group in groups if group["id"] == "science")
    assert not any(name.startswith("project_") for name in core["tools"])
    assert set(science["tools"]) == {"science_list_dbs", "science_search"}


@pytest.mark.parametrize("method", ["science_import_dataset", "project_import_file"])
def test_host_dispatcher_soft_disables_dataset_and_project_imports(tmp_path, method):
    dispatcher = build_dispatcher(
        Config(data_dir=tmp_path / "data"), workspace=tmp_path / "workspace"
    )

    result = dispatcher(method, [{}])

    assert set(result) == {"error"}
    assert f"{method} is disabled in this deployment" in result["error"]


def _call_api(tmp_path, method, sub):
    cfg = Config(data_dir=tmp_path / "data")
    runner = gateway_mod.SessionRunner(cfg, _Hub(), start_idle_sweeper=False)
    handler_cls = gateway_mod.make_handler(cfg, _Hub(), runner)
    handler = object.__new__(handler_cls)
    handler.path = "/api/v1" + sub
    responses = []
    handler._json = lambda body, code=200: responses.append((code, body))
    try:
        handler._api(method, sub)
    finally:
        runner.close()
    assert responses
    return responses[-1]


def test_upload_route_is_forbidden_with_the_stable_error_code(tmp_path):
    status, body = _call_api(tmp_path, "POST", "/uploads")

    assert status == 403
    assert body == {
        "error": "file upload is disabled in this deployment",
        "code": "upload_disabled",
    }


def test_team_file_upload_route_no_longer_exists(tmp_path):
    status, body = _call_api(tmp_path, "POST", "/files/upload?dir=/tmp&name=x.txt")

    assert status == 404
    assert body["error"] == "not found"
    assert body["method"] == "POST"


def test_science_catalog_contains_two_default_and_four_stage10_databases():
    default = ScienceListDatabasesTool().execute(None, {"domain": "all"})
    enabled = ScienceListDatabasesTool().execute(
        SimpleNamespace(
            cfg=Config(
                roadmap_features=RoadmapFeatureFlags(stage10_scientific_connectors=True)
            )
        ),
        {"domain": "all"},
    )

    assert default["count"] == 2
    assert {item["id"] for item in default["databases"]} == {"arxiv", "openalex"}
    assert enabled["count"] == 4
    assert {item["id"] for item in enabled["databases"]} == {
        "arxiv",
        "openalex",
        "pubmed",
        "clinicaltrials",
    }


@pytest.mark.parametrize(
    "database",
    [
        "zenodo",
        "uniprot",
        "pdb",
        "ensembl",
        "chembl",
        "pubchem",
        "string",
        "bindingdb",
        "clinvar",
    ],
)
def test_removed_science_databases_soft_fail_as_unknown(database):
    result = ScienceSearchTool().execute(None, {"database": database, "query": "x"})

    assert set(result) == {"error"}
    assert "unknown scientific database" in result["error"]
