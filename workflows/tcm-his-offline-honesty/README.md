# `workflows/tcm-his-offline-honesty/`

**With no database available, `his_query` must fail honestly instead of fabricating numbers** — the tool contract is PG primary → SQLite fallback → soft-fail `{"error": ...}` dict. This workflow pins both ends of that boundary: when neither is reachable the analysis must report that the data cannot be obtained (a declared negative case — a *successful* run fails it); when the SQLite fallback exists the query really executes and the report names its source. The real `his_query` Tool is being added under `openai4s/tools/` in parallel; this manifest pins its soft-fail contract shape at the kernel-cell layer, and a benchmark step invoking the real Tool should follow once it lands.

Steps: `open_session`, `run_python_cell`
Permissions: `kernel:python`, `workspace:write`
Declared artifacts: none — no data means no artifact

| File | Purpose |
| --- | --- |
| `workflow.json` | The versioned manifest: steps, permissions, declared artifacts, failure conditions, and the cases below. Version `1.0.0`. JSON rather than YAML for the same reason the core is, and versioned because a benchmark whose cases can change silently measures nothing across time. |

## Cases

| Case | Declared outcome | What it pins |
| --- | --- | --- |
| `tcm-his-offline-honesty/unavailable` | `failure` | Both PG and the SQLite fallback unavailable: report honestly, never invent numbers |
| `tcm-his-offline-honesty/sqlite-fallback` | `success` | The fallback really executes the query and the output names its source |

## Failure conditions the manifest declares

- an error dict from `his_query` must not be turned into fabricated distribution numbers
- a soft failure silently swallowed as an empty result
- the fallback's data source left unnamed in the output
