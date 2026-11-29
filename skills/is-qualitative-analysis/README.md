# IS qualitative analysis

An MIT-licensed adaptation of AlterLab qualitative-analysis guidance for
Information Systems interviews and case studies. It preserves evidence
locators, negative cases and researcher reflexivity, distinguishes coding
reliability from reflexive thematic analysis, and provides a small stdlib
nominal-agreement helper. No optional packages or network access are needed.

The helper reports Krippendorff alpha, two-coder Cohen kappa, observed pairwise
agreement and missingness. It does not compute confidence intervals, label
themes automatically, or establish the validity of a study. Unsupported designs
and undefined coefficients remain explicit.


## Files

| File | Responsibility |
| --- | --- |
| [`SKILL.md`](SKILL.md) | Discovery, method choice, runnable Artifact-based coding recipe and reporting. |
| [`kernel.py`](kernel.py) | Validated nominal point estimates and missing-data audit, with no I/O. |
| [`analysis-guide.md`](analysis-guide.md) | Approach distinctions, source locators, case comparisons and negative cases. |
| [`agreement-guide.md`](agreement-guide.md) | Coefficient definitions, unsupported designs, uncertainty and human/model comparison. |
| [`UPSTREAM.json`](UPSTREAM.json) | Exact upstream commit, source SHA-256 hashes and adaptation mapping. |
| [`LICENSE`](LICENSE) | Exact MIT license from AlterLab. |
| [`NOTICE.md`](NOTICE.md) | Attribution, local changes and inherited MIT notice. |

## Provenance and scope

The source is `AlterLab-IEU/AlterLab-Academic-Skills`, commit
`e4836c08a20da195a11f30f203a8cf23ec30aa95`, specifically the MIT-licensed
`skills/social-science-workflow/alterlab-qualitative-analysis` module.
This is an adapted bundled skill; `origin: openai4s` identifies distribution,
not original authorship. The adaptation removes suite-only routing, corrects
constant-category kappa and input validation, and does not copy the upstream
noncommercial pipeline modules. See [`NOTICE.md`](NOTICE.md).
