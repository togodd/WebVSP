# WebVSP Agent 3.0

Agent 3.0 is a durable, streaming engineering agent. A conversation is a **thread**;
one user turn is a **run**; every action is an **event**. The UI renders the event
stream, the model reads it back, and neither rewrites history.

## Engine and native middleware

`app/agent3/langchain_engine.py` is the only agent engine. It uses LangChain's
`create_agent` with the configured OpenAI-compatible chat model and the native
checkpointer. There is no custom `StateGraph`, JSON-action fallback, or rule planner;
LangGraph is used only through LangChain's native checkpointer and `Command` resume
support.

The middleware stack owns agent-loop behavior:

- `TodoListMiddleware` owns the model's native `write_todos` plan. Durable task state
  mirrors that plan for the UI; it is not a second planner.
- `HumanInTheLoopMiddleware` pauses gated writes and executions for approval. The same
  interrupt mechanism handles `ask_user` questions with `respond` decisions; question
  choices are validated as two or three options and may include a custom answer.
- `ModelRetryMiddleware` retries one transient model connection/timeout failure.
- `ToolRetryMiddleware` applies the configured read-tool retry policy; deterministic
  stale-base, unknown-effect, approval, and cancellation outcomes are not retried.
- `ToolErrorMiddleware` turns tool failures into model-visible observations rather than
  success claims.
- `SummarizationMiddleware` compacts older messages at the configured token threshold
  while retaining a recent message tail.
- `ModelCallLimitMiddleware` allows 500 model calls per native agent batch; the
  `ToolCallLimitMiddleware` allows 500 tool calls per batch, including 500 `python.run`
  calls. These are runaway guards, not design quotas; `WEBVSP_AGENT_BATCH_*_CALLS`
  overrides them.

The WebVSP registry remains responsible for tool schemas, scope, approvals, artifact
integrity, revision/readback checks, and evidence quality. Middleware is responsible for
native agent-loop behavior; these boundaries are intentional.

`app/agent3/runtime.py` supplies shared context only: compact event history, enabled skill
metadata, confirmed memory, browser cancellation, and timeout state. Without a model the
run reports an error instead of pretending to answer.

## Runtime

```
POST /api/agent3/threads/{id}/turns   queue a turn (202 + run_id)
GET  /api/agent3/runs/{id}            run status
GET  /api/agent3/threads/{id}/events  SSE, resumable with ?after=<seq>
POST /api/agent3/threads/{id}/stop    stop taking new steps
POST /api/agent3/approvals/{id}       allow/deny a write, then continue
```

A run is executed by a background worker, never inside the HTTP request. One turn at a
time per thread (`409 RUN_IN_PROGRESS`). Runs left `running` by a previous process are
marked interrupted on startup instead of disappearing.

- `app/agent3/tools.py` — registry and effect policy. Read/model tools run immediately;
  write/execute tools are approval-gated according to their spec and grants; unknown tool
  names never execute.
- `app/agent3/tools_impl.py` — combines the general tool set with browser-scoped model,
  geometry, analysis, workspace, report, skill, asset, memory, task, and design tools.
  Browser-bound runs use the scoped tools below and never fall back to another tab.
- `app/agent3/task_state.py` — durable engineering task snapshots, native todo mirrors,
  task budgets, analysis receipts, question records, and checkpoint metadata. It lazily
  creates `a3_engineering_tasks`, `a3_task_usage`, `a3_task_receipts`, and
  `a3_task_questions` in the existing AgentStore SQLite database.
- `app/agent3/task_tools.py` — `calculate`, `task_context`, `task_update`, `task_budget`,
  and the `ask_user` schema intercepted by native human-in-the-loop middleware.
