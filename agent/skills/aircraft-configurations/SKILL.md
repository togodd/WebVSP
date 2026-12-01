---
name: aircraft-configurations
description: Select generic layout constraints and native modeling patterns for conventional, flying-wing, BWB, canard, twin-boom, supersonic, eVTOL, and existing-model redesign tasks. Use after requirements are clear and before detailed geometry.
version: 5.0.0
allowed-tools: []
---

# Aircraft Configurations

## Selection

Choose a layout only after mission, payload, speed, field, propulsion, and control requirements are explicit. Configuration names do not supply hidden aerodynamic or mass coefficients.

## Conventional Layout

Use a main wing, fuselage, horizontal tail, and vertical tail when the control and stability concept requires them. Verify tail arms and surface areas from native geometry. A real elevator trim result is stronger than a tail-volume estimate.

## Flying Wing and BWB

Use multiple wing panels for a blended centerbody. Define washout and control surfaces at native stations. Reflex requires a compatible camber line from coordinates or CST data. Do not infer yaw stability from sweep alone.

## Canard and Twin Boom

Define canard lift sharing, stall sequencing assumptions, and main-wing interaction. Place booms as independent or parented bodies only when the hierarchy is verified. Mirrored vertical tails need explicit yaw-group sharing.

## Supersonic

Use thin or biconvex sections only where the thickness and wave-drag assumptions match. Check area distribution, reference area, and Mach range. Wave drag is not a substitute for transonic drag-rise or viscous heating analysis.

## eVTOL and Rotorcraft

Use real `PROP` geometry for lift and cruise rotors. Separate hover, transition, cruise, and OEI screens. Prescribe actuator-disk coefficients only as explicit assumptions. Mission closure and control transition are separate evidence.

## Existing Model Redesign

Freeze the source, preserve units, inspect exact IDs and drivers, and compare at common references and flow conditions. Save a new candidate unless overwrite is explicitly approved.

## References

Load only the needed layout reference:

- `conventional.md`
- `flying-wing-bwb.md`
- `canard-twin-boom.md`
- `supersonic.md`
- `evtol-rotorcraft.md`
- `existing-redesign.md`
