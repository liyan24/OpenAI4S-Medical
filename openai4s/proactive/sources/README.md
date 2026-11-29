# Proactive Sources

[中文说明](README_zh.md)

Side-effect-free Source contracts and built-in implementations. A Source only turns external read-only results into a `SourceBatch`; it never writes the Store, creates a Ticket/Mandate/Assignment/Effect, calls an LLM, sends a notification, or mutates an external system. `SourceScheduler` and `IntakeService` own persistence and evaluation.

## Files

| File | Responsibility |
| --- | --- |
| [`base.py`](base.py) | `Source`, `SourceContext`, and safe `SourceError` protocols. |
| [`doctor_request.py`](doctor_request.py) | Authenticated, explicitly acknowledged doctor push requests; no timer. |
| [`his_increment.py`](his_increment.py) | Fixed visit-key/department/time SQL templates, independent PostgreSQL/SQLite high-water marks, 600-second lookback, bounded batches, and department aggregate events. Patient keys are used only for cursor deduplication and hashes, never event bodies. |
| [`literature_watch.py`](literature_watch.py) | Stage 10 PubMed queries with one digest per query and batch, publication-date/PMID cursors, recent-ID overlap deduplication, and public citation evidence only. |
| [`data_quality.py`](data_quality.py) | Five built-in aggregate count rules with per-rule cursor commits, threshold-crossing suppression, and no patient-level samples. |
| [`README.md`](README.md) | This English guide. |
| [`README_zh.md`](README_zh.md) | 中文说明。 |

## Runtime and configuration

`ProactiveRuntime` reads `Config.proactive.source_config_json` (`OPENAI4S_PROACTIVE_SOURCES_JSON`) as an object keyed by `his_increment`, `literature_watch`, and `data_quality`. The global proactive switch and each `*_enabled` switch must both be on; all three switches default off. Runtime-created rows for these Sources always use `shadow` mode, including when other proactive capabilities use manual or auto mode.

- `his_increment`: `allowed_dept_ids` is an explicit allowlist (empty means no query), `initial_position` is `latest` by default, and SQLite fallback is separately opt-in. PostgreSQL and SQLite cursors are independent. Dual-backend failure raises a safe unavailable error and leaves the cursor unchanged.
- `literature_watch`: administrator `queries` contain `{query_id,pubmed_query,thread_key}`. Stage 10 scientific connectors, networking, and egress must permit PubMed. Connector refusal is unavailable, not an empty digest.
- `data_quality`: `rules` references only built-in template IDs and thresholds. Rule failures are isolated. Events contain count, threshold, rule version, observed window, and evidence hash only.

The scheduler stores wall-clock `next_poll_at`, uses a monotonic runtime wait, applies deterministic ±10% jitter, and backs off exponentially per Source. Startup recovery marks an overdue Source due once, not once per missed interval. External calls happen after the Source row is read and its Store lock has been released.