- `app/agent3/workspace_tools.py` — workspace list/read/write plus plan → apply → restore
  and `operation_get_receipt`; cleanup is reversible (trash), scoped to the run's browser.
  `workspace_save_candidate` reports success only if the target's IndexedDB record is read
  back and matches the candidate SHA-256. Its tool result carries `expected_sha256`,
  `durable_sha256` and `durability_status` (`verified`, `mismatch`, or `unknown`). A
  failed or unknown verification does not imply that the live file was unchanged. This
  is a content check at readback time, not proof that this call first produced that version;
  `workspace_read` still reads the live workspace, and cleanup receipts do not cover saves.
  For a requested `.vsp3` copy of a named candidate, the model is instructed to call the
  dedicated save tool first, without previewing or inspecting unless a geometry check is
  requested (create an isolated candidate first if geometry changes are needed), never to infer
  persistence from a live read or a different archive path. A LangChain save guard stops
  further model calls and mutating dispatch in the current run after an explicit save
  returns an unknown durable outcome. It records a `source: runtime` notice in the normal
  conversation/SSE stream, rejects unexecuted approval siblings in the same tool batch,
  and pauses an active plan instead of marking it complete. This is a run-scoped fence,
  not a persistent ban for later user turns. Known refusals and known readback mismatches
  still return to the model as ordinary tool results.
- `app/agent3/engineering_tools.py` — `model_inspect`, `geometry_inspect`,
  `analysis_submit`, `analysis_get_run`, `analysis_list`, `analysis_cancel`,
  `evidence_verify`, `artifact_build_report`, and `artifact_get`; project- and
  browser-bound, with explicit evidence states instead of inferred units or convergence.
- `app/agent3/design_tools.py` — native isolated design snapshot, candidate create/list,
  inspect, analyze, preview, and approval-gated apply tools.
- `app/agent3/isolated_jobs.py` — collects a snapshot-bound sweep from the browser and
  stores it only when the snapshot digest, solver exit, finite values, unique histories,
  and requested grid all match.
- `app/agent3/store.py` — base SQLite tables for threads, runs, events, approvals,
  knowledge, skills, assets and memory; task tables share this same database.

## Running cheaply and truthfully

Long work uses the model's native todo plan and a separate durable task record rather
than a fixed mission flow. Task state and usage reservations are stored in SQLite beside
the thread/event tables. A task starts with an analysis budget of 12 and model-call budget
of 500; an approved `task_budget` update may raise these up to 50 analyses and 500 model
calls, but never below already consumed usage.

- **Usage reserves before work.** Active-task model calls and analysis submissions reserve
  usage in `a3_task_usage`. Failed and unknown outcomes remain consumed; the same reserved
  call key cannot be silently executed a second time. A new analysis request reuses a
  live or completed job only for the same frozen snapshot, WASM build, condition grid and
  overrides; a failed job does not block a new attempt. A repeated delivery of the same
  native tool call is a separate idempotency check.
- **Native batch limits are runaway guards.** Each LangChain batch allows 500 model
  calls, 500 tool calls and 500 `python.run` calls, so a normal task never stops on a
  counter; the environment variables can lower them if an operator wants a tighter cap. Long tasks can continue in additional batches while
  task budget and checkpoints remain available; these limits do not guarantee an optimizer
  or a globally optimal design.
- **Questions resume the checkpoint.** `ask_user` creates a durable question linked to the
  native interrupt. Answers are validated and resume that checkpoint with `respond`; a
  process restart can resume from the same native checkpointer and task records.
- **Reuse before compute.** `analysis_list(model_ref=..., required_metric=...)` finds
  compatible evidence. A same-project historical run alone does not establish compatibility
  with the current model snapshot and conditions.
- **Quality grades describe screens, not flight validation.** A `verified` sweep must
  pass provenance, recorded convergence and the physical screen. `consistent` identifies
  trends without passing the residual screen; `sampled` lacks trend evidence, `unusable`
  contradicts the physical screen, and `unverified` lacks verified provenance.
  Pass `run_a` and `run_b` for candidate aerodynamic comparisons. The tool requires
  compatible effective solver settings, flow and references and will not extrapolate.
- **Safety-based approval.** `approval="auto"` is reserved for isolated reads/computation;
  writes stay gated unless the existing grant policy permits them. A grant may skip the
  prompt for its thread or project scope.
