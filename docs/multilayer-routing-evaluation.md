# Multilayer routing evaluation design and implementation

[中文说明](multilayer-routing-evaluation_zh.md)

## 1. Questions and hypotheses

The experiment does not equate “more models” with benefit. It tests four falsifiable hypotheses: L2 improves required expert/model coverage on composite tasks (H1); L3 reduces per-step and task-irrelevant Skill exposure under the same L1+L2 plan (H2); real execution improves Artifact-valid success and independent blind quality (H3); and any benefit must be reported together with expert turns, tokens, cost, and latency rather than assuming that multilayer routing is cheaper (H4). Offline results concern H1/H2 only. Fake models and routing labels cannot establish H3.

## 2. Ablation arms

| Arm | L1 | L2 expert/decomposition | L3 Skill allowlist | Purpose |
| --- | --- | --- | --- | --- |
| `fixed_default` | Off | One `main-agent + k3` step | Off | Fixed-model baseline |
| `l1_only` | On | Primary expert only | Off | Category-routing increment |
| `l1_l2` | On | Same full plan as the complete arm | Off in both prompt and Host scope | Isolates L3 |
| `multi_layer` | On | On | Enforced per step | Complete router |

Tasks, data connections, catalog, executor, and Artifact rules are shared. Every run gets a fresh session. Ablation controls live only in `harness/evals/multilayer_routing.py`; production routing is unchanged.

## 3. Frozen cases

`multilayer_routing_cases.json` contains 16 labeled cases: eight development and eight held-out test cases across simple/composite cohort, clustering, network, transition, association-rule, literature, vision, writing, and coding tasks. A SHA-256 lock covers every case. Use development cases for implementation and variance estimation. Score test cases only after freezing the protocol, with `--split test --confirm-test`; never tune against them. The 8+8 set is a pilot, not a representative clinical benchmark. Expert/model labels measure architectural conformance, not clinical correctness.

## 4. Endpoints

Offline metrics are category accuracy, ordered expert exact match, expert/model recall, potential Skill exposure per step, task-irrelevant exposure, and expert steps. Exposure means the theoretically available Skill set, not that every Skill was loaded.

The live primary endpoint, `task_success`, requires both a `done` graph and every declared Artifact kind represented by a `done` node with an exact `version_id`. Manuscripts/reports require `.docx`; Markdown is not counted as Word. Secondary endpoints are graph completion, Artifact coverage, five blind 1–5 scores (overall, correctness, completeness, faithfulness, reproducibility), latency, measured tokens/cost, and executed expert steps. Planner tokens are included when returned. Planner monetary cost is not invented without provider pricing; `cost_usd=null` does not mean free.

The preregistered benefit rule is a positive lower 95% paired-CI bound for `task_success` against both `fixed_default` and `l1_only`, supported by blind quality. L3 is primarily expected to reduce exposure relative to `l1_l2`, not to increase routing recall again.

## 5. Pairing and statistics

For every case and repeat, all arms run in seeded random order, sequentially and in fresh sessions over the same data/configuration. At least five repeats are recommended. Repeats are averaged within a case first; cases, not repeats, are the independent paired units. The report gives absolute and relative `multi_layer - baseline` changes plus a 2000-resample case-bootstrap 95% CI. Fewer than two cases yields a null CI. At least two reviewers should score randomized `*.blind.json` items and exact Artifacts without seeing the main report, graph, model, or arm.

## 6. Commands

Offline, with no provider/network/key:

```bash
uv run python -m harness.evals.multilayer_routing \
  --split dev --output docs/multilayer-routing-offline-dev.json
```

Small live connectivity pilot (eight billed pipelines):

```bash
uv run python -m harness.evals.multilayer_routing \
  --live --split dev --repeat 1 \
  --policies fixed_default,multi_layer \
  --output /tmp/routing-live-pilot.json
```

Full pilot protocol (160 pipelines plus planner/classifier calls; confirm budget first):

```bash
uv run python -m harness.evals.multilayer_routing \
  --live --split dev --repeat 5 --seed 20261129 \
  --data-dir /tmp/openhis-routing-eval-data \
  --output /tmp/routing-live-dev.json
```

The isolated data dir holds evaluation sessions/Artifacts while normal application environment configuration supplies HIS/Neo4j/models. Secrets are neither read by the evaluator nor printed. `--deterministic-planner` is an additional ablation. Merge human scores without rerunning models:

```bash
uv run python -m harness.evals.multilayer_routing \
  --report /tmp/routing-live-dev.json --scores /tmp/routing-scores.json \
  --output /tmp/routing-live-dev-scored.json
```

Each score row contains `review_id`, `reviewer_id`, and `scores` with `overall` and optional other dimensions in [1,5].

## 7. Current offline development results

The exact report is [`multilayer-routing-offline-dev.json`](multilayer-routing-offline-dev.json): eight cases and 32 offline plans.

| Metric | Fixed k3 | L1 only | L1+L2 | Complete |
| --- | ---: | ---: | ---: | ---: |
| Category accuracy | 0% | 87.5% | 87.5% | 87.5% |
| Expert exact match | 12.5% | 37.5% | 75% | 75% |
| Expert recall | 12.5% | 58.33% | 100% | 100% |
| Model recall | 39.58% | 60.42% | 100% | 100% |
| Skill exposure/step | 10 | 10 | 10 | 2.667 |
| Irrelevant exposure/step | 8 | 8 | 8 | 1.708 |
| Expert steps | 1 | 1 | 1.875 | 1.875 |

Against fixed k3, expert recall rises by 87.5 percentage points and model recall by 60.42 points. Against L1+L2, Skill exposure falls 73.33% and irrelevant exposure falls 78.65%. This table was recomputed from the exact report on 2026-11-30 after adding the evidence Skill.

Negative findings remain: one figure-only request is over-decomposed; one primary category disagrees with its label; L3 adds no offline expert/model recall over L1+L2; and average expert steps rise 87.5% over fixed. These are mechanism results on a small development set, not evidence of real manuscript quality, clinical correctness, or statistical significance. No paid live experiment was run in this implementation round, so there is no real success, quality, token, or latency conclusion yet.

## 8. Implementation

- `harness/evals/multilayer_routing.py`: validation, ablations, offline/live runners, Artifact scoring, paired bootstrap, blind-score merging, and CLI.
- `harness/evals/multilayer_routing_cases.json` and `.lock`: versioned cases and integrity lock.
- `tests/test_multilayer_routing_eval.py`: offline/ablation contracts and real Store/graph tests for exact Artifacts, usage, blinding, and statistics.
