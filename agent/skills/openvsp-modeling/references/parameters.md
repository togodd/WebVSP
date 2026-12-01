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

Do not pass a scoped group such as `XSec_2` as a parameter family. Use the family `XSec` plus an explicit section address.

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
