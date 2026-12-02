---
name: aircraft-concept-design
description: Develop quantitative aircraft requirements, configuration tradeoffs, constraint envelopes and mission mass/energy closure. Use for new concepts or conflicting requirements across conventional, tailless, supersonic and eVTOL layouts.
version: 6.1.0
allowed-tools: []
---

# Aircraft concept design

Quantify required mass, payload, speed, range/endurance, altitude, stall, field length and propulsion. Label sourced values and explicit assumptions. Resolve contradictions with engineering_math and flight_mechanics before geometry; ask only about decisions that change feasibility.

Use flight_mechanics actions constraints and mission for W/S, T/W or shaft P/W envelopes, rotor hover/OEI/transition screening and mass/energy closure. Propulsion capability must be specified at the operating condition. Do not invent empty mass regressions, CLmax, efficiency or a validated polar. The priors action lists required provenance, not aircraft class defaults.

Choose configuration from constraints: conventional, canard, twin boom, tailless/BWB, supersonic or rotorcraft. No configuration label grants stability, trim or performance. Use a blank vsp_base for new concepts and a frozen live base for existing models. Keep geometry, mass and aerodynamic evidence separate until they share a frozen snapshot and explicit units.

Load a configuration reference only when its constraints matter. Build once, inspect native dimensions/topology, analyze only the claims requested, then deliver verified artifacts. Track durable stages for multistep tasks; reuse evidence across turns.

## Executable recipes

Use these shapes as starting points; replace placeholders with inspected IDs and your own sourced values.

Recipe: flight_mechanics(action="constraints")
```json
{
  "action": "constraints",
  "mass_kg": 2.5,
  "altitude_m": 500,
  "cruise_speed_mps": 25,
  "stall_speed_mps": 9,
  "cl_max": 1.25,
  "cd0": 0.028,
  "aspect_ratio": 8,
  "oswald_efficiency": 0.8,
  "propeller_efficiency": 0.75,
  "available_power_weight_w_n": 0.09,
  "wing_loadings_n_m2": [80, 120, 160, 200]
}
```

Recipe: flight_mechanics(action="mission")
```json
{
  "action": "mission",
  "aircraft_class": "small electric UAV",
  "initial_mtow_kg": 2.5,
  "payload_kg": 0.5,
  "empty_mass_kg": 1.0,
  "propulsion": {
    "motor": {
      "kind": "electric",
      "efficiency": 0.85,
      "propeller_efficiency": 0.75,
      "rated_power_w": 300,
      "density_lapse_exponent": 1.0,
      "mach_lapse_coefficient": 0.0,
      "source": "explicit design assumption"
    }
  },
  "segments": [
    {
      "name": "cruise",
      "mode": "wing",
      "duration_s": 1200,
      "altitude_m": 500,
      "propulsion_ref": "motor",
      "speed_mps": 22,
      "wing_area_m2": 0.75,
      "cd0": 0.03,
      "induced_k": 0.05,
      "source": "explicit parabolic polar"
    }
  ],
  "battery_specific_energy_wh_kg": 200,
  "battery_usable_fraction": 0.85,
  "reserve_fraction": 0.2,
  "maximum_mtow_kg": 3.0,
  "empty_mass_source": "explicit empty-mass budget"
}
```

Recipe: vsp_base(action="blank")
```json
{"action": "blank", "name": "concept"}
```

References: constraints.md, mission-closure.md, conventional.md, flying-wing-bwb.md, canard-twin-boom.md, supersonic.md, evtol-rotorcraft.md, existing-redesign.md.
