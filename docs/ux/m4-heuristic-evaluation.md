# WebVSP Phase A · M4 Automated Cross-Configuration Heuristic Walkthrough

> **Recorded**: 2026-12-08 (zero-mock real Chromium + production `web/frontend/dist` + real OpenVSP 3.55.0 WASM + real FastAPI Agent backend + hardened `read_only` Linux `vsp-worker`).
>
> **Scope Note (E4 Honesty)**: This document records automated dual-persona heuristic inspection and deterministic zero-AI browser verification (`e2e-studio-workbench.mjs` + CI V&V benchmarks). **Independent E4 human aerospace-engineer usability sessions have not yet been conducted and remain scheduled for Phase B** — the ready-to-run field protocol, blind task cards, scoring rubric, and blank CSV templates are published in [E4 Human Engineer Blind-Test Execution Kit](e4-blind-test-kit.md).
>
> **Baselines & Protocols**: [Core Tasks T1–T4](core-tasks-t1-t4.md) · [E4 Blind-Test Kit](e4-blind-test-kit.md) · [M1 Baseline Report (E1)](m1-baseline-report.md) · **Active CI Harness**: [e2e-studio-workbench.mjs](../../web/frontend/scripts/e2e/e2e-studio-workbench.mjs) · **V&V Suite**: [tests/vv](../../agent/backend/tests/vv/test_vv_subsonic_fixed_wing.py)

---

## 1. Executive Summary & M1 → M4 Evolution

Across Milestones `M1 → M4`, WebVSP transitioned from an M1 geometry/sidecar baseline into a full multi-configuration aerospace conceptual design studio that preserves native OpenVSP 3.55.0 fidelity while supporting **zero-AI conceptual engineering workflows**, **cross-configuration physics (C4)**, **CI-gated public aircraft V&V benchmarks (D1)**, and **explicit physics fidelity & validity boundary disclosures (D2)**.

| Capability Dimension | M1 Baseline (`ff6a8340`) | Current Delivery (`main`) | Measured Proof |
| --- | --- | --- | --- |
| Supported Conceptual Regimes | Subsonic GA/UAV/Transport + eVTOL (AI-only ledger) | **8 Regimes** (GA, UAV, Transport/BWB, eVTOL + **C4 Glider, Helicopter/Multi-Rotor, Parallel Hybrid, Supersonic**) + honest `Not Applicable` for `airship` / `custom` / `M > 2.5` | `25` CI-gated conceptual V&V tests (`30` fast pytest + `3` native 3D VSPAERO wind-tunnel benchmarks = `33` collected) in `tests/vv/` + live browser C4 SVGs |
| Non-AI Engineering Deck | Read-only ledger display | Full zero-AI CRUD (Specs w/ provenance & inline edit, Mission w/ `propulsive_efficiency`, `load_cases`, External CSV, Screening w/ SI/Imperial unit parsing & persisted drag-point, 2D Sweep Carpet Plot, Airfoil 2D/CST, Class II w/ component overrides & V-n, Dynamics, Pareto, Cross-Config Performance, SVG/CSV export) | [e2e-studio-workbench.mjs](../../web/frontend/scripts/e2e/e2e-studio-workbench.mjs) (zero-AI Specs, Mission, Load Cases, Screen, Drag-Point, Sweep, Class II Overrides, Airfoil, C172S Perf) + [e2e-aero-mdo-ledger.mjs](../../web/frontend/scripts/e2e/e2e-aero-mdo-ledger.mjs) (Dynamics, Pareto, FLTK polar) |
| Physics Fidelity Transparency | Ad-hoc prose notes | Structured `fidelity` metadata (`level`, `method`, `regime`, `assumptions`, `limitations`) in UI (`FidelityDisclosure.tsx`, `CpFieldOverlay` w/ SI/Imperial units) & Review Package Section 8 (MD + HTML w/ climb & flight-envelope SVGs) | Verified in `design_review_report.md` & `.html` ([e2e-studio-workbench.mjs](../../web/frontend/scripts/e2e/e2e-studio-workbench.mjs)) |
| Multi-Persona Ergonomics | Single Blender-conflict keymap, no `?` sheet | **Three keymap profiles** (`Studio` CAD-safe default preserving OpenVSP `R`/`X`, `OpenVSP Classic`, `Blender`), bilingual searchable `?` Shortcuts Modal, 3D Measure/Clipping, 5-field `.adb`, Starter Library (incl. 3 public `.vsp3` aircraft w/ dirty-model guard), Copilot `XSec_n` parameter pinning (`PinParamPicker`), VSPAERO case progress%/ETA, live token/cost telemetry | Automated T1–T4 checks (`0` errors); human-engineer E4 study pending |

---

## 2. Historical M4 Prototype Walkthrough & Cross-Configuration Benchmarks

> **Traceability note**: The per-task timings below (`2.1`) were captured during the original M4 cross-configuration prototype walkthrough (`2026-12-07`); ongoing CI regression now runs those physics regimes via `tests/vv/` (`25` conceptual numerical benchmarks in `agent-regression.yml` plus `3` native 3D OpenVSP/VSPAERO benchmarks in `docker-smoke.yml`) and exercises the live zero-AI Workbench UI in [e2e-studio-workbench.mjs](../../web/frontend/scripts/e2e/e2e-studio-workbench.mjs) (`docker-smoke.yml`).

