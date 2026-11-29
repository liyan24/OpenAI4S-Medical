"""Schema-normalized access to public scientific databases.

The connectors are deliberately thin: they construct fixed, allowlisted API
URLs, use the existing :mod:`openai4s.webtools` fetch path, and normalize a
small useful subset of each upstream schema.  They do not replace code cells;
their stable records are designed to be looped over and joined inside the
persistent Python kernel.
"""

from __future__ import annotations

import hashlib
import json
import re
import time
import urllib.parse
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from typing import Any, Callable, Mapping


class ScienceConnectorError(RuntimeError):
    """A public API failed or returned a schema the connector cannot trust."""


@dataclass(frozen=True, slots=True)
class ScienceDatabase:
    id: str
    label: str
    description: str
    domains: tuple[str, ...]
    record_type: str
    query_hint: str
    filters: tuple[str, ...] = ()

    def public(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "label": self.label,
            "description": self.description,
            "domains": list(self.domains),
            "record_type": self.record_type,
            "query_hint": self.query_hint,
            "filters": list(self.filters),
        }


DATABASES: tuple[ScienceDatabase, ...] = (
    ScienceDatabase(
        "arxiv",
        "arXiv",
        "Open preprints across ML, physics, mathematics, and related fields.",
        ("literature", "ml", "physics"),
        "preprint",
        "arXiv API expression or free text searched across all fields.",
    ),
    ScienceDatabase(
        "openalex",
        "OpenAlex",
        "Scholarly works, authors, concepts, venues, citations, and open access.",
        ("literature", "ml", "physics", "biology", "chemistry"),
        "work",
        "Title, abstract, author, concept, DOI, or general scholarly text.",
        ("year_from", "year_to", "work_type"),
    ),
)

_DATABASE_BY_ID = {database.id: database for database in DATABASES}
_DOMAINS = frozenset({"all", "biology", "chemistry", "literature", "ml", "physics"})
_FILTERS = frozenset(
    {
        "organism_id",
        "species",
        "year_from",
        "year_to",
        "work_type",
        "required_score",
        "network_type",
        "cutoff",
        "affinity_type",
    }
)
_MAX_RESPONSE_CHARS = 5_000_000

#: Bumped whenever the shape a record is normalized into changes. Two results
#: with the same upstream bytes but different normalization versions are not
#: the same evidence, and without this a reader has no way to tell.
NORMALIZATION_VERSION = 1


