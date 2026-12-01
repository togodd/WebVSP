# Constraint Methods

## Fixed-Wing Screen

Use a common weight fraction and wing-loading grid for each operating point.

- Stall limit: `W/S <= 0.5 * rho * Vstall^2 * CLmax`.
- Level-flight thrust loading: `T/W = q * CD0 / (W/S) + k * (W/S) / q`.
- Induced-factor form: `k = 1 / (pi * e * AR)`.
- Turn adds `n^2` to the induced term.
- Small-angle climb adds `ROC / V` to the required thrust loading.
- Propeller shaft power: `Pshaft = T * V / eta_p`.
- Electrical input power: `Pelec = Pshaft / eta_system`.

The minimum area from the stall bound is `W / (W/S)_max`. This is a constraint result, not a selected design. Check that every candidate wing loading has a physically achievable lift coefficient.

## Operating Points

Use one row per altitude, weight fraction, speed, and configuration. Keep `T/W0` or `P/W0` normalized to the same initial weight. Installed thrust or power may lapse with density, Mach, temperature, or battery voltage only when a declared model supports it.

Do not compare a sea-level static rating with an altitude cruise requirement without a lapse assumption.

## Takeoff and Landing

A simple ground-roll screen may use average acceleration, rolling friction, liftoff speed factor, and an average speed fraction. It does not include obstacle clearance, wind, runway contamination, braking, thrust reverse, or certification margins.

## Rotor and Transition

- Hover ideal induced power scales with `T^(3/2) / sqrt(2 * rho * A)` and is divided by figure of merit.
- OEI screening removes the failed rotor contribution and checks the remaining active disk area and installed power.
- Transition screening uses an explicit wing-lift fraction, speed, and shaft power.

Report the screening assumptions. A transition point that closes a steady power balance is not proof that the transition is controllable.