### 2.1 Historical Measured Task Performance (M4 Prototype vs M1 Baseline)

| Persona / Scenario | Tasks & Configurations Exercised | M1 Baseline | M4 Measured | Uncaught Errors | Independent Verification |
| --- | --- | ---: | ---: | ---: | --- |
| **OpenVSP Veteran** (`openvsp` keymap) | **T1–T2**: Switch to `openvsp` keymap via `?` modal, build Wing + Fuselage, `TotalSpan` edits (`14.5 → 16.0`), native `ParmMgr` `Ctrl+Z` undo with unchanged `modelEpoch` | `3,441 ms` (T1 alone) | **`2,500 ms`** (T1 + keymap switch) | **0** | Span restored to `14.5` exact; `modelEpoch` unchanged; native FLTK screen parity preserved |
| **Conceptual Novice** (`studio` CAD-safe keymap) | **T3–T4**: Switch to `studio` keymap, open zero-AI Engineering Deck, add `Sailplane MTOW` spec, run C4 Glider (`ASK 21`), inspect `FidelityDisclosure` & export Review Package `.zip` | N/A (required AI prompt in M1) | **`280 ms`** (Spec + ASK 21 Glide Polar) | **0** | `wb-svg-glider-polar` rendered (`Best L/D=32.78`); zero fabricated fuel/battery charts |
| **C4 Glider (`ASK 21`)** | Unpowered sailplane glide polar + MacCready speed-to-fly + Thomas Class II weights | N/A | **`180 ms`** | **0** | `Best L/D = 32.78` (published `33.5–34`), `w_min = 0.765 m/s`, `OEW = 370 kg` vs `360 kg` |
| **C4 Helicopter (`R44 Raven II`)** | Glauert forward-flight power bucket `P(V)` + OGE hover ceiling + Breguet range | N/A | **`143 ms`** | **0** | `P_hover = 155.9 kW > P_min = 89.6 kW`, OGE ceiling `1,328 m` vs `1,372 m`, range `616 km` vs `560 km` |
| **C4 Parallel Hybrid** | Dual battery + fuel energy accounting (`H_P=0.40`, `Batt=140 kg`) + electric-boost ceiling | N/A | **`151 ms`** | **0** | Range conservation exact (`R_tot = R_elec + R_fuel`); ceiling strictly above pure piston |
| **C4 Supersonic (`F-5E Tiger II`)** | Sears–Haack / native WaveDrag + supersonic `K(M)` + dry/AB turbojet `h–M` envelope | N/A | **`252 ms`** | **0** | `M_max,AB = 1.56` (published `1.63`), ceiling `14,000 m` (published `15,800 m`), `OEW = 4,348 kg` vs `4,349 kg` |
| **C3 Honest Negative (`Airship`)** | Lighter-than-air aerostatic configuration submitted to Performance Deck | N/A | Instant guard | **0** | `applicability-na-banner` + `perf-not-applicable` shown; `0` fabricated SVG charts |

---

## 3. Nielsen 10 Usability Heuristics Audit

