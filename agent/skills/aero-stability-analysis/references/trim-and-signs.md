# Trim and Sign Conventions

## Pitch Moment

At a fixed reference CG, a positive `CMy` is nose-up in the OpenVSP aft-positive x convention. If the reference CG moves, the moment changes by the lift increment times the CG shift.

Do not describe a positive zero-lift moment as nose-down. Do not describe positive `CMy_alpha` as statically stable.

## Static Margin

For a local linear fit:

- `CL_alpha = dCL/dalpha`.
- `CMy_alpha = dCMy/dalpha`.
- Static margin in reference-chord units is `-CMy_alpha / CL_alpha`.
- Positive margin places the neutral point aft of the reference CG.

Use the same alpha interval and converged samples for both derivatives. State derivative units.

## Trim Solve

A two-variable trim solve targets required CL and zero CMy by changing alpha and one control deflection. Check:

- Both residuals are within tolerance.
- The control is active and belongs to the intended group.
- The solution remains inside physical bounds.
- The Jacobian is finite and not singular.
- The final candidate readback matches the reported deflection.

If the solver returns a best point without convergence, report the residual and next action. Do not label it trimmed.
