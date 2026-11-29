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
| `9d02a04` | Frozen base is the baseline; a built candidate is an improvement; `analysis` accepts `base_ref`; save receipts carry the candidate identity/totals | A4 analyzed a derived v2 candidate and called it the baseline; final answers had no saved-object summary |
| `7fd0006` | First `design_candidate_create`/`edit` requires `vsp-parameters`; first analysis requires `vspaero-result-audit` | A2/A3 never loaded the method skills; B loaded one but still invented constraints |
| `8db047d` | Successful mutation reopens the candidate-inspection budget; limit is 48 | A4 exhausted 24 reads before doing the final verification |
| `5ef7065` | `analysis_submit` identifies a live-model run separately from a candidate/base run | A live run could be read as if it were a candidate baseline |
| `bfd115a` | `design_candidate_apply` returns the applied candidate's label/role/totals and snapshot | The live model changed, but the apply receipt had no model identity to quote |
| `e9f6242` | Live `geometry_inspect` reads each station's own catalogue for repeated names; returns all matches plus `ambiguous_parameter_names`; adds `parameter_query` | The 737-ID flat scan stopped after 48 IDs and returned zero `Sweep` values on a real wing |
| `22b6688` | `workspace_mkdir` reports `created_paths` and `effect_state=unknown` on a partial failure | A later segment could fail after parents were created, yet the tool said `no_change` |
| `47b8973` | `python_run` maps a page-side `{ok:false, error}` to an outer failed tool result | The model could mistake a failed script for a successful measurement because the outer result was `ok=true` |
| `ed18d8d` | `workspace_write_text` rejects `.vsp3` paths and points to `workspace_save_candidate` | A text write would corrupt a native model or bypass the candidate receipt |
| `skill_run` receipt | `skill_digest` and `script_sha256` now travel with every run; script exceptions use `SKILL_SCRIPT_FAILED` with effect unknown | A skill result could not be tied to the exact script bytes, and an exception looked like a generic runner failure |
| `artifact_build_report` | `effective_config_verified` gates the `verified` flag and quality grade; metadata lists `quality_grades` | A report could label evidence verified while its solver settings/reference were absent |
| `workspace_restore` | An occupied destination returns `ok=false`, `RESTORE_CONFLICT`, and the intact trash batch | A conflict looked like a successful no-op, so the model could say restore completed |
| `workspace_plan_change` | `all_files` automatically excludes the associated or currently open model path; the plan lists `excluded_count`/`excluded_paths` | The description promised to keep the live model, but the plan selected its `.vsp3` for deletion |
| `workspace_read` | A mid-line character cap now sets `next_line` to the cut line instead of the line after the requested window; returns `line_count`/`end_line` | A long line was silently skipped because `next_line` jumped to `end + 1` |
| `workspace_list` | Returns `file_count`, `folder_count`, `entry_count`, `returned_count`; the summary names both kinds | `file_count=1` with two entries looked inconsistent and invited a false data-quality complaint |
| `task_update` | A stale patch returns `rebased_from`, `rebased_to`, and `result_version` | The result note said "rebased" but could not show which versions the patch crossed |
| `workspace_apply_change` / `workspace_restore` | Receipts persist the affected paths and expose `removed_paths`/`restored_paths` | Counts alone could not prove which files were moved, especially after a replay |
| `geometry_inspect` query | `parameter_query` now scans each station catalogue as well as the flat geometry list | `parameter_query="Sweep"` returned zero matches and `parameter_scan_truncated` on a real wing |
| `analysis_cancel` | `solver_stop` distinguishes `requested`, `confirmed`, `unknown` (legacy), and `not_requested` | The old result only had a nullable boolean, so a request could read like a stopped solver |
| Tool exposure | In browser-bound turns, the three design mutations stay out of the model's schema until `vsp-parameters` is loaded; `analysis_submit` stays visible so its `SKILL_REQUIRED` gate can trigger; unbound mode is unchanged | Hiding `analysis_submit` made a real Agent unable to even discover the submit path |
| `workspace_save_candidate` | `expected_file_version` is carried to the browser and a changed target returns `STALE_FILE` | An explicit overwrite could replace a file changed after planning |
| `task_budget` | Receipt carries `previous`, `changed` and `reason` alongside the updated task | An approved budget change only returned the new task, so the model could not quote what changed |
| `analysis_list` | Rows expose `case_count`, `effective_config_verified`, and `quality` alongside `pitch_slope_available` | A provenance-only run looked like a quality-verified candidate when scanning recent sweeps |
| `design_candidate_preview` | The tool reads the live model reference before and after the preview, returns `live_model_unchanged`, and raises `LIVE_MODEL_CHANGED` if it moved | The "read-only" preview had no positive check that the live model stayed put |
| `artifact_get` | Text reads echo the requested `range` and returned character count; metadata-only artifacts carry an explicit `next_action` | A page of text did not state which window it represented, and metadata-only looked like an empty result |
| `design_candidate_list` | Adds `offset`/`next_offset`, `returned_count`, and an explicit showing range | `limit` alone truncated older candidates with no way to page |
| Final-answer check | Completion claims such as "已保存"/"已应用" are checked against save/apply receipts; a missing receipt appends a visible runtime warning | The prompt and receipts were the only guard against unsupported final claims |
| `analysis_submit` | Optional `geom_set`/`thin_geom_set` and native `solver_settings` overrides reach the isolated VSPAERO inputs; the run exposes `actual_geometry_inputs` and names it as the authoritative set source | A wing with overlapping thick/thin sets failed with `meshed twice`; the model had no way to choose sets or reference dimensions |
| `design_candidate_analyze` | `analysis_settings` now accepts `GeomSet`/`ThinGeomSet` as well as flow/reference overrides | Candidate sweeps had no way to resolve the same thick/thin overlap |
| Solver override diagnostics | A mismatch lists each setting's requested and actual value instead of one generic sentence | A candidate sweep failed with "inputs did not match" but did not say which reference was rejected |
| Candidate reference mode | `RefFlag` is an accepted solver setting, and `GeomSet`/`ThinGeomSet` are checked against `geometryInputs`, not the sweep file | Explicit candidate references and thin-set overrides were rejected by the wrong input dump |
| Candidate reference check | `design_candidate_analyze` compares requested `Sref/bref/cref` to stored native totals and reports `matches`/`status`/`missing_fields`; live analysis does the same for wing totals | A live check with missing `TotalSpan/TotalChord` was reported as a mismatch, which overstated what was known |
| Exact geometry totals | Named scans use a wider bounded window; `TotalArea`, `TotalSpan`, and `TotalChord` were all returned on the real wing | The earlier 3-name window (40 IDs) stopped before `TotalSpan/TotalChord`, making the reference check look insufficient |
| Overlap preflight | An isolated sweep rejects `GeomSet === ThinGeomSet` before meshing and names `thin_geom_set=-1` as the fix | The solver used to fail later with the opaque `meshed twice` error |
| Run input receipt | `analysis_get_run` returns a compact actionable solver-input view plus the omitted-key list/count | The full native sweep input dump repeated dozens of inert defaults in every read |
| Forward design entry | `design_candidate_create` stays in the initial tool list; its `vsp-parameters` gate still refuses the call until the method is loaded | A real `design_new_base` flow saw the base but could not create the first candidate |
| Stale save semantics | A pre-write `STALE_FILE` refusal is preserved as `effect_state=no_change`; only genuinely unconfirmed writes stay unknown | The Agent said persistence was unconfirmed after a version check had already refused the overwrite |
| Candidate settings readback | `design_candidate_inspect(include_analysis_settings)` compares the 13 captured VSPAERO keys, not all 15 override-capable schema fields | The real candidate read failed with `INVALID_HOST_RESPONSE` after sets were added to the schema |
| Candidate default references | When no explicit refs are passed, `design_candidate_analyze` reads captured defaults and runs the same totals check with `source=captured_defaults`; a non-matching result adds `reference_warning` | The captured Sref=100 was silently accepted against a wing with TotalArea=78 |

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
- **Large model:** an earlier 24-geometry public model read succeeded after a retry.
  A later `uber2.vsp3` (879 KB) attempt did **not** return within a 300 s page timeout in
  the headless harness, even after retries; that remains an open environment limitation,
  not a claimed success.
