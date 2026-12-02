# VSPAERO Result Audit

## Required Binding

A usable result must bind to the intended frozen snapshot. Record:

- Snapshot SHA-256.
- Analysis mode and solver version.
- Geometry and thin-geometry sets.
- `Sref`, `bref`, `cref`, and moment reference.
- Density, speed, Mach, beta, Reynolds number, and alpha grid.
- Solver launches and product hashes.

If the snapshot or effective configuration does not match, the result is historical evidence, not evidence for the current candidate.

OpenVSP geometry set numbers are `0 = SET_ALL`, `1 = SET_SHOWN`, and `-1 = NONE`.
For concept wing/body models prefer `vk.configure_vspaero(mode='vlm')`: only
WING geometries enter the thin set; use ParasiteDrag separately for viscous buildup.
Do not put fuselages into a thin VLM set. Choose `mode='hybrid'` only for explicitly
required thick/thin coupling, or panel with `ThinGeomSet=-1` for thick-only models. Coincident surfaces can also produce
singular or non-finite solver fields. Diagnostic messages must retain both set numbers.

## Coverage

Check that the requested alpha range is present. A required lift coefficient outside the converged range is extrapolation. For stability, verify every requested point and the derivative units.

## Physical Screening

Reject or flag:

- Missing or non-finite coefficients.
- Non-positive total drag.
- Lift slope with the wrong sign for the stated configuration.
- Invalid cases or residuals outside the accepted grade.
- Spanwise or control data with inconsistent point counts.

## Grade

Report the shared convergence grade and exact residual. A result may be acceptable for trends while remaining unsuitable for a final design claim. State that boundary explicitly.
