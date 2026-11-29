# frontend/src/features/customize

[中文说明](README_zh.md)

F-19 Customize domain logic. Tab state machine, timer lease (unmount clears every poll), and same-origin API client. Window exports `openCust` / `custTab` / `telemetryRow` are assigned here, not in `compat/window-exports.ts`. Capability guards use `isReady` from `compat/stub.ts`. Ark and Volcengine protocols are hidden from model forms even if an older daemon advertises them.

## Files

| File | Responsibility |
| --- | --- |
| [`actions.ts`](actions.ts) | `openCust` / `custTab` / `closeCust`. `custTab` bumps generation so the pane remounts; `refreshCustTab` has the tab on screen re-read in place after a write and leaves a tab the user has left alone. |
| [`load.ts`](load.ts) | Bounded first load per tab generation: `beginCustomizeLoad` / `markCustomizeLoaded` / `markCustomizeFailed` / `markCustomizeTimedOut`, `CUST_LOAD_TIMEOUT_MS` (30 s, as app.js). |
| [`load.test.ts`](load.test.ts) | A `custTab()` starts a pending load; marks settle it once; the deadline only fires for the generation still pending. |
| [`dismiss.ts`](dismiss.ts) | How Customize closes. `customizeOpen` is the one owner: while `#cust` is the modal on top chrome's trap leaves Escape to Customize (nested editor first, then the modal), and any other path that hides `#cust` is followed by `closeCust()`. A backdrop closes only for a press that did not begin inside the dialog. |
| [`dismiss.test.ts`](dismiss.test.ts) | Escape in a nested editor closes only the editor; a modal above Customize keeps its Escape; an IME Escape is ignored; `#cust` hidden by another path closes Customize; a backdrop click whose press began inside the dialog does not close it. |
| [`api.ts`](api.ts) | `api` / `ApiError` / `apiErrorText`. Path must be a single leading slash. |
| [`environment.ts`](environment.ts) | Skill readiness note; `sanitizeStandardProfileReadiness`. |
| [`host.ts`](host.ts) | `hint` / `openViewer` via `isReady`; re-exports the real `loadModels` from `models.ts` (no window bridge); `effProject`, and `customizeProject` (a computed of it that notifies only when the project changes, for rendering). |
| [`index.ts`](index.ts) | `installCustomize` / `bootCustomize` and public re-exports. `window.openCust` / `custTab` load and mount the Settings UI first (`ensureCustomizeMounted` / `openCustomize`); a failed load says so and the next open retries. |
| [`layout.ts`](layout.ts) | `os-layout` density. `setLayout` / `applyLayout`. |
| [`memory.ts`](memory.ts) | Memory scope ids and names. Never send the literal `"default"`. |
| [`models.ts`](models.ts) | Local-endpoint sanitizer, protocol catalogue (with Ark/Volcengine hidden), capability-receipt reader; `loadModels` fills the composer `#model-select` stores from `GET /models`, keeping each entry's `revision`. Session model pins and ordered model writes are owned here as before. Copy lives in the feature-local `modelT` table; `resetSessionModelState` is for tests. |
| [`models.protocol.test.ts`](models.protocol.test.ts) | Ark and Volcengine stay out of protocol options while chatgpt, claude, gemini and openai_responses remain available. |
| [`mount.ts`](mount.ts) | `mountCustomize()`: renders the Settings modal into `#cust-root`. The only importer of the Customize component tree, loaded on first open (`ensureCustomizeMounted`), so the build keeps it out of the first-load bundle. |
| [`models.test.ts`](models.test.ts) | `loadModels` requests `/models` and fills the composer stores; session pin reads/writes, stale-read handling and boot wiring. |
| [`state.ts`](state.ts) | `customizeOpen` / `customizeTab` / `customizeGeneration` / `customizeRefresh` / `nestedEditor`. |
| [`tabs.ts`](tabs.ts) | Nine tab ids in product order: models, specialists, skills, connectors, compute, permissions, network, memory, general; `agents` → `specialists`; no argument still opens general. |
| [`tabs.test.ts`](tabs.test.ts) | Exact tab order, general default, aliases, and in-place refresh behavior. |
| [`telemetry.ts`](telemetry.ts) | Consent drain loop; contract `telemetryRow(host)`. |
| [`timers.ts`](timers.ts) | Per-mount timer lease. Dispose on unmount. |
| [`timers.test.ts`](timers.test.ts) | Unmount leaves zero timers; loopback-only local model discovery; window exports. |
