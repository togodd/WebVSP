---
name: aero-stability-analysis
description: Select and validate native VSPAERO, drag, section/projection, propeller and stability analyses, bounded trim/studies, and evidence coupled flight dynamics.
version: 6.3.0
allowed-tools: []
---

# Aerodynamics and stability

Analyze a frozen snapshot with explicit flow, Sref/bref/cref and moment reference. Use engineering_math atmosphere to derive Mach/Reynolds from speed and altitude; native units still require consistent conversion. For concept wing/body models, use a declared potential flow model and a separate viscous buildup. VLM thin sets must exclude bodies; hybrid requires intentional thick/thin coupling.

vsp_analyze batches compatible modalities. Alpha/Beta/Mach/Reynolds use native multidimensional sweeps; axes are uniformly spaced and coverage is checked. Reynolds force recalculation shares the inviscid convergence history. Control angle cases need separate runs. Keep incompatible ParasiteDrag settings separate. BladeElement BEM export represents the configured propeller, not independently verified efficiency.

Require finite coefficients, effective native inputs, complete requested coverage, reference readback and complete residuals. Standard verified convergence requires log10(MaxResidual) <= -2 for every native flow solve; coarse output supports preliminary trends only. A zero exit is insufficient. Reuse identical hash-bound evidence; changed wake/settings require the requested solve. Potential flow cannot demonstrate viscous stall. ParasiteDrag, induced drag and WaveDrag must use a consistent decomposition; WaveDrag alone cannot establish transonic behavior. PlanarSlice/Projection describe native geometry, not validated performance.

Static stability, trim and dynamic stability are separate. Prefer native stability derivatives; pitch/ac-center and adjoint modes have different evidence from full 6DOF and cannot supply missing derivatives. Dynamic modes require same-snapshot MassProps, trimmed native derivatives, actual CG equal to moment reference and consistent SI interpretation.

vsp_trim checks alpha/control bounds, residuals and the final candidate. Native trim has one control group/single case limitations and unbounded internal Newton updates; independently solve its proposed final point. Use the bounded fallback when unsupported or outside bounds. Never claim trim from an iteration line whose coefficients belong to the previous point. vsp_study handles bounded parameter exploration/targets; a selected sample is not a global optimum.


References: vspaero-audit.md, airfoils-and-drag.md, trim-and-signs.md, dynamic-modes.md, recipes.md.