- **Skill precondition:** a create task first received `SKILL_REQUIRED`, loaded
  `vsp-parameters` (including sections), then built the candidate.
- **Saved-object binding:** a save task returned the exact durable SHA-256 and
  candidate totals; the final answer quoted them and separately verified that the live
  model still had the original `Sweep=15°`.
- **Python failure:** an intentional `ValueError` returned outer `ok=false`, `data.ok=false`,
  and `PYTHON_ERROR: intentional`; the Agent did not present it as a successful run.
- **Skill run:** `wing-sizing-check/check.py` returned `verdict=pass` together with
  `script_sha256` and the skill digest; the Agent quoted the exact bytes that produced it.
- **Restore conflict:** trash `conflict.txt`, create a same-named folder, then restore:
  the tool returned `ok=false`, `RESTORE_CONFLICT`, `restored_count=0`, and the folder
  remained; the Agent did not claim the file was restored.
- **All-files cleanup:** a plan over a workspace containing only `wing.vsp3` returned
  `file_count=0`, `excluded_count=1`, and `excluded_paths=["wing.vsp3"]`; the Agent did
  not apply a plan that would delete the live model.
- **Bounded workspace read:** a >12k-character line window now resumes at the cut line
  rather than `end + 1`, so the skipped suffix is visible in the next read. The Agent
  long-input attempt was noisy; the boundary is covered by a deterministic unit test.
