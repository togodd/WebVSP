# Airfoils and Drag

## Reynolds Number

Use `Re = rho * V * c / mu` at the relevant chord and condition. Root, tip, low-speed, and cruise cases may differ materially.

## Airfoil Evidence

A section code or coordinate file provides geometry. It does not by itself provide CLmax, drag, transition, or stall behavior. Use measured or sourced polars when those values drive the conclusion.

Custom coordinates must be ordered, closed, normalized, and read back from the native model. Reflex requires a compatible camber line, not a thickness modification.

## Drag Components

- Parasite drag: wetted-area and form-factor buildup with explicit units.
- Induced drag: from a polar or a declared lifting-line relation.
- Wave drag: supersonic area-rule screening with a matching reference area.
- Total drag: use only when its decomposition is known.

Do not add the same induced or wave component twice.

## Stall and Compressibility

VSPAERO and similar potential-flow methods do not establish viscous CLmax or stall order. WaveDrag does not prove transonic drag-rise, shock stability, or buffet margins. Use higher-fidelity or sourced evidence for those claims.
