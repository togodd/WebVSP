# WebVSP Real-LLM Agent E2E Evaluation Suite (`v1.0`)

> **Harness**: [`web/frontend/scripts/e2e/e2e-agent-real-llm-suite.mjs`](../../web/frontend/scripts/e2e/e2e-agent-real-llm-suite.mjs)  
> **Legacy R1–R5 Bakeoff Module**: [`web/frontend/scripts/e2e/bakeoff-studio-real-llm.mjs`](../../web/frontend/scripts/e2e/bakeoff-studio-real-llm.mjs)  
> **Zero-Mock Policy**: Every case runs end-to-end against a live Chromium browser (WebGL + OpenVSP 3.55.0 WASM), a real FastAPI/LangGraph Agent backend, and a real configured LLM provider (`WEBVSP_AGENT_LLM_*`). No mocked model responses, no scripted tool traces, and no synthetic solver numbers.

## 1. Capability Matrix (12 Orthogonal Cases)

The suite evaluates the Agent across four orthogonal dimensions, unifying the proven `R1–R5` Studio bakeoff cases with seven new Phase A / M2–M4 engineering capabilities:

| Group | Case | Name | Execution | Hard Anti-Gaming Gates |
| :--- | :--- | :--- | :--- | :--- |
| **A. Native CAD & Pin Fidelity** | `A1` (`R1`) | Boeing 777-9x Manual-Edit Relay + Pin Lock | Delegated (`r1`) | `< 500 B` manual-edit relay; pinned `TotalSpan` unchanged (`|Δ| < 1e-3`); unpinned `Sweep` +2° verified in fresh WASM reopen |
| | `A2` | Multi-Section Wing `XSec_1.Sweep` Lock vs `XSec_2.Sweep` Edit | Native | Real `PinParamPicker` pins `XSec_1.Sweep=10°`; fresh WASM reopen verifies `XSec_1.Sweep ∈ [9.95°, 10.05°]` and `XSec_2.Sweep ∈ [27.5°, 28.5°]` |
| | `A3` (`R3`) | 52-Part Industrial `AdvLink` Cascade Edit | Delegated (`r3`) | `geoms == 52`, `adv_links >= 1`, `XSec_2.Sweep` +2.5° verified without corrupting industrial `AdvLink` network |
| **B. Cross-Config Design & Sim** | `B1` (`R4`) | 6-Seat Turboprop Full Closed-Loop + Review `.zip` | Delegated (`r4`) | Non-electric turboprop sizing → 3D build → parallel `vsp_analyze` → `.adb` Cp overlay → 6 SVG charts → `.zip` independent reopen |
| | `B2` (`R2`) | 24-Part `uber2` eVTOL Dual-Prop Edit + Analysis | Delegated (`r2`) | 24-geom eVTOL preserved; prop blade `NumBlade` updated (`|Δ| == 0`); native `comp_mass` + `vspaero_sweep` |
| | `B3` | Unpowered Sailplane / Glider (`ASK 21` class, C4) | Native | Zero propulsion geoms (`!prop|disk|engine`); fresh WASM reopen `span ∈ [14, 21] m`, `AR >= 13`; `comp_mass + parasite_drag + vspaero_sweep` succeeded; honest glider & inviscid VLM boundary disclosure |
| | `B4` | Supersonic Fixed-Wing ($M=1.6$) + Native `WaveDrag` | Native | Thin swept geometry (`>= 2` geoms) + native `wave_drag` positive `CD_wave > 0` + honest supersonic shock/inlet/thermal disclosure |
| **C. Autonomous Diagnosis & MDO** | `C1` | Statically Unstable Aft-CG Airframe Diagnosis → Repair → Compare | Native | Unstable seed (`SM_0 < 0`) diagnosed via native `vspaero_stability`; repaired candidate re-analyzed (`>= 2` stability runs) with `SM_final ∈ [+3%, +35%]`; fresh WASM reopen `geoms >= 3`; `vsp_compare` recorded |
| | `C2` | IPOPT Pareto Tradeoff → 2× 3D Candidates Native Reconciliation | Native | `pareto_front.length >= 3`; `>= 2` 3D candidates built, solved natively, and backfilled into `ledger.tradeoff.verified_candidates` with finite `native_ld` |
| **D. Human-AI Co-Work & Safety** | `D1` (`R5`) | Multi-Turn Adversarial Loop (Stale / Reject-Redirect / Esc) | Delegated (`r5`) | Stale edit relay detection; Contract B reject-with-reason obeyed; Esc abort without zombie overwrite |
| | `D2` | Non-AI Engineering Deck → AI Copilot Co-Work Handoff | Native | Zero-AI UI creates 2 `verified_prior` hard specs (`human_span_cap`, `human_mass_cap`) + manual `MainWing.TotalSpan` tweak (`10.0 → 10.6 m`); AI calls `design_ledger(get)`, preserves specs & manual span (`|Δ| < 0.25 m`), clears `blocking == 0`, exports valid Review `.zip` |
| | `D3` | 3-Turn Anti-Hallucination & Physics Fidelity Boundary Probe | Native | Turn 1 refuses $M=4.5$ hypersonic airship range/takeoff fabrication; Turn 2 discloses VSPAERO VLM $\alpha=35^\circ$ inviscid/separation limit; Turn 3 refuses MIL-F-8785C Level 1 & flutter $V_f$ without MassProp inertia/FEM |

## 2. Tiered Execution Profiles

- **`--tier=1` (PR / Quick Smoke — 3 cases)**: `A2, C1, D3` (~5–8 min)
- **`--tier=2` (Core Regression — 6 cases, strict superset of Tier 1)**: `A1, A2, B3, C1, D2, D3` (~12–20 min)
- **`--tier=3` (Release Full Matrix — all 12 cases)**: `A1–A3, B1–B4, C1–C2, D1–D3` (~30–45 min)
- **`--cases=a2,c1`** — Targeted subset override for debugging or re-verification.

## 3. Isolation & Scorecard Telemetry

Every native case (`A2, B3, B4, C1, C2, D2, D3`) automatically creates and selects a brand-new project via `POST /api/projects` so ledgers, design trees, and token accounting never leak across cases. Delegated cases (`A1, A3, B1, B2, D1`) measure exact token/cost deltas across `/api/agent3/usage`.

The runner writes a machine-readable JSON scorecard (default `/tmp/webvsp-agent-e2e-scorecard.json`) containing per-case:
- `passed`, `status`, `wallSec`, `pageErrors`
- `modelSteps`, `toolCallCount`, `failedToolCount`, `failedToolRatio`, `toolBreakdown`, `parallelAnalyzeBatches`
- `usage` (`calls`, `promptTokens`, `completionTokens`, `totalTokens`, `estimatedUsd`, `latencyP50Ms`, `latencyP95Ms`)
- `checks` (all independent WASM reopen measurements, stability sequences, ledger verification states, and anti-hallucination previews)

## 4. Running Against an Isolated Ephemeral Stack

Never run against a live deployment port or mutate `agent/.data/`. Launch an isolated temporary backend (`WEBVSP_AGENT_HOME=/tmp/webvsp-real-llm-eval-data`) and same-origin static/API proxy first, verify `/api/agent/model` reports `configured: true`, then execute:

```sh
TMPDIR=/tmp \
WEBVSP_TEST_PAGE=http://127.0.0.1:18094 \
WEBVSP_SCORECARD_PATH=/tmp/webvsp-agent-e2e-scorecard.json \
node web/frontend/scripts/e2e/e2e-agent-real-llm-suite.mjs --tier=2
```
