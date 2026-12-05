# frontend/src/components/customize

[中文说明](README_zh.md)

F-19 Customize modal. Ten tab components and a nested editor overlay. Class names (`#cust`, `.cust-tab`, `.prof-row`, `.cust-row`, `.toggle`) match the E2E contract. Tab unmount disposes the timer lease. Volcengine, DataPro and Doubao cards are no longer part of the UI.

## Files

| File | Responsibility |
| --- | --- |
| [`ComputeTab.tsx`](ComputeTab.tsx) | Compute, remote GPU, jobs. One job poll chain, 1500ms on the lease; a newer read supersedes an older one. The readiness card is onboarding's `EnvironmentCard`; the status comes from send's `refreshEnvironmentStatus`. |
| [`ComputeTab.test.tsx`](ComputeTab.test.tsx) | Submit and Cancel re-read the job list without starting a second poll chain; an older read that answers late is dropped. |
| [`ConnectorsTab.tsx`](ConnectorsTab.tsx) | Connector list and directory; Volcengine/DataPro entries are hidden without changing their backend services. |
| [`Customize.tsx`](Customize.tsx) | `#cust` shell, product-ordered tablist, Esc / backdrop close. |
| [`Customize.test.tsx`](Customize.test.tsx) | Backdrop and selection-drag behavior, stable modal rendering, and project-scoped Skills/Memory updates. |
| [`GeneralTab.tsx`](GeneralTab.tsx) | Theme, layout, language, API-key shortcut. |
| [`GeneralTab.test.tsx`](GeneralTab.test.tsx) | Theme/layout/language controls update in place and pass language choices to `setLang`. |
| [`DiagnosticsTab.tsx`](DiagnosticsTab.tsx) | Passive security posture, explicit checks, and redacted support-bundle download. Mounted from General. |
| [`DiagnosticsTab.test.tsx`](DiagnosticsTab.test.tsx) | Passive read, explicit checks/bundle, request-id copy and configuration invalidation contracts. |
| [`MemoryTab.tsx`](MemoryTab.tsx) | Memory enable / add / edit / delete with explicit scope. |
| [`MemoryTab.test.tsx`](MemoryTab.test.tsx) | First-read fanout and one save per in-flight write. |
| [`ModelsTab.tsx`](ModelsTab.tsx) | Routing model catalog with editable descriptions, profiles, local scan, probe and capability badges; no Volcengine panel or Ark/Volcengine form options. |
| [`ModelsTab.test.tsx`](ModelsTab.test.tsx) | Live-model and profile behavior, key-source labels, local add and composer-list refresh. |
| [`NestedEditor.tsx`](NestedEditor.tsx) | Skill / specialist / connector / job-output overlay. An edit form cannot save until its first read has succeeded. |
| [`NestedEditor.test.tsx`](NestedEditor.test.tsx) | Failed reads block blank saves and offer Retry. |
| [`SkillImport.test.tsx`](SkillImport.test.tsx) | Import review readiness and list refresh after import. |
| [`NetworkTab.tsx`](NetworkTab.tsx) | Allowlist, Tavily search configuration and telemetry drain; no Doubao card or config request. |
| [`PermissionsTab.tsx`](PermissionsTab.tsx) | Per-scope approval rules with optimistic decisions and rollback on refusal. |
| [`PermissionsTab.test.tsx`](PermissionsTab.test.tsx) | Accepted and refused decision rendering. |
| [`RoutingCatalog.tsx`](RoutingCatalog.tsx) | Model description display/editing and read-only specialist catalog from `GET /routing/catalog`. |
| [`RoutingPlannerTab.tsx`](RoutingPlannerTab.tsx) | Routing tab with icon-based model capabilities, expert model selectors, searchable Skill multi-select, validated saving, and defaults; never copies credentials or Skill bodies. |
| [`RoutingCatalog.test.tsx`](RoutingCatalog.test.tsx) | Specialist field rendering and model-description PATCH using HTTP fixtures. |
| [`refresh.test.tsx`](refresh.test.tsx) | Writes refresh only the tab still shown and never pull the user back from another tab/editor. |
| [`SkillsTab.tsx`](SkillsTab.tsx) | Personal / project / collection skills. |
| [`SpecialistsTab.tsx`](SpecialistsTab.tsx) | Routing specialist catalog plus existing custom specialists and builtin roles. |
| [`switches.test.tsx`](switches.test.tsx) | Network, Memory, Skill, specialist and connector switch read/write behavior. |
| [`customize.css`](customize.css) | Lane-local modal chrome and catalog form styles. |
| [`icons.tsx`](icons.tsx) | `Icon`: draws from the shared `features/icons/paths.ts` table. |
| [`icons.test.tsx`](icons.test.tsx) | Shared icon-name coverage. |
| [`hooks.ts`](hooks.ts) | `useTabRead` and optimistic server-setting controls. |
| [`index.ts`](index.ts) | Re-exports `Customize`. |
| [`ui.tsx`](ui.tsx) | Shared `Hdr` / `CustRow` / `Seg` / `Toggle` / `Pill`. |
| [`use-timer-lease.ts`](use-timer-lease.ts) | `useTimerLease` / `useAlive` bound to unmount. |
| [`ExperimentsTab.tsx`](ExperimentsTab.tsx) | Experimental semantic-judgment block on General. |
| [`ExperimentsTab.test.tsx`](ExperimentsTab.test.tsx) | Disclosure, environment lock, secret handling and connection probe states. |
