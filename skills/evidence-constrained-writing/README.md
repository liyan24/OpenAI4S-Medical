# Evidence-constrained writing Skill

A standard-library-only scientific writing workflow: build the analysis manifest and claim ledger before prose, generate tables/figures from exact sources, verify claims and DOCX media deterministically, then repair only failed claims with at most two bounded rounds. It does not retrieve sources or establish clinical validity.

## Files

| File | Responsibility |
| --- | --- |
| [`SKILL.md`](SKILL.md) | P0–P3 evidence-bundle, constrained-writing, deterministic-verification, and bounded-repair workflow. |
| [`kernel.py`](kernel.py) | `evidence_templates` and `check_evidence_bundle`, backed by the production `openai4s.routing.evidence` implementation. |
| [`README.md`](README.md) | English scope and file inventory. |
| [`README_zh.md`](README_zh.md) | 中文范围与文件清单。 |
