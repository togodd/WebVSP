# WebVSP design agent

The agent designs and evaluates frozen native OpenVSP models in the browser. One
conversation is a thread, one user turn is a run, and public events form its durable
history. Geometry, solver evidence and engineering assumptions have separate provenance.
See the [agent baseline](../../docs/architecture/agent-baseline.md) and
[maintained verification tools](../evals/README.md).

## Current tool contract

Read the [registered tools and input schemas](../backend/app/agent3/toolset_v5.py) for the exact calls available to the model. The [native loop](../backend/app/agent3/native_loop.py) runs them. Use [schema measurement](../evals/measure_tool_schemas.py) to inspect the actual context cost.

## Native ownership and modeling

The main page owns the GUI mirror. OpenVSP calls run on the engine thread; agent
candidate work runs through `engine_executor.py`, preferring the default Linux Native OpenMP +
STEPCode sidecar (`agent/native_worker/`) in `auto` mode and falling back to pooled non-GUI
browser Workers (`web/frontend/src/agent/isolated/`). Browser VSPAERO uses a fresh program Worker
per invocation. The agent never replaces an OpenVSP screen or edits the live model through an
isolated operation.

`run_python(runtime="vsp", snapshot_ref="blank"|"live"|"/work/..."|candidate_ref, ...)` executes
parametric `openvsp`/`vspkit` modeling scripts on an isolated frozen snapshot and returns a new
immutable `candidate_ref`. Read native parameters/drivers before modifying coupled wing dimensions,
and reopen the saved model to verify dimensions, airfoils, hierarchy, sets and controls. Native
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
hashed native products. Model-facing tool results allow up to 32,000 serialized
UTF-8 characters with structured truncation preserving stdout and key metrics, while
complete evidence stays addressable via `al.artifacts.read_json(ref)` or `fs_read`.
Truncated receipts identify omitted detail and point to complete evidence. Invalid values,
incomplete/duplicate coverage, snapshot or reference mismatch fail validation. Failed
or unconverged studies retain their evidence and must be reported as such. Aerodynamic
comparison requires matching source lineage, solver/flow/reference settings and quality.

## Agent loop, context and budgets

The [context assembler](../backend/app/agent3/context_assembler.py) projects durable history into a provider request. Clearing an old tool result from that request does not delete the receipt. For a missing reference, check the original event, the saved summary and the current request separately.

`run_python(runtime="vsp")` declares an explicit native solver-launch budget
(`max_solver_launches`, default zero); prefer `vsp_analyze` for native solvers and sweeps.
Engineering scripts (`runtime="engineering"`) execute inside an isolated child process with a
stripped environment, `sys.addaudithook` filesystem lockdown, and `workspace_write` policy
enforcement. Per-turn step limits (`WEBVSP_AGENT_MAX_STEPS`) act as runaway guards, pausing
cleanly so the user can resume at any time.

## Workspace and approvals

Browser calls bind to the run's captured session. A missing session returns
`HOST_OFFLINE`; another tab is never selected as a fallback. Candidate work does not
apply live until promoted via `fs_write(action="apply_live")` or live viewport sync.
Live apply/open and workspace mutations follow `a3_permission_policy` (`allow`/`ask`/`deny`)
and action-scoped grants (`fs_write:<action>`). Skills grant no permission.

Use `fs_write(action="save_candidate", candidate_ref=..., path="/work/...")` for a
requested model copy. Server-side project `/work` is authoritative in Docker mode and
mirrors bidirectionally with the browser WASM workspace FS (`GET/PUT/POST/DELETE
/api/projects/{id}/workspace/*`). A live file deletion and a failed durable checkpoint
remain distinct outcomes.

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
schemas. Shut down workers cleanly before closing the SQLite store. Tests use temporary homes.
Deployment upgrades also require a consistent backup of the entire data directory.

## Methods, knowledge and resources

The [bundled methods](../skills/) are product inputs. The model sees enabled paths in `<workspace_state>` and reads a method or reference through `fs_read` on demand. Listing a path does not load its body.

Installation grants nothing. `/skills/trial` validates manifest identity, manifest
content digest and the method-only policy without executing solver fixtures.
`/skills/enable` rechecks the package. Historical Python scripts can remain stored but
cannot pass method-only validation or run through a Skill tool. Retired generated
packages are archived outside the active catalogue; digest-pinned historical text
reports unavailable dependencies. User packages and records remain intact.

Knowledge uses local SQLite FTS5 + optional `sqlite-vec` vector storage (`app/agent3/knowledge.py`),
exposed to the model via `fs_read(path="/knowledge", pattern="...")`.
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

The [regression workflow](../../.github/workflows/agent-regression.yml) checks code contracts. A completed run still needs an [independent comparison](../evals/README.md) with the requested engineering outcome. See the [deployment guide](../../deploy/docker/README.md) for backups and rollback.
