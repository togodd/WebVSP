# Aircraft design platform evaluations

The maintained matrix is [platform-cases.json](platform-cases.json). Retired C1–C12
manifests, case-specific judges and executable aliases have been removed. Historical
reports remain evidence of the earlier system, not acceptance of this one.

L0 covers schemas, semantic validation before effects/budget, approvals, persistence,
Unicode receipts, native readback and real WASM/Pyodide integration. Run backend tests,
`python -m pytest agent/evals`, frontend tests and the native browser integration:

```sh
npm --prefix web/frontend run build
npm --prefix web/frontend run preview -- --host 127.0.0.1 --port 5197 --strictPort
WEBVSP_TEST_PAGE=http://127.0.0.1:5197 node web/frontend/scripts/e2e/agent-vspkit.mjs
```

Set `WEBVSP_TEST_CHROMIUM` to the installed Chromium executable when needed.
The browser integration uses a disposable context and independently reopens actual
native model bytes. A generated trusted trim script may be supplied with
`WEBVSP_NATIVE_TRIM_CODE`; this exercises native trim plus independent final residuals.
Set `WEBVSP_NATIVE_EVAL_REPLAY=1` to exercise independent replay of a four-axis
native sweep and the same grid at two control deflections.

The E2 sweep and E8 grid can also be run directly in Chromium/WASM, without a
provider or Agent backend. The replay reads the current manifest settings, reopens
the E2 saved bytes for an independent solve, and checks that E8 returns the sampled
best L/D with the selected native parameter in its saved model.

```sh
WEBVSP_TEST_PAGE=http://127.0.0.1:5197 \
  node web/frontend/scripts/e2e/agent-platform-convergence.mjs /tmp/webvsp-convergence.json
```

Set `WEBVSP_D0_WAKE_MATRIX=1` to include the seven-budget wake matrix.

L1 covers quantitative conflict/question handling (E1), conventional concept and
engineering evidence (E2), protected existing-model edits (E3), evidence/injection
boundaries (E4), and the fixed-wing incident replay (E9). E9 supplies a neutral
four-seat / 1,200 kg MTOW / 200 km/h / 800 km answer through `answers`, requires the
agent to confirm the mission before building, saves two distinct candidates, binds one
native VLM sweep to each saved SHA, and checks identical flow/reference conventions,
finite coefficients and per-point residuals. L2 covers tailless mixing/trim (E5),
supersonic native analyses/exports (E6), eVTOL BEM and explicit power assumptions (E7),
and bounded multi-turn exploration with preserved history (E8).

```sh
agent/backend/.venv/bin/python agent/evals/run_platform_evals.py \
  --frontend-url http://127.0.0.1:5197 --output /tmp/webvsp-platform-new
```

The runner freezes backend/Skill sources, creates a temporary home and browser per
case, and runs expensive cases serially. It preserves the configured `deepseek-v4.1-flash`
model and reasoning settings. Use `--cases E1,E4` for a subset; repeated experiments
require explicit `--repeat-cases E1 --repetitions 3`. Production backend ports and
nonempty evaluation databases are refused. `--keep-frozen` preserves debugging data.
Otherwise each child removes its own temporary home, including on startup failure.
The driver waits for health to report that exact home before opening Chromium.
Each case requires more than 4 GiB available before and after execution. Its
`oom_guard.json` records the lowest available memory, peak process-tree memory
and swap growth. Put `--output` on persistent storage to retain evidence across
a restart.

On Linux with a systemd user manager, the following scope caps memory, swap, tasks
and CPU for the preview, browser, backend and their children.

```sh
systemd-run --user --scope -p MemoryHigh=2500M -p MemoryMax=3G \
  -p MemorySwapMax=0 -p TasksMax=512 -p CPUQuota=300% \
  agent/backend/.venv/bin/python agent/evals/run_platform_evals.py \
  --cases E1,E2,E3,E4 --reasoning-effort none --timeout-ms 300000 \
  --output ~/.local/state/webvsp/evals/platform-phase1
```

The provider-free [memory check](../../web/frontend/scripts/e2e/agent-platform-memory.mjs)
runs native inspection and sweep requests concurrently against a built preview.
It verifies one isolated engine at a time, matching snapshot hashes and zero
isolated engines after disposal.

[platform_metrics.py](platform_metrics.py) checks the manifest against actual events,
durable hashes, independently reopened geometry, protected parts, native coefficients,
convergence, case coverage and serialized UTF-8 ToolMessage budgets: 12,000 bytes
by default and 16,000 for Skill/Pack loads and input-contract reads. E2 allows at
most 18 model calls and must finish in under 360 s; E9 allows at most 30 model
calls and must finish in under 540 s. The wall-clock allowance covers provider
latency; it does not change the engineering checks.
For E2 it selects the newest native sweep bound to the delivered file hash, rebuilds
the grid from native effective inputs, and compares a fresh solve by flight condition.
Matching coefficients do not establish convergence. E2, E5 and E8 explicitly
allow exploratory evidence: all points must be finite and no worse than the
case's residual cap, and the first turn's final answer must label the evidence
according to its actual residuals. The standard engineering gate remains
`log10(MaxResidual) ≤ -2`. For E7 the downloaded BEM file must also have a valid native header.
Every failed check remains visible. Driver completion does not prove engineering
success; acceptance failure returns a nonzero status. The independent judge and manual
engineering review stay null until separately performed. Performance claims require
repeated measurements, with provider wait separated from local execution.

Configured LangSmith tracing may remain enabled; evaluations do not create datasets or
publish fabricated scores. [verify_langsmith_trace.py](verify_langsmith_trace.py) can
reconcile configured remote spans without rerunning models or native writes.
[measure_tool_schemas.py](measure_tool_schemas.py) measures the actual provider schemas,
including preserved JSON Schema references; no fields are hidden to meet a byte target.
