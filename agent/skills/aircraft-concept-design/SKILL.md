---
name: aircraft-concept-design
description: Develop quantitative aircraft requirements, configuration tradeoffs, constraint envelopes and mission mass/energy closure. Use for new concepts or conflicting requirements across conventional, tailless, supersonic and eVTOL layouts.
version: 6.2.0
allowed-tools: []
---

# Aircraft concept design

Quantify required mass, payload, speed, range/endurance, altitude, stall, field length and propulsion. Label sourced values and explicit assumptions. Resolve contradictions with engineering_math and flight_mechanics before geometry; ask only about decisions that change feasibility.

Use flight_mechanics actions constraints and mission for W/S, T/W or shaft P/W envelopes, rotor hover/OEI/transition screening and mass/energy closure. Propulsion capability must be specified at the operating condition. Do not invent empty mass regressions, CLmax, efficiency or a validated polar. Call priors with only action. For mission, provide initial/maximum MTOW, payload, sourced empty mass, propulsion groups and segments. Use a declared propulsion_ref per segment. See recipes.md for complete inputs.

Choose configuration from constraints: conventional, canard, twin boom, tailless/BWB, supersonic or rotorcraft. No configuration label grants stability, trim or performance. Use a blank vsp_base for new concepts and a frozen live base for existing models. Keep geometry, mass and aerodynamic evidence separate until they share a frozen snapshot and explicit units.

Load a configuration reference only when its constraints matter. Build once, inspect native dimensions/topology, analyze only the claims requested, then deliver verified artifacts. Track durable stages for multistep tasks; reuse evidence across turns.


References: constraints.md, mission-closure.md, conventional.md, flying-wing-bwb.md, canard-twin-boom.md, supersonic.md, evtol-rotorcraft.md, existing-redesign.md, recipes.md.