- **Skills are data.** Enabled skill metadata is visible; the body loads on demand. A skill
  does not expand runtime permissions, and tool descriptions and system policy take
  precedence over skill prose.

## Concept sizing and cruise estimates

`sizing_estimate` does not invent an aircraft class, propulsion, or take-off mass. The
implemented empirical profile `small_prop_fixed_wing_v1` is an opt-in, sea-level,
propeller-driven fixed-wing screening method for masses up to 25 kg. Use explicitly
selected `study_masses_kg` for sensitivity studies. A range target needs an explicit
`steady_cruise_no_wind` mission simplification to convert it to cruise time; this does
not validate that either the range or endurance is achievable.

`performance_evaluate` can take explicit `requirements` and `sizing` from the same
study, or use the saved project data. Its optional cruise basis identifies the exact
snapshot, native length scale, density, Mach, Reynolds number and sideslip. Without a
compatible basis or converged coverage, cruise power and endurance remain unknown.
Steady alpha sweep samples do not independently establish stall speed.

## Regression checks

The Agent CI runs the backend suite and frontend tests/type checking on Agent changes.
To also check the production worker in a real local browser, build the frontend with
native WASM assets and run `node scripts/e2e/agent-candidate-regression.mjs` from the
frontend directory (set `WEBVSP_TEST_CHROMIUM` for a custom Chromium binary).
This script does not require provider credentials, an existing WebVSP server, or
access to an existing user workspace.

## Pitch-moment output

The isolated worker captures `CMytot` from both final-iteration history and the polar,
and compares the two. It records the actual solver setup's `X_cg`, `Y_cg`, `Z_cg`,
`Sref` and `Cref` and cross-checks each history's reference center.
`analysis_get_run(..., include=["metrics"])` returns `metrics.pitch_slope` fitted
from at least three distinct samples bracketing zero within ±5 degrees, under constant
Mach, beta and Reynolds number. It provides both per-degree and per-radian values,
fit R², sample count, converged count and the exact moment center. A sampled fit is
reported as sampled even when R² is high. The moment center is not proof of the
actual center of gravity; coordinate zero does not imply it was never configured.

## Model connection

`GET /api/agent3/provider` reports the effective connection: base URL, model, whether a key
exists, its last four characters, the retry policy and the saved model catalog. The key
itself never leaves the server.

`PUT /api/agent3/provider` writes `a3_provider` (one row) and `a3_provider_models`, then
applies the connection to the running client. An empty `api_key` keeps the stored key, so
the form can change other fields without re-entering it. On startup the saved row wins over
the environment; without one, `WEBVSP_AGENT_LLM_*` is used as before. With
`WEBVSP_AGENT_FIXED_PROVIDER=1`, the deployment environment wins and saved provider settings
are ignored; provider writes are rejected and `/provider/test` only tests the fixed
endpoint/model.

The retry policy is part of the connection: `default` retries only `analysis.status` and
`kb.search`, `never` disables retries, and `always` extends them to every read tool. Writes
and unknown outcomes (`OUTCOME_UNKNOWN`) are never retried, whatever the setting.

## Knowledge generations

Each ingest builds a generation and publishes it only after every chunk is written:
the new source becomes `active`, earlier versions of the same path become
`superseded`. A failed or empty build rolls back and leaves the previous generation
serving. Removing a source deletes its index rows (no new retrieval) but the source
row stays as a tombstone, so old citations still resolve to a path and generation.

Search returns `generation` and `status` with every chunk, and `/knowledge/search`
plus the `kb.search` tool return `citations` (path, page, heading, generation, quote).

## Resources

- **Knowledge** (`knowledge.py`): local FTS5 index. Ingest text/markdown, chunk by
  heading, search returns the source path and page. Project-scoped.
- **Skills** (`skills.py`): `SKILL.md` packages following the Agent Skills format;
  installed per project, loaded on demand. A skill is a method, not a permission.
