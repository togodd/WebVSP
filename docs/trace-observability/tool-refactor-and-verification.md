# Agent3 tool refactor and verification (2026-11-29)

This is the implementation follow-up to `complex-agent3-audit.md`. Every change below
was made against the real Agent3 source, not a scripted stand-in, and each tool change
has its own commit. The reproducible small-model driver is
`web/frontend/scripts/agent-tool-smoke.mjs`: it launches a disposable backend plus the
Vite page, opens a fixture, creates a project/thread, sends one Chinese engineering
request, and records the exact tool sequence.

## Landed changes

| Commit | Change | Why |
|---|---|---|
| `78df191` | Removed legacy `candidate.create/list/compare/promote`, `candidates.py`, and their tests | They stored change lists only, could not build or verify a native `.vsp3`, and overlapped with the native candidate tools |
| `b123283` | `geometry_inspect`: root-station/panel semantics, requested/unmatched names, `HOST_TIMEOUT` → actionable retryable error | The 777 audit read station 0 as a physical panel and turned a slow read into `ENGINE_ERROR` |
| `a6f964d` | `design_candidate_inspect`: returns every duplicate name plus `ambiguous_parameter_names` and `unmatched_parameter_names` | The old code kept the last same-name `Sweep` and hid ambiguity |
| `4da9175` | `design_component_edit`: preserves final `changed_after_write`/airfoil drift; no-op explicitly says no new version | Edit receipts dropped exactly the drift the create receipt reported |
| `78766c7` | `design_candidate_compare`: geometry identity + hierarchy path, per-parameter group labels, `geometry_seen`/`geometry_complete` | Two same-named parts and section-level parameters were silently collapsed |
| `9b58e24` | `analysis_get_run`: effective solver settings + complete reference required before `verified` | A provenance tag alone used to mark an unconfigured run verified |
| `4b1232a` | `design_candidate_inspect`/`compare` accept a frozen `base_ref` | The Agent naturally tried to inspect the base and got `DESIGN_NOT_FOUND` |
| `6a0894e` | `evidence_verify`: `frozen_inputs`/`best_ld` require effective configuration | The verifier could still pass what `analysis_get_run` refused to verify |
| `4909cbc` | Model open/read timeout raised to 120 s and model-load guidance separated from geometry narrowing | Large public models spent more than the generic 45 s in the engine queue |
| `197119d` | `analysis_get_run.design_binding`: candidate vs live model, label, lineage, snapshot match | A4 bound the run to a candidate but the receipt did not say so |
| `0eecabe` | `vsp-parameters` and `vspaero-result-audit` skills aligned with `group`/`groupName`, `totals`, `design_binding`, `cases[]`, and effective config | The old skills taught a reversed group meaning and a `cl_by_alpha[]` field that no longer exists |
| `2e50211` | Reused provider tool-call IDs are rewritten before ToolNode dispatch | Duplicate IDs across turns replayed a stale `ToolMessage` |
| `cdbab20` | Approval POST claims synchronously and returns; the graph resumes on a worker | A4's approval request blocked for the whole turn and timed out |
| `edce698` | Build/edit receipts include final `TotalSpan`, `TotalProjectedSpan`, `TotalArea`, `TotalChord`, `TotalAR` | A4 saved correct geometry but could not verify the final totals without another inspect |
| `8cfd2a0` | `workspace_save_candidate` requires a `.vsp3` path | A native candidate could be written under a misleading extension |
| `ba390aa` | Same-condition comparison rejects different solver `setup` (including control deflection) | A control-deflection change could be reported as a 100% L/D gain |

## Real Agent evidence

- **Legacy removal:** a wing task asked for a recorded candidate. The Agent used
  `design_snapshot → design_candidate_create → design_candidate_inspect`; no `candidate.*`
  call was offered or made.
- **Root panels and timeout:** a read of the 777/wing outer panel now reports
  `section_semantics.panels`; the Agent answered “station 0 is root airfoil, panel 2 is
  station 1→2” and distinguished `Sweep` from `Sec_Sweep`.
- **Duplicate parameters:** a wing candidate returned three `Sweep` matches
  (`XSec_0/1/2`), `ambiguous_parameter_names: ["Sweep"]`; the Agent reported all three
  and the 18° outer-panel value instead of silently picking one.
- **Comparison:** two candidates (18° vs 20°) produced
  `geometry_seen={a:1,b:1,matched:1}`, `geometry_complete=true`, and
  `Sweep [XSec_2] 18→20, delta +2`; no empty “no changes” result.
- **Edit:** a second edit to 20° returned `changed=true`, a new candidate, and the
  previous→actual readback.
- **Base and evidence:** the Agent inspected a `base_ref` directly, then verified
  `XSec_2 Sweep=15.0` in native units; `evidence_verify` returned `pass`.
- **Build totals:** a create receipt was sufficient to report
  `TotalSpan=40`, `TotalArea=78`, `TotalChord=2.2`, `TotalAR=20.4738` with no inspect call.
- **Large model:** `uber2.vsp3` first read timed out, the retry succeeded with 24
  geometries and the correct parent hierarchy.

## Test status

- Backend: `627 passed, 0 xfailed` after the final comparator fix; all previously
  characterized audit gaps now pass their desired-behavior tests.
- Frontend: `npx tsc -b`; `designBridge.test.ts` 9/9; judge/audit Node tests are
  unchanged by these tool edits.
- Real VSPAERO sweep validation on a full model was blocked by this headless
  environment: the wing-only fixture fails VSPAERO meshing (“meshed twice: Wing_iso”),
  and the 1.3–1.4 MB 777/eCRM tabs timed out or disconnected during load. The solver
  path itself is covered by the existing complex audit and isolated-job tests; the
  `analysis_get_run` binding/effective-config changes have unit coverage.

## Still open

- Bound registry is still 47 tools / ~79.8 KB of JSON schema. Phase-scoped exposure is
  the next structural improvement; it was not attempted here because hiding a tool by a
  guessed task phase is riskier than the current explicit catalog.
- A4's final answer can still contradict a correct receipt; totals and
  `design_binding` make the truth available, but there is no final-answer verifier.
- B's “recommend the largest compliant lift” still depends on the model reading the
  constraint; the skills now state the evidence semantics but do not add a constraint
  solver.
- The live `:8090` image was not rebuilt; these commits are source changes. The
  disposable source backend on `:8765` was used for the Agent runs above.
