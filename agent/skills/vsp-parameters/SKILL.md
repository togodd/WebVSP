---
name: vsp-parameters
description: Use to read or change exact OpenVSP parameters on an open model or isolated candidate. Covers locating a wing panel, reading Sweep in degrees at its chord reference, and checking a targeted edit before saving a copy.
version: 3.0.0
allowed-tools: []
---

# OpenVSP parameter semantics

This method does not grant permission to edit. Do not infer metres from native length
values; a wing section's `Sweep` and `Sec_Sweep` are angles in **degrees**.

## Current model: read a wing panel, or edit it and save a copy

1. Use `vsp_inspect(action="live", arguments={...})` to locate the exact current geometry and obtain `model_ref` and its
   ID. Read `vsp_inspect(action="geometry", arguments={...})` with `include: ["sections"]`: `sections[].id` is the **surface**;
   `sections[].xsecs` contains the ordered station IDs. Station 0 is the root airfoil,
   not a panel. On the intended surface, `outer_section_id` locates its last real panel.
2. Use `section: {surface_index, section_index}` from that topology, or pass the
   opaque station `section_id`, not both. Request `include: ["parameters"]` and
   `parameter_names: ["Sweep", "Sweep_Location"]`. `Sweep` is the angle at its chord
   fraction (`0` leading edge, `1` trailing edge); `Sec_Sweep` is a different angle at
   `Sec_Sweep_Location`. If both requested fields are not read back, or the location
   is not 0, do not present the native `Sweep` as a verified leading-edge angle. For
   a read-only request stop here: do not freeze, build or try a write to see what happens.
   When `include: ["sections"]` returns a wing, use `section_semantics.panels`: station 0
   is the root airfoil, and panel `i` runs from station `i-1` to station `i`.
3. To change just this panel's leading-edge angle when its reference is 0, freeze the
   current model with `vsp_base(action="live", arguments={"model_ref": model_ref})` and use its **returned `base_ref`**
   in `vsp_design(action="create", arguments={...})`. A base snapshot is also valid input to
   `vsp_inspect(action="candidate", arguments={...})` and `vsp_compare(action="candidates", arguments={...})`; it is not a candidate and
   does not need to be rebuilt just to read it. Send one `set_parameter` operation on the chosen
   `section: {surface_index, section_index}`, `parameter: {name: "Sweep", group: "XSec"}`.
   Do not substitute whole-wing span or recompute a different parameter. Verify the
   candidate readback identifies this part and station and matches the expected previous
   and actual angles, with no later drift for that field.
4. For a requested copy, save that candidate with `workspace_io(action="save", arguments={...})` at the
   requested workspace-relative path, without applying it to the live model. The tool's
   verified receipt for that path is the delivery evidence, not the automatic archive,
   preview or same-tab filesystem. Do not overwrite an existing file without authorization.

## Every parameter is one of three things

1. **A driver** — an input you may set.
2. **Derived from the selected drivers** — recomputed immediately; writing it is
   overwritten, and the next read differs from what you asked for.
3. **An aggregate or output** — use for checking the result; some whole-wing aggregates
   also scale geometry if you set them. Do not use them as substitutes for a panel field.

The same name can change role. For driver-coupled fields confirm the selected drivers
where available; a generic `active` flag is not the driver selection.

## Wing sections (WING, per station)

A panel selects its planform drivers from `Aspect`, `Span`, `Area`, `Taper`,
`Avg_Chord`, `Root_Chord`, `Tip_Chord`, and `Sec_Sweep`. `Sweep`, `Sweep_Location`
and `Sec_Sweep_Location` are separate native fields, not part of that driver selection.
Unselected planform quantities can be recomputed from the selected drivers:

- Setting `Tip_Chord` while `Taper` or `Area` is selected does not stick — Taper/Area wins.
- Setting `Area` or `Aspect` does nothing unless that driver is selected.
- If you need a specific chord, select the chord driver first (or set the driving
  `Taper`/`Area` consistently), then read back.

Station 0 has a **ghost panel**: station 1's `Root_Chord` also writes station 0's
`Tip_Chord`. It is not a second independent panel. However station 0's root airfoil
is real: explicit `set_airfoil` at station 0 must stay there.

### Single-panel defaults and explicit station selection

