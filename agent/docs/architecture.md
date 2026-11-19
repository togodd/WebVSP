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
| `run_vspaero(case)` | `SetAnalysisInputDefaults` / `ExecAnalysis('VSPAEROComputeGeometry')` / result getters |
| `export_model(path)` | `WriteVSPFile` |

Every tool returns the API's own result plus the artifact and evidence ids.

## Where compute runs

The bridge lives in the page, so the page is the compute host while it is open.
Closing the browser stops computation. Two ways to keep "close the browser and the
job continues", both still using the same API and the same wasm engine:

1. **Headless WebVSP host** — run the same `vsp.wasm` plus the same Python bridge in
   a Node worker on the backend. Same API, no native OpenVSP.
2. **Page-bound host** — the job pauses and resumes when the page reconnects; the
   task row records `waiting_for_host`.

The host is an interface (`ComputeHost.call(api, args)`), so this choice does not
change the tools or the workflow. Phase 0/1 use `RecordingHost` in tests.

## Consequences for earlier plans

- "Backend Compute Runtime with native OpenVSP/VSPAERO" is withdrawn.
- Phase 3 geometry and Phase 4 aero are implemented as bridge calls, not adapters.
- Deterministic engineering math (sizing, mass, performance) stays in Python: it is
  not an OpenVSP operation and needs no engine.
