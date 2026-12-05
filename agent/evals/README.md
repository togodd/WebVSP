# Agent Evaluation & Guard Tools

Maintained guard scripts for the WebVSP Agent platform:

- [`measure_tool_schemas.py`](measure_tool_schemas.py) — Measures the exact wire JSON schema sent to model providers and enforces the platform contract (`<= 9` public tools, `<= 12 KB` compact UTF-8 JSON, `unavailable_actions == []`).
- [`resource_guard.py`](resource_guard.py) — Zero-swap Linux cgroup v2 runner used to isolate full-stack browser/WASM and Docker benchmarks under explicit memory and CPU caps.

## End-to-End Verification Suites

Full-stack browser/WASM and Docker acceptance suites live in `web/frontend/scripts/e2e/`:

- `browser-smoke.mjs` — Core OpenVSP WASM UI & traditional modeling smoke check.
- `agent-step2.mjs` — E2E-3 full-stack native Mode, `.des`, 5-object Project Engineering Ledger, coupled invalidation, FLTK `focusGeomEditor` jump, and counterfactual rejections.
- `agent-step3.mjs` — E2E-4 dual-executor parity & speedup (`BrowserWasmExecutor` SIMD vs Docker `NativeOpenVspExecutor` OpenMP), browser-disconnect survival, `AeroSandbox` AD sensitivity + 2D Pareto ↔ OpenVSP 3D multi-fidelity loop, pure-SVG decision views, and graceful Sidecar-off fallback.

## Running Core Guards

```sh
cd agent/backend
uv run ruff check app tests
uv run pytest -q tests
uv run python ../evals/measure_tool_schemas.py --output /tmp/webvsp-tool-schemas.json
```
