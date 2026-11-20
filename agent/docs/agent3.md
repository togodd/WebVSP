# WebVSP Agent 3.0

Agent 3.0 is a durable, streaming engineering agent. A conversation is a **thread**;
one user turn is a **run**; every action is an **event**. The UI renders the event
stream, the model reads it back, and neither rewrites history.

## Design flow

The design pipeline is plain functions in `app/skills/design/flow.py`
(`generate_concepts`, `finalize_sizing`). It used to be a LangGraph graph whose only
graph feature was `interrupt()` waiting for a human concept choice; the approvals table
already models that, so `/design/start` now writes an approval and `/approvals/{id}/decide`
finalizes sizing. `app/graph/` is gone. LangGraph remains only as the dependency of
`create_agent`, used for its checkpointer and `Command`.

## LangChain middleware

The single engine now uses LangChain middleware instead of custom limits/retry branches:

- `HumanInTheLoopMiddleware`: write/execute approvals;
- `SummarizationMiddleware`: long-thread compaction;
- `ToolErrorMiddleware`: converts tool exceptions into model-visible observations;
- `ToolRetryMiddleware`: retries only `analysis.status` and `kb.search` transient errors;
  deterministic `STALE_BASE`, `UNKNOWN_EFFECT`, approval and cancellation errors never retry;
- `ModelCallLimitMiddleware(run_limit=24)`: caps model calls per run;
- `ToolCallLimitMiddleware(run_limit=40)`: caps tool calls per run.

The WebVSP registry still owns asset/revision/readback/verifier safety; middleware owns
agent-loop behavior. This is the intentional LangChain boundary.

## Engine

`app/agent3/langchain_engine.py` is the only engine: LangChain's `create_agent` with our
tools bound natively through `ChatOpenAI`, `HumanInTheLoopMiddleware` for write/execute
tools, and streamed updates translated into `tool_call` / `tool_result` /
`approval_requested` / `assistant_message` events. LangGraph is present only as the
framework's dependency, used for its checkpointer and `Command`.

`app/agent3/runtime.py` contains shared context only (history, enabled skills, confirmed
memory, cancellation tokens, timeout budget). It is not an agent engine. Without a model
there is no rule fallback; the run reports an error instead of pretending to answer.

## Design flow

The design pipeline is plain functions in `app/skills/design/flow.py`
(`generate_concepts`, `finalize_sizing`). `/design/start` writes an approval and
`/approvals/{id}/decide` finalizes sizing; `app/graph/` is gone.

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

- `app/agent3/runtime.py` — the loop. The model returns one structured action
  (`answer`, `plan`, `tool`). Write/execute tools stop at an approval event that
  stores the transcript, so resuming continues where it stopped.
- `app/agent3/tools.py` — registry and effect policy. Read tools run immediately;
  write/execute tools require approval; unknown tool names never execute.
- `app/agent3/tools_impl.py` — the WebVSP tool set: model inspection, parameters,
  VSPAERO submit/status, workspace read/write, Python WASM, knowledge search, skills,
  assets, memory proposals, candidate promotion with read-back verification.
- `app/agent3/store.py` — SQLite tables for threads, runs, events, approvals,
  knowledge, skills, assets and memory.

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

## Guarantees

- A sweep artifact records the task that produced it; `analysis.status` reads only
  that task's result, never "the latest sweep".
- An approval can be claimed once (`claim_approval`); a repeated decision returns
  `409 APPROVAL_ALREADY_DECIDED` and performs no second write.
- Each turn rebuilds its context from the event log, so follow-ups refer to the
  same model, revision and evidence instead of only the current sentence.

## Candidates

`candidate.create` records an isolated change with the base revision; it never edits
the live model. `candidate.compare` ranks only candidates that carry evidence —
missing data means "unranked", not "worst". `candidate.promote` re-checks the base
revision (`STALE_BASE`), writes each change, reads it back (`UNKNOWN_EFFECT` with a
best-effort restore) and marks the candidate `promoted`; a second promotion fails with
`ALREADY_FINAL`.

## LangChain-first retrieval and Skills

The agent-facing knowledge tool now goes through `WebVSPVectorStore`, LangChain's
`VectorStore`/`Document` contract. The storage backend remains local SQLite + FTS5 +
sqlite-vec because it owns project/generation/citation lifecycle; this is an adapter
boundary, not a second retriever protocol.

Enabled Skills are metadata-first in thread context: name/version/digest/description
and script names are visible, but the body is not injected. The model must call
`skill.load` to read instructions, then `skill.run` to execute a Python script. The
thread pins the first seen digest; updating a Skill does not silently change a running
thread.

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
attributes each call to the thread's project so costs are never anonymous.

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
  /provider/switch` changes the model for this process only (restart restores `.env`).

## Deliberate limits

- No native OpenVSP or headless runtime: tools go through the page bridge.
- The runtime does not store private reasoning; only the public plan and tool events.
- Bash is not exposed yet (the project opts in later with a sandbox).
- Without a model the runtime falls back to a rule planner and says so in an `error`
  event rather than pretending it answered.
