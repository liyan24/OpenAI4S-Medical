"""Connector manifests describe the fields the remaining adapters actually need."""

from __future__ import annotations

import copy
import json

import pytest

from openai4s.host import stage10_science as stage10_mod
from openai4s.host.connector_manifest import (
    CANARY_IDS,
    EACH,
    MANIFEST_BY_ID,
    MANIFESTS,
    present,
    resolve,
)
from openai4s.host.science import DATABASES, ScienceConnectorService
from openai4s.host.stage10_science import STAGE10_DATABASES
from tests.test_science_connectors import RESPONSES
from tests.test_stage10_connectors import PUBMED_SUMMARY, TRIALS

pytestmark = pytest.mark.stubbed_backend


@pytest.fixture(autouse=True)
def _clear_stage10_cache():
    with stage10_mod._CACHE_LOCK:
        stage10_mod._CACHE.clear()
    yield
    with stage10_mod._CACHE_LOCK:
        stage10_mod._CACHE.clear()


# manifest id -> (database id, upstream fixture, probe query, stage10 flag)
_PROBE = {
    "arxiv": ("arxiv", None, "electron", False),
    "openalex": (
        "openalex",
        RESPONSES["api.openalex.org"],
        "CRISPR",
        False,
    ),
    "pubmed": ("pubmed", PUBMED_SUMMARY, "BRCA2", True),
    "clinicaltrials": ("clinicaltrials", TRIALS, "BRCA", True),
}


def _service_returning(document, *, stage10=False):
    body = json.dumps(document)

    def fetch(url, fmt, timeout, max_chars):
        return body

    return ScienceConnectorService(fetch=fetch, stage10=stage10)


def test_every_remaining_science_database_has_exactly_one_manifest():
    database_ids = {db.id for db in DATABASES + STAGE10_DATABASES}
    manifest_ids = set(MANIFEST_BY_ID)

    assert (
        manifest_ids
        == database_ids
        == {
            "arxiv",
            "openalex",
            "pubmed",
            "clinicaltrials",
        }
    )
    assert len(MANIFESTS) == len(MANIFEST_BY_ID) == 4


def test_openalex_keeps_the_default_live_canary():
    assert CANARY_IDS == ("openalex",)


def test_every_probe_query_is_non_empty():
    for manifest in MANIFESTS:
        assert manifest.probe_query.strip(), f"{manifest.id} has no probe query"


@pytest.mark.parametrize("manifest", MANIFESTS, ids=lambda m: m.id)
def test_required_paths_exist_in_the_connector_fixture(manifest):
    _database_id, fixture, _query, _stage10 = _PROBE[manifest.id]
    if fixture is None:
        assert manifest.required == ()
        return
    for path in manifest.required:
        assert resolve(
            fixture, path
        ), f"{manifest.id}: required path {path} is absent from its own fixture"


def _delete_first(document, path):
    """Remove the leaf reached by ``path`` from the first matching array row."""
    node = document
    for i, step in enumerate(path):
        if step is EACH:
            if not isinstance(node, list) or not node:
                return document
            node = node[0]
        elif i == len(path) - 1:
            if isinstance(node, dict):
                node.pop(step, None)
        else:
            node = node.get(step) if isinstance(node, dict) else None
            if node is None:
                return document
    return document


@pytest.mark.parametrize("manifest", MANIFESTS, ids=lambda m: m.id)
def test_every_required_path_is_load_bearing(manifest):
    database_id, fixture, query, stage10 = _PROBE[manifest.id]
    if fixture is None or not manifest.required:
        pytest.skip("XML or dynamic multi-response source has no static JSON paths")

    healthy = _service_returning(fixture, stage10=stage10).search(
        database_id, query, limit=5
    )
    assert healthy["results"], f"{manifest.id} fixture should yield a record"

    for index, path in enumerate(manifest.required):
        broken_doc = _delete_first(copy.deepcopy(fixture), path)
        result = _service_returning(broken_doc, stage10=stage10).search(
            database_id, f"{query}-mutation-{index}", limit=5
        )
        assert not result[
            "results"
        ], f"{manifest.id}: deleting required path {path} still returned a record"


def test_resolve_fans_out_over_array_elements():
    doc = {"results": [{"id": "a"}, {"id": "b"}, {"no_id": "c"}]}
    assert resolve(doc, ("results", EACH, "id")) == ["a", "b"]


def test_resolve_returns_empty_for_an_absent_path():
    assert resolve({"results": [{"x": 1}]}, ("results", EACH, "id")) == []
    assert resolve({}, ("results",)) == []


def test_a_manifest_reports_a_missing_required_path():
    manifest = MANIFEST_BY_ID["openalex"]
    healthy = {"results": [{"id": "https://openalex.org/W1"}]}
    drifted = {"results": [{"openalex_id": "W1"}]}

    assert manifest.check(healthy)["required"] == []
    assert manifest.check(drifted)["required"] == ["results.[].id"]


def test_a_required_field_emptied_to_null_is_drift():
    manifest = MANIFEST_BY_ID["openalex"]
    drift = manifest.check({"results": [{"id": None}]})
    assert drift["required"] == ["results.[].id"]


def test_a_required_field_emptied_to_an_empty_string_is_drift():
    manifest = MANIFEST_BY_ID["openalex"]
    drift = manifest.check({"results": [{"id": ""}]})
    assert drift["required"] == ["results.[].id"]


def test_one_usable_value_among_nulls_is_still_present():
    manifest = MANIFEST_BY_ID["openalex"]
    drift = manifest.check(
        {"results": [{"id": None}, {"id": "https://openalex.org/W1"}]}
    )
    assert drift["required"] == []


def test_a_falsy_but_real_value_is_not_drift():
    assert present(
        {"results": [{"cited_by_count": 0}]}, ("results", EACH, "cited_by_count")
    )
    assert present({"results": [{"is_oa": False}]}, ("results", EACH, "is_oa"))


def test_resolve_still_reports_what_the_document_literally_contains():
    assert resolve({"results": [{"id": None}]}, ("results", EACH, "id")) == [None]