- **Workspace listing:** after creating `tmpdir`, a root listing returned
  `file_count=1`, `folder_count=1`, `entry_count=2`, `returned_count=2`; the Agent
  explained the relation correctly instead of calling the counts inconsistent.
- **Task rebase:** two `task_update` calls reusing version 2 returned
  `rebased_from=2`, `rebased_to=3/4`, `result_version=4/5`; the Agent quoted the exact
  chain instead of claiming a silent success.
- **Workspace cleanup:** applying a plan for `note.txt` returned
  `removed_paths=["note.txt"]`; the Agent listed `wing.vsp3` and the unchanged model
  afterward, so both the removal and the protected file were verified.
- **Live parameter query:** `geometry_inspect(parameter_query="Sweep")` returned 24
  station parameters across 3 containers, including `Sweep=0/5/15°`, with no truncation;
  the Agent distinguished `Sweep` from `Sec_Sweep` and stated the chord-reference caveat.
- **Cancellation:** requesting cancellation of a running legacy task returned
  `solver_stop="requested"` (not "confirmed"), and the second call was a no-op. A live
  solver was not available in this environment, so the confirmed branch is unit-tested.
- **Phased exposure:** a bound Agent task could not see `design_candidate_create` initially;
  after `skill_load("vsp-parameters")` it created and saved an 18° outer-section candidate,
  quoted the durable SHA/totals, and left the live model unchanged. Unbound wire mode still
  declares its full legacy set.
- **Analysis discovery:** hiding `analysis_submit` caused a real Agent to report no submit
  tool at all. After restoring its visibility (skill gate unchanged), the Agent called it,
  received `SKILL_REQUIRED`, loaded `vspaero-result-audit`, and submitted a single-point
  sweep. The solver then failed with the model's explicit `meshed twice: Wing` error, which
  the Agent reported verbatim; that is a model VSPAERO thick/thin-set defect, not a
  tool-contract failure.
- **VSPAERO geometry sets:** submitting the same wing with `geom_set=1, thin_geom_set=-1`
  completed (`run_status=succeeded`) and returned CLtot=0.077339 at alpha=0, with
  `actual_geometry_inputs.GeomSet=1, ThinGeomSet=-1`; grade remained `sampled` because a
  single point and a residual above the convergence threshold. The Agent correctly refused
  to call it verified or extrapolate a trend.
- **VSPAERO settings and trend:** a four-point sweep at alpha −2…4 with `Sref=78`,
  `bref=40`, `cref=2.2` and `thin_geom_set=-1` returned `succeeded` and
  `quality.grade=consistent`; all four residuals were above the −3 threshold, so the Agent
  quoted CL/CD/L/D and dCM/dα ≈ −0.0953/deg as trend data, explicitly not verified and not
  safe for a stability conclusion.
- **Candidate analysis:** the first real candidate sweep with explicit `Sref/bref/cref`
  failed because the frozen reference mode rejected those overrides. After exposing
  `RefFlag` and validating set overrides against the mesh inputs, the same candidate ran
  to `succeeded` with `quality.grade=consistent` (CL at alpha 0 = 0.09979, four points,
  residuals still above the −3 threshold). The Agent reported trend-only values and did
  not claim verified improvement.
- **Reference check:** the candidate's stored totals (78/40/2.2) now travel with a
  `reference_check`; a matching override is explicit evidence, a mismatch is reported
  rather than silently assumed. A live attempt found only `TotalArea`; the tool correctly
  reported `status=insufficient` rather than a mismatch. After widening the named-scan
  window, a real live run returned `reference_check.matches=true` with
  `matched_geometry=QSUHFYQZWT` and totals 78/40/2.2; the solver still produced only a
  single-point `sampled` record, so no trend claim was made.
