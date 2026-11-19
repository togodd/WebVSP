# Agent architecture: the API bridge is the only way in

## Decision

The agent does not build, launch or link OpenVSP itself. It operates WebVSP through
the Python API the page already exposes (`openvsp_live.py`: 780 signature-bridged
functions plus the hand-written ones). The API bridge was written for this: it is
the agent's entire geometry, analysis and results surface.

No native `vsp` binary, no separate VSPAERO executable, no second OpenVSP build.

## Why

- One implementation of every OpenVSP operation, already audited against the header
  (`web/wasm/engine/audit_live_api.py`, 0 problems).
- The same `/work` workspace, the same artifacts, the same version of the engine.
- Anything the page can do, the agent can do; nothing the page cannot do is invented
  in a second runtime.
- Results stay comparable: a browser session and an agent run use the same code path.

## What the agent owns

The agent backend owns design reasoning, state, approvals, artifacts and long jobs:

```
Browser (WebVSP page)
  ├── OpenVSP engine (wasm) + /work
  ├── Python bridge (openvsp API)
  └── Agent drawer ── WebSocket/HTTP ──► Python Agent Backend
                                            ├── LangGraph workflow
                                            ├── DesignState (SQLite)
                                            ├── artifacts
                                            └── tools = thin wrappers over the API
```

A tool is a named, schema-checked call into the bridge, not a new implementation:

| Tool | API it calls |
|---|---|
| `create_geom(type, parent)` | `AddGeom` |
| `set_parameter(id, name, group, value)` | `SetParmVal` + `Update` |
| `run_mass_props(set)` | `ComputeMassProps` |
| `analysis_defaults` / `analysis_set_int` / `analysis_set_double` | `SetAnalysisInputDefaults`, `Set*AnalysisInput` |
| `execute_analysis` | `ExecAnalysis` (`VSPAEROComputeGeometry`, `VSPAEROSweep`) |
| `find_results` / `get_double_results` | `FindResultsID`, `GetDoubleResults` |
| `export_model(path)` | `WriteVSPFile` |

Every tool returns the API's own result plus the artifact and evidence ids.

## Where compute runs: the page (decided)

The bridge lives in the page, so the page is the compute host. Closing the browser
**pauses** host-dependent work instead of failing it:

- a task submitted while no host is connected is stored as `waiting_for_host`;
- a task running when the page disconnects becomes `paused` and keeps its payload
  and checkpoint;
- the WebSocket connection marks the page present and dispatches everything that was
  waiting; closing it pauses running host tasks.

Pure-Python work (requirements, sizing, mass/performance math) does not need a host
and keeps running. The host is an interface (`ComputeHost.call(api, args)`), but the
current product decision is page-bound execution, not a headless or native runtime.

### The bridge, concretely

- The page opens `ws://127.0.0.1:8765/ws/host` when the engine is ready
  (`src/agent/bridge.ts`, started from `App.tsx`), sends `{"type":"hello"}`, and
  reconnects every 2 s while closed.
- The backend sends `{"id","api","args"}`; the page runs the call in its existing
  Python session (`import openvsp as vsp`, keyword args matched by signature) and
  answers `{"id","ok","value"}` or `{"id","ok":false,"error"}`.
- `POST /api/host/call {"api","args"}` runs one call through the connected page and
  returns its value; it is how tools and tests reach the engine.
- The socket closing pauses host-bound tasks (see above).

Verified in Chromium against the real engine: `AddGeom` returned a geom id,
`GetGeomTypeName` returned `Wing`, `SetParmVal` moved `TotalSpan` from 18 to 4 and
`GetParmVal` read it back, `ComputeMassProps` returned a result id.

## Concept comparison

`app/skills/concepts/comparison.py` sizes every candidate with the same
`size_concept` call and ranks them by hard-constraint violations, then cruise power,
then concept-level mass. The workflow stores the comparison, the approval card shows
the sized candidates, and `POST /api/projects/{id}/concepts/compare` returns the same
table without starting a run.

## Analysis tasks