class ScienceConnectorService:
    """Query fixed public APIs and return one stable cross-database envelope."""

    def __init__(
        self,
        # A fetch may answer with the content alone, or with a mapping that
        # also describes the raw response bytes. See _retrieve.
        fetch: Callable[[str, str, float, int], str | Mapping[str, Any]] | None = None,
        *,
        stage10: bool = False,
    ) -> None:
        self._fetch = fetch or self._default_fetch
        # Upstream responses observed during the call in flight. Reset per
        # search so one query never inherits another's provenance.
        self._responses: list[dict[str, Any]] = []
        self._stage10 = bool(stage10)

    def _catalog(self) -> tuple[ScienceDatabase, ...]:
        if not self._stage10:
            return DATABASES
        from openai4s.host.stage10_science import STAGE10_DATABASES

        return DATABASES + STAGE10_DATABASES

    def list_databases(self, domain: str = "all") -> dict[str, Any]:
        selected = str(domain or "all").strip().lower()
        if selected not in _DOMAINS:
            raise ScienceConnectorError(
                f"unknown science domain {selected!r}; choose one of: "
                + ", ".join(sorted(_DOMAINS))
            )
        databases = [
            database.public()
            for database in self._catalog()
            if selected == "all" or selected in database.domains
        ]
        return {
            "domain": selected,
            "count": len(databases),
            "databases": databases,
            "result_schema": {
                "id": "stable source identifier",
                "title": "human-readable record title",
                "url": "canonical public record URL",
                "type": "normalized record kind",
                "attributes": "source-specific typed fields",
            },
        }

    def search(
        self,
        database: str,
        query: str,
        *,
        limit: int = 10,
        cursor: str | None = None,
        filters: Mapping[str, Any] | None = None,
        timeout: float = 30.0,
    ) -> dict[str, Any]:
        database_id = str(database or "").strip().lower()
        metadata = {item.id: item for item in self._catalog()}.get(database_id)
        if metadata is None:
            known = ", ".join(item.id for item in self._catalog())
            raise ScienceConnectorError(
                f"unknown scientific database {database_id!r}; choose one of: " + known
            )
        raw_query = str(query or "")
        if database_id == "string":
            # STRING uses line breaks as identifier separators. The prose
            # normalization used by other sources would merge a protein set
            # into one unresolved identifier before the adapter saw it.
            normalized_query = "\n".join(
                " ".join(line.split())
                for line in raw_query.splitlines()
                if line.strip()
            )
        else:
            normalized_query = " ".join(raw_query.split())
        if not normalized_query:
            raise ScienceConnectorError("science query must not be empty")
        if len(normalized_query) > 500:
            raise ScienceConnectorError("science query is limited to 500 characters")
        requested_limit = int(limit)
        if not 1 <= requested_limit <= 50:
            raise ScienceConnectorError("science result limit must be between 1 and 50")
        requested_timeout = float(timeout)
        if not 1 <= requested_timeout <= 120:
            raise ScienceConnectorError(
                "science timeout must be between 1 and 120 seconds"
            )
        clean_filters = self._filters(filters)
        active_filters = {
            key: value
            for key, value in clean_filters.items()
            if value not in (None, "")
        }
        unsupported_filters = sorted(set(active_filters) - set(metadata.filters))
        if unsupported_filters:
            raise ScienceConnectorError(
                f"{metadata.label} does not support filter(s): "
                + ", ".join(unsupported_filters)
            )

        adapter = getattr(self, f"_search_{database_id}", None)
        if adapter is None and self._stage10:
            from openai4s.host.stage10_science import SEARCHERS

            searcher = SEARCHERS.get(database_id)
            if searcher is not None:

                def adapter(*args, _search=searcher):
                    return _search(self, *args)

        if adapter is None:
            raise ScienceConnectorError(f"unknown scientific database {database_id!r}")
        self._responses = []
        retrieved_at = int(time.time() * 1000)
        try:
            results, next_cursor, request_url = adapter(
                normalized_query,
                requested_limit,
                str(cursor or ""),
                active_filters,
                requested_timeout,
            )
        except ScienceConnectorError:
            raise
        except Exception as exc:  # noqa: BLE001 - normalize public API failures
            raise ScienceConnectorError(
                f"{metadata.label} request failed: {type(exc).__name__}: {exc}"
            ) from exc
        responses = list(self._responses)
        self._responses = []
        return {
            "database": database_id,
            "source": metadata.label,
            "query": normalized_query,
            "count": len(results),
            "results": results[:requested_limit],
            "next_cursor": next_cursor or None,
            "request_url": request_url,
            # The provenance envelope. Without it a retrieved record cannot
            # answer the two questions that decide whether it is evidence:
            # when was this true, and was it the same bytes I am looking at?
            "provenance": {
                "database": database_id,
                "source": metadata.label,
                "retrieved_at": retrieved_at,
                "request_url": request_url,
                "query": normalized_query,
                "filters": dict(active_filters),
                "normalization_version": NORMALIZATION_VERSION,
                "responses": responses,
                "response_sha256": _combined_digest(responses),
            },
        }

    @staticmethod
    def _filters(filters: Mapping[str, Any] | None) -> dict[str, Any]:
        values = dict(filters or {})
        unknown = sorted(set(values) - _FILTERS)
        if unknown:
            raise ScienceConnectorError(
                "unknown science filters: " + ", ".join(unknown)
            )
        for key in ("year_from", "year_to"):
            if key in values and values[key] not in (None, ""):
                try:
                    values[key] = int(values[key])
                except (TypeError, ValueError) as exc:
                    raise ScienceConnectorError(f"{key} must be an integer") from exc
                if not 1000 <= values[key] <= 3000:
                    raise ScienceConnectorError(f"{key} must be between 1000 and 3000")
        if values.get("year_from") and values.get("year_to"):
            if values["year_from"] > values["year_to"]:
                raise ScienceConnectorError("year_from must not exceed year_to")
        if "required_score" in values and values["required_score"] not in (None, ""):
            score = values["required_score"]
            if isinstance(score, bool) or not isinstance(score, (int, str)):
                raise ScienceConnectorError("required_score must be an integer")
            try:
                values["required_score"] = int(score)
            except (TypeError, ValueError) as exc:
                raise ScienceConnectorError(
                    "required_score must be an integer"
                ) from exc
            if not 0 <= values["required_score"] <= 1000:
                raise ScienceConnectorError("required_score must be between 0 and 1000")
        if values.get("network_type") not in (None, "", "functional", "physical"):
            raise ScienceConnectorError("network_type must be functional or physical")
        return values

    @staticmethod
    def _default_fetch(
        url: str, fmt: str, timeout: float, max_chars: int
    ) -> dict[str, Any]:
        from openai4s import webtools

        response = webtools.web_fetch(
            url,
            fmt=fmt,
            timeout=timeout,
            max_chars=max_chars,
        )
        if response.get("truncated"):
            raise ScienceConnectorError("scientific database response exceeded 5 MB")
        return {
            "content": str(response.get("content") or ""),
            "raw_sha256": response.get("raw_sha256"),
            "raw_bytes": response.get("raw_bytes"),
        }

    def _retrieve(
        self, url: str, fmt: str, timeout: float, max_chars: int
    ) -> tuple[str, dict[str, Any] | None]:
        """Fetch, keeping whatever the transport can say about the raw bytes.

        The injectable ``fetch`` may still return a bare string — a caller
        supplying pre-fetched content has no wire bytes to describe — so both
        shapes are accepted and the difference is recorded rather than papered
        over.
        """
        payload = self._fetch(url, fmt, timeout, max_chars)
        if isinstance(payload, Mapping):
            return str(payload.get("content") or ""), dict(payload)
        return str(payload or ""), None

    def _json(
        self,
        url: str,
        timeout: float,
        *,
        allow_empty: bool = False,
        empty_value: Any = None,
    ) -> Any:
        raw, observed = self._retrieve(url, "json", timeout, _MAX_RESPONSE_CHARS)
        self._observe(url, raw, observed)
        if allow_empty and not raw.strip():
            return empty_value
        try:
            return json.loads(raw)
        except (TypeError, ValueError) as exc:
            raise ScienceConnectorError(
                "scientific database returned invalid JSON"
            ) from exc

    def read_json(self, url: str, timeout: float) -> tuple[Any, list[dict[str, Any]]]:
        """Read one fixed JSON endpoint with only its own response receipts.

        For callers outside `search` (a dataset import resolving its exact
        record) that still need the same transport, byte hashing and
        per-operation provenance scope.
        """
        self._responses = []
        try:
            value = self._json(url, timeout)
            return value, list(self._responses)
        finally:
            self._responses = []

    def _text(self, url: str, timeout: float) -> str:
        raw, observed = self._retrieve(url, "text", timeout, _MAX_RESPONSE_CHARS)
        self._observe(url, raw, observed)
        return raw

    def _observe(
        self, url: str, raw: str, observed: Mapping[str, Any] | None = None
    ) -> None:
        """Note what came back, before anything interprets it.

        Every adapter reaches upstream through `_json`/`_text`, so hashing here
        covers all seven sources without one of them having to remember to.

        The hash is of the **response body as received**, which is not what the
        string reaching this function contains. `web_fetch` decodes with
        ``errors="replace"`` — every invalid byte sequence collapses onto the
        same U+FFFD — and for JSON re-serialises through a load/dump round trip
        that discards the original whitespace entirely. Hashing the string
        therefore answered "do these normalise the same", not "are these the
        same bytes we received", and the recorded length was the normalised
        length rather than what arrived. Evidence provenance promises the
        latter.

        When the transport cannot describe the raw bytes — an injected fetch
        that returns a string — the record says so via ``hashed`` instead of
        quietly presenting a content hash as a response hash.

        A search may make several requests (a query then a detail fetch). All
        of them are kept, in order, because a result assembled from two
        responses is only reproducible if both are named.
        """
        payload = raw if isinstance(raw, str) else ""
        digest = str((observed or {}).get("raw_sha256") or "")
        size = (observed or {}).get("raw_bytes")
        if digest and isinstance(size, int):
            entry = {
                "url": _string(url, 4000),
                "sha256": digest,
                "bytes": int(size),
                "hashed": "response_bytes",
            }
        else:
            encoded = payload.encode("utf-8")
            entry = {
                "url": _string(url, 4000),
                "sha256": hashlib.sha256(encoded).hexdigest(),
                "bytes": len(encoded),
                "hashed": "decoded_content",
            }
        self._responses.append(entry)

    def _search_arxiv(self, query, limit, cursor, filters, timeout):
        del filters
        start = 0
        if cursor:
            try:
                start = max(0, int(cursor))
            except ValueError as exc:
                raise ScienceConnectorError(
                    "arXiv cursor must be a non-negative integer"
                ) from exc
        expression = (
            query
            if re.search(r"\b(?:all|ti|au|abs|cat|id):", query)
            else f"all:{query}"
        )
        params = urllib.parse.urlencode(
            {
                "search_query": expression,
                "start": start,
                "max_results": limit,
                "sortBy": "relevance",
            }
        )
        url = f"https://export.arxiv.org/api/query?{params}"
        raw = self._text(url, timeout)
        try:
            root = ET.fromstring(raw)
        except ET.ParseError as exc:
            raise ScienceConnectorError("arXiv returned invalid Atom XML") from exc
        atom = "{http://www.w3.org/2005/Atom}"
        arxiv = "{http://arxiv.org/schemas/atom}"
        results = []
        for entry in root.findall(f"{atom}entry")[:limit]:
            record_url = _element_text(entry, f"{atom}id")
            identifier = record_url.rsplit("/", 1)[-1]
            if not identifier:
                continue
            authors = [
                _element_text(author, f"{atom}name")
                for author in entry.findall(f"{atom}author")
            ]
            categories = [
                _string(category.attrib.get("term"))
                for category in entry.findall(f"{atom}category")
                if category.attrib.get("term")
            ]
            results.append(
                _record(
                    identifier,
                    _element_text(entry, f"{atom}title") or identifier,
                    record_url or f"https://arxiv.org/abs/{identifier}",
                    "preprint",
                    {
                        "authors": authors[:50],
                        "published": _element_text(entry, f"{atom}published"),
                        "updated": _element_text(entry, f"{atom}updated"),
                        "categories": categories,
                        "doi": _element_text(entry, f"{arxiv}doi"),
                        "abstract": _element_text(entry, f"{atom}summary", 4000),
                    },
                )
            )
        next_cursor = str(start + len(results)) if len(results) == limit else ""
        return results, next_cursor, url

    def _search_openalex(self, query, limit, cursor, filters, timeout):
        params: dict[str, Any] = {
            "search": query,
            "per-page": limit,
            "cursor": cursor or "*",
        }
        clauses = []
        if filters.get("year_from"):
            clauses.append(f"from_publication_date:{filters['year_from']}-01-01")
        if filters.get("year_to"):
            clauses.append(f"to_publication_date:{filters['year_to']}-12-31")
        work_type = str(filters.get("work_type") or "").strip()
        if work_type:
            if not re.fullmatch(r"[A-Za-z0-9_-]{1,50}", work_type):
                raise ScienceConnectorError("work_type contains unsupported characters")
            clauses.append(f"type:{work_type}")
        if clauses:
            params["filter"] = ",".join(clauses)
        url = "https://api.openalex.org/works?" + urllib.parse.urlencode(params)
        payload = self._json(url, timeout)
        rows = payload.get("results") if isinstance(payload, dict) else None
        if not isinstance(rows, list):
            raise ScienceConnectorError("OpenAlex returned an unexpected result schema")
        results = []
        for row in rows[:limit]:
            if not isinstance(row, dict):
                continue
            identifier_url = _string(row.get("id"))
            identifier = identifier_url.rsplit("/", 1)[-1]
            if not identifier:
                continue
            authors = []
            for authorship in row.get("authorships") or []:
                name = _nested(authorship, "author", "display_name")
                if name:
                    authors.append(_string(name))
            concepts = [
                _string(concept.get("display_name"))
                for concept in (row.get("concepts") or [])[:10]
                if isinstance(concept, dict) and concept.get("display_name")
            ]
            doi = _string(row.get("doi"))
            results.append(
                _record(
                    identifier,
                    _string(row.get("display_name")) or identifier,
                    doi or identifier_url,
                    "work",
                    {
                        "doi": doi,
                        "publication_year": row.get("publication_year"),
                        "work_type": _string(row.get("type")),
                        "authors": authors[:50],
                        "concepts": concepts,
                        "cited_by_count": row.get("cited_by_count"),
                        "is_open_access": _nested(row, "open_access", "is_oa"),
                        "language": _string(row.get("language")),
                    },
                )
            )
        meta = payload.get("meta") or {}
        next_cursor = _string(meta.get("next_cursor"), 2000)
        return results, next_cursor, url


