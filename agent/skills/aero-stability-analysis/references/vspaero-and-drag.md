# VSPAERO Audit, Drag Decomposition, and Evidence Fidelity

## Required Binding & Geometry Sets

A usable native result must bind to the intended frozen snapshot. Record:
- Snapshot SHA-256, analysis mode, and solver version.
- Geometry and thin-geometry sets (`0 = SET_ALL`, `1 = SET_SHOWN`, `-1 = NONE`, user sets `>= 3`).
- `Sref`, `bref`, `cref`, and moment reference `(Xcg, Ycg, Zcg)`.
- Density, speed, Mach, beta, Reynolds number, and alpha grid.
- Solver launches, convergence grade, and product hashes.

Prefer `vk.configure_vspaero(mode='vlm')` for wing/body concepts: only WING (and active PROP actuator disks) enter `ThinGeomSet`, while `GeomSet=-1` and `ParasiteDrag` handles viscous buildup. Use `mode='hybrid'` only when thick/thin coupling is explicitly required, or `mode='panel'` (`ThinGeomSet=-1`) for thick-only models (excluding `"Packaging"`). Coincident surfaces can produce singular or non-finite fields.

## Coverage & Physical Screening

- Check that the requested alpha range is present; a target `CL` outside the converged range is extrapolation.
- Reject or flag missing/non-finite coefficients, non-positive total drag, wrong-sign lift slope, unconverged residuals, or inconsistent spanwise/control counts.
- Report the shared convergence grade and exact `log10(MaxResidual)`. Exploratory results may guide trends but must be labeled exploratory.

## Airfoils, Reynolds Number, and Drag Components

- `Re = rho * V * c / mu` varies across root, tip, low-speed, and cruise conditions.
- A section code or coordinate file provides geometry, not viscous `CLmax`, transition, or stall order; use NeuralFoil via `run_python(runtime="engineering")` (`aerolib.airfoil(...)`) or sourced polars when those drive the conclusion. Custom coordinates must be ordered, closed, normalized, and read back; reflex requires a compatible camber line.
- Keep drag components distinct and never double-count:
  - **Parasite drag**: wetted-area + form-factor buildup with explicit units (`LengthUnit=2, VelocityUnit=1, AltLengthUnit=1, FreestreamPropChoice=0` for SI).
  - **Induced drag**: from converged VSPAERO polar or declared lifting-line relation.
  - **Wave drag**: supersonic area-rule screening (`Mach > 1`) with matching `Sref`.
- Potential flow does not establish viscous stall; WaveDrag does not prove transonic drag rise, shock stability, or buffet margins.

## Candidate Comparison & Evidence Fidelity

Use identical reference tuple (`Sref`, `bref`, `cref`, `Xcg`, `Ycg`, `Zcg`), flow, alpha grid, and geometry-set policy across candidates. Keep `vsp_analyze` native receipts separate from screening calculations and preserve failed/superseded artifacts for auditability.