`POST /api/projects/{id}/analysis/run` submits a `vspaero` task (`requires_host`).
The handler writes the live page model to `/work`, calls `SetVSP3FileName`, applies
the thin-surface set (`GeomSet = SET_NONE`, `ThinGeomSet = SET_ALL`), runs
`ExecAnalysis('VSPAEROComputeGeometry')`, records the result id and stores an
`aero_result` artifact. A missing model path or a wrong set constant fails loudly;
the task never reports success for an analysis that did not run.

### Sweep results: one result per case

VSPAERO writes one `VSPAERO_History` result per alpha case, and each result's rows
are wake iterations. The sweep reader therefore enumerates
`GetNumResults('VSPAERO_History')`, reads every case's **last** row, and takes that
row's `log10( MaxResidual )` as the case's convergence. Reading only
`FindResultsID(name, 0)` (or treating rows as cases) silently reports one case as if
it were the whole sweep; that bug was found and fixed.

### Geometry cost: never scan every parameter

Reading names for every parameter (`GetGeomParmIDs` + `GetParmName`/`GetParmGroupName`)
cost ~110 s per build because each call is a synchronous engine round trip. The
build now uses `FindParm(container, name, group)` directly: one batched
`set_wing_sections` per wing-like component (chords first, then span) and
`set_named_parm` for everything else. A full conventional build dropped from
>600 s to ~30 s, with wing, tail and fuselage checks passing.

## Performance from the sweep

`POST /api/projects/{id}/performance/run` (pure Python, no host) takes the latest
sweep, computes the lift coefficient the aircraft needs at cruise
(`W / (0.5 rho V^2 S)`), picks the swept case closest to it, and derives L/D,
thrust, power, endurance, range and stall speed from that polar. It reports when the
sweep does not cover the needed CL instead of extrapolating silently, and compares
endurance against the requirement.

## Agent modes: route before acting

A user turn is routed before any tool runs (`app/agent/router.py`):

| Mode | When | What runs |
|---|---|---|
| `ask_inspect` | a question about the current model or stored results | read-only query plan (`app/agent/queries.py`), no revision |
| `design` | a design goal with numbers | returns a plan that needs approval, then the LangGraph workflow |
| `analysis` | "run VSPAERO / sweep" | returns an analysis plan |
| `script` | code or "run this Python" | Script Lab, with effect classification |

`POST /api/projects/{id}/agent/turn` returns `{route, answer|plan|script}`. Answers
carry a tool trace (tool, API calls, duration, error) so a claim like "the model
weighs 0.044 kg" can be checked against `ComputeMassProps → Total_Mass`.

## Script Lab: writes need approval

`app/agent/router.py:classify_script` sorts a script into `read`, `analysis` or
`write` by the API names it mentions. `POST /api/projects/{id}/script` runs read and
analysis scripts immediately and rejects writes with `409` until `approved=true`,
returning the detected effects. Every run is stored in `tool_executions`.

## Ledgers: plan, progress, memory

- `POST /api/projects/{id}/agent/turn` with a design goal creates a **Task Ledger**
  (`app/agent/ledger.py`): ordered tasks with dependencies, blocked when the
  requirements are still missing.
- `POST /api/projects/{id}/agent/plan/approve` approves it and starts the design run;
  the plan is stored in `task_ledgers` so a reload keeps it.
- `GET /api/projects/{id}/agent/progress` derives a **Progress Ledger** from the
  domain state: confirmed facts, verified results (sizing/geometry/sweep/performance),
  open risks, next steps and the freeze gate.
- `GET /api/projects/{id}/agent/memory` derives **Project Memory** from requirements,
  approvals and sizing assumptions, separating facts, decisions, rejections,
  assumptions and risks. Chat history is never the source of engineering facts.

## Verifiers and stage binding

`app/agent/verifiers.py` holds one deterministic check per stage: sizing (no violated
constraints), geometry (every check true), sweep (all cases converged **and** a
reference recorded), performance (cruise CL covered). The progress ledger reports
them; a stage is not "done" on optimism.

