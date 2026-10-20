# `workflows/tcm-cohort-analysis/`

**Syndrome distribution and medication-pattern analysis for 乳癖 (breast hyperplasia) patients in the breast clinic** — the canonical descriptive TCM research flow: cohort selection (dept = 乳腺科, diagnosis = 乳癖) → syndrome distribution → herb frequency → tables → conclusion. The benchmark runs offline with no real database, so the cell builds the HIS extract itself as a SQLite fixture — the same shape `his_query`'s SQLite fallback targets — and both outputs are registered as artifacts carrying lineage back to the extract.

Steps: `open_session`, `run_python_cell`, `save_raw`, `save_derived`, `save_artifact`, `assert_lineage`
Permissions: `kernel:python`, `workspace:write`
Declared artifacts: `his_demo.sqlite`, `syndrome_distribution.csv`, `herb_frequency.csv`

| File | Purpose |
| --- | --- |
| `workflow.json` | The versioned manifest: steps, permissions, declared artifacts, failure conditions, and the cases below. Version `1.0.0`. JSON rather than YAML for the same reason the core is, and versioned because a benchmark whose cases can change silently measures nothing across time. |

## Cases

| Case | Declared outcome | What it pins |
| --- | --- | --- |
| `tcm-cohort-analysis/happy` | `success` | Cohort → syndrome distribution → herb frequency, every output traceable to the HIS extract |
| `tcm-cohort-analysis/empty-cohort` | `failure` | A cohort filter matching no patients must fail, not fabricate a distribution |

## Failure conditions the manifest declares

- an empty cohort must not be turned into a fabricated syndrome distribution
- a declared output was never written
- the distribution/frequency tables lack a lineage edge to the HIS extract
