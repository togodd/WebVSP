---
name: aircraft-sizing
description: Size and close fixed-wing, rotorcraft, or eVTOL concepts from explicit requirements, constraint screens, propulsion assumptions, and mission energy. Use before geometry or when mass, area, power, or feasibility is unresolved.
version: 5.0.0
allowed-tools: []
---

# Aircraft Sizing

## Inputs

Separate user requirements, assumptions, and verified evidence. Record mass in kg, force in N, power in W, speed as true airspeed, altitude as geometric altitude, and energy in J or Wh. Convert mass wing loading to force per area before comparing it with a force-based loading.

Do not invent aircraft-class priors. Empty-mass fraction, aerodynamic coefficients, propulsive efficiency, specific energy, BSFC, TSFC, reserve, and installed capability need a source or explicit assumption.

## Constraint Screen

Use `aircraft_sizing(action="constraints", ...)` for a common wing-loading grid. Check stall, cruise, climb, turn, takeoff, hover, transition, and OEI only when required inputs exist. State the governing constraint and the altitude and speed where installed capability is available.

Use `atmosphere` for ISA properties and `calculate` for compact cross-checks. Do not replace a closed constraint set with one rule of thumb.

## Mass and Energy Closure

Use `aircraft_sizing(action="mission", ...)` for multi-segment MTOW iteration. Each propulsion group must define efficiency, lapse, rated capability, and fuel or energy consumption. Wing segments need a consistent polar or bound native evidence. Hover and prescribed transition segments need explicit power.

Keep empty mass, payload, energy storage, reserve, and fuel burn distinct. A failed MTOW closure means that the stated assumption set does not close, not that the mission is impossible.

## Rotor and eVTOL Screening

Use active disk area, rotor count, figure of merit, installed shaft power, and OEI power factor explicitly. Hover and OEI checks are steady screening methods. They do not prove transition controllability, failure handling, structural integrity, or certification margins.

## Delivery

Return binding constraints, closure mass, required power or thrust, reserve, unresolved assumptions, and sensitivity to the dominant uncertainty. Keep native values separate from estimates.

## References

- `constraints.md`: formulas, feasible-domain checks, and multi-point interpretation.
- `mission-closure.md`: mission mass, energy, propulsion, and evidence binding.
