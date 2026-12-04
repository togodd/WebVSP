# WebVSP design agent

The agent designs and evaluates frozen native OpenVSP models in the browser. One
conversation is a thread, one user turn is a run, and public events form its durable
history. Geometry, solver evidence and engineering assumptions have separate provenance.
See the [Agent platform plan](../../docs/agent-v2/OPENVSP_AGENT_PLATFORM_PLAN_V3.md) and
[maintained evaluations](../evals/README.md).

## Current tool contract

The model receives exactly 15 tool names. Action fields are flat and typed; the
provider schema and runtime validation retain required fields, unions, bounds and
JSON Schema references. Validation happens before approvals, budget reservations or
effects. Historical event names remain readable but cannot execute as tool aliases.

| Tool | Purpose |
| --- | --- |
| `vsp_inspect` | Live/frozen model, geometry, parameters, sets, assets, artifacts and indexed evidence |
| `vsp_base` | Empty native vehicle or frozen live snapshot |
| `vsp_design` | Ordered native operations and verified readback on isolated candidates |
| `vsp_compare` | Geometry and explicitly compatible engineering evidence comparisons |
| `vsp_python` | Coordinated native Python/`vspkit` operations in an isolated Worker |
| `vsp_analyze` | Native mass, aerodynamic/stability and geometry analyses or exports |
| `vsp_trim` | Bounded trim with independent final coefficient verification |
| `vsp_study` | Bounded exploration with explicit variables, objectives and solver usage |
| `vsp_render` | Candidate views for inspection |
| `flight_mechanics` | Explicit-assumption constraints, mission closure, modes and tail-volume algebra |
| `engineering_math` | Atmosphere and bounded arithmetic with declared units |
| `workspace` | Read/save files, reversible cleanup, receipts and gated live application |
| `knowledge` | Load method/reference text, retrieve citations and propose memory |
| `task_update` | Durable stages, evidence, budgets, verification and reports |
| `ask_user` | Durable questions with two or three choices and a custom answer |

`model_tools.py` maps public actions to private handlers. These handler names in stored
receipts identify implementation events; they are not extra model tools. Public project,
task and Inspector evidence REST APIs remain available independently of the model surface.

## Native ownership and modeling

The main page owns the GUI mirror. OpenVSP calls run on the engine thread; agent
candidate work uses pooled non-GUI Workers. VSPAERO uses a fresh program Worker per
invocation. The agent never replaces an OpenVSP screen or edits the live model through
an isolated operation.

`vsp_base` produces a frozen base; `vsp_design` or `vsp_python` produces a new candidate.
Read native parameters/drivers before modifying coupled wing dimensions, and reopen the
saved model to verify dimensions, airfoils, hierarchy, sets and controls. Native
ReadFileAirfoil handles supported Selig/Lednicer files; analytic profiles use native
section types. `vk.help()` exposes actual helper signatures, and `vk.add_*` returns a
dictionary whose `geom_id` identifies the geometry. Temporary Python files live only
for that isolated call; the native model is the persisted state between calls.

Model length and stored mass units must be explicit. Native stored-mass properties and
effective-solid density models have different meaning; neither substitutes for a
validated aircraft weight estimate. Local component CG includes its native transform.
Physical symmetric and antisymmetric control behavior must be checked against native
copy orientation and gains.

## Analysis and evidence

`vsp_analyze` captures the exact source hash, native effective inputs, results and
products. Supported families include CompGeom/MassProp, ParasiteDrag, VSPAERO sweeps
and stability, WaveDrag, PlanarSlice, Projection, SurfacePatches, GeometryAnalysis,
BladeElement, FEA meshing and native CAD/mesh exports. FEA and interference analyses
require actual configured structures/check cases. A nonempty BEM is a geometry
representation, not a thrust prediction. Prescribed actuator-disk RPM/CT/CP are inputs.

Alpha/Beta/Mach/Reynolds Cartesian sweeps use one native solver invocation; different
control settings reopen the frozen model and launch separately. Grids are bounded,
uniformly increasing and limited to 41 cases. Additional Reynolds results may be native
force recalculations from the first-Reynolds flow solution; receipts identify this and
record the convergence Reynolds number. Stability currently requires scalar Beta,
Mach and Reynolds. Full six-DOF stability supports bounded alpha grids; specialized
modes require one flight case. Native aerodynamic-center output labels the +1 degree
perturbation in its header; requested alpha and perturbation are recorded separately.

Native `-trim` supports one control group and one flight case. Its printed final
angles may be paired with coefficients from the preceding solve. Acceptance therefore
requires an independent solve at the proposed final angles and explicit CL/moment
residual checks. Other supported cases use a bounded search. A solver exit of zero,
a mesh image or finite coefficients alone never establishes convergence or stability.

Each successful analysis stores a complete JSON evidence artifact and separately
hashed native products. Model-facing ToolMessages allow up to 12,000 serialized
UTF-8 bytes by default and 16,000 for on-demand Skills, Packs, and input contracts.
Compact calculation previews retain their smaller budget. Truncated receipts identify
omitted detail and point to complete evidence. Invalid values,
incomplete/duplicate coverage, snapshot or reference mismatch fail validation. Failed
or unconverged studies retain their evidence and must be reported as such. Aerodynamic
comparison requires matching source lineage, solver/flow/reference settings and quality.

## Agent loop, context and budgets

