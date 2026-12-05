"""Reusable evidence-bundle helpers loaded into the scientific kernel."""

from __future__ import annotations

import json
from pathlib import Path


def evidence_templates(task):
    from openai4s.routing.evidence import claims_template, manifest_template

    return {"manifest": manifest_template(task), "claims": claims_template()}


def check_evidence_bundle(manifest_path, claims_path, manuscript_path, source_dir="."):
    from openai4s.routing.evidence import evaluate_bundle, read_csv_rows

    root = Path(source_dir)
    manifest = json.loads(Path(manifest_path).read_text("utf-8"))
    claims = json.loads(Path(claims_path).read_text("utf-8"))

    def load_source(filename):
        direct = root / filename
        if direct.is_file():
            return read_csv_rows(direct.read_bytes())
        candidates = sorted(root.glob(f"dependency-*-{Path(filename).name}"))
        if not candidates:
            raise FileNotFoundError(filename)
        return read_csv_rows(candidates[-1].read_bytes())

    return evaluate_bundle(
        manifest,
        claims,
        Path(manuscript_path).read_bytes(),
        load_source,
    )
