"""Data-driven claim/evidence contracts and deterministic manuscript checks."""

from __future__ import annotations

import csv
import hashlib
import io
import json
import math
import zipfile
from pathlib import Path
from typing import Any, Callable, Mapping
from xml.etree import ElementTree

MANIFEST_FILENAME = "analysis_manifest.json"
CLAIMS_FILENAME = "claims.json"
VALIDATION_FILENAME = "validation_report.json"
EVIDENCE_SCHEMA_VERSION = 1
MAX_SOURCE_ROWS = 100_000


def manifest_template(task: str) -> dict[str, Any]:
    return {
        "schema_version": EVIDENCE_SCHEMA_VERSION,
        "task": task,
        "sources": [
            {
                "filename": "source.csv",
                "version_id": "exact-version-id",
                "role": "analysis|figure|code|manuscript",
                "sha256": "optional-content-sha256",
            }
        ],
        "analysis": {
            "unit_of_analysis": "required",
            "population": "required",
            "time_range": {"start": "required", "end": "required"},
            "inclusion_exclusion": ["required"],
            "methods": ["actual methods used"],
            "parameters": {"parameter_name": "actual value"},
        },
        "figures": [
            {
                "filename": "figure.png",
                "version_id": "exact-version-id",
                "caption": "figure claim",
                "required": True,
            }
        ],
        "limitations": ["required research limitations"],
    }


def claims_template() -> dict[str, Any]:
    return {
        "schema_version": EVIDENCE_SCHEMA_VERSION,
        "claims": [
            {
                "claim_id": "claim-1",
                "text": "Exact factual statement allowed in the manuscript.",
                "value": 0,
                "unit": "count|ratio|lift|text",
                "scope": "explicit population and subgroup",
                "must_appear": True,
                "evidence": {
                    "filename": "source.csv",
                    "operator": "row_count|max|min|sum|mean|eq|top|threshold_count|exists",
                    "column": "numeric source column, except row_count/exists",
                    "filters": {"column": "exact source value"},
                    "target_column": "for top: column containing the claimed label",
                    "rank": 1,
                    "threshold": 0,
                    "direction": ">=|>|<=|<",
                },
            }
        ],
    }


def _check(
    checks: list[dict[str, Any]],
    check_id: str,
    passed: bool,
    detail: str,
    *,
    severity: str = "high",
    claim_id: str = "",
) -> None:
    checks.append(
        {
            "check_id": check_id,
            "status": "pass" if passed else "fail",
            "severity": severity,
            "detail": detail,
            **({"claim_id": claim_id} if claim_id else {}),
        }
    )


def _normalise_text(value: Any) -> str:
    return " ".join(str(value or "").split())


def _numeric(value: Any) -> float:
    if isinstance(value, bool):
        raise ValueError("boolean is not numeric evidence")
    return float(value)


def _close(actual: float, expected: float, evidence: Mapping[str, Any]) -> bool:
    return math.isclose(
        actual,
        expected,
        rel_tol=float(evidence.get("relative_tolerance", 0.011)),
        abs_tol=float(evidence.get("absolute_tolerance", 1e-9)),
    )


def read_csv_rows(data: bytes) -> list[dict[str, str]]:
    text = data.decode("utf-8-sig")
    reader = csv.DictReader(io.StringIO(text))
    rows = []
    for row in reader:
        if len(rows) >= MAX_SOURCE_ROWS:
            raise ValueError(f"source exceeds {MAX_SOURCE_ROWS} rows")
        rows.append({str(key): str(value or "") for key, value in row.items()})
    return rows


