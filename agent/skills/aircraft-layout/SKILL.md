---
name: aircraft-layout
description: 整机概念设计：从需求到约束分析、主参数、布局、重心与尾容量、性能核验的顺序方法与判据。
version: 2.0.0
allowed_tools: []
---

# Laying out a whole aircraft

## Scope: the outer shape, not the systems

This is preliminary external-shape design. Model the fuselage, wing, tails and other
externally visible parts, and their relative positions. Do not build intake ducts,
nozzles, cockpit interiors, landing-gear detail or actuator hardware: OpenVSP has no
hollow-duct or flow-through intake primitive here, and VSPAERO cannot resolve intake or
exhaust flow anyway. Where a detail matters for the outline, approximate it (a simple
converging afterbody instead of a nozzle) and say once that intake/nozzle internal flow is
not modelled.

## The design sequence (do not skip steps)

A concept is a **converged set of numbers**, not a bag of parts. Work in this order and
carry the numbers forward; every stage produces values the next stage consumes.

1. **Requirements** — mission, MTOW, span limit, cruise speed/altitude, endurance or
   range, field length, payload, wing-loading ceiling. Ask only for what changes the
   answer (one batch of questions, then proceed).
2. **Constraint analysis** — pick wing loading `W/S` and power loading `W/P` that satisfy
   every requirement at once. Stall sets an upper bound on `W/S`:
   `W/S ≤ ½·ρ·V_stall²·C_Lmax`; cruise/climb set a lower bound on `P/W`. Plot or table the
   binding constraints and state which one sizes the aircraft.
3. **Weight breakdown** — empty weight from a class statistic
   `W_e/W_0 = A·W_0^C` (Roskam/Raymer class constants), payload + battery, then iterate
   `W_0 = W_e + W_payload + W_fuel(or battery)` to convergence. For electric:
   `m_battery = E_required / (e_specific · η_chain)` with `e_specific ≈ 150–250 Wh/kg`.
4. **Wing sizing** — `S = W_0/(W/S)`; if span is fixed, `AR = b²/S` (this is a
   *consequence*, not a free choice); otherwise pick `AR` from the cruise L/D trade.
   Taper 0.4–0.6, quarter-chord sweep from the cruise Mach (or the layout requirement),
   `t/c` 0.10–0.15, `C_Lmax` 1.2–1.6 with flaps.
5. **Tail sizing** — use `tail_sizing` with `V_H = 0.5–0.8`, `V_V = 0.03–0.06`, arm
   `l_h ≈ 0.55–0.70·L_fuselage`; horizontal tail span 25–40% of wing span.
6. **Layout** — fuselage length first; wing at 25–30% MAC of the fuselage station;
   tails behind the wing; vertical tail above the fuselage centreline; set Z for
   high/low wing and dihedral 3–6°, wing incidence 1–3°, washout 1–3°.
7. **CG and static margin** — put the battery/payload so the CG lands 5–15% MAC ahead of
   the aerodynamic centre (`SM = (x_ac − x_cg)/MAC`); a tail volume that satisfies
   `V_H` but a CG behind the AC is an unstable aircraft, not a design.
8. **Aerodynamic verification** — `atmosphere` for Mach/Re at the cruise condition, then
   a VSPAERO alpha sweep with explicit `Sref/bref/cref/Xcg`; report `C_Lα`, `C_D0`,
   `L/D`, `C_mα` and the residual of every point.
9. **Performance closure** — stall speed, cruise L/D and endurance/range, climb rate or
   excess power, takeoff roll estimate. Compare against the requirements and state the
   margin; if it fails, go back to step 2 with a changed binding constraint.

## A new fuselage is a balloon until you size its sections

`add_geometry` FUSELAGE creates OpenVSP's default body: **5 sections, each an ellipse about
1 m across**, whatever `Length` you set. Setting `Length = 2.2` therefore gives a fineness
ratio of 2.2, not 9 — the part looks like a balloon and no warning is raised by OpenVSP.

Size the body section by section (they are section parameters, so they do not appear in the
geometry `drivers` list):

```json
{"kind": "set_parameter", "target": {"name": "Fuselage"},
 "section": {"surface_index": 0, "section_index": 1},
 "parameter": {"name": "Ellipse_Width", "group": "XSecCurve"}, "value": 0.20}
```

The end stations of a new fuselage are **POINT** sections: they have no width or height, so
`Ellipse_Width` does not exist there. Give them a shape first:

```json
{"kind": "set_section_shape", "target": {"name": "Fuselage"},
 "section": {"surface_index": 0, "section_index": 0}, "shape": 2}
```

