from __future__ import annotations

import hashlib
import io
import json
import zipfile
from pathlib import Path
from types import SimpleNamespace

from openai4s.routing.evidence import (
    canonical_validation_report,
    evaluate_bundle,
    evaluate_graph_evidence,
)
from openai4s.store import Store


def _docx(text: str, media=("../image.png",)):
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr(
            "word/document.xml",
            '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:body><w:p><w:r><w:t>'
            + text
            + "</w:t></w:r></w:p></w:body></w:document>",
        )
        for index, image in enumerate(media, 1):
            archive.writestr(f"word/media/image{index}.png", image)
    return buffer.getvalue()


def _manifest():
    return {
        "schema_version": 1,
        "task": "test",
        "sources": [{"filename": "results.csv", "version_id": "v-source"}],
        "analysis": {"parameters": {"min_support": 0.05}},
        "figures": [{"filename": "figure.png", "required": True}],
        "limitations": ["observational"],
    }


def _claims(value=8.851, text="三味规则最高提升度为 8.851。"):
    return {
        "claims": [
            {
                "claim_id": "maximum",
                "text": text,
                "value": value,
                "must_appear": True,
                "evidence": {
                    "filename": "results.csv",
                    "operator": "max",
                    "column": "lift",
                },
            }
        ]
    }


def _rows():
    return [{"lift": "6.277"}, {"lift": "8.851"}]


def test_host_validation_suppresses_contradictory_deterministic_model_checks():
    machine = evaluate_bundle(
        _manifest(), _claims(), _docx("三味规则最高提升度为 8.851。"), lambda _: _rows()
    )
    report = canonical_validation_report(
        machine,
        {
            "checks": [
                {"check_id": "docx_readable", "status": "fail"},
                {"check_id": "embedded_figures", "status": "warn"},
                {"check_id": "numeric_consistency:claim-1", "status": "warn"},
                {"check_id": "causal_overreach", "status": "fail"},
            ],
            "conclusion": "all checks passed",
        },
    )

    assert report["passed"] is True
    assert report["machine_passed"] is True
    assert report["requires_human_review"] is True
    assert report["semantic_status"] == "failed"
    assert report["suppressed_deterministic_duplicates"] == [
        "docx_readable",
        "embedded_figures",
        "numeric_consistency:claim-1",
    ]
    assert [check["check_id"] for check in report["checks"]].count(
        "semantic:causal_overreach"
    ) == 1
    assert "all checks passed" not in report["conclusion"]


def test_computable_claims_reject_non_csv_sources():
    manifest = _manifest()
    manifest["sources"][0]["filename"] = "analysis_summary.md"
    claims = _claims()
    claims["claims"][0]["evidence"]["filename"] = "analysis_summary.md"

    report = evaluate_bundle(
        manifest,
        claims,
        _docx("三味规则最高提升度为 8.851。"),
        lambda _: _rows(),
    )

    assert report["passed"] is False
    assert any(
        check["check_id"] == "claim_source_csv" and check["status"] == "fail"
        for check in report["checks"]
    )


def test_bundle_recomputes_values_and_checks_claim_presence_and_media():
    report = evaluate_bundle(
        _manifest(), _claims(), _docx("三味规则最高提升度为 8.851。"), lambda _: _rows()
    )

    assert report["passed"] is True
    assert report["embedded_media_count"] == 1
    assert report["failure_count"] == 0


def test_wrong_value_missing_claim_and_missing_image_are_not_hidden():
    wrong = evaluate_bundle(
        _manifest(), _claims(value=6.28), _docx("三味规则最高提升度为 8.851。"), lambda _: _rows()
    )
    absent = evaluate_bundle(
        _manifest(), _claims(), _docx("其他内容"), lambda _: _rows()
    )
    no_image = evaluate_bundle(
        _manifest(), _claims(), _docx("三味规则最高提升度为 8.851。", media=()), lambda _: _rows()
    )

    assert wrong["passed"] is False
    assert absent["passed"] is False
    assert no_image["passed"] is False
    assert no_image["embedded_media_count"] == 0
    assert any(check["check_id"] == "embedded_figures" for check in no_image["checks"] if check["status"] == "fail")


def test_top_threshold_and_row_count_are_computed_from_filtered_rows():
    rows = [
        {"syndrome": "A", "n": "30", "lift": "1.2"},
        {"syndrome": "B", "n": "20", "lift": "0.8"},
        {"syndrome": "B", "n": "5", "lift": "1.4"},
    ]
    manifest = _manifest()
    claims = {
        "claims": [
            {
                "claim_id": "top",
                "text": "B 排名第一。",
                "value": "B",
                "evidence": {
                    "filename": "results.csv",
                    "operator": "top",
                    "column": "n",
                    "target_column": "syndrome",
                    "filters": {"syndrome": "B"},
                    "rank": 1,
                },
            },
            {
                "claim_id": "threshold",
                "text": "B 有两条规则满足 lift>1。",
                "value": 1,
                "evidence": {
                    "filename": "results.csv",
                    "operator": "threshold_count",
                    "column": "lift",
                    "filters": {"syndrome": "B"},
                    "direction": ">",
                    "threshold": 1,
                },
            },
            {
                "claim_id": "rows",
                "text": "B 有两行。",
                "value": 2,
                "evidence": {
                    "filename": "results.csv",
                    "operator": "row_count",
                    "filters": {"syndrome": "B"},
                },
            },
        ]
    }
    report = evaluate_bundle(
        manifest, claims, _docx("B 排名第一。B 有两条规则满足 lift>1。B 有两行。"), lambda _: rows
    )

    assert report["passed"] is True