- **Overlap preflight:** a real Agent submission without `thin_geom_set` failed with the
  explicit `VSPAERO thick and thin geometry both use set 1; pass thin_geom_set=-1...`
  message instead of the solver's `meshed twice`; the Agent quoted the fix and did not
  claim any aerodynamic result.
- **Compact inputs:** a run receipt now returns 28 actionable keys (split/alpha/flow/
  reference/sets) plus `actual_solver_input_count` and `...omitted`, instead of the full
  native sweep dump; `actual_geometry_inputs` remains the authority for sets.
- **Report flow:** a real Agent ran a single-point sweep (`succeeded`, `quality=sampled`),
  built an HTML report from only its `aero_result` (`verified=false`, 6745 bytes), and
  read the first 500 characters of that report. `missing=[]`, range 0–500, total 6745;
  the Agent kept the sampled/unconverged caveat instead of presenting the report as a
  verified result.
- **A/B comparison:** a real Agent built two 18°/20° candidates from the same frozen base
  and compared them. Both were correctly labelled `improvement` (no baseline), the matched
  geometry was exact, Sweep delta +2.0°, TotalArea/TotalSpan unchanged, and the Agent
  refused to call it a baseline comparison or produce aerodynamic deltas without runs.
- **Evidence verification:** a real Agent read `TotalArea=78.0` with `parameter_ref
  MXCUGJEPNKU`, then verified it with `expected=78`, native units, tolerance 0. The tool
  returned `pass`, `actual_native_value=78.0`, and an identity-scoped browser source; the
  Agent kept the "native, unit unknown" caveat.
- **Engineering calculators:** a real Agent ran `atmosphere(1000 m, 50 m/s, cref=2.2)`,
  `tail_sizing(tail_arm, V_H=0.6, S_h=3.0)` and `calculate(78*2.2)`. Results were
  internally consistent (rho=1.11164, Mach=0.14862, Re=6.9566e6, arm=34.32), and the
  Agent surfaced the tail-sizing `H_AREA_RATIO`/`ARM_TO_MAC` warnings instead of hiding
  them.
- **Forward design:** `design_new_base` produced an empty base (geometry_count=0) but the
  Agent could not see `design_candidate_create`; after keeping that tool discoverable, the
  same flow created a one-wing candidate `ef749dc7…` (geometry_count=1) from the blank
  base without reading or editing the live model.
- **Component edit:** a real Agent created the 18° candidate, edited the same station to
  20° with `design_component_edit` (previous 18.0, actual 20.0, recomputed=false), and
  independently inspected 20.0. Totals stayed 78/40/2.2; only the outer LE sweep changed.
- **Candidate save:** a real Agent saved the 18° candidate to `saves/candidate18.vsp3`
  with `overwrite=false`; the receipt reported 103901 bytes, durability `verified`, and
  `file_version == durable_sha256`. The live model stayed unchanged and the Agent
  distinguished the save target from the automatic `candidates/` archive.
- **Stale overwrite:** a second save with a deliberately wrong `expected_file_version`
  returned `STALE_FILE` with `effect_state=no_change`; the Agent read the file back and
  confirmed it still had candidate A's version. Before the fix the same refusal was
  reported as an unknown persistence outcome.
- **Wake iterations:** a four-point sweep with `WakeNumIter=20` improved residuals only
  from roughly −0.35…−0.94 to −0.98…−1.05, still two orders of magnitude above −3, and
  took substantially longer. The Agent kept `quality=consistent`, reported trend slopes
  with the residual caveat, and said the remaining error looked like mesh/discretization,
  not a setting to keep increasing.
- **Candidate settings:** a real candidate read with `include_analysis_settings=true`
  returned all 13 native VSPAERO settings (MachStart=0, BetaStart=0, ReCref=1e7, ...,
  RefFlag=0) after the validator stopped comparing them to the 15-field override schema.
  The Agent immediately flagged the captured Sref=100 versus TotalArea=78 as a future
  reference conflict. The analyzer now performs that check itself when no explicit
  references are supplied and adds `reference_warning` when the defaults disagree with
  the candidate's own totals.
- **Candidate overwrite:** a save with an explicit `expected_file_version` forwards it to
  the browser; the browser refuses a changed target with `STALE_FILE` instead of replacing
  it. The test drives this through the registry/browser boundary; no live stale overwrite
  was manufactured.