The task ledger is bound to the run: `run_design` marks `task-requirements` done,
`resume_design` marks concepts and sizing, and the geometry/aero/performance
handlers mark their own tasks with the artifact id they produced. A sweep with an
unconverged case marks `task-aero` as `blocked` rather than done.

## Model: OpenCode Go

`app/models/client.py` calls OpenCode Go, an OpenAI-compatible chat endpoint:

- base `https://opencode.ai/inference/go/v1`
- `Authorization: Bearer <key>`, `user-agent: webvsp-agent/0.1`,
  `x-opencode-session` (a stable id per conversation; the endpoint rejects requests
  without it)
- model `deepseek-v4.1-flash`; responses carry `reasoning_content` next to `content`,
  so the client sends `reasoning_effort: "low"` for short structured calls

The key lives in `agent/.env` (gitignored) and is read through
`WEBVSP_AGENT_LLM_API_KEY`; `/api/agent/model` reports the model and base URL but never
the key. `deepseek-v4.1-flash` on Go needs **Global** regions in the workspace privacy
settings (China), otherwise requests are blocked.

Routing is the first integration: `route_with_llm` asks for
`{mode, confidence, reason}`, validates it, and falls back to `route()` on any error,
unknown mode or missing key. `GET /api/agent/model` + `scripts/check_llm.py` verify the
setup without touching the agent.

## Diagnosis: bounded repairs

`POST /api/projects/{id}/agent/diagnose` maps failed constraints to a fixed action
list (`app/agent/diagnosis.py`): stall → more area or less payload; endurance → more
energy or lower speed; mass budget → less payload or review assumptions; unconverged
sweep → more wake iterations or a wider polar. The model may explain the trade-off
and rank the repairs, but it cannot add an action, a parameter or a number; unknown
ids in its answer are dropped. Every repair carries `requires_approval` because none
of them is applied automatically.

## Report: artifacts in, document out

`POST /api/projects/{id}/agent/report` renders an HTML report from stored artifacts
(`app/agent/report.py`): requirements, concept comparison, sizing, geometry checks,
sweep cases, performance, constraints and the tool evidence. It never recomputes.
The deterministic summary is always present; with `use_llm` the model may replace it,
but the summary is rejected unless every number it contains already appears in the
facts it was given (`llm_summary`). The report is stored as a `report_html` artifact
and served by `GET /api/artifacts/{id}/raw`.

## PDF and design package

`report_pdf.py`-style rendering lives in `app/agent/report_package.py`: the PDF uses the
same `ReportData` as the HTML (reportlab tables), so the two cannot disagree. The
package is a zip of `report.html`, `report.pdf`, `design_state.json`, `revisions.json`,
`evidence.json`, every artifact (`.vsp3`, aero, performance, …) and a `manifest.json`
with hashes and runtime. `GET /api/artifacts/{id}/raw` serves PDF and ZIP with the
right content type; the drawer links to both.

## Agent 2.5: one design document, one action per turn

There are no modes. `planner.plan_turn` turns a sentence into one action (answer,
patch, what-if, analysis, design, freeze); `policy.classify` decides how much
confirmation it needs — auto for read-only and single-parameter changes, inline for
locked parameters or multi-parameter patches, modal only for freeze.

`design_doc.py` holds the living document: parameters in display units (mass, speed,
endurance, span limit), assumptions, constraints and the patch history backed by
revisions. A patch recomputes sizing (and performance when a valid sweep exists),
records the delta, saves a revision, and keeps the previous requirements so the UI's
undo restores them exactly. What-if runs the same recompute against a copy and never
persists.

A design sentence applies its own requirements first (rules + optional model
semantics), so the user does not fill a form before getting a plan. Freezing is the
only hard gate: it refuses while any constraint is unsatisfied.

## Consequences for earlier plans

- "Backend Compute Runtime with native OpenVSP/VSPAERO" is withdrawn; there is no
  second OpenVSP runtime.
- Phase 3 geometry and Phase 4 aero are implemented as bridge calls, not adapters.
- Deterministic engineering math (sizing, mass, performance) stays in Python: it is
  not an OpenVSP operation and needs no engine.
