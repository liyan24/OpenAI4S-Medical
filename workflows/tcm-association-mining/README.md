# `workflows/tcm-association-mining/`

**Syndrome–herb association rule mining** — on the 乳癖 cohort, mine rules of the form 证型 → 中药: compute support and confidence for every pair, keep the pairs above threshold, and sort by confidence. The data source is the same SQLite-fixture HIS extract as `tcm-cohort-analysis`; the rule table is registered as an artifact.

Steps: `open_session`, `run_python_cell`, `save_artifact`
Permissions: `kernel:python`, `workspace:write`
Declared artifacts: `syndrome_herb_rules.csv`

| File | Purpose |
| --- | --- |
| `workflow.json` | The versioned manifest: steps, permissions, declared artifacts, failure conditions, and the cases below. Version `1.0.0`. JSON rather than YAML for the same reason the core is, and versioned because a benchmark whose cases can change silently measures nothing across time. |

## Cases

| Case | Declared outcome | What it pins |
| --- | --- | --- |
| `tcm-association-mining/happy` | `success` | Rules are mined and the rule table is written and registered |
| `tcm-association-mining/no-rules-above-threshold` | `failure` | No rule above the support threshold must fail, not fabricate rules |

## Failure conditions the manifest declares

- no rule above the thresholds must not be turned into fabricated rules
- support/confidence outside [0, 1] or computed on a zero denominator
- the declared rule table was never written
