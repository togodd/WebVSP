# Dynamic Modes

## Inputs

Rigid-body mode calculation needs:

- Native or sourced mass.
- Center of gravity.
- Inertia tensor.
- Aerodynamic moment reference.
- Converged force and moment derivatives.
- Consistent units and axis conventions.

If mass and aerodynamic references differ, do not combine them without an explicit transfer.

## Evidence

Use one frozen snapshot for mass properties and stability derivatives. Check that the aircraft is trimmed before using the mode linearization. Preserve the full eigenvalue result, including unstable modes.

## Interpretation

Name the expected longitudinal and lateral-directional modes only when the state ordering and derivative units are known. A negative real part indicates decay; a positive real part indicates growth. Oscillatory frequency and damping must be reported with units.

These rigid-body modes exclude aeroelasticity, flight-control laws, actuator dynamics, and structural flexibility unless separately modeled.