- **Assets / memory**: `.vsp3` revisions and proposed/approved project memories are
  separate tables; neither is a source of measured values.

## Engineering tools

The preserved sizing/geometry/performance skills are exposed as tools, not as a
pipeline: `sizing.estimate` (read-only concept sizing), `geometry.build` (a job) and
`performance.evaluate` (computes from one specific sweep task). The model decides
when to use them.

### Browser-bound tools

A turn started from the page records the browser session (`a3_run_hosts`). Tools then
route to that session only: `HostRegistry.session()` resolves it, and a missing session
returns `HOST_OFFLINE` instead of falling back to another tab. `/api/host/call` refuses
the scoped names (`agent_workspace_*`, `engineering_*`, `agent_operation_get_receipt`),
so they cannot run outside a run's own binding.

`model_inspect` derives `model_ref` from the project, browser session and model epoch,
and `geometry_inspect` re-checks the echoed identity. Units stay `unknown` and driver
constraints are reported as unavailable rather than guessed.

`analysis_submit` captures a `.vsp3` snapshot, hands it to `runIsolatedSweep`, and submits
an `isolated_vspaero` task that polls the browser job. The record is stored only when the
solver exits 0, the digest matches, every requested alpha is present and finite, and each
history ID is unique; `converged` means final `log10(max residual) <= -3`, a stated
screen rather than solver certification. `analysis_get_run` can wait briefly
(`wait_seconds`, ≤ 20) for a running job, and reports `verified_best_ld` only for a
snapshot-verified record with eligible cases. Legacy `vspaero` tasks keep
`provenance: unverified_legacy_live_runner` and never claim a verified best L/D.

## Timeouts

Each tool declares `timeout_s`; the runtime sets it as the active budget before the tool
runs and `ComputeHost.call` uses it for that call. Tools may pass their own value, and
`python.run` / `skill.run` accept `timeout_s` (5–600) in their arguments. A timeout comes
back to the model as a normal failed observation (`… timed out after Ns`), so it can
choose a smaller request instead of retrying blindly.

## Stopping a run

`POST /threads/{id}/stop` sets a per-run cancellation event. The model client streams
through httpx and checks that event for every chunk, so an in-flight generation is
closed instead of awaited; `Cancelled` propagates out of the loop (never treated as a
model failure) and the run is recorded as `cancelled` with no reply event.

Tool calls carry the same token into `ComputeHost.call`, which polls the pending future
in 100 ms slices and abandons the wait when the token is set. VSPAERO jobs the run
submitted are cancelled through the task runner and listed in the `cancelled` event.

Limitation: a page-side computation (Pyodide or the engine call already running) cannot
be preempted from the backend; a stop abandons the wait and marks the run cancelled, but
the browser may finish its work in the background.

`POST /threads/{id}/resume` starts a new run over the existing event history, so a paused
thread continues where it stopped without re-typing the request.

The client resolves its proxy from `HTTPS_PROXY`/`ALL_PROXY` itself with
`trust_env=False`, because a bracketed IPv6 entry in `no_proxy` makes httpx fail with
`Invalid port`.

## Guarantees and design candidates

- A sweep artifact records the task that produced it; `analysis_get_run` reads only
  that task's result, never "the latest sweep".
- Workspace cleanup is reversible: `workspace_plan_change` freezes the scope, apply and
  restore commit through IndexedDB with a receipt, and an interrupted call reports
  `OUTCOME_UNKNOWN` with the receipt to check rather than claiming success.
- Browser-bound design tools operate on isolated native `.vsp3` snapshots. The flow is
  `design_snapshot` → `design_candidate_create` → `design_candidate_inspect` /
  `design_candidate_analyze` /
  `design_candidate_preview` → approval-gated `design_candidate_apply` when explicitly
  requested. Candidate creation, inspection, preview, and analysis do not modify the live
  model; apply is an unsaved live-model edit and verifies the new browser identity.