- **Budget change:** a real Agent changed `analysis_limit` from 12 to 5 with reason
  `验证预算回执`; the receipt quoted `previous`, `changed`, the reason, and the updated
  `task.budget` with `analysis_used` preserved.
- **Analysis listing:** a provenance-only sweep is now listed with
  `effective_config_verified=false` and `quality=unverified` (or insufficient); it is no
  longer indistinguishable from a fully configured run. No live solver evidence was
  available to run this through the Agent this round.
- **Candidate preview:** a real Agent built an outer-section 18° candidate, opened the
  preview (`live_model_unchanged=true`, 2 surfaces, 1650 vertices), then re-read the live
  wing at 15° with the same `model_ref`; no apply or save was needed to prove the preview
  was read-only.
- **Artifact read:** a report range read now returns `range={start,length,returned_chars}`
  and `total_chars`; an unsupported preview says `preview_available=false` with a
  download/open `next_action` instead of looking empty.
- **Candidate pagination:** a real Agent created one 18° candidate and listed it with
  `limit=1`: offset 0 returned the candidate with `total=1` and `next_offset=null`; offset 1
  returned an empty page with the same total. The Agent explained the empty page as an
  out-of-range offset, not a truncated list.
- **Final claims:** a "已保存" answer with no verified save receipt now emits a
  `verification_warning` plus a separate runtime assistant message. A first execution
  exposed that the event type was not persistable; adding it to the event schema and the
  UI transcript fixed a real run-stuck failure. A real Agent refused to utter the
  unsupported claim, so the warning path is proven by the runtime hook and pure tests,
  not by coercing the model into a false statement.
- **Baseline/improvement:** comparing a frozen `base_ref` with an 18° candidate returned
  `roles={a: baseline, b: improvement}`, `baseline_candidate=base_…`, and
  `Sweep [XSec_2] 15→18`; the Agent explicitly said `improvement` does not prove the
  design is better.
- **Apply:** the Agent built a candidate, requested approval, applied it to the live
  model, then re-read the same station: 15°→18°. The apply receipt returned
  `design_identity` with the candidate label, role, snapshot and final totals.
- **Live analysis:** `analysis_submit` now returns `design_identity.kind=live_model`; a
  live run cannot be described as a candidate baseline. A full live VSPAERO attempt on
  `uber2.vsp3` still did not settle in this headless environment, so this path has unit
  coverage rather than a completed solver trace.
- **Live duplicate parameters:** `geometry_inspect(parameter_names=["Sweep"])` without a
  section returned all three station values (0/5/15°), `ambiguous_parameter_names:
  ["sweep"]`, and no truncation; the Agent correctly said the three containers are
  distinct and the chord reference still needs `Sweep_Location`.

## Test status

- Backend: `653 passed, 0 xfailed` after the Agent-behavior, live-geometry,
  workspace-folder, Python-error, text-path, restore-conflict, phased-tool,
  candidate-overwrite, candidate-pagination, final-claim, verification-event,
  VSPAERO geometry-set, override-diagnostic, candidate-reference-mode,
  reference-check, candidate-settings and stale-save-semantics changes; all previously
  characterized audit gaps now pass their desired-behavior tests.
- Frontend: `npx tsc -b`; `designBridge.test.ts` 9/9; judge/audit Node tests are
  unchanged by these tool edits.
- The wing-only VSPAERO path now completes (`succeeded`, `quality=consistent` for
  four points; `sampled` for one point) with `ThinGeomSet=-1`, matched references and
  actionable overlap errors. The full 777/eCRM tab still does not load reliably in this
  headless harness, and convergence remains above the `log10(MaxResidual) <= -3` gate.

## Still open

- The bound registry is still a large catalog. Candidate creation stays visible for
  forward design; edit/apply remain skill-phase scoped; analysis stays visible so its
  `SKILL_REQUIRED` gate can fire. Further phase inference is deferred because guessing
  a task phase is riskier than the explicit catalog.
- The final-answer verifier covers explicit saved/applied completion claims, not every
  semantic overclaim. It adds a visible `verification_warning`; it is not a hard gate.
- Large public model loading (`uber2.vsp3`) remains blocked in this headless
  environment even after retries; this is an engine/harness limitation, not a verified
  tool success.
- VSPAERO residuals on the wing fixture remain above -3 even with `WakeNumIter=20`
  (roughly -1.0 vs -0.35…-0.94 at the default), so solver results are trend-only.
- The live `:8090` image was not rebuilt; these commits are source changes. The
  disposable source backend on `:8765` was used for the Agent runs above.
