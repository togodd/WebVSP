# eVTOL and Rotorcraft

## Geometry

Create native prop geometry for each lift and cruise rotor. Use explicit positions, diameters, blade counts, RPM, thrust coefficient, and power coefficient. Actuator-disk coefficients are assumptions, not measured maps.

## Analysis

Use BladeElement with real blade geometry and section data or a sourced model. Check prop-on and prop-off cases before claiming slipstream coupling.

## Mission

Define hover, transition, cruise, descent, and reserve segments. Use total active disk area and total installed shaft power. OEI screening must state the failed unit and remaining capability.

## Limits

Hover power does not prove transition controllability. Mission closure does not prove structural, thermal, acoustic, or certification margins.
