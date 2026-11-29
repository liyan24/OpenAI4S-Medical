"""Offline contracts for the remaining schema-normalized scientific connectors."""

from __future__ import annotations

import json
import urllib.parse

import pytest

from openai4s.host.science import ScienceConnectorError, ScienceConnectorService

pytestmark = pytest.mark.stubbed_backend

ARXIV_XML = """<?xml version="1.0" encoding="UTF-8"?>
<feed xmlns="http://www.w3.org/2005/Atom"
      xmlns:arxiv="http://arxiv.org/schemas/atom">
  <entry>
    <id>https://arxiv.org/abs/2401.12345v2</id>
    <updated>2024-02-02T00:00:00Z</updated>
    <published>2024-01-20T00:00:00Z</published>
    <title>Structured scientific agents</title>
    <summary>A reproducible agent study.</summary>
    <author><name>Ada Researcher</name></author>
    <category term="cs.AI" />
    <arxiv:doi>10.1234/example</arxiv:doi>
  </entry>
</feed>
"""


RESPONSES = {
    "api.openalex.org": {
        "meta": {"next_cursor": "next-page-token"},
        "results": [
            {
                "id": "https://openalex.org/W123",
                "display_name": "Scientific foundation models",
                "doi": "https://doi.org/10.1234/foundation",
                "publication_year": 2025,
                "type": "article",
                "authorships": [{"author": {"display_name": "Grace Scientist"}}],
                "concepts": [{"display_name": "Machine learning"}],
                "cited_by_count": 12,
                "open_access": {"is_oa": True},
                "language": "en",
            }
        ],
    },
}


class FakeFetch:
    def __init__(self) -> None:
        self.calls: list[tuple[str, str, float, int]] = []

    def __call__(self, url: str, fmt: str, timeout: float, max_chars: int) -> str:
        self.calls.append((url, fmt, timeout, max_chars))
        host = urllib.parse.urlsplit(url).hostname
        if host == "export.arxiv.org":
            return ARXIV_XML
        return json.dumps(RESPONSES[host])


@pytest.mark.parametrize(
    ("database", "query", "filters", "expected_id", "expected_type"),
    [
        ("arxiv", "scientific agents", {}, "2401.12345v2", "preprint"),
        ("openalex", "foundation models", {"year_from": 2024}, "W123", "work"),
    ],
)
def test_each_connector_returns_the_common_record_schema(
    database, query, filters, expected_id, expected_type
):
    fetch = FakeFetch()
    service = ScienceConnectorService(fetch)

    result = service.search(database, query, limit=5, filters=filters)

    assert result["database"] == database
    assert result["count"] == 1
    assert result["results"][0]["id"] == expected_id
    assert result["results"][0]["type"] == expected_type
    assert set(result["results"][0]) == {"id", "title", "url", "type", "attributes"}
    assert result["request_url"].startswith("https://")
    assert len(fetch.calls) == 1
    assert fetch.calls[0][2:] == (30.0, 5_000_000)


def test_database_catalog_covers_the_remaining_default_sources():
    service = ScienceConnectorService(FakeFetch())

    assert service.list_databases()["count"] == 2
    assert {item["id"] for item in service.list_databases()["databases"]} == {
        "arxiv",
        "openalex",
    }
    assert {item["id"] for item in service.list_databases("ml")["databases"]} == {
        "arxiv",
        "openalex",
    }
    assert {item["id"] for item in service.list_databases("physics")["databases"]} == {
        "arxiv",
        "openalex",
    }
    with pytest.raises(ScienceConnectorError, match="unknown science domain"):
        service.list_databases("astrology")


def test_openalex_filters_and_cursor_are_encoded_without_arbitrary_urls():
    fetch = FakeFetch()
    service = ScienceConnectorService(fetch)

    result = service.search(
        "openalex",
        "genome model",
        cursor="opaque-token",
        filters={"year_from": 2020, "year_to": 2025, "work_type": "article"},
    )

    query = urllib.parse.parse_qs(urllib.parse.urlsplit(result["request_url"]).query)
    assert query["cursor"] == ["opaque-token"]
    assert query["filter"] == [
        "from_publication_date:2020-01-01,to_publication_date:2025-12-31,type:article"
    ]
    assert result["next_cursor"] == "next-page-token"
    assert result["provenance"]["filters"] == {
        "year_from": 2020,
        "year_to": 2025,
        "work_type": "article",
    }
    assert result["provenance"]["response_sha256"]


def test_arxiv_cursor_is_a_bounded_offset():
    fetch = FakeFetch()

    result = ScienceConnectorService(fetch).search(
        "arxiv", "scientific agents", limit=1, cursor="4"
    )

    params = urllib.parse.parse_qs(urllib.parse.urlsplit(result["request_url"]).query)
    assert params["start"] == ["4"]
    assert params["max_results"] == ["1"]
    assert result["next_cursor"] == "5"
    with pytest.raises(ScienceConnectorError, match="cursor"):
        ScienceConnectorService(fetch).search("arxiv", "x", cursor="not-a-cursor")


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
def test_removed_databases_are_unknown_before_network(database):
    fetch = FakeFetch()

    with pytest.raises(ScienceConnectorError, match="unknown scientific database"):
        ScienceConnectorService(fetch).search(database, "x")

    assert fetch.calls == []


@pytest.mark.parametrize(
    ("kwargs", "message"),
    [
        ({"database": "unknown", "query": "x"}, "unknown scientific database"),
        ({"database": "arxiv", "query": ""}, "must not be empty"),
        ({"database": "arxiv", "query": "x", "limit": 0}, "between 1 and 50"),
        (
            {
                "database": "openalex",
                "query": "x",
                "filters": {"year_from": 2025, "year_to": 2020},
            },
            "must not exceed",
        ),
        (
            {
                "database": "openalex",
                "query": "x",
                "filters": {"url": "https://example.org"},
            },
            "unknown science filters",
        ),
        (
            {
                "database": "arxiv",
                "query": "x",
                "filters": {"year_from": 2024},
            },
            "arXiv does not support filter.*year_from",
        ),
    ],
)
def test_invalid_searches_fail_before_network(kwargs, message):
    fetch = FakeFetch()
    service = ScienceConnectorService(fetch)

    with pytest.raises(ScienceConnectorError, match=message):
        service.search(**kwargs)

    assert fetch.calls == []


def test_invalid_upstream_schema_is_a_bounded_connector_error():
    service = ScienceConnectorService(lambda *_args: json.dumps({"unexpected": []}))

    with pytest.raises(ScienceConnectorError, match="OpenAlex.*unexpected"):
        service.search("openalex", "foundation models")


def test_invalid_arxiv_xml_is_a_bounded_connector_error():
    service = ScienceConnectorService(lambda *_args: "not XML")

    with pytest.raises(ScienceConnectorError, match="arXiv returned invalid Atom XML"):
        service.search("arxiv", "scientific agents")


def test_result_limit_is_applied_to_normalized_records():
    row = RESPONSES["api.openalex.org"]["results"][0]
    payload = {
        "meta": {"next_cursor": None},
        "results": [
            dict(row, id=f"https://openalex.org/W{index}") for index in range(3)
        ],
    }
    service = ScienceConnectorService(lambda *_args: json.dumps(payload))

    result = service.search("openalex", "x", limit=2)

    assert result["count"] == len(result["results"]) == 2
    assert [item["id"] for item in result["results"]] == ["W0", "W1"]
