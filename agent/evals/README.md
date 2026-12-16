# Agent Verification & Guard Tools

Maintained guard scripts for the WebVSP Agent platform:

- [`measure_tool_schemas.py`](measure_tool_schemas.py) — Observational telemetry script reporting exact wire JSON schema sizes for the atomic toolset (`toolset_v5.py`).

## Deterministic End-to-End Suites

The 4 deterministic browser/Docker E2E suites live in `web/frontend/scripts/e2e/`:

1. `e2e-modeling-interop.mjs` — Native OpenVSP modeling, Python console interop, independent reopen, and Studio workbench controls.
2. `e2e-studio-workbench.mjs` — Multi-project workspace, native FLTK mirror, viewport tools, and starter workflows.
3. `e2e-aero-mdo-ledger.mjs` — Multi-propulsion conceptual design, aerodynamic analysis buildup, ledger invalidation, and charts.
4. `e2e-dual-executor-resilience.mjs` — Browser WASM vs Linux Native OpenMP Sidecar parity, disconnect survival, approvals, and review package export.

## Running Core Guards

```sh
cd agent/backend
uv run ruff check app tests ../native_worker ../evals ../../scripts \
  ../../web/wasm/engine/gen_live_api.py ../../web/wasm/engine/gen_enums.py \
  ../../web/wasm/engine/audit_live_api.py ../../web/frontend/src/python/python/openvsp_live.py \
  ../../web/frontend/src/python/python/vspkit*.py
uv run pytest -q tests
python3 ../../scripts/check-python-cycles.py
python3 ../../scripts/check-contracts.py
uv run python ../evals/measure_tool_schemas.py --output /tmp/webvsp-tool-schemas.json
```