def evaluate_claim(
    claim: Mapping[str, Any], rows: list[Mapping[str, Any]]
) -> tuple[bool, str]:
    evidence = claim.get("evidence")
    if not isinstance(evidence, Mapping):
        return False, "claim has no evidence object"
    filters = evidence.get("filters") or {}
    if not isinstance(filters, Mapping):
        return False, "evidence filters must be an object"
    selected = [
        row
        for row in rows
        if all(str(row.get(str(column), "")) == str(value) for column, value in filters.items())
    ]
    operator = str(evidence.get("operator") or "")
    expected = claim.get("value")
    if operator == "exists":
        wanted = bool(expected if expected is not None else True)
        return wanted == bool(selected), f"filtered rows={len(selected)}, expected existence={wanted}"
    if operator == "row_count":
        actual = len(selected)
        return _close(float(actual), float(expected), evidence), f"row_count={actual}, claim={expected}"
    if not selected:
        return False, "no source rows match the declared filters"
    column = str(evidence.get("column") or "")
    if operator == "top":
        rank = int(evidence.get("rank", 1))
        target = str(evidence.get("target_column") or "")
        if rank < 1 or not target:
            return False, "top evidence requires rank>=1 and target_column"
        ordered = sorted(selected, key=lambda row: _numeric(row[column]), reverse=True)
        if rank > len(ordered):
            return False, f"rank {rank} exceeds {len(ordered)} source rows"
        actual = str(ordered[rank - 1].get(target, ""))
        return actual == str(expected), f"rank {rank} label={actual}, claim={expected}"
    values = [_numeric(row[column]) for row in selected]
    if operator == "eq":
        unique = sorted(set(values))
        if len(unique) != 1:
            return False, f"filtered values are not unique: {unique[:10]}"
        actual = unique[0]
    elif operator == "max":
        actual = max(values)
    elif operator == "min":
        actual = min(values)
    elif operator == "sum":
        actual = sum(values)
    elif operator == "mean":
        actual = sum(values) / len(values)
    elif operator == "threshold_count":
        threshold = _numeric(evidence.get("threshold"))
        direction = str(evidence.get("direction") or "")
        comparisons = {
            ">=": lambda value: value >= threshold,
            ">": lambda value: value > threshold,
            "<=": lambda value: value <= threshold,
            "<": lambda value: value < threshold,
        }
        if direction not in comparisons:
            return False, f"unsupported threshold direction {direction!r}"
        actual = float(sum(1 for value in values if comparisons[direction](value)))
    else:
        return False, f"unsupported evidence operator {operator!r}"
    return _close(actual, _numeric(expected), evidence), f"computed={actual}, claim={expected}"


