"""PubMed digest source backed by the Stage 10 science connector."""

from __future__ import annotations

from collections.abc import Mapping
from datetime import datetime
from typing import Any

from openai4s.proactive.models import (
    ProactiveError,
    SourceBatch,
    SourceEvent,
    SourceKind,
    canonical_json,
    sha256_hex,
)
from openai4s.proactive.sources.base import SourceContext, SourceError


def _date_key(value: Any) -> str:
    text = str(value or "").strip()
    if not text:
        return ""
    for fmt in ("%Y-%m-%d", "%Y %b %d", "%Y %B %d", "%Y %b", "%Y %B", "%Y"):
        try:
            parsed = datetime.strptime(text[:10] if fmt == "%Y-%m-%d" else text, fmt)
        except ValueError:
            continue
        return parsed.strftime("%Y-%m-%d")
    try:
        return datetime.fromisoformat(text.replace("Z", "+00:00")).strftime("%Y-%m-%d")
    except ValueError:
        return f"{text[:4]}-00-00" if text[:4].isdigit() else ""


def _pmid_number(value: str) -> tuple[int, int | str]:
    return (0, int(value)) if value.isdigit() else (1, value)


class LiteratureWatchSource:
    kind = SourceKind.LITERATURE_WATCH.value

    def __init__(self, config: Mapping[str, Any] | None = None):
        self._config = self.validate_config(config or {})

    def validate_config(self, config: Mapping[str, Any]) -> Mapping[str, Any]:
        if not isinstance(config, Mapping):
            raise ProactiveError(
                "invalid_source_config", "source config must be an object"
            )
        queries = config.get("queries", ())
        if not isinstance(queries, (list, tuple)) or len(queries) > 50:
            raise ProactiveError(
                "invalid_source_config", "queries must contain at most 50 entries"
            )
        normalized = []
        seen = set()
        for item in queries:
            if not isinstance(item, Mapping):
                raise ProactiveError(
                    "invalid_source_config", "each literature query must be an object"
                )
            values = {}
            for name in ("query_id", "pubmed_query", "thread_key"):
                value = item.get(name)
                if not isinstance(value, str) or not value.strip():
                    raise ProactiveError(
                        "invalid_source_config", f"{name} must be non-empty"
                    )
                values[name] = value.strip()
            if len(values["pubmed_query"]) > 500:
                raise ProactiveError(
                    "invalid_source_config", "pubmed_query is limited to 500 characters"
                )
            if values["query_id"] in seen:
                raise ProactiveError(
                    "invalid_source_config", "query_id values must be unique"
                )
            seen.add(values["query_id"])
            normalized.append(values)
        for name, default, low, high in (
            ("interval_s", 21600, 3600, 604800),
            ("limit", 50, 1, 50),
            ("recent_id_cap", 500, 50, 5000),
            ("timeout_s", 30, 1, 120),
        ):
            value = config.get(name, default)
            if type(value) is not int or not low <= value <= high:
                raise ProactiveError(
                    "invalid_source_config", f"{name} must be in [{low}, {high}]"
                )
        if config.get("digest", True) is not True:
            raise ProactiveError(
                "invalid_source_config", "literature_watch requires digest=true"
            )
        projects = config.get(
            "allowed_projects", (config.get("project_id", "default"),)
        )
        if not isinstance(projects, (list, tuple)) or any(
            not isinstance(item, str) or not item.strip() for item in projects
        ):
            raise ProactiveError(
                "invalid_source_config", "allowed_projects must be strings"
            )
        project_id = str(config.get("project_id", projects[0] if projects else ""))
        if project_id not in projects:
            raise ProactiveError(
                "invalid_source_config", "project_id must be in allowed_projects"
            )
        return {
            "enabled": config.get("enabled", False) is True,
            "project_id": project_id,
            "allowed_projects": tuple(projects),
            "queries": tuple(normalized),
            "interval_s": config.get("interval_s", 21600),
            "limit": config.get("limit", 50),
            "digest": True,
            "recent_id_cap": config.get("recent_id_cap", 500),
            "timeout_s": config.get("timeout_s", 30),
        }

    def poll(
        self, ctx: SourceContext, cursor: Mapping[str, Any], now_ms: int
    ) -> SourceBatch:
        if not isinstance(cursor, Mapping):
            raise SourceError(
                "invalid_cursor", False, "literature cursor must be an object"
            )
        query_cursors = dict(cursor.get("queries") or {})
        events: list[SourceEvent] = []
        warnings: list[Mapping[str, Any]] = []
        failures: list[SourceError] = []
        for query in self._config["queries"]:
            query_id = query["query_id"]
            previous = self._query_cursor(query_cursors.get(query_id))
            try:
                result = ctx.science_search(
                    "pubmed",
                    query["pubmed_query"],
                    limit=int(self._config["limit"]),
                    timeout=float(self._config["timeout_s"]),
                )
                records = self._records(result)
            except SourceError as error:
                failures.append(error)
                warnings.append({"query_id": query_id, "error_code": error.code})
                continue
            except Exception:
                failure = SourceError(
                    "source_unavailable",
                    True,
                    "PubMed watch is temporarily unavailable",
                )
                failures.append(failure)
                warnings.append({"query_id": query_id, "error_code": failure.code})
                continue
            recent = list(previous["recent_pmids"])
            new_records = [
                record
                for record in records
                if record["pmid"] not in recent and self._is_new(record, previous)
            ]
            batch_hash = sha256_hex(canonical_json(records))
            next_state = self._advance(previous, records, batch_hash)
            query_cursors[query_id] = next_state
            if not new_records:
                continue
            new_records.sort(key=lambda record: record["pmid"])
            external_id = sha256_hex(
                canonical_json(
                    [query_id, sorted(record["pmid"] for record in new_records)]
                )
            )
            evidence = tuple(self._evidence(record, result) for record in new_records)
            screening = self._screen(ctx, evidence)
            body = {
                "project_id": self._config["project_id"],
                "desired_scope": {
                    "project_id": self._config["project_id"],
                    "department_ids": [],
                },
                "request": f"Review the new PubMed digest for {query_id}",
                "action": "literature_digest",
                "query_id": query_id,
                "new_pmids": [record["pmid"] for record in new_records],
                "digest_count": len(new_records),
                "last_batch_sha256": batch_hash,
                "screening": screening,
            }
            events.append(
                SourceEvent(
                    external_id=external_id,
                    thread_key=query["thread_key"],
                    kind=self.kind,
                    title=f"PubMed digest: {query_id} ({len(new_records)})",
                    body=body,
                    evidence=evidence,
                    observed_at=int(now_ms),
                )
            )
        if failures and len(failures) == len(self._config["queries"]):
            raise failures[0]
        next_cursor = dict(cursor)
        next_cursor["queries"] = query_cursors
        batch_digest = sha256_hex(canonical_json(query_cursors))[:20]
        return SourceBatch(
            tuple(events),
            next_cursor,
            f"{self.kind}:{batch_digest}",
            warnings=tuple(warnings),
        )

    @staticmethod
    def _query_cursor(value: Any) -> dict[str, Any]:
        if value is None:
            value = {}
        if not isinstance(value, Mapping):
            raise SourceError(
                "invalid_cursor", False, "literature query cursor is invalid"
            )
        recent = value.get("recent_pmids", ())
        if not isinstance(recent, (list, tuple)) or any(
            not isinstance(item, str) for item in recent
        ):
            raise SourceError(
                "invalid_cursor", False, "literature PMID cursor is invalid"
            )
        return {
            "max_publication_date": str(value.get("max_publication_date") or ""),
            "max_publication_date_key": str(
                value.get("max_publication_date_key") or ""
            ),
            "max_pmid": str(value.get("max_pmid") or ""),
            "recent_pmids": list(recent),
            "last_batch_sha256": str(value.get("last_batch_sha256") or ""),
        }

    def _records(self, result: Any) -> list[dict[str, Any]]:
        if not isinstance(result, Mapping) or result.get("error"):
            raise SourceError(
                "source_unavailable", True, "PubMed watch is temporarily unavailable"
            )
        raw_records = result.get("results")
        if not isinstance(raw_records, (list, tuple)):
            raise SourceError(
                "source_schema_invalid", True, "PubMed result schema is invalid"
            )
        records = []
        for raw in raw_records:
            if not isinstance(raw, Mapping):
                raise SourceError(
                    "source_schema_invalid", True, "PubMed record schema is invalid"
                )
            attributes = raw.get("attributes")
            if not isinstance(attributes, Mapping):
                attributes = {}
            pmid = str(attributes.get("pmid") or raw.get("id") or "").strip()
            if not pmid:
                raise SourceError(
                    "source_schema_invalid", True, "PubMed record has no PMID"
                )
            publication_date = str(attributes.get("pubdate") or "")
            records.append(
                {
                    "pmid": pmid,
                    "title": str(raw.get("title") or pmid),
                    "url": str(
                        raw.get("url") or f"https://pubmed.ncbi.nlm.nih.gov/{pmid}/"
                    ),
                    "journal": str(attributes.get("journal") or ""),
                    "doi": str(attributes.get("doi") or ""),
                    "publication_date": publication_date,
                    "publication_date_key": _date_key(publication_date),
                }
            )
        return records

    @staticmethod
    def _is_new(record: Mapping[str, Any], previous: Mapping[str, Any]) -> bool:
        date_key = record["publication_date_key"]
        previous_date = previous["max_publication_date_key"]
        if date_key and previous_date:
            return date_key >= previous_date
        previous_pmid = previous["max_pmid"]
        if not previous_pmid:
            return True
        return _pmid_number(record["pmid"]) >= _pmid_number(previous_pmid)

    def _advance(
        self,
        previous: Mapping[str, Any],
        records: list[dict[str, Any]],
        batch_hash: str,
    ) -> dict[str, Any]:
        recent = list(
            dict.fromkeys(
                [*previous["recent_pmids"], *(record["pmid"] for record in records)]
            )
        )[-int(self._config["recent_id_cap"]) :]
        maximum = dict(previous)
        for record in records:
            candidate = (record["publication_date_key"], _pmid_number(record["pmid"]))
            current = (
                maximum["max_publication_date_key"],
                _pmid_number(maximum["max_pmid"]) if maximum["max_pmid"] else (-1, 0),
            )
            if candidate >= current and record["publication_date_key"]:
                maximum.update(
                    max_publication_date=record["publication_date"],
                    max_publication_date_key=record["publication_date_key"],
                    max_pmid=record["pmid"],
                )
            elif not maximum["max_pmid"] or _pmid_number(record["pmid"]) > _pmid_number(
                maximum["max_pmid"]
            ):
                maximum["max_pmid"] = record["pmid"]
        maximum["recent_pmids"] = recent
        maximum["last_batch_sha256"] = batch_hash
        return maximum

    @staticmethod
    def _evidence(
        record: Mapping[str, Any], result: Mapping[str, Any]
    ) -> dict[str, Any]:
        provenance = result.get("provenance")
        response_hash = (
            str(provenance.get("response_sha256") or "")
            if isinstance(provenance, Mapping)
            else ""
        )
        evidence = {
            "id": f"pubmed:{record['pmid']}",
            "url": record["url"],
            "title": record["title"],
            "journal": record["journal"],
            "publication_date": record["publication_date"],
            "pmid": record["pmid"],
        }
        if record["doi"]:
            evidence["doi"] = record["doi"]
        if response_hash:
            evidence["provenance_sha256"] = response_hash
        return evidence

    @staticmethod
    def _screen(ctx: SourceContext, evidence: Any) -> Mapping[str, Any]:
        try:
            verdict = ctx.screen(canonical_json(evidence), "pubmed")
        except Exception:
            return {"status": "unavailable"}
        if isinstance(verdict, Mapping):
            status = str(verdict.get("status") or "unavailable")
        else:
            status = "flagged" if getattr(verdict, "injected", False) else "clean"
        if status not in ("clean", "flagged", "unavailable"):
            status = "unavailable"
        return {"status": status}

    def close(self) -> None:
        return None


__all__ = ["LiteratureWatchSource"]
