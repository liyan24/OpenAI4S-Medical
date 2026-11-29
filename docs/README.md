# Code-adjacent documentation

[中文说明](README_zh.md)

The documentation that travels with the OpenAI4S source lives here, along with
the historical paths older references still link to. The public bilingual
website is maintained separately in
[`Nobody-Zhang/openai4s-docs`](https://github.com/Nobody-Zhang/openai4s-docs),
and the internal plans in this directory are not published by that site.

## Files

| File | Purpose and status |
| --- | --- |
| `windows-wsl-parity-audit.md` | WSL2/macOS parity investigation at bca1183f: reproduced gaps, shell/process inventory, workflow acceptance and implementation order; not a release certification. |
| `windows-wsl-parity-audit_zh.md` | Chinese counterpart of the WSL2/macOS parity investigation. |
| `windows-wsl-parity-evidence.json` | Synthetic-data observations from the real WSL parity probe, including the Windows interoperability boundary and unavailable secure store. |
| `windows-wsl-shell-inventory.json` | Baseline per-file shell inventory, Ubuntu Bash syntax results, generated templates and recognizable Python process call sites. |
| `skill-development.md` / `skill-development_zh.md` | Empirical Skill development record, implemented APIs and validation boundaries. |
| `architecture.md` | Current dual-loop architecture and Host API overview; compatibility entry for contributors. |
| `ark-agent-plan-9.9.png` | Volcengine Ark Agent Plan pricing screenshot displayed by the repository's root README. |
| `auto-mode.md` | The frozen Stage 0 Auto Mode product contract plus the current Stages 1–12 implementation contract: normalized preset and precedence, finite budget ceilings, provisional/terminal truth, durable evidence, recovery, projection rules, and the independent default-off rollout boundaries. |
| `auto-mode-stage12-evidence.md` | Stage 12 evidence table mapping Stages 0–12 to the integrated implementation, focused verification, rollback conditions, and reproducible full gates. |
| `backend-extension-guide.md` | Current extension seams: where a new tool, Host service, storage repository, provider, Skill, or Web session service is meant to plug in. |
| `compute.md` | Remote compute, the BYOC providers, and `host.fold`: how they behave and where their limits are. |
| `configuration.md` | How the provider, environment, daemon, kernel, and data directory are configured. |
| `docker.md` | Bilingual container guide: the image, `compose.yaml`, the Kubernetes manifests, and what a wildcard bind actually changes. It states the trade a container makes with the kernel sandbox rather than implying the container replaces it, names the derived `OPENAI4S_SECRET_<SCOPE>_<NAME>` variables the image expects, and lists the limitations that are real today — no R, no IPv6, and no access logs. Startup logs do not include the access token; `docker exec … openai4s url` prints the sign-in link. |
| `model-backend-bringup.md` | Framework-level accelerator routing, checkpoint staging, real-inference canary admission, connector portability, and the extension contract for checkpoint-backed model tools. |
| `model-backend-bringup_zh.md` | Chinese counterpart of the model backend bring-up and admission guide. |
| `platforms.md` | The supported-platform matrix the code enforces: macOS stable, Linux beta, Windows **refused** rather than warned about. Names the gates not yet met (Developer ID signing and notarization, which is why v0.3.0 publishes no DMG) instead of implying they are, and explains why the tiers differ — not the code, but what has been proven. Also the separate question of what actually ships per platform, including why a Windows download and a refused Windows platform are not a contradiction. |
| `release-validation.md` | The gates a release passes: the local gate, the evidence bundle, the enforced contracts, the macOS app image, the Linux app bundle, the Windows package, trusted publication, the draft-first pipeline, and the external gates that deliberately stay outside CI. It also states the macOS signing state as one named value computed from evidence rather than from configuration, and says outright that `verified` is unreachable in this version, so no reader has to infer a limitation from an absence. |
| `science-connectors.md` | The seven default public scientific databases behind `science_search`, plus the three Stage 10 flag-gated sources: per-source endpoint, disciplines, and the normalized record each returns. Also the two managed Volcengine surfaces beside them — Doubao Search Custom, the primary managed web search whose product check has deliberately no fallback, and the fixed `volcengine-datapro` MCP Streamable HTTP connector for professional datasets — both resolving the shared Agent Plan Key through SecretBroker only as each outbound request is assembled. |
| `security.md` | Threat model, trust boundaries, enforcement layers, and known coverage gaps. |
| `skills.md` | Bundled/user Skill format, loading, sidecars, and lifecycle. |
| `startup-guide.md` | Bilingual macOS walkthrough: install the v0.3.0 preview image (Apple Silicon, ad-hoc signed) with its Gatekeeper steps or from PyPI, model setup, and one-key Doubao Search authorization in the UI, with Tavily/keyless backups. |
| `upgrading.md` | Upgrade guides, newest first. The next release (schema 32 to 35): stop the daemon and copy the data directory first, because the judge-audit rewrite deletes its own pre-upgrade copy on success and downgrade is unsupported; then the egress allowlist gate, tokens leaving the logs, background-cell receipts, and the `GET /frames/{fid}/delegations` shape change. 0.2.x to 0.3.0: back up `openai4s.db` before the first start (schema 27 to 32), why going back to 0.2.x is unsupported, the access token that is now always required, and the other changes an upgrading user meets. |
| `upgrading_zh.md` | Chinese counterpart of the upgrade guides. |
| `TODO.md` / `TODO_zh.md` | Bilingual running ledger of remaining work and known gaps. |
| `team-server.md` / `team-server_zh.md` | The operator's page for multi-user mode: what to turn on, in what order, and what each switch exposes. Everything in it is off by default, so a default install is the single-user workbench it has always been (INV-1). It is deliberately blunt about two things people get wrong — team mode adds accounts but does not make the daemon safe to expose, and the relay is not a third way to reach a lab server (it publishes a redacted projection of one session, not the workbench). |
| `webapp-api.md` | Detailed REST/WebSocket surface and compatibility behavior. |
| `windows-wsl.md` | Bilingual Windows/WSL2 installation and operations guide: Ubuntu 24.04, the bubblewrap preflight, checksum-verified offline payload, authenticated browser launch, detached lifecycle, mainland mirrors, and the localhost:7897 NAT/mirrored-network distinction. |
| `response-schemas.json` | The shape of every HTTP response the offline suite exercises, captured from real responses rather than written by hand. Generated by [`scripts/capture_response_schemas.py`](../scripts/capture_response_schemas.py); a diff here means a route changed what it returns. Coverage is partial and deliberately visible: a route absent from the file is one no offline test reaches. Subtrees that describe the host rather than the API — the kernel's `sandbox` block, whose field *types* differ between a machine that can enforce a sandbox and one that cannot, and `default_host`, which the compute registry documents as `"<alias>" \| null` so that a machine with an ssh alias configured and one without disagree about its type — are recorded as `machine_state` instead of being pinned. Pinning one of these does not catch drift; it freezes whichever machine captured the file and reports every other machine as a breaking API change. Tests marked `stubbed_backend` contribute nothing: a route driven against a stubbed service returns a fabrication, and publishing that as the contract is worse than leaving the route unpinned, because a reader believes it. Those routes are watched by unit tests instead. |
| `response-contract.json` | Which routes exist and what *kind* of answer each gives — the statuses and content types a caller branches on. Like its sibling it is captured, not hand-written, but by a different method: [`scripts/capture_response_contract.py`](../scripts/capture_response_contract.py) drives every known route against a real handler with no parameters, so most entries record the 4xx a caller gets wrong rather than a success body. That is why it does not rerun the suite and stays cheap. `--check` fails when a routable route has no entry at all — an unreachable route is a gap in the tests, not an absence to tolerate. The coarser of the two: this file says a route answers and in what form, `response-schemas.json` says what the JSON inside looks like. |
| `v020-linux-release-prep.md` | Maintainer packet for the Linux half of v0.2.0: a release-notes draft and the exact system packages plus commands that produce the desktop tarball, the wheel, and the sdist. It does not publish. The Chinese counterpart is `v020-linux-release-prep_zh.md`. |
| `v020-linux-release-prep_zh.md` | Chinese counterpart of the v0.2.0 Linux desktop release-prep packet. |
| `inbound-connection-design.md` / `inbound-connection-design_zh.md` | P2-02 preparation: separate HTTP/header/upload/WS clocks, bounded admission and status headroom, actual connection release, and local fault acceptance; no new runtime quotas or deadlines. |
| `webapp.md` | Web workbench concepts, projections, status, and operator-facing behavior. |
| `webshare.md` | Web sharing: the read-only snapshot + outbound relay tunnel, deployment, and the trust model. |
| `experimental-judgment.md` | Operator guide for the default-off experimental semantic judgment layer (TypeSafe Jev): what it is, what each capability sends, how to enable and disable it, doctor/audit status, known limits, graduation, FAQ. |
| `experimental-judgment_zh.md` | Chinese counterpart of the experimental judgment-layer operator guide. |
| `release-notes-judgment.md` | Copy-paste **Experimental** release-notes entry for the next GitHub Release. The live user-facing changelog remains the root README News section; this tree has no unreleased `v0x-*.md` slot. |

## Where this fits

Executable behavior and tests outrank prose. When a historical plan conflicts
with `openai4s/` or `tests/`, treat the implementation and contract tests as the
current source of truth and update the standalone documentation repository.
