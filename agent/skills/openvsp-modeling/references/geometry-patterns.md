# Geometry Patterns

## Conventional Aircraft

Build a main wing, fuselage, horizontal tail, and vertical tail. Place surfaces from declared lever arms and quarter-chord estimates. Use no planar symmetry on a centerline vertical tail. Add a real elevator and verify its group and gains.

## Flying Wing and BWB

Use multiple wing panels when the centerbody and outer wing have different chords or sweep. Apply washout at native stations. Reflex requires source coordinates or CST data; a standard symmetric section is not reflex.

Create elevons with one native control surface and separate pitch and roll groups. Verify physical deflection limits after mixing.

## Canard and Twin Boom

Keep canard and main-wing lift sharing explicit. Place booms as independent bodies unless parenting is verified. Use mirrored vertical tails with explicit yaw-group sharing when requested.

## eVTOL

Represent lift rotors and cruise propellers as native `PROP` geometry. Prescribe RPM, thrust coefficient, and power coefficient only as a declared actuator-disk assumption. Use BladeElement only with real blade data or a sourced model.

## Topology Checks

After every build or topology edit, verify:

- Geometry count and type.
- Parent-child hierarchy.
- Planar or rotational symmetry count.
- Actual span, area, chord, length, and location.
- Airfoil shape and station.
- Control group count, gains, and summed deflection.

Geometry readback proves topology, not aerodynamic performance.