then set the size. Shape numbers: 0 point, 1 circle, 2 ellipse, 6/7 airfoil.

Plan the stations first (nose, max area, tail) and give each one a width and height:
for a 2.2 m body at fineness 9 the widest section is about 0.24 m across. The build result
now reports `warnings` when a fuselage's fineness is below 5 — treat that as "the body is
still default-sized" and fix the sections before analysing.

## A delta wing is a measured trailing edge, not the word "delta"

`Sweep` alone does not make a delta. A straight trailing edge (perpendicular to the
centreline) is what defines one, and the numbers are constrained:

- straight-TE delta: `S = b·c_root/2`, `λ = 0`, and `Λ_LE = atan((b/2)/c_root)`.
  For `b = 2.5 m`, `S = 1.60 m²` that gives `c_root = 1.28 m` and `Λ_LE ≈ 44.3°`;
- asking for `Λ_LE = 55°` **and** `λ = 0.06` at that span/area produces a swept wing:
  measured trailing-edge sweep was 27.5°, which is not a delta;
- never report "delta" from the requested angle: read the trailing-edge sweep back.

Every candidate build returns `planform` measured from the native tessellation:

```json
{"name": "MainWing", "span": 2.5, "rootChord": 1.208, "tipChord": 0.072,
 "leSweep": 55.0, "teSweep": 27.5, "shape": "swept"}
```

`shape` is `delta` when `|teSweep| ≤ 5°`.

Order matters, and the span is the first thing that breaks. `TotalSpan` at geometry
level and section chords fight each other: write `TotalSpan`, then `Root_Chord`/`Tip_Chord`,
and the span is re-derived (a 2.5 m wing came back as 1.265 m, which then reports a −46°
trailing edge that looks like a taper). Use the **section** inputs as the independent ones —
`Span = b/2`, `Root_Chord`, `Tip_Chord` — and read `planform.span` back before trusting
any angle. A tip chord of exactly 0 collapses the tip to a point and makes the trailing
edge undefined; use about 2 % of root chord for a near-delta. When it is `swept` but the requirement said
delta, change the geometry (straighten the TE: raise `c_root`, drop `λ`, set `Λ_LE` from
the formula) and rebuild — do not restate the request. A warning with the measured
angles arrives in the same result, so no image is needed to notice this.

## Rotated parts require world-coordinate verification

A geometry's rotation depends on its transform origin, rotation-centre settings and parent
frame. Do not assume a universal half-span offset, root height of zero, or rotation about
the geometric centre. A test on an unrotated parent does not establish the behaviour for
all aircraft. Inspect the actual geometry and effective transforms.

Set native section dimensions explicitly; verify `TotalSpan` after symmetry changes.
For attachment, determine the intended attachment point on the host surface in world
coordinates, then verify the transformed root at that point. Sweep changes the host tip's
X position; incidence, dihedral and parent rotation can change its Z position. Matching
only Y, or using a fixed X from another geometry, is insufficient.

`design_candidate_inspect` bbox values are world-coordinate bounds of native surface 0.
They are a broad-phase check: disjoint bounds prove a gap between those surfaces; overlapping
bounds do not prove surface contact. A mirrored geometry may have additional surfaces outside
surface 0; do not mistake its half-box for the entire geometry. `bbox_missing: true` means
verification failed, never that the part passed. Rotated parts support native boxes; rotation
alone is not a reason for a missing box. Do not claim attachment without measured contact.

Use independent non-mirrored parts or a verified symmetry configuration, and check that both
sides point in the intended direction. Do not automatically move parts to make boxes overlap.

## Placement mechanics in this build

Position a part with its own transform parameters: `X_Rel_Location` / `Y_Rel_Location` /
`Z_Rel_Location` (relative to the parent), and `Abs_Or_Relitive_flag` to choose absolute
coordinates. Set the wing on the fuselage at the quarter chord station (about 25–30 % of
the fuselage length), read each part's `origin` back, and confirm the totals with
`TotalArea` / `TotalSpan` rather than assuming the write took effect.

## Parts are placed, not welded

Nothing joins two parts automatically. A wing sits on the fuselage only because its
transform puts it there, so a gap means the numbers are wrong, not that the tool failed.

- The part's own `X_Rel_Location` / `Y_Rel_Location` / `Z_Rel_Location` are a translation
  in the parent's frame (`Abs_Or_Relitive_flag` chooses absolute vs relative); they are
  **not** a fraction of the fuselage length.