- Snapshot and candidate transport is base64 over the browser bridge with a hard 3 MiB
  byte limit per `.vsp3` payload. Candidate creation accepts 1–128 typed operations and
  supports native numeric parameter changes, adding supported geometry types, and explicit
  NACA four-digit airfoil station operations. NACA4 values are checked and read back from
  the native section parameters; an image or visual resemblance cannot prove a unique
  airfoil.
- Candidate analysis runs a steady, static-blade, single-CPU isolated VSPAERO alpha sweep
  with the requested alpha grid (1–41 points, -180° to +180°). Optional native settings
  include Mach, beta, Reynolds/`ReCref`, velocity, density, reference dimensions, moment
  center, and wake iterations; captured native limits are enforced, and manual reference
  dimensions require manual reference mode. The initial isolated setup preserves the
  captured VSPAERO settings and forces `NCPU=1`.
- A candidate list has no implicit score and the system provides no global optimizer
  guarantee. It can compare explicitly evidenced runs, but sampled results are not
  certified optimization or physical validation.
- Non-finite native solver values, incomplete cases, duplicate histories, mismatched
  snapshot/reference settings, and invalid readbacks fail the operation rather than being
  converted into a result. Finite values and a residual screen support an evidence grade;
  they do not prove certification.
- An approval can be claimed once (`claim_approval`); a repeated decision returns
  `409 APPROVAL_ALREADY_DECIDED` and performs no second write.
- Each turn rebuilds its public context from the event log and native checkpoint; follow-ups
  refer to the same model, revision, task, and evidence rather than only the current sentence.

## Candidates

Native design candidates are the only candidate tools: `design_candidate_create`
builds an isolated `.vsp3` from a frozen `base_ref`, `design_candidate_inspect`
reads it, `design_candidate_compare` checks explicit runs, and
`design_candidate_apply` applies it only after a fresh approval and a base check.
The old change-list (`candidate.create/list/compare/promote`) was removed because it
could not build, open, or verify a native model and overlapped with the design tools.

## LangChain-first retrieval and Skills

The agent-facing knowledge tool now goes through `WebVSPVectorStore`, LangChain's
`VectorStore`/`Document` contract. The storage backend remains local SQLite + FTS5 +
sqlite-vec because it owns project/generation/citation lifecycle; this is an adapter
boundary, not a second retriever protocol.

Enabled Skills are metadata-first in thread context: name/version/digest/description
and script names are visible, but the body is not injected. The model must call
`skill.load` to read instructions, then `skill.run` to execute a Python script. The
runtime instance pins the first seen digest for that instance. The worker builds a fresh
runtime for each run, so this is not a durable thread-wide pin across turns; a Skill update
is not silently applied while the current instance runs.

## Shared reference library

Standards and handbooks live in a `reference` scope, separate from any one project:

- six public documents (NACA TR-824, NASA SEH, FAA weight and balance, EASA CS-23,
  EASA CS-25, a NASA-hosted VSPAERO paper) are indexed once under `reference`;
- `knowledge.search` searches the project's own sources plus `reference`, so every
  project can cite the same standards without duplicating 15k chunks;
- the resources panel lists them with a "参考库" badge, and `GET /knowledge/sources`
  accepts `include_reference=true`;
- EASA documents are free to download but remain EASA copyright: they are kept in the
  local data directory for indexing and are not redistributed with the repository.

## Bundled method skills

The backend seeds every bundled, tool-free skill into the shared `reference` scope at
startup (currently nine: `engineering-methods`, `capability-discovery`,
`requirements-shaping`, `evidence-validation`, `aircraft-layout`, `vsp-parameters`,
`wing-sizing-check`, `mass-budget-check`, and `vspaero-result-audit`). They are available
to every project and follow the same metadata-first, digest-pinned lifecycle as other
shared skills. These methods help the agent discover actual run capabilities, shape
measurable requirements, and validate sources, units, quality, and readback. They do not
encode a mission-specific flow, grant permissions, guarantee an optimum, or replace tool
evidence.

## Project identity