def evaluate_bundle(
    manifest: Mapping[str, Any],
    claims_payload: Any,
    manuscript_bytes: bytes,
    source_loader: Callable[[str], list[Mapping[str, Any]]],
) -> dict[str, Any]:
    checks: list[dict[str, Any]] = []
    sources = manifest.get("sources")
    source_names = {
        str(source.get("filename") or "")
        for source in sources or []
        if isinstance(source, Mapping)
    }
    _check(checks, "manifest_sources", bool(source_names), "manifest must declare source files")
    analysis = manifest.get("analysis")
    _check(checks, "manifest_analysis", isinstance(analysis, Mapping), "analysis metadata object is required")
    _check(
        checks,
        "manifest_limitations",
        bool(manifest.get("limitations")),
        "research limitations must be explicit",
        severity="medium",
    )
    claims = (
        claims_payload.get("claims")
        if isinstance(claims_payload, Mapping)
        else claims_payload
    )
    _check(checks, "claims_nonempty", isinstance(claims, list) and bool(claims), "claims list is required")

    try:
        with zipfile.ZipFile(io.BytesIO(manuscript_bytes)) as archive:
            names = archive.namelist()
            media = [name for name in names if name.startswith("word/media/") and not name.endswith("/")]
            xml = archive.read("word/document.xml")
        root = ElementTree.fromstring(xml)
        paragraphs = [
            "".join(paragraph.itertext())
            for paragraph in root.iter(
                "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}p"
            )
        ]
        document_text = _normalise_text(" ".join(paragraphs))
        _check(checks, "docx_readable", True, "DOCX contains word/document.xml")
    except (OSError, ValueError, KeyError, zipfile.BadZipFile) as error:
        _check(checks, "docx_readable", False, f"DOCX is unreadable: {type(error).__name__}")
        media = []
        document_text = ""

    required_figures = [
        figure
        for figure in manifest.get("figures") or []
        if not isinstance(figure, Mapping) or figure.get("required", True)
    ]
    _check(
        checks,
        "embedded_figures",
        len(media) >= len(required_figures),
        f"embedded_media={len(media)}, required_figures={len(required_figures)}",
    )

    if isinstance(claims, list):
        for index, raw_claim in enumerate(claims, 1):
            claim_id = str(raw_claim.get("claim_id") or f"claim-{index}") if isinstance(raw_claim, Mapping) else f"claim-{index}"
            if not isinstance(raw_claim, Mapping):
                _check(checks, "claim_shape", False, "claim must be an object", claim_id=claim_id)
                continue
            evidence = raw_claim.get("evidence")
            filename = str(evidence.get("filename") or "") if isinstance(evidence, Mapping) else ""
            if not filename or filename not in source_names:
                _check(checks, "claim_source_declared", False, f"claim {claim_id} does not reference a declared source", claim_id=claim_id)
                continue
            if not filename.casefold().endswith(".csv"):
                _check(checks, "claim_source_csv", False, "computable claims require a CSV source", claim_id=claim_id)
                continue
            try:
                rows = source_loader(filename)
                passed, detail = evaluate_claim(raw_claim, rows)
            except (OSError, ValueError, KeyError, TypeError) as error:
                passed, detail = False, f"{type(error).__name__}: {error}"
            _check(checks, "claim_evidence", passed, detail, claim_id=claim_id)
            text = _normalise_text(raw_claim.get("text"))
            if raw_claim.get("must_appear", True):
                _check(
                    checks,
                    "claim_present",
                    bool(text) and text in document_text,
                    "the exact evidence-bound claim text must appear in the manuscript",
                    claim_id=claim_id,
                )
    failures = [check for check in checks if check["status"] == "fail"]
    return {
        "schema_version": EVIDENCE_SCHEMA_VERSION,
        "passed": not failures,
        "checks": checks,
        "failure_count": len(failures),
        "high_severity_failures": sum(check["severity"] == "high" for check in failures),
        "embedded_media_count": len(media),
        "claim_count": len(claims) if isinstance(claims, list) else 0,
    }


def canonical_validation_report(
    machine_report: Mapping[str, Any], semantic_report: Mapping[str, Any]
) -> dict[str, Any]:
    """Keep model semantics separate from authoritative deterministic checks."""

    deterministic = {
        "artifact_resolution",
        "claims_ledger_present",
        "claims_nonempty",
        "docx_readable",
        "embedded_figures",
        "manifest_analysis",
        "manifest_limitations",
        "manifest_present",
        "manifest_sources",
    }
    deterministic_prefixes = (
        "claim_evidence",
        "claim_present",
        "numeric_consistency",
        "term_consistency",
    )
    checks: list[dict[str, Any]] = []
    suppressed: list[str] = []
    for raw in semantic_report.get("checks") or []:
        if not isinstance(raw, Mapping):
            continue
        check_id = str(raw.get("check_id") or raw.get("check") or "semantic_check")
        if check_id in deterministic or check_id.startswith(deterministic_prefixes):
            suppressed.append(check_id)
            continue
        checks.append(
            {
                **dict(raw),
                "check_id": f"semantic:{check_id}",
                "authority": "model_semantic",
            }
        )
    machine_checks = [
        {**dict(check), "authority": "host_deterministic"}
        for check in machine_report.get("checks") or []
        if isinstance(check, Mapping)
    ]
    semantic_failures = [
        check for check in checks if str(check.get("status")) == "fail"
    ]
    inconsistencies = [
        check
        for check in [*machine_checks, *checks]
        if str(check.get("status")) in {"fail", "warn"}
    ]
    machine_passed = machine_report.get("passed") is True
    return {
        "schema_version": EVIDENCE_SCHEMA_VERSION,
        "passed": machine_passed,
        "machine_passed": machine_passed,
        "semantic_status": (
            "failed" if semantic_failures else "reviewed"
        ),
        "requires_human_review": bool(semantic_failures),
        "machine_report": dict(machine_report),
        "checks": [*machine_checks, *checks],
        "inconsistencies": inconsistencies,
        "suppressed_deterministic_duplicates": list(dict.fromkeys(suppressed)),
        "conclusion": (
            "Deterministic evidence checks passed; model output cannot override them. "
            "Read semantic checks and requires_human_review for remaining limitations."
            if machine_passed
            else "Deterministic evidence checks failed; targeted repair is required."
        ),
    }