`langchain_engine.py` uses LangChain `create_agent`, the configured chat provider and
SQLite checkpointer. Middleware owns schema delivery, scoped approvals/questions,
transient read/model retries, progress, durable task usage, context editing, summary,
final review and audit. Tool failures are model-visible observations. Unknown write
outcomes and deterministic refusals are not automatically repeated.

Large tool history is cleared at 24,000 tokens while retaining recent calls; summary
starts at 60,000 tokens by default. Task state retains an evidence ledger beyond prose
compaction. Pending draft answers survive suspension; final review may request one
text-only repair. A review or explanation returns text/citations without creating files
or models unless the user requested those effects.

Usage is reserved before work. Python declares an explicit native solver-launch budget
(default zero); trim/study reserve their maximum evaluations and refund verified unused
launches. A verified cache hit consumes no new solver launch. Failed or uncertain work
remains charged unless the receipt proves actual usage. Budget increases follow the
existing approval policy. Call limits are runaway guards, not evidence of a completed
design or an optimum.

## Workspace and approvals

Browser calls bind to the run's captured session. A missing session returns
`HOST_OFFLINE`; another tab is never selected as a fallback. Candidate work does not
apply live. Live apply/open, destructive cleanup, overwrite, live Python and budget
increases retain their existing approval and grant policy. Skills grant no permission.

Use `workspace(action="save_candidate", candidate_ref=..., path="/work/...")` for a
requested model copy. Success requires committed IndexedDB bytes with the candidate
SHA-256. A live read or download does not prove durable delivery. An uncertain save
fences additional writes/model calls in that run, records a runtime notice and pauses
active stages. Cleanup uses plan/apply/restore receipts and reversible trash. A live
file deletion and a failed durable checkpoint are distinct outcomes.

## Durable runtime and API

```text
POST /api/agent3/threads/{id}/turns   queue turn, return run_id
GET  /api/agent3/runs/{id}           run status
GET  /api/agent3/threads/{id}/events  resumable SSE with ?after=<seq>
POST /api/agent3/threads/{id}/stop   cancel further steps
POST /api/agent3/approvals/{id}      decide a gated operation
```

A background worker runs turns, one at a time per thread. Startup marks abandoned
running records interrupted. Questions and approvals resume native checkpoints; send
idempotency, per-thread cursors and event deduplication survive reconnect/history.
Stopping interrupts model streaming and abandons pending browser waits. An individual
native operation already running may still complete in the browser.

Persistence keeps existing records, backs up before schema upgrades and rejects future
schemas. Shut down workers before closing the checkpointer. Tests use temporary homes.
Deployment upgrades also require a consistent backup of the entire data directory.

## Methods, knowledge and resources

Four bundled methods are seeded into reference scope: `aircraft-concept-design`,
`openvsp-native-modeling`, `aero-stability-analysis`, and `verification-and-delivery`.
Metadata loads into context; `knowledge(action="skill_load", ...)` retrieves selected
instructions/references. Each runtime instance pins the first loaded digest. This is
not a durable thread-wide pin across turns.

Installation grants nothing. `/skills/trial` validates manifest identity, manifest
content digest and the method-only policy without executing solver fixtures.
`/skills/enable` rechecks the package. Historical Python scripts can remain stored but
cannot pass method-only validation or run through a Skill tool. Retired generated
packages are archived outside the active catalogue; digest-pinned historical text
reports unavailable dependencies. User packages and records remain intact.

Knowledge uses local FTS5/vector storage through a LangChain VectorStore adapter.
Generation publication is atomic; failed ingestion retains the prior active version.
Search results cite source, page/heading, generation and quote. Deleted sources retain
tombstone metadata so historical citations remain resolvable. Reference scope and
project scope stay distinct. Inspect `/knowledge/embedder` for the actual configured
embedding provider or fallback instead of assuming vector quality.

Browser uploads accept project knowledge, zipped Skills, assets and private thread
attachments. Traversal and symlinks are rejected. Attachment context preserves requested
text/image order; public metadata exposes IDs, hashes and safe names, never host paths
or raw private bytes. Vision support depends on the configured provider; rejection is
reported without fabricated image interpretation. Approved memory enters context;
rejected proposals are recorded so they are not repeatedly proposed.

## Provider and observability

`GET /api/agent3/provider` reports effective connection/model and masked key metadata.
Provider updates preserve an omitted/empty secret and apply saved configuration. With
`WEBVSP_AGENT_FIXED_PROVIDER=1`, deployment configuration wins and writes are rejected.
Tests do not silently switch model or reasoning effort. Remote tracing is optional;
local audit independently records model calls, actual ToolMessage bytes, receipts and
native usage. A tracing failure never retries a native write. `/usage` reports recorded
calls, tokens, cost and latency; these reporting totals differ from task reservations.

## Maintenance and acceptance

`bootstrap.py` owns construction/shutdown; `routes/` owns durable endpoints;
`design/`, `engineering/` and `persistence/` own contracts and services. The preserved
project/Inspector APIs use `evidence.py` and shared math in `app/engineering/`.
The frontend workbench separates thread/SSE and resources from its views; canonical
event types match the backend. Isolated jobs import a real static Worker entry.

Run backend/frontend/Python contract checks, native API and production guards, then
real WASM integration and the serial E1–E8 matrix described in the
[evaluation guide](../evals/README.md). Completion status alone does not pass a case.
Independent engineering review remains distinct from automated acceptance. Docker
build/deployment and backup instructions are in the
[deployment guide](../../deploy/docker/README.md).