The Agent now shares one in-flight `connect()` across React StrictMode and the dock
effect. Before the fix a first load created two projects; the newest was saved, leaving
an ever-growing list of "未命名飞机设计". Existing duplicates are not removed.

## Browser uploads

Resources are uploaded from the browser; the API no longer needs a server path:

- `POST /api/agent3/knowledge/upload`: PDF, Markdown or TXT, stored under
  `uploads/<project>/<id>/<original name>` so citations keep the real filename;
- `POST /api/agent3/skills/upload`: a zip with `SKILL.md`; traversal and symlinks are
  rejected, the package is validated (Python only) and installed from its permanent path;
- `POST /api/agent3/assets/upload`: `.vsp3` or `.adb`, registered as a project asset;
- `POST /api/agent3/threads/{id}/attachments`: text, Markdown, PDF, JSON, Python, PNG,
  JPEG, or WebP. Attachment bytes are private, thread-scoped records; public metadata
  contains an attachment ID, safe name, kind, MIME type, size, digest, and image dimensions,
  never a host path or raw bytes. Text/PDF extraction is preserved for model context and is
  not added to the project knowledge base unless the user chooses that scope.
- A turn may reference up to eight existing attachment IDs (32 MiB total; images up to
  10 MiB and documents up to 20 MiB). The engine builds standard LangChain text/image
  content blocks in the requested order. Provider vision capability is intentionally
  unknown by default: the image is sent to the configured model, whose API may reject it;
  the backend does not infer or fabricate image contents. The helper can return an explicit
  unsupported error when a caller has confirmed the provider lacks vision. Attachment IDs
  and safe metadata may be replayed; raw image content is
  not placed in public event/history payloads.

## Geometry dock

The geometry dock renders mirrored windows at 1:1 inside scrollable regions. The tree is
compact (capped at 240 px) and the properties pane takes the remaining height; the modes
are "tree and properties", "tree only" and "properties only". No CSS scale is applied, so
changing a set, selecting a component or resizing the dock never changes the text size.

## Skills are Python-only

A skill package may contain `.md`, `.txt`, `.json`, `.yaml`, `.csv` and `.py` only; shell,
Node or compiled helpers are rejected at install time, because scripts run in the page's
Pyodide session. `skill.run` executes a script from an enabled skill inside a fresh
namespace (`__name__` is not `__main__`, so CLI blocks do not read stdin), prints the
script's return value as JSON, and parses it back. Execute-effect, so it needs approval.

Three aircraft-design skills live in `agent/skills/`: `wing-sizing-check`,
`vspaero-result-audit`, `mass-budget-check`.

## Skill lifecycle

Installing records the package and its declared `allowed-tools`; it grants nothing and
rejects unknown tool names. Enabling requires a trial first: `POST /skills/trial` runs
four fixtures in isolation (valid input, missing reference area, version mismatch,
attempted model write) without dispatching any tool. `POST /skills/diff` shows what a
new version adds or drops relative to the enabled one; `POST /skills/enable` switches
to the trialled version and disables the previous one; `POST /skills/revoke` takes
effect on the next tool call. Re-installing the same digest updates the row instead of
stacking duplicates.

## Retrieval: pages and vectors

Ingestion parses PDFs with `pypdf` page by page, so a chunk carries the real page
number; text and Markdown carry `page: null` and an ordinal instead of a fake page.

Each chunk is embedded by a local provider and stored in a `sqlite-vec` `vec0` table.
The provider is resolved once: an Ollama server at `WEBVSP_EMBED_BASE_URL`
(default `http://127.0.0.1:11434`) with `WEBVSP_EMBED_MODEL` (default `bge-m3`, 1024
dimensions) when it answers, otherwise a deterministic character-trigram embedding
(256 dimensions). Switching to a different dimension drops and rebuilds `vec_chunks`;
`POST /knowledge/reindex` recomputes vectors for active chunks, and
`GET /knowledge/embedder` reports the active provider. Search runs FTS5 and KNN, fuses them with
reciprocal rank fusion, and only then filters to the project and active sources. If the
extension is missing, retrieval degrades to FTS plus a substring fallback instead of
failing.

