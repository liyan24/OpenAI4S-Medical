# Proactive research work orders

[中文说明](README_zh.md)

This package contains the provider-neutral domain and execution layers for proactive research work orders. The feature is default-off and creates no engines, sources, model clients, or service singletons at import time. The server composition root installs execution only when `Config.proactive.enabled` is true.

## Files

| File | Responsibility |
| --- | --- |
| [`__init__.py`](__init__.py) | Re-exports stable domain types and helpers without instantiating services. |
| [`models.py`](models.py) | Standard-library-only closed enums, frozen values, canonical JSON and SHA-256 helpers, scope checks, fail-closed assessments, and immutable mandate invariants. |
| [`policy.py`](policy.py) | Active-policy seeding and draft activation plus the deterministic ten-step Gate, which alone computes strength and safe mandate templates. |
| [`assessor.py`](assessor.py) | Tool-free “input is not a command” prompts, injectable `AssessmentModelPort`, schema/evidence checks, unavailable mapping, and provider/model/prompt/hash audit data. |
| [`intake.py`](intake.py) | Bounded SourceEvent validation, control-character normalization, evidence checks, idempotent repository intake, and cursor-safe errors. |
| [`scheduler.py`](scheduler.py) | Due Source selection, Store-lock-free external polling, deterministic jitter, independent exponential backoff, persistent health-based source-error Attention projection, and post-intake Eval execution. |
| [`evals.py`](evals.py) | Leased Eval execution with Gate-before-model ordering, shadow-only suggestions, auto-rule checks, and unavailable Decisions. |
| [`tickets.py`](tickets.py) | Policy/hash/actor revalidation, idempotent accept/stop, subscriber-only resume/follow-up state checks, and atomic Input plus human Assignment creation. |
| [`assignments.py`](assignments.py) | Single-live Assignment helpers, caller-supplied terminal Reports, and independent auto/human/eval/effect worker capacities with bounded waits. |
| [`effects.py`](effects.py) | Closed Effect handler registry, due claims, receipts, exact exponential backoff with deterministic jitter, lease uncertainty, and supersession. |
| [`engine.py`](engine.py) | Single-writer command queue, bounded close barrier, and startup reconciliation for Evals, Assignments, Effects, and Source polling. |
| [`service.py`](service.py) | Narrow Host/REST application service with caller-scoped projections, Ticket-state continuation routing, scope-change re-evaluation, and current-Store resolution on every call. |
| [`execution_context.py`](execution_context.py) | Frozen Mandate execution context and scoped `ContextVar` binding used by SessionRunner and Host hard limits. |
| [`executor.py`](executor.py) | Trusted work-order prompts, plan/resume seeds, `run_message` outcome mapping, exact terminal Assignment/Report persistence, and the `run_assignment` Effect handler. |
| [`delivery.py`](delivery.py) | Exact Artifact-version delta inspection built on `CompletionDeliveryService`, path-free manifests, format/privacy/small-cell checks, and manifest-bound efficacy confirmation. |
| [`sources/`](sources/) | Side-effect-free Source protocols, explicit doctor push, and shadow-only HIS increment, PubMed digest, and aggregate data-quality Sources. |

## Execution and external adapters

`ProactiveExecutor` injects the existing `SessionRunner.run_message` callable; it never constructs an `AgentEngine`. A completed ordinary turn becomes ready only after structured-completion evidence and an exact, verified Artifact manifest exist. Planning turns end waiting with a plan Attention. Turn exhaustion and no-progress outcomes are failures, while cancellation and Guardian blocking remain stopped/blocked.

`openai4s.server.proactive_runtime.ProactiveRuntime` is the opt-in composition root. `build_app_server` creates it after `SessionRunner`, registers the real Assignment handler and receipt-only lightweight Effects, calls `recover()` during daemon startup, and calls `close()` from runner teardown. Disabled configuration creates no Engine or EffectExecutor and leaves the original turn path unchanged.

Host adapters live in `openai4s/host_dispatch.py`; the three model-facing controls live in `openai4s/tools/proactive.py`. REST routes live in `openai4s/server/proactive_routes.py` under `/api/v1/proactive`. Write calls require idempotency and their expected policy/revision/manifest token; caller identity comes from the execution principal rather than model JSON. `_m_proactive_resume` and the REST resume endpoint both dispatch open waiting/blocked follow-ups versus ended resume; no follow-up model Tool is registered.

`ProactiveService` exposes `status(actor, ticket_id=None, root_frame_id=None, status=None, limit=20, cursor=None)`, `accept(decision_id, expected_policy_version, expected_trigger_sha256, mandate_ack, actor, idempotency_key)`, `stop(ticket_id, expected_revision, reason, actor, idempotency_key)`, `resume(ticket_id, expected_revision, request, actor, idempotency_key)`, `followup(ticket_id, request, actor, idempotency_key)`, and `resolve_attention(report_id, expected_manifest_sha256, resolution, comment, actor, idempotency_key)`.

Follow-up and resume persist `proactive_inputs` and return the original route for an actor/client-request replay. Only open `waiting`/`blocked` Tickets accept follow-up; ended Tickets resume. A changed project or department scope creates a new explicit doctor-request Trigger and runs `EvalService.run_once` through Intake instead of executing under the old Mandate. The result is `scope_expansion_requires_eval`; human acceptance of that new Decision creates a separate Ticket and Mandate.
