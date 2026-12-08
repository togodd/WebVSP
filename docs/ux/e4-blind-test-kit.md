# WebVSP E4 Human Aerospace-Engineer Blind-Test Execution Kit

> **Execution Status**: `READY TO RUN — NOT YET EXECUTED`
>
> **Honesty & Data Integrity Policy**: This document is a field-ready protocol, blind task-card pack, scoring rubric, and blank telemetry template for conducting independent human aerospace-engineer usability evaluations (Phase A/B · E4). **No human participant sessions have been run yet, and zero participant timings, SUS scores, or quotes are recorded or fabricated here.** Record real session outputs in a separate dated log (e.g., `docs/ux/e4-session-log-YYYY-MM-DD.md`) after live testing.
>
> **Related Protocols**: [Core Tasks T1–T4](core-tasks-t1-t4.md) · [M4 Automated Heuristic Walkthrough](m4-heuristic-evaluation.md) · [M1 Baseline Report](m1-baseline-report.md)

---

## 1. Study Design & Participant Matrix

| Cohort | Target Profile | Minimum Sample | Default Starting Mode | Primary Hypotheses Tested |
| --- | --- | ---: | --- | --- |
| **P1 — OpenVSP Desktop Veteran** | ≥ 2 years desktop OpenVSP 3.x experience (geometry modeling, `VSPAERO`, `CompGeom`, `ManageView`) | 3 engineers | OpenVSP Classic keymap optional (discovered by user, not pre-set) | Muscle-memory transfer (`X`/`R`/COR/View Normal/ManageView), native FLTK screen fidelity, dual-window split dock, zero-reload `Ctrl+Z` undo, STEP AP203 export |
| **P2 — Conceptual Designer / Novice** | Aerospace engineer or graduate student familiar with aircraft sizing/aerodynamics (`L/D`, `V-n`, `W/S`, `T/W`, Breguet) with little or no OpenVSP GUI experience | 3 engineers | Default `Studio` mode (`Co-Design` + `studio` CAD-safe keymap) | Zero-AI conceptual sizing & performance closure in Engineering Deck, Starter Library onboarding, honest `Not Applicable` & `FidelityDisclosure` comprehension, bilingual UI clarity |

### Environment Pre-Flight Checklist (Facilitator Only)

Run 10 minutes before each participant arrives (keep a clean isolated instance per participant):

- [ ] Start a clean WebVSP stack (isolated `WEBVSP_AGENT_DATA_DIR`, fresh browser profile with cleared `localStorage` and IndexedDB).
- [ ] Confirm `GET /healthz` returns `200 OK` and `GET /api/health` reports `native_worker.step_export: true`.
- [ ] Confirm test fixture directory contains one clean reference `.vsp3` (e.g., `c172_baseline.vsp3`) and one 3-view reference `.png` (for optional Background3D verification) outside the browser workspace.
- [ ] Enable screen + audio recording with participant consent (no keystroke logging of personal credentials).
- [ ] Set browser window to `1440×900` (standard workstation viewport) and verify initial UI language matches participant preference (`EN` or `ZH`) without mentioning where the toggle is.
- [ ] Verify AI provider is either **disabled/offline** for the mandatory Zero-AI tasks (T1–T4) or explicitly disclosed before any optional AI-assisted extension.

---

## 2. Facilitator Protocol & Intervention Rules

### Opening Script (Read Verbatim — ~90 seconds)

> "Thank you for joining this usability study of WebVSP. We are testing the software, not you — anything confusing or slow is a defect in our design, not a mistake on your part. Please think aloud as you work: say what you expect to happen before you click, and tell us when something surprises you. You have four short engineering tasks on printed cards. I will stay quiet while you work unless you are completely stuck for more than two minutes or ask to skip a task."

### Strict Non-Leading Intervention Scale

Record the highest intervention level required for each task:

| Level | Code | Facilitator Action | Task Outcome Classification |
| ---: | --- | --- | --- |
| **0** | `UNASSISTED` | Zero hints given (neutral "what are you looking for?" prompts only). | **Pass (Unassisted)** |
| **1** | `CONCEPT_NUDGE` | High-level domain reminder without naming a button, menu, or shortcut (e.g., *"You can check the keyboard help or workspace panels"*). | **Pass with Friction (P2)** |
| **2** | `UI_LOCATOR` | Explicit UI location or shortcut given after >120 s deadlock. | **Assisted Fail (P1 defect)** |
| **3** | `ABANDONED` | Participant gives up, or software crashes / corrupts state / loses data. | **Hard Fail (P0 defect)** |

