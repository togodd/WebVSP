# Sizing Constraints and Mission Closure

## Fixed-Wing Constraint Screening

Use a common weight fraction and wing-loading grid for each operating point:
- Stall limit: `W/S <= 0.5 * rho * Vstall^2 * CLmax` (`S_min = W / (W/S)_max`).
- Level-flight thrust loading: `T/W = q * CD0 / (W/S) + k * (W/S) / q`, with `k = 1 / (pi * e * AR)`.
- Sustained turn adds `n^2` to the induced term; small-angle climb adds `ROC / V`.
- Propeller shaft power: `P_shaft = T * V / eta_p`; electrical input power: `P_elec = P_shaft / eta_system`.
- Normalize `T/W0` or `P/W0` to the same initial weight; never compare a sea-level static rating with an altitude cruise requirement without an explicit lapse model.
- Simple ground-roll takeoff/landing screens exclude obstacle clearance, wind, braking, thrust reverse, and certification margins unless modeled explicitly.

## Rotor, Hover, and Transition Screening

- Ideal hover induced power scales as `T^(3/2) / sqrt(2 * rho * A)` divided by figure of merit `FM` (and shroud factor for ducted fans).
- OEI screening removes the failed rotor contribution and checks remaining active disk area and installed power.
- Steady transition power balance does not by itself prove transition controllability.

## Mission Mass & Energy Closure

Build explicit mission segments (`climb`, `cruise`, `loiter`, `dash`, `hover`, `transition`, `descent`, `reserve`) with declared altitude, speed, duration, reserve fraction, propulsion/battery specific energy or TSFC/BSFC, and payload drops.
- Use `run_python(runtime="engineering")` with `aerolib.screen(...)` / `aerolib.tradeoff(...)` / `aerolib.performance(...)` / `aerolib.buildup(...)` rather than ad-hoc arithmetic.
- Always state the governing constraints, margin (Wh or kg), and most sensitive assumption. If closure fails, show the exact gap and which design variable must change — never silently relax a hard requirement.

```python
import aerolib as al
perf = al.performance(
    aircraft_class="ga", propulsion_type="fuel", engine_type="piston",
    mtow_kg=1150.0, sref_m2=16.2, aspect_ratio=7.4, cd0=0.028,
    cruise_altitude_m=3000, v_cruise_m_s=75.0,
)
print(perf["status"], perf.get("payload_range"), perf.get("climb_ceiling"))
```
