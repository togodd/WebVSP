# Executable tool recipes

Use these shapes as starting points. Replace placeholder refs and IDs with values returned by the preceding call. Each JSON block is validated against the current tool contract.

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
  "wing_loadings_n_m2": [80, 120, 160, 200],
  "operating_points": [
    {"name": "cruise", "altitude_m": 500, "cruise_speed_mps": 25}
  ]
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