---

## 3. Blind Participant Task Cards (Print / Hand Out One at a Time)

> **Important**: Never show Section 1, Section 2, or the Facilitator Verification Checklist to the participant. Hand over ONLY the quoted card text below.

### Card T1 — Build, Refine & Undo a Baseline Aircraft (Target ≤ 7 min)

> **Scenario**: You are starting a clean concept study for a small utility aircraft.
> 1. Create a baseline geometry consisting of a wing and a fuselage (either from scratch or using any built-in starter you prefer).
> 2. Adjust the main wing span three times to explore proportions (for example, `11 m → 12.5 m → 14 m → 15.5 m`), then revert **only the last two span edits** so the wing returns to `12.5 m` without losing your current selection.
> 3. Run a wetted-area / geometry volume check and save your working model to the workspace as `t1_baseline.vsp3`.
> 4. Export a clean PNG screenshot of the 3D view into your workspace.
>
> *Tell the facilitator when `t1_baseline.vsp3` and your screenshot are saved.*

**Facilitator Verification Checklist (T1 — Hidden from Participant)**:
- [ ] `t1_baseline.vsp3` exists in `/work` and reloads cleanly.
- [ ] Undo restored `TotalSpan` accurately without full `.vsp3` reload (`modelEpoch` unchanged).
- [ ] Wetted area / volume check executed and read out by participant.
- [ ] PNG file exists in `/work` with valid non-blank 3D render.
- [ ] Record whether P1 discovered keymap preference (`Studio` vs `OpenVSP Classic`) without prompting.

---

### Card T2 — Multi-Configuration Zero-AI Sizing & Fidelity Boundary Check (Target ≤ 8 min)

> **Scenario**: Without using AI chat, evaluate two contrasting concepts in the engineering workspace:
> 1. Record a design requirement for a light single-engine aircraft (e.g., `MTOW <= 1200 kg`) and run a conceptual performance analysis (payload-range, takeoff/landing field length, climb ceiling). Export at least one chart as SVG or CSV.
> 2. Next, test a non-conventional aircraft configuration — either an **unpowered sailplane**, a **single-rotor helicopter (e.g., R44)**, or a **supersonic fighter** — and explain in your own words:
>    - What physical method the tool used, and
>    - At least **two modeling assumptions or validity limits** the tool warns you about.
> 3. Finally, attempt to evaluate a **lighter-than-air airship** in the same performance tool and tell the facilitator what happens.
>
> *Tell the facilitator once you have reviewed the airship response.*

**Facilitator Verification Checklist (T2 — Hidden from Participant)**:
- [ ] Participant completed performance run with **zero AI messages**.
- [ ] Exported valid `.svg` or `.csv` chart file.
- [ ] Participant located and accurately paraphrased `FidelityDisclosure` method & ≥ 2 limitations (e.g., Sears–Haack wave-drag prior, inviscid VLM stall limit, Class II ±10–20% scatter).
- [ ] Participant observed honest `Not Applicable` guard for `airship` and confirmed no fabricated curves were shown.

---

### Card T3 — Multi-Window Inspection, Checkpoints & Data Safety (Target ≤ 7 min)

> **Scenario**: You are preparing a design review with two concurrent parameter windows and strict workspace hygiene:
> 1. Open two native parameter/tool windows at the same time (for example, your wing geometry parameters alongside view/measurement or another component) and arrange them so both are visible simultaneously.
> 2. Switch the 3D viewport to show multiple orthographic/isometric angles at once, then return to single view.
> 3. Create a named snapshot/checkpoint of your current geometry, then make a structural change (add or delete a component), and restore the checkpoint to confirm the original component list returns.
> 4. Create a subfolder in your workspace files, rename one file, and test deleting a file — verify whether the tool protects you from accidental single-click deletion.
>
> *Tell the facilitator when your checkpoint is restored and file safety has been checked.*

**Facilitator Verification Checklist (T3 — Hidden from Participant)**:
- [ ] Used dual-pane docked split (`Split V` / `Split H`) or undocked floating windows to view 2 native screens simultaneously.
- [ ] Exercised multi-viewport layout (`1×2`, `2×1`, or `2×2`) and returned to `1×1`.
- [ ] Checkpoint restore recovered exact prior geometry count and preserved filename.
- [ ] Observed single-click delete confirmation guard before file removal.