## Memory and usage in the loop

Approved memory is injected into the system prompt as `Project memory (confirmed by the
user)`; rejected items are listed under `Previously rejected — do not propose these
again`, so a declined suggestion is not repeated. Memory is still only written after the
user accepts a proposal.

`GET /api/agent3/usage?project_id=` reports calls, tokens, failures, cost, p50/p95
latency and a per-kind breakdown, read from the recorded model calls. The workbench shows
`N 次调用 · M tok` in the header and refreshes it when an answer event arrives. The runtime
attributes each call to the thread's project so costs are never anonymous. Task model and
analysis reservations are separate from this reporting table and remain durable in the
AgentStore database.

## Verification and reports

`verifier.py` answers four questions from artifacts, not from prose: geometry checks all
pass, every swept case converged and a reference area exists and the sweep covers the
required CL, the mass budget closes without violated constraints, and the performance
result's cruise-CL coverage is satisfied. Each stage is `pass`, `fail` or `inconclusive`;
the project is `ready` only when all four pass. Results are stored so a later report can
cite them, and `GET /verifier` refreshes them.

`report.py` renders HTML and PDF from those same artifacts and lists the verification
table first, so an unverified number cannot look verified. `POST /report` writes a
`report_html` and `report_pdf` artifact; `report.build` is the tool form and
`design_package` zips the report with the artifacts and a manifest whose `verified` flag
comes from the verifier.

## Resource management

- **Assets**: `POST /assets/from-project` registers the project's latest exported
  geometry as the next revision of a named asset; the workbench has one button for it.
- **Memory**: proposed items can be kept, dropped, or forgotten later
  (`POST /memory/{id}/forget`); the list is grouped by status.
- **Provider**: `GET /provider` reports base URL and model and only whether a key is
  present. `POST /provider/test` makes a tiny call and reports latency; `POST
  /provider/switch` is a compatibility route that persists the chosen model with the
  current connection settings and applies it to this process. Fixed-provider deployments
  reject both writes and only permit testing the configured endpoint/model.

## Deliberate limits

- No backend-native OpenVSP runtime: browser-bound engineering and design tools go through
  the page bridge; an unbound run reports that the browser capability is unavailable.
- The runtime does not store private reasoning; public events contain plans/todos, tool
  calls, bounded results, approvals, questions, and task checkpoints.
- Bash is not exposed as a general agent tool; skills are Python-only and their declared
  permissions do not override runtime policy.
- Native solver outputs must be finite and structurally complete. Non-finite CL/CD/CM or
  residual values fail validation, while sampled finite results remain sampled rather than
  certified.
- The candidate workflow is an evidence-driven modeling and comparison capability, not a
  global optimizer. It cannot promise a best design or physical certification from a finite
  candidate set.
- Image providers are not assumed to support vision. A provider rejection is reported
  truthfully; no text or geometry is fabricated from an image.

## Source organization and maintenance

`api.py` assembles routers from `routes/`. `design_tools.py` and `engineering_tools.py` preserve
import compatibility while delegating to `design/` and `engineering/` contracts and services.
`store.py` owns connections and schema setup; `persistence/` contains thread, resource and audit
queries. API composition and shutdown live in `app/bootstrap.py` and `app/api/main.py`.
The supported project/Inspector evidence view lives in `app/agent3/evidence.py`; shared sizing,
units and performance math live under `app/engineering/`.

The browser workbench uses `useAgentThread` with separate chat, header, resource and activity
components. `eventTypes.ts` is checked against the backend EventType literal. HTTP clients share
`agent/httpClient.ts`; multipart uploads let the browser supply the boundary.
The isolated engine has a static Worker entry under `agent/isolated/`; requests and results use
shared types, and build/inspection/sweep validation do not access the live editor.

Maintained evaluations: [agent/evals](../evals/README.md). Historical audit snapshots are indexed
in [the history note](../../docs/trace-observability/README.md).