def evaluate_graph_evidence(store: Any, graph: Any) -> dict[str, Any]:
    artifacts = [
        node
        for node in graph.nodes
        if node.get("kind") == "artifact" and node.get("status") == "done" and node.get("version_id")
    ]
    by_filename: dict[str, list[Mapping[str, Any]]] = {}
    for artifact in artifacts:
        by_filename.setdefault(str(artifact.get("filename") or ""), []).append(artifact)

    def bytes_for(artifact: Mapping[str, Any]) -> bytes:
        metadata = store.version_meta(str(artifact["version_id"])) or {}
        snapshot = str(metadata.get("snapshot_path") or "")
        if snapshot and Path(snapshot).is_file():
            return Path(snapshot).read_bytes()
        path = store.resolve_artifact_path(str(artifact["version_id"]))
        if not path:
            raise FileNotFoundError(str(artifact["version_id"]))
        return Path(path).read_bytes()

    manifests = by_filename.get(MANIFEST_FILENAME) or []
    claims = by_filename.get(CLAIMS_FILENAME) or []
    manuscripts = [
        artifact
        for artifact in artifacts
        if str(artifact.get("filename") or "").casefold().endswith(".docx")
        and artifact.get("expert_id") in {"paper-writer", "result-synthesizer"}
    ]
    if not manifests or not claims or not manuscripts:
        return {
            "schema_version": EVIDENCE_SCHEMA_VERSION,
            "passed": False,
            "failure_count": 1,
            "checks": [
                {
                    "check_id": "evidence_artifacts_present",
                    "status": "fail",
                    "severity": "high",
                    "detail": "manifest, claims, and DOCX manuscript are all required",
                }
            ],
        }
    pinned = graph.validation.get("evidence_bundle") or {}
    manifest_id = str(pinned.get("manifest_version_id") or "")
    claims_id = str(pinned.get("claims_version_id") or "")
    manifest_artifact = next(
        (item for item in manifests if item.get("version_id") == manifest_id),
        manifests[-1],
    )
    claims_artifact = next(
        (item for item in claims if item.get("version_id") == claims_id),
        claims[-1],
    )
    manifest = json.loads(bytes_for(manifest_artifact).decode("utf-8"))
    claims_payload = json.loads(bytes_for(claims_artifact).decode("utf-8"))

    sources = {
        str(source.get("filename") or ""): source
        for source in manifest.get("sources") or []
        if isinstance(source, Mapping)
    }

    def source_loader(filename: str) -> list[Mapping[str, Any]]:
        if not filename.casefold().endswith(".csv"):
            raise ValueError(f"computable claims require a CSV source: {filename}")
        source = sources.get(filename) or {}
        version_id = str(source.get("version_id") or "")
        if version_id:
            data = bytes_for({"version_id": version_id})
        else:
            candidates = by_filename.get(filename) or []
            if not candidates:
                raise FileNotFoundError(filename)
            data = bytes_for(candidates[0])
        expected_sha = str(source.get("sha256") or "")
        if expected_sha and hashlib.sha256(data).hexdigest() != expected_sha:
            raise ValueError(f"source checksum mismatch: {filename}")
        return read_csv_rows(data)

    return evaluate_bundle(
        manifest, claims_payload, bytes_for(manuscripts[-1]), source_loader
    )


__all__ = [
    "CLAIMS_FILENAME",
    "EVIDENCE_SCHEMA_VERSION",
    "MANIFEST_FILENAME",
    "VALIDATION_FILENAME",
    "canonical_validation_report",
    "claims_template",
    "evaluate_bundle",
    "evaluate_claim",
    "evaluate_graph_evidence",
    "manifest_template",
    "read_csv_rows",
]