def _combined_digest(responses: list[dict[str, Any]]) -> str | None:
    """One hash over every upstream response a search consumed.

    A single value the caller can carry on a derived artifact, in the order the
    requests were made -- reordering them would be a different retrieval and
    must not hash the same.
    """
    if not responses:
        return None
    if len(responses) == 1:
        return str(responses[0].get("sha256") or "") or None
    joined = "|".join(str(item.get("sha256") or "") for item in responses)
    return hashlib.sha256(joined.encode("utf-8")).hexdigest()


def _record(
    identifier: str,
    title: str,
    url: str,
    record_type: str,
    attributes: Mapping[str, Any],
) -> dict[str, Any]:
    return {
        "id": _string(identifier, 500),
        "title": _string(title, 1000),
        "url": _string(url, 4000),
        "type": record_type,
        "attributes": {
            key: value
            for key, value in attributes.items()
            if value not in (None, "", [], {})
        },
    }


def _string(value: Any, limit: int = 500) -> str:
    return " ".join(str(value or "").split())[:limit]


def _nested(value: Any, *keys: str) -> Any:
    current = value
    for key in keys:
        if not isinstance(current, Mapping):
            return None
        current = current.get(key)
    return current


def _element_text(parent: ET.Element, path: str, limit: int = 1000) -> str:
    element = parent.find(path)
    return _string(element.text if element is not None else "", limit)


__all__ = [
    "DATABASES",
    "ScienceConnectorError",
    "ScienceConnectorService",
    "ScienceDatabase",
]
