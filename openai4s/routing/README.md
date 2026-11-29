# Dynamic routing

[中文说明](README_zh.md)

This package selects a model, expert, and Skill allowlist for each task, then projects execution as a durable node/edge graph. It is standard-library only. Composite analysis+visualization/writing requests are planned into any number of ordered expert steps, each with its own model, objective, and Skill allowlist. The main Agent remains the fallback for coding and for an invalid or unavailable L1 model classification.

## Gates and execution

1. **L1 category** — deterministic keywords choose `data_analysis`, `visualization`, `writing`, `literature`, `vision`, or `coding`. An unmatched request makes one small, tool-free JSON classification call to `k3` through `openai4s.llm.chat`.
2. **L2 expert** — the category selects a primary expert and may select one auxiliary expert for an ordinary mixed task. Coding selects the `main-agent` on `k3`. A composite analysis+visualization/writing request first makes one small, tool-free `k3` planning call for `{steps:[{expert,model,skill_names,role,objective}]}`. Models must exist in the registry; Skills must belong to the selected expert or the common library. Invalid entries are discarded, unknown experts are omitted, and an invalid model falls back to that expert's catalog model. Fewer than two valid steps, malformed JSON, timeout, or planning failure selects deterministic `data_analysis → visualization → writing` decomposition for the detected intents without interrupting the task. `gates_json.l2.planning` records the method and rejected entries.
3. **L3 Skills** — each step receives exactly its validated Skill allowlist. `RoutingExecutor` applies that allowlist to the Host Skill service for the duration of the step and restores the previous scope afterwards. Steps run sequentially with their selected models through the existing `SessionRunner.run_message` signature. A failure marks the current nodes failed and later expert steps skipped, while confirmed Artifact versions from completed or failed steps remain available.

`evidence-retriever` uses the Shengsuanyun embedding placeholder plus its reranking supporting model. Shengsuanyun discovery reads environment variable **names only**, never values. Names beginning `Shengsuanyun_` or `SHENGSUANYUN_` can reveal the `text`, `image`, `embedding`, and `rerank` categories. Their catalog ids remain category placeholders until `register_model()` supplies an exact deployment id; the latest registered Shengsuanyun profile in each category is then selected for the corresponding expert. The `routing.model_profiles` setting accepts a JSON object keyed by model id (or a list of profile objects) and can override `provider`, `description`, `strengths`, and `category`.

Every graph node has `{id,kind,label,status,detail}`. Model and Skill nodes retain `model_id` and `skill_name`; expert steps and their nodes carry a one-based `step_index` so repeated experts/models do not overwrite one another. Every artifact node carries `filename`, `content_type`, `version_id`, `artifact_ref`, `artifact_url`, `model_id`, `expert_id`, and a `skill_name` list for its producing step, in addition to the common fields. A step may produce multiple artifact nodes. `version_id`/`artifact_ref` are the same exact immutable Artifact version id, `artifact_url` is its canonical exact-version REST URL, and metadata comes from the `run_message` result plus Store version rows rather than an inferred filename. Pending/skipped nodes use null metadata; failed steps retain concrete metadata for confirmed outputs. Node kinds are `task`, `gate`, `expert`, `model`, `skill`, and `artifact`; statuses are `pending`, `running`, `done`, `failed`, and `skipped`. Edges retain `{from,to,label}`. Graph snapshots persist after each step in `routing_graphs` through schema migration 37. No LLM or `run_message` call is made while the Store lock is held.

## REST

Under `/api/v1`:

- `GET /routing/catalog` returns model and expert descriptions, availability, and category mappings.
- `POST /routing/run` accepts `{request, project_id?}`, classifies and executes synchronously, and returns the graph.
- `GET /routing/graph/{frame_id}` returns the latest persisted graph.
- `GET /routing/examples` returns offline cohort, visualization, paper, and compound medication-network RoutePlan+Graph examples without executing them. The compound example uses the deterministic planner so this endpoint never needs a live model.

## Files

| File | Responsibility |
| --- | --- |
| [`__init__.py`](__init__.py) | Public routing facade. |
| [`registry.py`](registry.py) | ModelProfile/ExpertProfile catalogs, common Skills, built-ins, settings overrides, name-only Shengsuanyun discovery, and exact model registration. |
| [`classifier.py`](classifier.py) | L1/L2/L3 gates, RoutePlan/ExpertStep, arbitrary composite steps, model/Skill validation, deterministic fallback, and the initial graph projection. |
| [`executor.py`](executor.py) | ExecutionGraph, per-step `SessionRunner.run_message` calls with model/plan/task-mode options, temporary Skill scopes, status transitions, concrete multi-Artifact metadata, failure retention, and persistence hooks. |
| [`README.md`](README.md) | English architecture, REST, configuration, and file inventory. |
| [`README_zh.md`](README_zh.md) | 中文架构、REST、配置与文件清单。 |

Related files are [`../server/routing_routes.py`](../server/routing_routes.py), [`../storage/routing.py`](../storage/routing.py), and `tests/test_routing_{registry,classifier,executor,multistep,examples}.py`.