| # | Heuristic | M4 Assessment | Concrete Evidence in Codebase | Residual Risks / Phase B Follow-Ups |
| --- | --- | --- | --- | --- |
| 1 | **Visibility of System Status** | **Pass** | Non-blocking 8-domain DAG `ClosureChecklistBar` (`verified` / `stale` / `missing_input` / `ready` / `not_applicable`), live `CopilotTokenStrip` (`tokens / context % / est. USD`), `Sidecar` health pill, and stateful VSPAERO stdout case progress/ETA (`solverProgress.ts`). | Add sub-case wake-iteration progress interpolation for single-alpha browser WASM solves. |
| 2 | **Match Between System & Real World** | **Pass** | Aerospace-standard terminology (`L/D`, `Vbg`, `Vms`, `Vbe`, `Vbr`, `H_P`, `H_E`, `CD_wave`, `M_AB`, FAR-23/25 `V-n`, MIL-F-8785C Level 1–3) + project-wide SI/Imperial unit toggle (`unitSystem.ts`). | Allow custom user unit presets (e.g., mixed `ft` altitude + `kt` speed + `kg` mass). |
| 3 | **User Control & Freedom** | **Pass** | Native `ParmMgr` `Ctrl+Z`/`Ctrl+Shift+Z` undo/redo without `.vsp3` reload, structural checkpoint restore, Esc abort on AI/Python runs, and zero-AI full deck control. | Add explicit "Compare Two Saved Checkpoints" overlay in the 3D viewport. |
| 4 | **Consistency & Standards** | **Pass** | Unified dark-graphite deck design tokens, consistent SVG/CSV export buttons on every chart card, `ProvenanceBadge` (`native_evidence` / `verified_prior` / `user_input` / `explicit_assumption`) everywhere. | Align remaining legacy `SettingsModal` spacing with `deck.css` density tokens. |
| 5 | **Error Prevention** | **Pass** | Honest `Not Applicable` guards prevent physically invalid calculations (`airship`, `glider + fuel`, `supersonic + electric`, `M > 2.5`); dirty `.vsp3` `beforeunload` & open-file confirmation prevent data loss; CAD-safe `studio` keymap prevents accidental `X`-delete. | Add inline input range hints on C4 forms before submission. |
| 6 | **Recognition Rather Than Recall** | **Pass** | One-click reference presets (`C172S`, `ASK 21`, `R44`, `Hybrid`, `F-5E`), Starter Aircraft Library, `?` Shortcuts Cheat-Sheet, and dynamic `PinParamPicker` grouped by real `XSec_n` sections. | Add hover tooltips explaining MacCready thermal settings and Glauert advance ratio `μ`. |
| 7 | **Flexibility & Efficiency of Use** | **Pass** | Experts switch instantly to `openvsp` keymap + split native FLTK mirrors + Python IDE (`Ctrl+\``); conceptual designers stay in Studio CAD + Engineering Deck + AI Copilot. | Support saving custom user performance presets per project. |
| 8 | **Aesthetic & Minimalist Design** | **Pass** | Default-collapsed `28px` whisper deck bar maximizes 3D viewport; collapsible `FidelityDisclosure` cards surface solver limits on demand without cluttering charts. | None blocking. |
| 9 | **Help Users Recognize, Diagnose & Recover** | **Pass** | Actionable error banners retain context on offline/backend failures; `FidelityDisclosure` explicitly calls out missing native `WaveDrag`, inviscid VLM stall limits, and Class II `±10–20%` scatter. | Surface direct "Run Native WaveDrag" shortcut button inside supersonic validity notice when Sidecar is online. |
| 10 | **Help & Documentation** | **Pass** | Self-contained bilingual searchable `?` Shortcuts Modal, Review Package `.zip` with Section 8 Fidelity & Validity Boundaries table, and verified repo docs (`0` broken links across `66` Markdown files). | Add interactive onboarding tour toggle for first-time users in Phase B. |

---

## 4. D1 Public Reference Aircraft V&V Summary (`tests/vv/`)

All **25 conceptual V&V benchmarks** (+ 5 SQLite migration tests = **30 fast pytest cases** in `~1.6 s`) run automatically in `.github/workflows/agent-regression.yml`, and **3 native 3D OpenVSP 3.55.0 + VSPAERO wind-tunnel polar benchmarks** run in `.github/workflows/docker-smoke.yml` against the live `vsp-worker` sidecar (`@pytest.mark.native_vsp`):

- **Subsonic Fixed-Wing**: Cessna 172S Skyhawk (GA piston + FAR-23 V-n + DAPCA-IV), ATR 72-600 (regional turboprop), Airbus A320-200 (narrowbody turbofan w/ stratospheric thrust lapse & transonic warning).
- **eVTOL & Optimization**: Joby S4-class tilt-rotor eVTOL, Raymer multi-propulsion `constraint_envelope`, AeroSandbox Opti IPOPT strict Pareto monotonicity & CasADi AD sensitivity.
- **C4 Cross-Configuration**: Schleicher ASK 21 sailplane, Robinson R44 Raven II helicopter, Northrop F-5E Tiger II supersonic jet (both Sears–Haack prior and native `WaveDrag` provenance upgrade), Parallel Hybrid-Electric fixed-wing, plus **9 parameterized C3 `not_applicable` guards**.
- **Flying-Wing / BWB & Pure Multi-Rotor** ([test_vv_flying_wing_and_multirotor.py](../../agent/backend/tests/vv/test_vv_flying_wing_and_multirotor.py)): Liebeck BWB-450 tailless transport (`htail=0`, `vtail=0`), pure swept flying-wing UAV (`fuselage=0`, MH 60 reflex airfoil `Cm0 > 0` vs NACA 2412, `elevon` 4-DOF trim), and DJI Matrice 600 Pro electric hexacopter (`n_rotors=6` vs quadcopter scaling, hover endurance at MTOW/empty & Glauert bucket).
- **Native 3D OpenVSP/VSPAERO Wind-Tunnel Benchmarks** ([_native_vspaero_suite.py](../../agent/backend/tests/vv/_native_vspaero_suite.py) / [test_vv_native_vspaero.py](../../agent/backend/tests/vv/test_vv_native_vspaero.py)): NACA 0012 AR=6 rectangular wing (`CL_alpha`, `x_ac/c`, parabolic `CDi`, native `ParasiteDrag`), ONERA M6 swept tapered wing (`M=0.262 → 0.50` Prandtl–Glauert compressibility scaling), and swept tailless flying wing + Elevon 6-DOF stability derivatives handed off into 4-DOF `analyze_dynamics`.
- **2D Airfoil & 4-DOF Dynamics**: NACA 2412 NeuralFoil polar vs Abbott & von Doenhoff + Kulfan CST round-trip (caught & fixed 6-vs-8 CST weight bug in `airfoil_2d.py`), textbook Cessna 182 4-DOF modal eigenvalues vs MIL-F-8785C, and zero-fabrication missing-inertia guard.