def test_graph_evaluation_reads_exact_artifacts(tmp_path):
    store = Store(tmp_path / "evidence.db")
    try:
        root = store.new_frame(kind="turn", project_id="default")
        records = {}
        payloads = {
            "results.csv": b"lift\n6.277\n8.851\n",
            "analysis_manifest.json": json.dumps(_manifest()).encode("utf-8"),
            "claims.json": json.dumps(_claims()).encode("utf-8"),
            "paper.docx": _docx("三味规则最高提升度为 8.851。"),
        }
        for filename, payload in payloads.items():
            if filename == "analysis_manifest.json":
                manifest = _manifest()
                manifest["sources"][0].update(
                    {
                        "version_id": records["results.csv"]["version_id"],
                        "sha256": hashlib.sha256(payloads["results.csv"]).hexdigest(),
                    }
                )
                payload = json.dumps(manifest).encode("utf-8")
            path = tmp_path / filename
            path.write_bytes(payload)
            records[filename] = store.record_cell_artifact(
                path=str(path),
                filename=filename,
                content_type="application/octet-stream",
                size_bytes=len(payload),
                checksum=hashlib.sha256(payload).hexdigest(),
                producing_cell_id=None,
                frame_id=root,
                root_frame_id=root,
                project_id="default",
                snapshot_path=str(path),
            )
        graph = SimpleNamespace(
            validation={},
            nodes=[
                {
                    "kind": "artifact",
                    "status": "done",
                    "filename": filename,
                    "version_id": record["version_id"],
                    "expert_id": "paper-writer" if filename == "paper.docx" else "evidence-steward",
                }
                for filename, record in records.items()
                if filename != "results.csv"
            ]
        )

        report = evaluate_graph_evidence(store, graph)

        assert report["passed"] is True
        assert report["claim_count"] == 1

        bad_claims = tmp_path / "newer-claims.json"
        bad_claims.write_text('{"claims": []}', encoding="utf-8")
        bad_record = store.record_cell_artifact(
            path=str(bad_claims),
            filename="claims.json",
            content_type="application/json",
            size_bytes=bad_claims.stat().st_size,
            checksum=hashlib.sha256(bad_claims.read_bytes()).hexdigest(),
            producing_cell_id=None,
            frame_id=root,
            root_frame_id=root,
            project_id="default",
            snapshot_path=str(bad_claims),
        )
        graph.nodes.append(
            {
                "kind": "artifact",
                "status": "done",
                "filename": "claims.json",
                "version_id": bad_record["version_id"],
            }
        )
        graph.validation["evidence_bundle"] = {
            "manifest_version_id": records["analysis_manifest.json"]["version_id"],
            "claims_version_id": records["claims.json"]["version_id"],
        }
        pinned = evaluate_graph_evidence(store, graph)
        assert pinned["passed"] is True
        assert pinned["claim_count"] == 1
    finally:
        store.close()


def test_skill_sidecar_and_new_expert_use_the_same_evidence_contract(tmp_path):
    from importlib import util

    from openai4s.routing.registry import RoutingRegistry

    sidecar = Path(__file__).parents[1] / "skills" / "evidence-constrained-writing" / "kernel.py"
    spec = util.spec_from_file_location("evidence_constrained_writing_kernel", sidecar)
    skill = util.module_from_spec(spec)
    spec.loader.exec_module(skill)
    templates = skill.evidence_templates("test")
    assert "manifest" in templates and "claims" in templates

    (tmp_path / "results.csv").write_text("lift\n6.277\n8.851\n", encoding="utf-8")
    (tmp_path / "analysis_manifest.json").write_text(json.dumps(_manifest()), encoding="utf-8")
    (tmp_path / "claims.json").write_text(json.dumps(_claims()), encoding="utf-8")
    (tmp_path / "paper.docx").write_bytes(_docx("三味规则最高提升度为 8.851。"))
    report = skill.check_evidence_bundle(
        tmp_path / "analysis_manifest.json",
        tmp_path / "claims.json",
        tmp_path / "paper.docx",
        source_dir=tmp_path,
    )
    assert report["passed"] is True

    experts = {profile.id: profile for profile in RoutingRegistry(environ={}).list_experts()}
    assert experts["evidence-steward"].model_id == "k3"
    assert experts["paper-writer"].skill_names == ("evidence-constrained-writing",)
    assert experts["logic-validator"].skill_names == ("evidence-constrained-writing",)