- Wing **section** `X_Rel_Location` is different: it is a fraction of that section's chord
  (0 = leading edge, 1 = trailing edge). Do not mix the two.
- After building, read `origin` and `detached` from `design_candidate_inspect`: a part
  whose bounding box misses its parent is flagged `detached: true`. Attach the child to the
  fuselage (parent) and set its station from the fuselage geometry, then re-read.
- Read the **whole aircraft in one call**: pass `geometry_ids: [...]` and every part comes
  back with its origin, drivers, surfaces and bounding box. One call per part is the slow
  path; the tool is built for the batch.

## Numbers that must be consistent

| Quantity | Relation | Sanity band (light UAV) |
|---|---|---|
| Wing loading | `W/S` | 8–20 kg/m² (electric, 3 m class) |
| Aspect ratio | `b²/S` | 6–12 |
| Tail volume H | `S_h·l_h/(S·MAC)` | 0.5–0.8 |
| Tail volume V | `S_v·l_v/(S·b)` | 0.03–0.06 |
| Static margin | `(x_ac − x_cg)/MAC` | 5–15% |
| Cruise `L/D` | from the sweep | 10–20 |
| Endurance | `E = e_batt·η·(L/D)/(g·(W/S)·…)` | check against the requirement |

If a computed value falls outside a band, say so and say why (e.g. "AR=4 because the span
is limited to 3 m at this wing loading") — never silently accept it.

## Deliverable: a design table, not prose

Report at least: `W_0`, `W/S`, `S`, `b`, `AR`, taper, MAC, airfoil, tail areas and arms,
`V_H`, `V_V`, CG and static margin, `C_Lα`, `C_D0`, `L/D` at cruise, stall speed, and the
binding constraint. Every number must come from a tool call or a stated formula.

## Tool map: what each tool actually calls

| Tool | Native work behind it |
|---|---|
| `design_snapshot` / `design_new_base` | `ReadVSPFile` bytes of the tab model, or an empty model; returns a frozen `base_ref` |
| `design_candidate_create` | `addGeom`, `SetParmVal`/`SetParmValUpdate` per parameter, `ChangeXSecShape` for airfoils, `InsertXSec`/`CutXSecByID`, `SetGeomName`/`SetGeomParent`/`DeleteGeom`, `AutoGroupVSPAEROControlSurfaces`/`SetVSPAEROControlGroupName`/`AddAllToVSPAEROControlSurfaceGroup`/`SetVSPAERORefWingID`, then `WriteVSPFile` into a new candidate |
| `design_component_edit` | Same builder, but the base is the candidate's own `.vsp3`; result is a new candidate with `derived_from` |
| `design_candidate_inspect` | `GetGeomVec`/`GetGeomTypeName`/`GetGeomParent`, `GetXSecSurf`/`GetXSec`, `GetParmVec`, `GetGeomBBoxMin/Max`, `GetGeomChildren`; returns each part's top drivers |
| `design_candidate_analyze` | VSPAERO setup (`SetVSPAERORefWingID`, Mach/ReCref/Vinf/Rho/Sref/bref/cref), `LaunchSolver`, residual + `CL/CD/CM` readback |
| `tail_sizing` | Volume-coefficient algebra `V_H = S_h·l_h/(S·MAC)`, `V_V = S_v·l_v/(S·b)` |
| `atmosphere` | ISA standard atmosphere → Mach, Re, dynamic pressure |
| `python_run` | Pyodide: `import openvsp as vsp` plus ordinary Python, same `/work` file system as the page |

## Iterate in one candidate, do not rebuild it

`design_candidate_create` builds from the frozen base every time. Rebuilding the same
layout produces an identical candidate, adds another wing to the project and makes the
next round slower. The tool refuses that with `DUPLICATE_CANDIDATE` and names the
candidate that already holds the result.

- change something: `design_component_edit(candidate_ref=<latest>, …)` — the result is a
  new version derived from it, and that new ref is the one to keep editing;
- start a new candidate only for a genuinely different layout (two planforms, two wing
  loadings), one at a time, then keep editing it;
- `NO_DESIGN_CHANGE` means the candidate already holds those values: stop editing, read
  it, analyse or save it.

## Fine tuning without a read-first round trip

`set_parameter` takes an absolute `value`, or a relative change the page resolves
against the current number:

```json
{"kind": "set_parameter", "target": {"name": "MainWing"},
 "section": {"surface_index": 0, "section_index": 1},
 "parameter": {"name": "Root_Chord"}, "delta_percent": 5}
```

`delta` adds native units (`-0.02` m), `delta_percent` scales (`5` = +5 %). Exactly one
of `value`, `delta`, `delta_percent` is allowed. Use a relative change for "a bit more
span", "slightly less sweep"; use an absolute value when the target number is the point.

Because the backend never sees the resolved number, a relative write is reported with the
actual value and is not compared against an absolute request — read the readback before
chaining another edit on the same parameter.

## Optimising: compare, do not re-eyeball

One build is a starting point, not a design. When the user states a goal ("maximise
cruise L/D", "lower wing loading", "fit the cruise CL inside the sweep"), run rounds:

1. build the baseline and read it (`planform`, dimensions, one recorded sweep);
2. change one thing at a time with `design_component_edit`, so the effect is attributable;
3. call `design_candidate_compare` after every edit:

```json
{"candidate_a": "<baseline>", "candidate_b": "<variant>",
 "parameter_names": ["TotalSpan", "TotalArea", "Root_Chord", "Tip_Chord"], "alpha": 4}
```

It returns per-geometry parameter changes with absolute and percent deltas, plus the
same-alpha CL/CD/L-D/CM difference when both candidates have a recorded sweep.

4. keep the best variant, state the objective value it improves, and record what it cost
   elsewhere (stall margin, wing loading, trim authority). A variant that improves L/D by
   raising wing loading is not automatically better.

The tool reports differences; the judgement belongs to the stated objective.

## Address parts by name, parameters by name + group

Identifiers belong to one build. `geometry_id`, `parameter_ref` and section ids are new
every time a candidate is rebuilt, so a stored id goes stale the moment you edit again:

```json
{"kind": "set_parameter", "target": {"name": "Wing"},
 "section": {"surface_index": 0, "section_index": 1},
 "parameter": {"name": "Sweep", "group": "XSec"}, "value": 12}
```

- part → `{"name": "Wing"}` (stable across builds); a local `{"ref": "wing"}` only works
  for geometry created earlier in the same operation list;
- station → `surface_index` / `section_index`;
- parameter → `{"name": "Root_Chord", "group": "XSec"}`, **never** `parameter_ref`.

### Single-panel wings resolve the station for you

A freshly built WING has one XSec surface and two stations: station 0 is the ghost panel,
station 1 is the only real panel. For exactly that topology the builder resolves an
unscoped panel input (`Taper`, `Sweep`, `Dihedral`, `Span`, `Root_Chord`, `Tip_Chord`, …)
to station 1 and reports it:

```json
{"kind": "set_parameter", "target": {"name": "MainWing"},
 "parameter": {"name": "Taper"}, "value": 0.5}
```
→ readback entry carries `resolved_section: {surface_index: 0, section_index: 1}` and
`section_resolution: "single_wing_panel"`.

Rules that follow from this:

- do **not** invent `group: "XSec_0"` / `"XSecCurve_1"`; those are display names of
  stations, and the native group is `XSec` (curve parameters live in `XSecCurve`);
- an **explicit** `section` always wins and is never redirected — station 0 keeps its
  root airfoil, so `set_airfoil` at station 0 is legitimate;
- on a **multi-panel** wing nothing is guessed: the build fails once with every ambiguous
  operation listed (`Parameter selection errors (3): … Taper, Sweep, Dihedral`), and you
  must supply `section` for each;
- a resolved value can still be recomputed by a driver (`Taper` follows `Root_Chord` /
  `Tip_Chord`); the receipt says `recomputed: true` with requested vs effective — change
  the driver, do not repeat the same build.

## Keep each iteration

Create a project folder with `workspace_mkdir`, save each version with
`workspace_save_candidate` (`v1.vsp3`, `v2.vsp3`, …) and keep `NOTES.md` with the design
table and the checks. Iterations that only exist in chat cannot be compared later.

## python_run rules

Use it only when no typed tool covers the task (custom geometry maths, reading `.polar`,
batch post-processing): every path under `/work`, no `..`, print the numbers you rely on,
never silently change the live model, and report a traceback instead of guessing.

## Reference material behind this method

Raymer, *Aircraft Design: A Conceptual Approach* (constraint analysis, weight fractions);
Roskam, *Airplane Design I–II* (class statistics, tail volume); Sadraey, *Aircraft Design*
(sizing sequence); Hoerner, *Fluid-Dynamic Drag* (component drag build-up); USAF DATCOM
(stability derivatives); Raymer's and Roskam's tail-volume bands are the source of the
0.5–0.8 / 0.03–0.06 ranges above.
