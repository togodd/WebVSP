# Aircraft conceptual design agent baseline

This document defines the clean architectural baseline for WebVSP's aircraft conceptual design LLM agent. All future agent, prompt, skill, tool, and evaluation work builds on this baseline.

## Architecture at the baseline

WebVSP separates native geometry, conceptual physics, and LLM orchestration into four layers.

1. **Browser workbench (`web/wasm/`, `web/frontend/`)**: Runs OpenVSP 3.55.0 in WebAssembly with FLTK screen mirroring, a Three.js 3D viewport, live Pyodide Python (`vspkit`), a non-AI Engineering Deck, and the Copilot UI.
2. **Native OpenVSP sidecar (`agent/native_worker/`)**: Runs headless Linux OpenVSP 3.55.0, multi-core OpenMP VSPAERO, STEP AP203 export, and deterministic geometry/render audits in a pre-warmed process pool. The backend prefers this sidecar in `auto` mode and falls back to isolated browser Workers.
3. **Conceptual physics SDK and ledger (`agent/backend/app/engineering/`, `agent/backend/app/agent3/ledger/`)**: Provides `aerolib` (ISA atmosphere, NeuralFoil 2D airfoils to Kulfan CST, constraint screening, IPOPT Pareto tradeoff, Class II weights and FAR-23/25 V-n loads, 4-DOF MIL-F-8785C dynamics, and multi-propulsion mission performance across GA, UAV, transport, BWB, eVTOL, glider, helicopter, hybrid, and supersonic classes) plus a 5-object engineering ledger with dependency invalidation.
4. **Event-sourced agent runtime (`agent/backend/app/agent3/`)**: Runs one turn at a time per thread over SQLite (`a3_*` tables), streams SSE events, enforces action-scoped approvals and pinned-parameter checks, and exposes 8 atomic tools to the model.

## Atomic tool surface

`agent/backend/app/agent3/toolset_v5.py` exposes 8 tools to the model (~17 KB wire JSON schema total, checked via `agent/evals/measure_tool_schemas.py`):

| Tool | Purpose |
| --- | --- |
| `run_python` | Run isolated OpenVSP modeling (`runtime="vsp"`, `openvsp`/`vspkit`) on a frozen snapshot, or conceptual engineering Python (`runtime="engineering"`, `aerolib`) in a sandboxed subprocess. |
| `vsp_analyze` | Run 1 to 6 native analyses in parallel on one frozen snapshot (`comp_mass`, `parasite_drag`, `vspaero_sweep`, `vspaero_stability`, `wave_drag`, `blade_element`, `planar_slice`, `projection`, `eminton_lord`, `geometry_check`, `surface_intersection`, `surface_patches`, `degen_geom`, `degen_geom_mesh`, `fea_mesh`, `export_cad`). |
| `vsp_render` | Render orthographic, detail, X-ray, section-sheet, blueprint-overlay, or custom-camera PNG views with geometry and mesh audits. |
| `vsp_inspect` | Inspect geometry IDs, named sets, parameters, and unit evidence on a frozen snapshot. |
| `inspect_live` | Inspect the active browser canvas without creating a snapshot. |
| `fs_read` | Read, list, or search `/work`, `/knowledge`, `/skills`, and `/docs/api` (`aerolib`, `vspkit`, `components`). |
| `fs_write` | Write or edit `/work` files, save a reviewed `candidate_ref` (`save_candidate`), open a `/work/*.vsp3`, or promote a candidate to the live canvas (`apply_live`). |
| `ask_user` | Ask a structured clarification question when missing requirements change the aircraft concept. |

## Bundled runtime skills

`agent/skills/` holds 4 configuration-agnostic skills loaded on demand through `fs_read(path="/skills/...")`:

- `aircraft-concept-design`: Requirements clarification, physics sizing, 3D modeling, native verification, and delivery workflow across all layouts.
- `openvsp-native-modeling`: Component catalog discovery, `vspkit` parametric scripts, OpenVSP mechanical conventions, and existing-model retrofits.
- `aero-stability-analysis`: Batched VSPAERO, drag, mass, stability, trim, and convergence checks.
- `verification-and-delivery`: Evidence separation, unit and reference hygiene, convergence grading, and save vs. live-apply rules.

## Preserved invariants and boundaries

- **Native OpenVSP fidelity**: Mirror desktop OpenVSP behavior on the engine thread. Keep all `window.__webvsp*` browser hooks and `.vsp3` file compatibility intact.
- **Public HTTP contracts**: Preserve all public project, artifact, task, blueprint, component, host, report, run/audit, thread, ledger, asset, provider, permission, knowledge, skill, and memory routes even when the current UI does not call them.
- **Separate outcomes**: Keep frozen candidate creation, durable `/work` save (`save_candidate`), and live viewport promotion (`apply_live`) distinct.
- **Clean persistence**: Fresh boots initialize 56 SQLite tables in `agent/.data/agent.db` with zero legacy LangGraph checkpoint tables, vision-round tables, or prior-pack tables.

## Rules for optimizing the agent from this baseline

1. **No regex policing of natural language**: Do not parse user prompts or assistant prose with regex heuristics to restrict tools, fabricate tool calls, rewrite final answers, or infer authorization rules. Use explicit permission policies, user approvals, and clear tool contracts.
2. **No scenario-specific overfitting**: Do not add aircraft-specific or benchmark-specific detectors, cost calculators, outline thresholds, or prose rules to prompts, tools, skills, or render audits. Every capability must generalize across aircraft configurations and propulsion types.
3. **Keep prompts and schemas lean**: Keep `SYSTEM_PROMPT` concise (~3 KB) and wire tool schemas compact. Put domain procedures in `agent/skills/` and exact signatures in `/docs/api/*` for on-demand reading instead of stuffing defensive patches into the system prompt.
4. **No model-babysitting loop hacks**: Do not add duplicate-call blockers, string-similarity spin detectors, artificial closeout timers, or sampling temperature overrides to `native_loop.py`. Fix root causes in tool feedback, schema clarity, and error messages.
5. **Verify physics on real artifacts**: Distinguish exploratory conceptual estimates from verified native receipts. Require explicit units, matched reference tuples (`Sref`, `bref`, `cref`, CG), and real solver convergence (`log10(MaxResidual) <= -2`) rather than process exit code or regex matching.

## Baseline verification commands

Run these commands from the repository root to verify the baseline:

```sh
python3 scripts/check-contracts.py
python3 scripts/check-python-cycles.py
python3 scripts/check-doc-links.py

cd agent/backend
uv run ruff check app tests ../native_worker ../evals ../../scripts
uv run pytest -q tests
uv run python ../evals/measure_tool_schemas.py

cd ../../web/frontend
node scripts/build/check-native-modules.mjs
node scripts/build/gen-python-completions.mjs --check
npm run check:i18n
npm run check:cycles
npm run typecheck
npm run lint
npm test
npm run build
```
