# OpenVSP Parameter Semantics

## Parameter Roles

Classify every parameter before writing it:

- Driver: an active input that controls geometry.
- Derived: recomputed from active drivers.
- Aggregate: reports the whole geometry and may rescale it when written.

Read the current value and active driver selection. A value that changes after an unrelated update is derived.

## Wing Stations

A wing surface contains ordered stations. Station zero is the root airfoil and ghost-panel source. Panel `i` spans station `i-1` to station `i`.

Common station families:

- `XSec`: planform and placement fields such as `Span`, `Root_Chord`, `Tip_Chord`, `Taper`, `Sweep`, `Dihedral`, and `Twist`.
- `XSecCurve`: airfoil or section-curve fields such as `Camber`, `CamberLoc`, `ThickChord`, and trailing-edge closure.
- `XForm`: geometry placement and rotation.
- `Sym`: planar symmetry.

In declarative tool selectors, do not pass a scoped group such as `XSec_2` as a parameter family. Use the family `XSec` plus an explicit section address.

## Native Python Discovery

Prefer `vsp_inspect(action='candidate', candidate_ref=..., geometry_id=...,
include=['parameters'], parameter_names=[...])` for bounded readback. In a coordinated
Python edit, `vk.find_parms(geom_id, 'Span')` returns native IDs, family `group`,
scoped `display_group` (such as `XSec_1`), active flag and value.
Use `vsp.GetParmName(pid)`, `GetParmDisplayGroupName(pid)` and `GetParmVal(pid)`
when additional metadata is needed. Do not infer station scope from family alone.
`vsp.GetXSecParmIDs(xsec_id)` lists curve parameters; `GetXSecParm(xsec_id,name)`
resolves section parameters first, then curve parameters. Wing planform fields
Span/Area/Root_Chord belong to XSec, while camber/thickness belong to XSecCurve.
Fuselage `XLocPercent` is not a wing planform parameter. Never guess a missing API.

## Existing Wing Span and Area

For an explicitly requested whole-wing proportional span/area rescale, use the
native aggregate setters. They update each panel's complete driver state:

```python
baseline_span = vsp.GetParmVal(gid, 'TotalProjectedSpan', 'WingGeom')
baseline_area = vsp.GetParmVal(gid, 'TotalArea', 'WingGeom')
vsp.SetParmValUpdate(gid, 'TotalProjectedSpan', 'WingGeom', target_projected_span)
current_area = vsp.GetParmVal(gid, 'TotalArea', 'WingGeom')
current_chord = vsp.GetParmVal(gid, 'TotalChord', 'WingGeom')
vsp.SetParmValUpdate(gid, 'TotalChord', 'WingGeom', current_chord * target_area / current_area)
vsp.Update()
```

Do not batch raw Span/Root_Chord/Tip_Chord writes across multiple panels and call
Update only once: only the active section and its neighbors are reconciled;
other panels can retain stale derived quantities and change when reopened.
For local panel edits, update and verify each native panel before proceeding.
For a whole-wing rescale, preserve XForm, dihedral, twist, symmetry, protected
geometry and analysis settings. Verify actual TotalProjectedSpan/TotalArea,
then save/reopen the candidate before claiming it meets the constraints.
Use `vsp.GetSetFlag(gid, index)` for set membership; `GetGeomSet` accepts a name or integer index.
Read `vk.find_parms(gid, keyword)` once per needed keyword; pass a whole keyword
string, not its individual characters. Avoid printing entire parameter lists.

## Fuselage

`Length` is a geometry-level design parameter. Station location is normalized along length. Ellipse width and height scale with the fuselage length. A point station has no ellipse or airfoil parameters.

Whole-wing `TotalArea`, `TotalSpan`, `TotalChord`, and `TotalAR` are aggregates. Read them to verify a design; write them only when a whole-wing rescale is intended.

## VSPAERO Settings

Reference values (`Sref`, `bref`, `cref`), moment reference (`Xcg`, `Ycg`, `Zcg`), and flight conditions (`Vinf`, `MachStart`, `Rho`, `BetaStart`, `ReCref`) are separate inputs. Coefficients are comparable only when the reference values match.

## Write Diagnostics

When a write does not read back:

1. Re-read the parameter and its active driver.
2. Read the neighboring planform or shape fields that can recompute it.
3. Change the actual driver.
4. Re-read the target and aggregate dimensions.

Do not store native IDs across topology changes without validation.
