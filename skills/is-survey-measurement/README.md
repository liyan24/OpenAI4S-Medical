# IS survey measurement

[中文](README_zh.md)

Information Systems survey analysis with explicit construct/item definitions,
reverse coding, missing-data decisions, ordinal CFA and evidence limits for
reliability and group comparisons. It reuses existing data-audit and literature
skills. It is a measurement recipe, not a validated questionnaire or causal model.


## Runtime and scope

Scoring uses the Python standard library. The analysis example uses the independent
OpenAI4S R kernel and the optional `lavaan` package; ordinal score reliability
optionally uses `semTools`. Missing R/packages are reported, not installed or
replaced by invented output. The analysis has no network access requirements and
adds no core dependency. No `kernel.py` sidecar or external MCP is required.

## Attribution and adaptation

Adapted from AlterLab-IEU/AlterLab-Academic-Skills at the exact commit recorded in
`UPSTREAM.json`. Its individual SEM/psychometrics skill declares MIT. The retained
`LICENSE` is the upstream notice; `origin: openai4s` marks bundled distribution,
not original authorship. General fit cutoffs and loading-only omega shortcuts are
qualified by model assumptions. Claude-specific tools and unavailable sibling
skills are replaced with OpenAI4S reading, local files and existing skills.

## Files

| File | Responsibility |
| --- | --- |
| [`SKILL.md`](SKILL.md) | Scope, item audit/scoring recipe, optional ordinal CFA, artifact and interpretation requirements. |
| [`method-notes.md`](method-notes.md) | Fit, model-based reliability, ordinal versus continuous invariance and unsupported comparisons. |
| [`UPSTREAM.json`](UPSTREAM.json) | Pinned repository, source SHA-256 hashes, license evidence and adaptation mapping. |
| [`LICENSE`](LICENSE) | Unmodified MIT notice from the upstream repository. |
| [`NOTICE.md`](NOTICE.md) | Upstream attribution, adaptation scope and inherited MIT notice. |
