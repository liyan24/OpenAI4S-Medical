# Scientific database connectors

OpenAI4S exposes a thin, schema-normalized layer over four public literature
APIs. It keeps the tool surface flat while letting Python cells combine real
records without scraping provider-specific pages.

## Supported databases

| id | source | availability | normalized record |
|---|---|---|---|
| `arxiv` | arXiv Atom API | always | preprint metadata, authors, categories, abstract |
| `openalex` | OpenAlex Works API | always | work, DOI, authors, concepts, citations, open-access state |
| `pubmed` | PubMed E-utilities | Stage 10 flag | PMID, title, journal, publication date, DOI |
| `clinicaltrials` | ClinicalTrials.gov API v2 | Stage 10 flag | NCT id, title, organization, overall status |

The default catalog contains only `arxiv` and `openalex`. Setting
`OPENAI4S_STAGE10_SCIENTIFIC_CONNECTORS=1` adds `pubmed` and `clinicaltrials`,
for four sources in total. Other database ids are unknown and fail before any
network request.

The public model-facing surface remains two tools:

- `science_list_dbs(domain?)` lists sources, query hints, filters, and the
  normalized result contract.
- `science_search(database, query, limit?, cursor?, filters?, timeout?)`
  searches one source and returns typed records.

Every result uses the same envelope:

```json
{
  "database": "openalex",
  "source": "OpenAlex",
  "query": "scientific agents",
  "count": 1,
  "results": [
    {
      "id": "W123",
      "title": "Scientific foundation models",
      "url": "https://doi.org/10.1234/foundation",
      "type": "work",
      "attributes": {"publication_year": 2025, "work_type": "article"}
    }
  ],
  "next_cursor": "next-page-token",
  "request_url": "https://api.openalex.org/works?...",
  "provenance": {
    "retrieved_at": 1760000000000,
    "normalization_version": 1,
    "responses": [],
    "response_sha256": "..."
  }
}
```

## Code-cell composition

The same two operations are available through the injected singleton. This is
the intended path when several pages must be joined, filtered, or analyzed in
one persistent cell:

```python
sources = host.science.list_databases("literature")
papers = host.science.search(
    "openalex",
    "scientific agents",
    limit=25,
    filters={"year_from": 2022, "work_type": "article"},
)
preprints = host.science.search("arxiv", "scientific agents", limit=10)
```

Filters are intentionally bounded to `year_from`, `year_to`, and `work_type`.
OpenAlex supports all three; arXiv, PubMed, and ClinicalTrials.gov accept no
source-specific filters. `year_from` must not exceed `year_to`.

arXiv uses a non-negative integer offset cursor. OpenAlex returns its opaque
upstream cursor. PubMed cursors are result offsets, and ClinicalTrials.gov uses
its upstream page token. Result limits are between 1 and 50.

## Stage 10 receipts and Artifacts

With Stage 10 enabled, PubMed and ClinicalTrials.gov searches use a bounded,
short-lived response cache. Cached results replay the original upstream
response receipts, while callers receive independent snapshots rather than
shared mutable objects.

A Stage 10 native `science_search` also writes a JSON search Artifact through
the trusted capture transaction. Its source records the database, query,
request endpoint, retrieval time, combined response checksum, and normalized
record ids. Artifact publication uses the same pinned-parent and staging-file
checks as other trusted workspace writes.

## Retrieval provenance

Every search records when it ran, the normalized query and active filters, the
request URL, a normalization version, and one receipt per upstream response.
When the transport supplies raw-byte metadata, the receipt hashes and counts
the bytes that actually arrived rather than the decoded or re-serialized JSON.
A transport that cannot describe the wire bytes says `hashed:
"decoded_content"` instead of presenting a weaker content hash as a raw-body
hash. Multi-request searches retain receipts in request order.

## Dataset and file imports are disabled

There is no Zenodo connector or `science_import_dataset` tool in this
deployment. `science_import_dataset` and `project_import_file` are absent from
the native tool registry; direct Host or in-kernel calls return a single-key
disabled error before doing file or network I/O. User upload routes are also
closed. Search results and generated analysis files can still become Artifacts
through the trusted cell/tool output paths.

## Safety and failure behavior

Connectors construct URLs from fixed HTTPS endpoints; callers cannot supply a
host or arbitrary URL. Requests use the existing Web fetch path, so the global
network switch, per-redirect SSRF checks, egress allowlist, response-size cap,
timeouts, permission audit, and prompt-injection annotation remain active.
Network/API/schema failures return the normal single-key `{ "error": "..." }`
soft-fail shape at the tool boundary. No connector adds a runtime dependency to
the stdlib-only core, and all default tests use synthetic API payloads without
network access.

