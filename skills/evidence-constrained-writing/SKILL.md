---
name: evidence-constrained-writing
description: Build a data-driven analysis manifest and claim ledger, write a manuscript only from evidence-bound claims, verify source values and embedded figures deterministically, and repair only failed claims with at most two bounded revision rounds. Use for scientific papers and investigation reports.
origin: openai4s
category: research-workflow
license: Apache-2.0
capabilities:
  network:
    mode: none
    domains: []
---

# Evidence-constrained scientific writing

This Skill implements a local Chain-of-Evidence workflow for tabular research. It is inspired by the claim-verifier principle, not a copy of an external implementation. No retrieval or network call is performed.

## 1. Build the evidence bundle before writing

Read every source table and the actual analysis code/output. Create `analysis_manifest.json` and `claims.json` with `evidence_templates(task)` from `kernel.py`.

The manifest records the population, unit of analysis, time range, inclusion/exclusion, actual methods and parameters, exact source versions, figures, and limitations. Do not infer missing dates, thresholds, cohort counts, or references.

Every claim in `claims.json` has:

- a stable `claim_id`, exact allowed `text`, value/unit/scope, and `must_appear`;
- an evidence filename and exact version;
- a computable operator (`row_count`, `max`, `min`, `sum`, `mean`, `eq`, `top`, `threshold_count`, or `exists`), source column, and exact filters as needed. For `top`, `value` is the exact label from `target_column` at `rank`, never the count or metric.

Do not make a claim merely because it sounds plausible. Use only CSV files for computable claims; JSON/Markdown may describe provenance or limitations but cannot bind a numeric claim. Keep claims atomic: split independent numeric results into separate claims and do not leave unbound patient counts, percentages, or parameters in the text. Do not use an unfiltered maximum for a subgroup claim. Do not turn an association into effectiveness or causality.

## 2. Write only from the evidence bundle

Read `analysis_manifest.json` and `claims.json` before drafting. Use the exact claim text without changing its value, population, method, or direction. Generate tables directly from CSV files and embed the actual declared figures. The manuscript must contain every claim whose `must_appear` is true.

Use existing evidence-bound drafts as candidate inputs, but verify them rather than assuming they are correct. Do not introduce a new result, parameter, citation, reference, or clinical implication while writing. Interpretations stay at the strength supported by the design. Missing evidence is reported, not filled from memory.

## 3. Verify before delivery

Run:

```python
report = check_evidence_bundle(
    "analysis_manifest.json",
    "claims.json",
    "manuscript.docx",
    source_dir=".",
)
```

The helper recomputes every claim from the declared CSV rows, checks exact claim presence, opens the DOCX, and counts actual embedded media. A reported error must name the claim, computed value, and expected value. Never hardcode a media or data outcome. `report["passed"]` is false whenever any high/medium finding is marked failed.

The machine report proves these deterministic checks only. It does not prove clinical validity, literature quality, causal identification, or freedom from all semantic errors. A model reviewer must not repeat or overwrite deterministic outcomes; it may add only cross-table logic, causal, temporal, and citation checks. The Host merges those semantic checks into the canonical report and suppresses contradictory deterministic duplicates explicitly.

## 4. Repair only failed claims

If the report fails, read the failed checks, repair the exact statement/table/figure, and rerun. If the ledger itself has a wrong value/operator/source, correct `claims.json` and the manuscript together from the same exact CSV; never alter source data. Preserve valid sections and artifacts. At most **two** repair rounds are allowed. Do not rewrite the manuscript freely, hide an inconsistency, or add claims to make the report look better. If the second repair still fails, deliver the report as needing human review instead of claiming publication readiness.

## References

Citations must come from the retrieval record or a verified source ledger. Never generate bibliographic details from model memory. A missing source is explicitly unverified. Existing `paper-narrative` may guide story and figure order after the evidence bundle is complete; it cannot override evidence.

Method references: [Google Science One / Chain-of-Evidence](https://research.google/blog/science-one-framework-a-verifiable-autonomous-research-framework-via-chain-of-evidence/) and [Hermes grounded-citations](https://raw.githubusercontent.com/NousResearch/hermes-agent/main/skills/research/grounded-citations/SKILL.md). These supply design principles only; this Skill is an independent local implementation.