A freshly created WING has one XSec surface and two stations (0 and 1), hence one real
panel (1). For that exact topology only, the candidate builder resolves unscoped panel
inputs such as `Taper`, `Sweep`, `Dihedral`, `Span`, `Root_Chord`, and `Tip_Chord` to
`section: {surface_index: 0, section_index: 1}` automatically. The receipt includes
`resolved_section` and `section_resolution: "single_wing_panel"` so this is visible.
Do not ask for `group: WingGeom` for those panel inputs: their native group is `XSec`.
`XSec_0` and `XSec_1` are station-scoped group names for two stations, not two different
parameter families. The tool does not infer a station on multi-panel wings; give the
section explicitly. A requested name that occurs on several stations is returned as every
match with `ambiguous_parameter_names`; do not silently keep the last one.

```json
{"kind": "set_parameter", "target": {"name": "Wing"},
 "section": {"surface_index": 0, "section_index": 1},
 "parameter": {"name": "Sweep", "group": "XSec"}, "value": 12}
```

Explicit sections normally take precedence. Some named panel inputs at wing surface 0,
station 0 redirect to station 1 and report `ghost_panel_redirect`; never choose station 0
for a physical panel. Shape and airfoil edits preserve the selected station. Driver coupling still applies:
if a correctly resolved value is recomputed, use the receipt's requested/effective values
and change the driving dimensions rather than repeating the same build.

Per-station placement and attitude: `X_Rel_Location`, `Y_Rel_Location`, `Z_Rel_Location`,
`X_Rel_Rotation`, `Y_Rel_Rotation`, `Z_Rel_Rotation`, `Twist`, `Dihedral`,
`Abs_Or_Relitive_flag`. The flag switches locations/rotations between absolute model
coordinates (`ABS`) and values relative to the parent or previous section (`REL`); the
number means different things in the two modes. Set the flag deliberately and re-read.

## Wing totals are not panel controls

`TotalSpan`, `TotalProjectedSpan`, `TotalChord`, `TotalArea`, and `TotalAR` describe the
whole wing. OpenVSP recomputes them from the sections, but explicitly setting span,
projected span, chord, or area can also **rescale multiple sections**. Use them only to
check a scoped edit unless the user wants that whole-wing change. Never set `TotalSpan`
when the user asks to change only one panel's `Sweep`.

## Section curves (airfoil-shaped stations)

On a station's cross-section curve: `CamberInputFlag`, `Camber`, `CamberLoc`,
`ThickChord`, plus trailing/leading-edge trim and close settings (`TE_Trim_*`,
`TE_Close_*`, `LE_Trim_*`, `LE_Close_*`). `Camber` and `CamberLoc` are *normalized*
fractions of chord (0–0.09 and 0.1–0.9 ranges by default), and `ThickChord` is a chord
fraction, so they do not change when the chord changes. A four-series airfoil sets these
same fields, so after applying one, read them back rather than assuming a code like
"NACA 2412" landed unchanged.

## Fuselage

`Length` under `Design`; each station has `XLocPercent` (0–1 along the fuselage) and, for
an ellipse section, `Ellipse_Width` / `Ellipse_Height`. Width/height scale with the same
fuselage `Length` driver, so resizing length moves every station's absolute station,
not its normalized X.

## VSPAERO settings

Reference and operating values are separate inputs, not derived from each other:
`Sref`, `bref`, `cref` normalize coefficients; `Xcg`, `Ycg`, `Zcg` are the moment
reference; `MachStart`, `ReCref`, `Vinf`, `Rho`, `BetaStart`, `WakeNumIter` describe the
case. `CL` and `CM` are reported against `Sref`/`bref`/`cref`, so comparing two candidates
with different reference values compares apples to oranges. Speed, Mach and Reynolds
number are three independent numbers: derive one from the others only with a stated
assumption, and list it as an assumption.

## Address parts by name, parameters by name + group

Identifiers must be checked against the current candidate. Some native IDs survive a file round trip,
but do not assume parameter/section IDs remain usable after topology edits. Prefer stable scoped names:

- part → `{"name": "Wing"}` (stable across builds);
- station → `surface_index` / `section_index` (stable indices);
- parameter → `{"name": "Root_Chord", "group": "XSec"}`, **not** `parameter_ref`.

If a call fails with "not found in the current model", do not retry the same id: re-inspect
the candidate or switch to the name-based form above.

## Which native group is which

`vsp_inspect(action="candidate", arguments={...})` reports two group fields: `group` is the station-scoped
native group (`XSec_0`, `XSec_1`, …) and `groupName` is the family (`XSec`). The write
schema wants the **family** plus an explicit `section`; do not copy a scoped
`group` such as `XSec_2` into `parameter.group` as if it were the family. When you write
a parameter, pass the native family:

| Parameter | Native group |
|---|---|
| `Taper`, `Sweep`, `Dihedral`, `Span`, `Root_Chord`, `Tip_Chord`, `Twist` | `XSec` (station) |
| `TotalSpan`, `TotalArea`, `TotalAR`, `Sweep` (wing-level driver) | `WingGeom` |
| `X_Rel_Location`, `Z_Rel_Rotation`, `Abs_Or_Relitive_flag` | `XForm` |
| `Sym_Planar_Flag` | `Sym` |
| `Length` (fuselage), `Diameter` | `Design` |
| `Ellipse_Width`, `Ellipse_Height`, `Camber`, `ThickChord` | `XSecCurve` |

`XSec_0` / `XSec_1` are not parameter families: they name stations. Use
`section: {surface_index, section_index}` instead.

## vsp_python recipe: change a section shape safely

OpenVSP does not raise when `ChangeXSecShape` fails; the parameters of the new shape simply
do not exist yet, and a later `SetParmVal` fails with "Can't Find Parm". Always
**change → Update → verify → then write**:

```python
import openvsp as vsp

def parm(owner, name, group, is_xsec=False):
    ids = vsp.GetXSecParmIDs(owner) if is_xsec else vsp.GetGeomParmIDs(owner)
    for pid in ids:
        if vsp.GetParmName(pid) == name and vsp.GetParmGroupName(pid) == group:
            return pid
    return None

def set_shape(surf, index, shape):
    """Change one station's curve type and report what actually happened."""
    xsec = vsp.GetXSec(surf, index)
    if vsp.GetXSecShape(xsec) != shape:
        vsp.ChangeXSecShape(surf, index, shape)
        vsp.Update()
        xsec = vsp.GetXSec(surf, index)
    return vsp.GetXSecShape(xsec) == shape, xsec

fid = vsp.AddGeom("FUSELAGE", "")
vsp.SetGeomName(fid, "Fuselage")
vsp.Update()
surf = vsp.GetXSecSurf(fid, 0)

# Geometry-level drivers first (Length lives on the geometry, not the section).
pid = parm(fid, "Length", "Design")
if pid:
    vsp.SetParmVal(pid, 1.40)

for i in range(vsp.GetNumXSec(surf)):
    xsec = vsp.GetXSec(surf, i)
    # Station as a fraction of length (XLocPercent is always 0…1).
    xp = parm(xsec, "XLocPercent", "XSec", True)
    if xp:
        vsp.SetParmVal(xp, [0.0, 0.10, 0.32, 0.62, 1.0][i])
    width = [0.0, 0.150, 0.160, 0.050, 0.0][i]
    if width <= 0:
        continue                      # a POINT station has no ellipse parameters
    ok, xsec = set_shape(surf, i, vsp.XS_ELLIPSE)
    if not ok:
        print(i, "shape change failed, skipped")
        continue
    for name, value in (("Ellipse_Width", width), ("Ellipse_Height", width * 1.1)):
        pid = parm(xsec, name, "XSecCurve", True)
        if pid:
            vsp.SetParmVal(pid, value)
        else:
            print(i, "missing", name)
vsp.Update()
print("Length", round(vsp.GetParmVal(fid, "Length", "Design"), 4))
```

Rules this encodes:

- `XLocPercent`, `Sweep`, `Root_Chord` live on the **section** (`XSec`); `Length`,
  `TotalSpan`, `X_Rel_Location` live on the **geometry**;
- after any shape change call `vsp.Update()` and re-read the section before writing;
- use `GetParmVal`/`SetParmVal` by name+group, not a stored `pid` from an earlier run;
- a POINT station legitimately has no ellipse/airfoil parameters — skip it instead of
  forcing a write.

## Probe budget

Two controlled writes per geometry family are enough to tell a driver from a derived value.
After that, stop guessing: read the names you need in one `vsp_inspect(action="candidate", arguments={...})`
call with `parameter_names` (up to 32, case-insensitive) and pick from what exists.
Twenty substring probes are a symptom of not reading the catalogue, not of a hard model.

## When a write does not read back

`xsecSetParm: Readback differs from requested value` normally means the parameter is
derived in the current driver selection, or a dependent value recomputed it. Do not retry
the same write and do not report a changed geometry. Instead:

1. Read the station's driver selection and the parameter's current value.
2. Read the neighbours that could drive it (`Taper`, `Area`, `Span`, `Root_Chord`,
   `Tip_Chord`).
3. Change the *driver* that actually determines the value, or select the driver you need.
4. Read back the parameter and the dependent `Total*` values. Only then state what changed.

A single controlled change plus a readback is the cheapest way to settle a semantic
question; saying "I am unsure which chord is in effect" while showing the readback is
better than asserting a value the model did not produce.
