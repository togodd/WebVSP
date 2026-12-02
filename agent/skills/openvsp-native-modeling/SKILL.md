---
name: openvsp-native-modeling
description: Construct and modify native OpenVSP geometry, wing drivers, airfoils, sets, control groups, mass and solver settings. Use for exact candidate modeling or existing aircraft redesign.
version: 6.4.0
allowed-tools: []
---

# Native OpenVSP modeling

Use vsp_inspect for batched native reads and vsp_design for focused edits. Before a new multi-component build read vk.help() for chosen constructors, controls and mass helpers, then use one coordinated vsp_python call. vk.add_* returns a dict: pass result['geom_id'] onwards. Tails are native WING geometries. Only .vsp3 state survives isolated calls; create and consume temporary files together.

Discover IDs/groups with GetGeomParmIDs or vk.find_parms. Station 0 is the root airfoil/source; panel i spans stations i-1 to i. Planform fields use XSec plus station, curves XSecCurve. Read active flags/drivers first. set_driver_group selects three independent native drivers. rescale_wing preserves TotalProjectedSpan/TotalArea by updating native TotalChord after span. Save/reopen to verify coupled dimensions.

Use typed native airfoil profiles or vk.set_airfoil. ReadFileAirfoil parses Selig/Lednicer files; do not replace native parsers or NACA generators. Use sourced coordinates/CST for otherwise unsupported reflex profiles. Modified five digit changes thickness, not reflex.

Preserve hierarchy, symmetry, transforms, twist/dihedral, protected parts and named sets. GetGeomSet accepts name/index. Native dimensions are primary; mesh bounds have tessellation error. Use real subsurfaces/control groups. An XZ mirrored wing uses pitch gains [+1,-1], roll [+1,+1]; verify physical mixing. Prescribed actuator-disk RPM/CT/CP do not predict a propeller map. FEA/interference analyses require configured structures/check cases.

Declare model length/mass units. vk.set_mass_props CG is geometry-local, including rotation. A requested inertia needs all six named components; omit unrequested inertia. comp_mass stored mode requires stored mass units; effective_solid requires density per geometry. Readback must match intended values; inspect native clamping/driver recomputation once instead of blind retries.


References: parameters.md, geometry-patterns.md, recipes.md.