---

### Card T4 — Downstream CAD STEP Handoff & Project Portability (Target ≤ 6 min)

> **Scenario**: A structures colleague needs CAD geometry in millimeters and a complete archival copy of your project:
> 1. Export your current 3D aircraft geometry as a **STEP (`.stp`)** CAD file with explicit **millimeter (`mm`)** units and component name labels enabled.
> 2. Export a **complete portable project archive (`.zip`)** containing your workspace files, design ledger, and model state.
> 3. Switch the interface language (`EN ↔ 中文`) once and confirm whether all controls you used remain readable without missing labels or raw internal keys.
>
> *Tell the facilitator when both the `.stp` and `.zip` files are downloaded.*

**Facilitator Verification Checklist (T4 — Hidden from Participant)**:
- [ ] Exported `.stp` passes structural check (`ISO-10303-21;` header, `MILLI` length unit, `END-ISO-10303-21;` footer).
- [ ] Exported `.zip` bundle contains `bundle_manifest.json`, workspace `.vsp3`, and ledger records, with zero API keys.
- [ ] Live `EN ↔ 中文` switch produced zero raw dictionary keys (e.g., `deck.*`, `studio.*`) and zero layout overflow.

---

## 4. Quantitative Scoring Rubric & Release Exit Criteria

| Metric | Measurement Method | Phase B Release Target |
| --- | --- | --- |
| **Unassisted Task Completion Rate** | `%` of `(participant × task)` cells scored Level `0` | **≥ 85%** overall (≥ 80% per cohort) |
| **Hard Failures / Data Loss (`P0`)** | Count of Level `3` tasks, uncaught `pageerror`, corrupted `.vsp3`/`.stp`, or silent data loss | **0** |
| **Assisted Failures (`P1`)** | Count of Level `2` tasks requiring explicit UI locator rescue | **0** on T1 and T4; ≤ 1 across all sessions |
| **System Usability Scale (SUS)** | Standard 10-item Brooke (1996) 0–100 score per participant | **Mean ≥ 75**, no individual < 60 |
| **Fidelity Comprehension Rate** | `%` of participants accurately identifying ≥ 2 solver validity limits in T2 | **100%** |
| **Language Parity Defects** | Count of untranslated keys, broken truncation, or mixed-language regressions observed in T4 | **0** |

### Standard 10-Item SUS Form (1 = Strongly Disagree … 5 = Strongly Agree)

1. I think that I would like to use WebVSP frequently for conceptual aircraft modeling/analysis.
2. I found WebVSP unnecessarily complex.
3. I thought WebVSP was easy to use.
4. I think that I would need the support of a technical person to be able to use WebVSP.
5. I found the various functions in WebVSP were well integrated.
6. I thought there was too much inconsistency in WebVSP.
7. I would imagine that most aerospace engineers would learn to use WebVSP very quickly.
8. I found WebVSP very cumbersome to use.
9. I felt very confident using WebVSP.
10. I needed to learn a lot of things before I could get going with WebVSP.

*(SUS Score = `2.5 × (Σ(odd − 1) + Σ(5 − even))`, range `0–100`.)*

---

## 5. Blank Session Recording Templates

### 5.1 Per-Task Telemetry CSV Template (`e4-telemetry.csv`)

```csv
session_id,date_iso,participant_id,cohort,ui_locale,keymap_used,task_id,duration_s,intervention_level,error_count,artifact_verified,notes
```

### 5.2 Friction & Defect Log Template (`e4-issues.csv`)

```csv
issue_id,session_id,participant_id,cohort,task_id,severity_p0_p3,heuristic_num,screen_or_component,observed_behavior,expected_behavior,repro_steps
```

### 5.3 Post-Session 5-Minute Debrief Prompts

1. Which single moment felt the most natural or confidence-inspiring?
2. Which single moment caused the most hesitation or made you question whether the physics/geometry state was trustworthy?
3. *(P1 Veterans)* Did any OpenVSP mental model (coordinate system, shortcuts, FLTK screens, `VSPAERO` setup) behave differently than you expected?
4. *(P2 Conceptual Designers)* Did the fidelity cards and `Not Applicable` guards make the engineering boundaries clearer, or did anything feel hidden or overly technical?
5. What single improvement would most increase your willingness to use WebVSP on a real preliminary design project?