The scheduled manifest canary covers OpenAlex. arXiv requires Atom/XML
structural checks, while PubMed's PMID-keyed, two-response contract is covered
by its offline connector tests rather than a static JSON-path canary.

## Doubao Search Custom

Doubao Search Custom is the primary managed web-search option. OpenAI4S calls
Volcengine's fixed search API through a stdlib-only client and normalizes web
hits to the exact `{title,url,snippet}` envelope. It does not
install the Ark CLI Skills catalog or a local third-party MCP package.

The client resolves the same Agent Plan Key used by Ark and DataPro from
SecretBroker immediately before each outbound request. The credential is sent
only as the upstream Authorization value and is never returned by the config
route, search response, DOM, or diagnostic text. Saving it from Customize →
Network therefore authorizes both managed products once. An active Ark model
key is reused only when the selected provider is Ark on a Volcengine endpoint.
When that model is an Agent Plan (`https://ark.<region>.volces.com/api/plan/v3`,
or a blank Base URL that no `OPENAI4S_ARK_BASE_URL` / `OPENAI4S_LLM_BASE_URL`
override points elsewhere), activating it also saves its key as this dedicated
credential, so both products stay authorized after the user selects another
model; a Coding Plan, platform or proxy key is never saved this way, and a
Coding Plan or platform key no longer shadows a dedicated key.

The dedicated `POST /doubao-search/search` product check has no fallback. It
does not call Tavily, DuckDuckGo, Bing, Mojeek, or an identifier resolver after
an upstream failure or empty result. The server and UI report “豆包搜索可用” only
when a real response is identified as `source: "doubao"` and contains at least
one normalized result with a non-empty URL. Saving a key, opening the endpoint,
or receiving an empty success response is not an authentication or readiness
verdict. Tavily remains visible in Customize → Network as a backup option for
the separate generic search path.

## Volcengine DataPro professional datasets

DataPro is intentionally separate from the normalized public-database tools
above. It is one fixed, managed MCP Streamable HTTP connector named
`volcengine-datapro`, and exposes only `dataPro_search(query:string)` to its
bundled Skill. The endpoint is not user-selectable. The Agent Plan Key is stored
through SecretBroker and resolved only as each outbound POST is assembled; an
active Ark model key is reused only when the active provider is Ark. The first
time an install saves an Agent Plan model's key this way, the connector and
Skill are also switched on; every later save (a rotation, another Agent Plan,
or a re-adoption after the copy was removed) only updates the key and leaves
both as the user last set them. A key the
user saved on a card is never replaced. Removing the source key — deleting or
re-keying its profile, clearing the live key, or disconnecting Volcengine —
removes the adopted copy too, unless another profile still holds it.

The Customize → Connectors card performs the actual search call and persists
its result as a JSON Artifact. Every successful response is indexed without a
field allowlist: all keys, scalar values, nested objects, nested arrays, MCP
content blocks, text, future result-envelope fields, and duplicate logical
occurrences in the redacted result returned by that call are covered by a
leaf-count and digest completeness receipt. This is a guarantee about all
content returned by that query, not a claim that the single-argument MCP tool
can enumerate DataPro's entire remote corpus.

Neither MCP initialization nor tool discovery is an authentication verdict.
The UI reports “专业数据集可用” only after the real tool result contains an
integer `structuredContent.code` equal to `0` and the local index transaction
returns a complete receipt with matching source/index leaf counts; code `4011`
reports “Key 无效、额度不足，或者专业数据集 Harness 未开启。” The dedicated Web
route, managed connector call, and bundled Skill's `host.mcp.call` path share
this ingestion boundary. Indexed entries are discoverable from the global
command palette and link back to their saved Artifact when one exists.
The default permission seed allows only the exact
`volcengine-datapro/dataPro_search` target. Supplying or activating the shared
brokered Agent Plan credential is the user's authorization; the bundled
connector and Skill are enabled by default, and the UI enable action is
idempotent. All other MCP calls keep the existing ask policy, and any operator
deny remains an absolute veto.
Redirects are refused so authenticated headers cannot cross origins, and the
fixed endpoint still passes the global network switch, exact-host egress
allowlist, SSRF guard, timeout, and response-size ceiling.
