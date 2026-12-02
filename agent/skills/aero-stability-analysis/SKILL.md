---
name: aero-stability-analysis
description: Select and validate native VSPAERO, drag, section/projection, propeller and stability analyses, bounded trim/studies, and evidence coupled flight dynamics.
version: 6.4.0
allowed-tools: []
---

# Aerodynamics and stability

Analyze a frozen snapshot with explicit flow, Sref/bref/cref and moment reference. Use engineering_math atmosphere for Mach/Reynolds. Use consistent units and a separate viscous buildup. Thin-only VLM uses GeomSet=-1 and ThinGeomSet=the existing lifting-only set.

vsp_analyze batches compatible modalities. Native flow axes are uniformly spaced. Reynolds recalculation shares the inviscid convergence history. Control angles need separate runs. Keep ParasiteDrag settings separate. BEM describes geometry only.

Check finite coefficients, effective inputs, coverage, references and every residual. Standard convergence requires log10(MaxResidual) <= -2 for every solve. Coarse output supports preliminary trends only. Reuse identical hash-bound evidence. Potential flow cannot demonstrate stall. Decompose induced, parasite and wave drag consistently. WaveDrag alone cannot establish transonic performance. PlanarSlice/Projection describe geometry.

Use vsp_analyze with analysis="vspaero_stability", stability_mode="6dof" for longitudinal, lateral and directional derivatives. Pitch/ac-center and adjoint modes supply different evidence. Dynamic modes require same-snapshot MassProps, trimmed native derivatives, CG equal to moment reference and consistent SI units.

vsp_trim selects the pitch group by zero-based control_group_index. Pass requested max_evaluations and max_log10_residual explicitly. Inherit frozen flight settings. When wake count is free, use 24 for trim to resolve deflected points. Native trim needs one group and case; otherwise use bounded trim. Judge final CL/CMy errors. Keep failed evidence and avoid identical reruns.

Use separate calls for WaveDrag (inputs.Mach={type:"double",values:[Mach]}) and each export_format. BladeElement uses inputs.PropID={type:"string",values:[prop_id]}; read the returned BEM product receipt.

For hover/OEI use engineering_math(action="hover_power") with the installed rotor count and each rotor's diameter. Report all three power levels from each receipt.

References: vspaero-audit.md, airfoils-and-drag.md, trim-and-signs.md, dynamic-modes.md, recipes.md.
