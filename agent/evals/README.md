# Agent Evaluation & Guard Tools

Maintained guard scripts for the WebVSP Agent platform:

- [`measure_tool_schemas.py`](measure_tool_schemas.py) — Measures the exact wire JSON schema sent to model providers and enforces the platform contract (`<= 15` public tools, currently `10` with first-class `vsp_render`; `<= 10,500 B` compact UTF-8 JSON; `unavailable_actions == []`).

## Golden End-to-End Verification Suites

All 4 orthogonal, zero-mock E2E suites live in `web/frontend/scripts/e2e/`:

1. `e2e-modeling-interop.mjs` — Free topology, `AdvLink`/`VarPreset`/`ModeMgr`/`.des`, Kulfan CST airfoil, `vk.batch()`, traditional Python console 1:1 reproduction + independent fresh-WASM reopen, large model inspection (`Boeing_777-9x_ref.vsp3`), `< 500 B` FLTK/3D manual-edit delta sensing, and Studio PinParamPicker / Modes / Command Palette / Split FLTK checks (also serves as the CI Docker smoke check).
2. `e2e-aero-mdo-ledger.mjs` — Multi-propulsion conceptual loop (electric, fuel turboprop BSFC IPOPT Pareto + AD, supersonic `WaveDrag`, eVTOL dual `ModeMgr`), `NeuralFoil 0.3.3` → CST, Class II weights + CG Potato + FAR-23/25 $V-n$, native `MassProp` (6 inertia terms) + `ParasiteDrag` + `VSPAERO(sweep+stab+lod)` → 4-DOF 5-mode eigenvalues & trim, FLTK `.polar` import, coupled DAG invalidation, `unverified` guard, and all 6 pure-SVG charts in Chromium.
3. `e2e-dual-executor-resilience.mjs` — Browser WASM vs Linux Native OpenMP Sidecar full-modality numerical parity, mid-solve browser disconnect survival, Docker restart persistence, Studio HITL contracts (approval reject redirect, `ask_user`, Esc stop + draft preservation), Design Tree lineage/diff/rollback, and one-click `.zip` review package export + independent `.vsp3` reopen.
4. `e2e-agent-real-llm-suite.mjs` — Unified 12-case Tiered Real-LLM Agent E2E Evaluation Suite (`A1–A3, B1–B4, C1–C2, D1–D3`) natively covering Boeing 777-9x manual-edit pin lock, multi-section pin lock, 52-part `AdvLink` cascade, 6-seat turboprop full closed loop + `.zip`, 24-part `uber2` eVTOL, sailplane/glider, supersonic `WaveDrag`, unstable aft-CG repair, IPOPT Pareto 3D reconciliation, adversarial HITL loop, Non-AI Deck → Copilot handoff, and 3-turn anti-hallucination probes. See [`docs/evals/agent-real-llm-e2e-suite.md`](../../docs/evals/agent-real-llm-e2e-suite.md).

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
