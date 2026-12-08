# WebVSP Core Engineering Tasks & Usability Baseline Protocol (Phase A · E1)

> **Purpose**: Define 4 repeatable, configuration-agnostic aircraft conceptual design tasks (**T1–T4**) with dual execution paths (**No-AI Native/Studio Path** and **AI-Assisted Co-Design Path**) so M1–M4 progress is measured quantitatively by completion time, step count, error count, and independent artifact verification.

---

## Task Definitions

### T1 — Build Configuration From Scratch & Run Baseline Aero/Mass Analysis
- **Engineering Scenario**: Starting from an empty workspace, construct a baseline Wing + Fuselage aircraft geometry, iteratively adjust wing span across 3 design edits, verify exact parameter-level undo/redo (`Ctrl+Z` / `Ctrl+Shift+Z`) without losing selection or `modelEpoch`, save to `/work/t1_baseline.vsp3`, and compute wetted area / volume (`CompGeom`) and baseline aerodynamics.
- **No-AI Path**: Studio Topbar/Outliner + native OpenVSP FLTK screens (`WingScreen`, `FuselageScreen`, `CompGeom`, `VSPAERO`), `Ctrl+Z` / `Ctrl+Shift+Z`, `/work` save.
- **AI-Assisted Path**: Prompt Copilot to create baseline geometry + run parallel `vsp_analyze(analyses=["comp_mass", "vspaero_sweep"])`, inspect preview, apply candidate.
- **Independent Verification**: `.vsp3` exists in `/work`, `CompGeom` wetted area finite and positive, 3× `Ctrl+Z` restores exact pre-edit `TotalSpan` with unchanged `modelEpoch` and active selection.

### T2 — Modify Existing `.vsp3`, Manage Multi-Project & Full Threads, Verify Data Safety
- **Engineering Scenario**: Maintain two separate aircraft projects without state leakage (rename, archive/restore), create and manage 10+ design threads in one project (search beyond 8 items, rename, export Markdown), organize `/work` files with folders/renaming, verify accidental delete interception and `beforeunload` unsaved-change protection.
- **No-AI Path**: `WorkspaceMenu` project/thread controls, `CopilotPanel` project/thread header, `BranchFilesList` (`+ Folder`, `Rename`, confirmed `Delete`), `beforeunload` dirty guard.
- **AI-Assisted Path**: Switch between two aircraft projects with separate ledgers/threads and verify manual edits in Project A never bleed into Project B.
- **Independent Verification**: Two isolated projects in backend; 10/10 threads visible and searchable in UI; Markdown export contains exact heading; single click on file delete `×` displays confirmation banner and preserves file until confirmed.

### T3 — Parameter Tradeoff Study & Structural Checkpoint Rollback
- **Engineering Scenario**: Sweep wing span (`12 m`, `15 m`, `18 m`) to compare geometry/wetted-area or aerodynamic response across variants, capture explicit structural/manual checkpoints in the History panel, modify topology (add/delete tail surface), and cleanly restore a prior checkpoint.
- **No-AI Path**: Native parameter edits / isolated sweeps + Topbar History panel (`+ Checkpoint`, `Restore`).
- **AI-Assisted Path**: `design_ledger(action="tradeoff")` + `DesignTreePane` branch comparison & rollback.
- **Independent Verification**: Monotonic wetted-area increase across `12 m < 15 m < 18 m` spans; structural checkpoint restore recovers exact geometry count and preserves model filename.

### T4 — CAD STEP Handoff & Cross-Machine Project Bundle Round-Trip
- **Engineering Scenario**: Deliver downstream CAD handoff files (**STEP AP203 `.stp`** via default `vsp-worker` with explicit unit/naming options, plus **IGES `.igs`** browser WASM fallback when sidecar is unavailable) and archive the complete project (backend DB + threads + artifacts + `/work` + live model) into a **Project Bundle `.zip`**, then import it into a clean browser & clean backend instance.
- **No-AI Path**: Studio `Export CAD` modal (STEP AP203 & IGES fallback) + `WorkspaceMenu` → `Export Project Bundle (.zip)` / `Import Project Bundle (.zip)`.
- **AI-Assisted Path**: `vsp_analyze(analysis="export_cad", export_format="step")` + `Export Review Package (.zip)` + `Export Project Bundle (.zip)`.
- **Independent Verification**:
  - `.stp` starts with `ISO-10303-21;`, contains `B_SPLINE_SURFACE_WITH_KNOTS`, custom length unit (`MILLI`), geometry name labels, and `END-ISO-10303-21;`.
  - Clean-instance `.zip` import restores 100% of threads, artifacts, `/work` files, and live model geometry without leaking provider API keys.

---

## Recorded Metrics Per Run
Each milestone records the following in `docs/ux/m<N>-baseline-report.md`:
1. **Wall-Clock Completion Time (ms)** per task (T1–T4)
2. **User Interaction Steps** (discrete clicks/keystrokes/commands)
3. **Errors / Friction Incidents** (`pageerror`, HTTP 5xx, unexpected rejections, manual retries)
4. **Independent Artifact Proof** (SHA-256, file byte counts, numerical invariants)

See [M1 Baseline Measurement Report](m1-baseline-report.md) for the live measured M1 baseline, [M4 Heuristic Evaluation](m4-heuristic-evaluation.md) for automated cross-configuration walkthroughs, and [E4 Human Engineer Blind-Test Kit](e4-blind-test-kit.md) for the field-ready human usability study protocol.
