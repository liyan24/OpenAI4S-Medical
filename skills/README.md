# Bundled Skills

[中文说明](README_zh.md)

This tree exposes 28 bundled Skills for the PostgreSQL HIS + Neo4j Traditional Chinese Medicine research assistant, plus general statistics, literature, writing, figures, and remote-compute workflows. A Skill is a recipe—code and operational knowledge—not a provider JSON Tool. Only a selected Skill's `SKILL.md` and optional `kernel.py` sidecar are loaded.

## Install

Install the current repository catalog with Node 18+ and `git` on `PATH`:

```bash
npx github:PKU-YuanGroup/OpenAI4S install --all --target claude
npx github:PKU-YuanGroup/OpenAI4S install tcm-his-schema tcm-graph-queries --dir ./my-skills
```

`--target claude` writes to `~/.claude/skills`; `--dir <path>` writes to a directory you choose. Use `--dry-run` to inspect the plan before writing. If OpenAI4S is already installed, its wheel carries these bundled Skills and no separate installation is needed.

## Subdirectories

| Directory | Responsibility |
| --- | --- |
| [`audit-dataset/`](audit-dataset/) | Audit tabular data for schema drift, missingness, duplicates, imbalance, and entity leakage. |
| [`did-analysis/`](did-analysis/) | Audited difference-in-differences, event studies, placebo checks, and bounded staggered designs. |
| [`evaluate-model/`](evaluate-model/) | Held-out classification and regression evaluation with deterministic bootstrap intervals. |
| [`evidence-constrained-writing/`](evidence-constrained-writing/) | Build analysis manifests and evidence-bound claims, verify manuscript values/media, and perform at most two targeted repair rounds. |
| [`evidence-walkthrough/`](evidence-walkthrough/) | Reference end-to-end research pass with versioned artifacts and an exportable evidence package. |
| [`example_stats/`](example_stats/) | Pure-stdlib descriptive statistics and the worked example of a user-authored Skill. |
| [`figure-composer/`](figure-composer/) | Compose and review publication-grade multi-panel figures. |
| [`figure-style/`](figure-style/) | Figure correctness, legibility, and render-then-verify rules. |
| [`is-qualitative-analysis/`](is-qualitative-analysis/) | Interview and case-study coding with bounded agreement diagnostics. |
| [`is-research-design/`](is-research-design/) | Information Systems research design, constructs, rival explanations, and evaluation plans. |
| [`is-survey-measurement/`](is-survey-measurement/) | Survey constructs, item coding, measurement models, reliability, and invariance. |
| [`literature-review/`](literature-review/) | Retrieve, verify, and synthesize scientific literature without fabricated citations. |
| [`panel-data-preprocessing/`](panel-data-preprocessing/) | Build and audit entity-time panel data with explicit cleaning and window checks. |
| [`paper-narrative/`](paper-narrative/) | Review the story told by a manuscript and its figure deck. |
| [`pdf-explore/`](pdf-explore/) | Parse PDFs once and search, map, and extract across multiple sections. |
| [`plan-ml-experiment/`](plan-ml-experiment/) | Plan reproducible machine-learning experiments with leakage-safe split boundaries. |
| [`remote-compute-nvidia/`](remote-compute-nvidia/) | Submit GPU jobs to self-hosted or hosted NVIDIA NIM through the common job contract. |
| [`remote-compute-ssh/`](remote-compute-ssh/) | Submit, poll, harvest, and recover jobs on SSH or SLURM hosts. |
| [`tcm-cohort-builder/`](tcm-cohort-builder/) | Build TCM real-world cohorts and record CONSORT-style inclusion/exclusion counts. |
| [`tcm-graph-queries/`](tcm-graph-queries/) | Parameterized Neo4j Cypher templates for TCM graph and patient-trajectory queries. |
| [`tcm-his-schema/`](tcm-his-schema/) | Data dictionary and SQL guidance for the allowlisted PostgreSQL HIS clinical tables. |
| [`tcm-paper-writer/`](tcm-paper-writer/) | Write TCM real-world IMRaD papers using retrieved evidence and generated artifacts. |
| [`tcm-prescription-mining/`](tcm-prescription-mining/) | Analyze prescription frequency, associations, clustering, and classical-formula matches. |
| [`tcm-rws-stats/`](tcm-rws-stats/) | Descriptive observational statistics and between-group comparisons for TCM RWS. |
| [`tcm-syndrome-analysis/`](tcm-syndrome-analysis/) | Analyze syndrome distributions, co-occurrence networks, and temporal transitions. |
| [`text-features/`](text-features/) | Turn free-text rows into calibrated numeric features with leakage-safe evaluation. |
| [`using-model-endpoint/`](using-model-endpoint/) | Call a registered model endpoint from its scoped inference workflow. |
| [`volcengine-datapro/`](volcengine-datapro/) | Discover and call the configured Volcengine DataPro professional-dataset search tool. |

## Where this fits

- `openai4s/skills_loader/` discovers these directories. Bundled Skills are read-only and win name collisions with writable user Skills.
- A directory holding `COLLECTION.json` remains a supported generic collection: its members live one level below and are enumerated with `list_skills` pagination. No particular collection name is hardcoded.
- A `kernel.py` sidecar holds definitions only, is compile-checked before use, and must not add a hard dependency to the core.
