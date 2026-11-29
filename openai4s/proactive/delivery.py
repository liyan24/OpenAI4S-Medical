"""Mandate checks on top of the existing exact-version delivery verifier."""

from __future__ import annotations

import csv
import io
import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterable, Mapping

from openai4s.proactive.models import canonical_json, sha256_hex
from openai4s.server.delivery import (
    CompletionDeliveryService,
    DeliveryValidationError,
    VerifiedDeliveryManifest,
)


class DeliveryRefusal(RuntimeError):
    def __init__(
        self,
        code: str,
        message: str,
        *,
        attention_kind: str = "review",
        manifest: VerifiedDeliveryManifest | None = None,
    ) -> None:
        self.code = code
        self.attention_kind = attention_kind
        self.manifest = manifest
        super().__init__(message)


@dataclass(frozen=True)
class DeliveryInspection:
    manifest: VerifiedDeliveryManifest
    version_ids: frozenset[str]


class DeliveryInspector:
    ALLOWED_SUFFIXES = frozenset({".csv", ".json", ".md", ".markdown", ".png", ".svg"})
    ALLOWED_CONTENT_TYPES = frozenset(
        {
            "text/csv",
            "application/json",
            "text/markdown",
            "image/png",
            "image/svg+xml",
        }
    )
    _PATIENT_KEY = re.compile(
        r"(?i)(?:[\"'\b_])(patient_key|visit_key|doctor_key|raw_json)(?:[\"'\b_])"
    )
    _SMALL_N = re.compile(r"(?i)(?:\bn\s*[=:]\s*|\"n\"\s*:\s*)([0-4])(?:\D|$)")
    _EFFICACY = re.compile(
        r"(?i)\b(efficacy|treatment\s+effect|causal\s+effect|cure[ds]?)\b|疗效|治愈|因果结论"
    )

    def __init__(
        self,
        store_provider: Any,
        data_dir: str | Path,
        *,
        delivery_service: CompletionDeliveryService | None = None,
    ) -> None:
        self._store_provider = store_provider
        self._data_dir = Path(data_dir)
        self._delivery_service = delivery_service

    @staticmethod
    def version_cursor(store: Any, root_frame_id: str) -> frozenset[str]:
        grouped = store.list_root_artifact_versions(root_frame_id)
        return frozenset(
            str(version["version_id"])
            for versions in grouped.values()
            for version in versions
        )

    def inspect(
        self,
        *,
        ticket: Mapping[str, Any],
        mandate: Mapping[str, Any],
        before_version_ids: Iterable[str],
        turn_result: Mapping[str, Any],
    ) -> DeliveryInspection:
        store = self._store_provider()
        root_frame_id = str(ticket["root_frame_id"])
        project_id = str(ticket["project_id"])
        current = self.version_cursor(store, root_frame_id)
        new_ids = sorted(current - frozenset(before_version_ids))
        previous = None if new_ids else self._previous_manifest(ticket)
        candidate_ids = new_ids or list(previous or ())
        if not candidate_ids:
            raise DeliveryRefusal(
                "artifact_manifest_required",
                "No new exact Artifact versions or reusable confirmed manifest exists",
            )
        service = self._delivery_service or CompletionDeliveryService(
            store=store, data_dir=self._data_dir
        )
        try:
            verified = service.build_manifest(
                root_frame_id=root_frame_id,
                project_id=project_id,
                versions=candidate_ids,
            )
        except DeliveryValidationError as error:
            raise DeliveryRefusal("artifact_verification_failed", str(error)) from error
        value = self._public_manifest(verified)
        manifest = VerifiedDeliveryManifest(
            value=value, sha256=sha256_hex(canonical_json(value))
        )
        if not self._structured_completion(
            store, ticket, turn_result, set(candidate_ids)
        ):
            raise DeliveryRefusal(
                "structured_completion_required",
                "A valid structured completion is required before ready",
                manifest=manifest,
            )
        efficacy_text = False
        try:
            for entry in value["artifacts"]:
                self._check_format(entry)
                self._check_aggregate_image(store, entry, mandate=mandate)
                if self._is_text(entry):
                    version = store.version_meta(entry["version_id"])
                    try:
                        body = service.read_verified_snapshot(version)
                    except DeliveryValidationError as error:
                        raise DeliveryRefusal(
                            "artifact_verification_failed", str(error)
                        ) from error
                    self._check_text(body, entry)
                    efficacy_text = efficacy_text or bool(
                        self._EFFICACY.search(body.decode("utf-8"))
                    )
        except DeliveryRefusal as refusal:
            if refusal.manifest is None:
                refusal.manifest = manifest
            raise
        if self._efficacy_related(ticket, value) or efficacy_text:
            if self._efficacy_resolved(ticket, manifest.sha256):
                return DeliveryInspection(manifest, frozenset(candidate_ids))
            raise DeliveryRefusal(
                "efficacy_confirmation_required",
                "Efficacy-related delivery requires human confirmation of this exact manifest",
                attention_kind="efficacy",
                manifest=manifest,
            )
        return DeliveryInspection(manifest, frozenset(candidate_ids))

    def _previous_manifest(self, ticket: Mapping[str, Any]) -> tuple[str, ...] | None:
        repository = self._store_provider().proactive
        reports = repository.list_reports(str(ticket["ticket_id"]))
        for report in reversed(reports):
            raw = report.get("artifact_manifest_json")
            if not raw:
                continue
            try:
                manifest = json.loads(raw)
            except (TypeError, ValueError):
                continue
            rows = manifest.get("artifacts") if isinstance(manifest, Mapping) else None
            if isinstance(rows, list) and rows:
                ids = tuple(
                    str(row.get("version_id") or "")
                    for row in rows
                    if isinstance(row, Mapping) and row.get("version_id")
                )
                if len(ids) == len(rows):
                    return ids
        return None

    def _structured_completion(
        self,
        store: Any,
        ticket: Mapping[str, Any],
        turn_result: Mapping[str, Any],
        version_ids: set[str],
    ) -> bool:
        structured = turn_result.get(
            "structured_completion", turn_result.get("completion")
        )
        if isinstance(structured, Mapping) and structured:
            return True
        # The engine's own completion ledger is authoritative in every
        # delivery posture, not only Stage 1: a `completed` action event
        # carries the structured completion payload of submit_output /
        # finalize_response. completion_deliveries exists only when Stage 1
        # trusted delivery is on, so checking it alone made ready impossible
        # in the default posture.
        try:
            rows = store._conn.execute(
                "SELECT ae.result FROM action_events ae "
                "JOIN action_groups ag ON ag.group_id = ae.group_id "
                "WHERE ag.root_frame_id = ? AND ae.type = 'completed' "
                "ORDER BY ae.created_at DESC LIMIT 5",
                (str(ticket["root_frame_id"]),),
            ).fetchall()
        except (AttributeError, RuntimeError, ValueError):
            rows = []
        for (raw,) in rows:
            try:
                payload = json.loads(raw or "")
            except ValueError:
                continue
            if isinstance(payload.get("completion"), Mapping) and payload["completion"]:
                return True
        try:
            deliveries = store.completion_deliveries_for_session(
                str(ticket["root_frame_id"]), limit=1000
            )
        except (AttributeError, RuntimeError, ValueError):
            return False
        for delivery in reversed(deliveries):
            manifest = delivery.get("manifest")
            rows = manifest.get("artifacts") if isinstance(manifest, Mapping) else None
            if isinstance(rows, list) and any(
                isinstance(row, Mapping) and row.get("version_id") in version_ids
                for row in rows
            ):
                return delivery.get("status") in ("committed", "published")
        return False

    def _check_format(self, entry: Mapping[str, Any]) -> None:
        filename = str(entry.get("filename") or "")
        content_type = str(entry.get("content_type") or "").split(";", 1)[0].lower()
        if (
            Path(filename).suffix.lower() not in self.ALLOWED_SUFFIXES
            and content_type not in self.ALLOWED_CONTENT_TYPES
        ):
            raise DeliveryRefusal(
                "artifact_format_denied",
                "Mandate permits only aggregate CSV, JSON, Markdown, PNG, or SVG",
            )

    def _check_aggregate_image(
        self,
        store: Any,
        entry: Mapping[str, Any],
        *,
        mandate: Mapping[str, Any] | None = None,
    ) -> None:
        content_type = str(entry.get("content_type") or "").lower()
        if not content_type.startswith("image/"):
            return
        version = store.version_meta(str(entry["version_id"]))
        source = version.get("source") if isinstance(version, Mapping) else None
        if isinstance(source, str):
            try:
                source = json.loads(source)
            except ValueError:
                source = None
        aggregate = isinstance(source, Mapping) and (
            source.get("aggregate_only") is True
            or source.get("aggregate") is True
            or source.get("aggregation_verified") is True
        )
        if aggregate:
            return
        # A gateway-captured matplotlib figure has no `source` declaration of
        # its own: its verifiable aggregate evidence is the real producing
        # cell running under an aggregate-only Mandate. Requiring an explicit
        # per-image declaration made every figure-producing RWS delivery
        # impossible, including the ordinary matplotlib capture path.
        if (
            mandate
            and mandate.get("aggregate_only")
            and version.get("producing_cell_id")
        ):
            return
        raise DeliveryRefusal(
            "aggregate_evidence_required",
            "Image delivery requires verifiable aggregate generation evidence",
        )

    @staticmethod
    def _is_text(entry: Mapping[str, Any]) -> bool:
        content_type = str(entry.get("content_type") or "").lower()
        return (
            Path(str(entry.get("filename") or "")).suffix.lower()
            in {".csv", ".json", ".md", ".markdown", ".svg"}
            or content_type.startswith("text/")
            or "json" in content_type
            or "svg" in content_type
        )

    def _check_text(self, body: bytes, entry: Mapping[str, Any]) -> None:
        try:
            text = body.decode("utf-8")
        except UnicodeDecodeError as error:
            raise DeliveryRefusal(
                "artifact_text_invalid", "Text delivery must be valid UTF-8"
            ) from error
        if self._PATIENT_KEY.search(text):
            raise DeliveryRefusal(
                "patient_key_export_denied",
                "Patient, visit, doctor, or raw record keys cannot be delivered",
            )
        small_cell = bool(self._SMALL_N.search(text))
        if Path(str(entry.get("filename") or "")).suffix.lower() == ".csv":
            reader = csv.DictReader(io.StringIO(text))
            for row in reader:
                for key, value in row.items():
                    if str(key or "").strip().casefold() not in {
                        "n",
                        "count",
                        "sample_size",
                        "cell_count",
                    }:
                        continue
                    try:
                        small_cell = small_cell or 0 <= int(str(value).strip()) < 5
                    except (TypeError, ValueError):
                        continue
        if small_cell:
            raise DeliveryRefusal(
                "small_cell_denied",
                "Aggregate delivery contains a cell with n<5",
            )

    def _efficacy_related(
        self, ticket: Mapping[str, Any], manifest: Mapping[str, Any]
    ) -> bool:
        repository = self._store_provider().proactive
        trigger = repository._one(
            "SELECT body_json FROM proactive_triggers WHERE thread_id=? "
            "ORDER BY thread_seq DESC LIMIT 1",
            (ticket["thread_id"],),
        )
        try:
            body = json.loads(trigger["body_json"]) if trigger else {}
        except (TypeError, ValueError):
            body = {}
        if body.get("efficacy_related") or body.get("clinical_recommendation"):
            return True
        return any(
            self._EFFICACY.search(str(row.get("filename") or ""))
            for row in manifest["artifacts"]
        )

    def _efficacy_resolved(
        self, ticket: Mapping[str, Any], manifest_sha256: str
    ) -> bool:
        repository = self._store_provider().proactive
        for report in repository.list_reports(str(ticket["ticket_id"])):
            if (
                report.get("attention_kind") == "efficacy"
                and report.get("attention_status") == "resolved"
                and sha256_hex(report.get("artifact_manifest_json") or "")
                == manifest_sha256
            ):
                return True
        return False

    @staticmethod
    def _public_manifest(verified: VerifiedDeliveryManifest) -> dict[str, Any]:
        artifacts = []
        for row in verified.value["artifacts"]:
            artifacts.append(
                {
                    "artifact_id": row["artifact_id"],
                    "version_id": row["version_id"],
                    "filename": row["filename"],
                    "content_type": row["content_type"],
                    "size": row["size_bytes"],
                    "sha256": row["sha256"],
                    "url": row["url"],
                }
            )
        return {
            "schema_version": 1,
            "root_frame_id": verified.value["root_frame_id"],
            "project_id": verified.value["project_id"],
            "artifacts": artifacts,
        }


__all__ = ["DeliveryInspection", "DeliveryInspector", "DeliveryRefusal"]
