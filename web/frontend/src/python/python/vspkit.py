"""High-level native OpenVSP helpers shared by the console, isolated Worker, and Native Sidecar.

Thin stable facade re-exporting cohesive submodules (core, airfoil, geometry,
aero, inspect, components, configuration, studies). Every write is followed by
native readback verification.
"""
from __future__ import annotations

import openvsp as vsp  # noqa: F401

from vspkit_core import (  # noqa: F401
    _api,
    _batch_active,
    _geometry_copies,
    _get,
    _get_many,
    _new_geometry,
    _parm,
    _section,
    _set,
    _set_many,
    _symmetry_mask,
    _unwrap_geom_id,
    _vspaero_settings_id,
    _write_parm,
    _write_parms_many,
    batch,
)
from vspkit_airfoil import (  # noqa: F401
    _AIRFOIL_PARAMETER_NAMES,
    AirfoilCoordinates,
    _airfoil_station_indices,
    _bounded_coordinates,
    _collapse_consecutive_duplicates,
    _normalized_airfoil_sides,
    _selected_airfoil_stations,
    _shape_name,
    _xyz_rows,
    airfoil_profile,
    set_airfoil,
)
from vspkit_geometry import (  # noqa: F401
    _WING_PANEL_PARAMETER_NAMES,
    _bbox_readback,
    _descendants,
    _direct_children,
    _fuselage_sections,
    _wing_panel_parameters,
    _xform_readback,
    add_boom,
    add_fuselage,
    add_pod,
    add_prop,
    add_wing,
    add_wing_panels,
    configure_actuator_disk,
    set_mass_props,
    translate_geometry,
)
from vspkit_aero import (  # noqa: F401
    _VSPAERO_ALIASES,
    _VSPAERO_BY_NORMALIZED,
    _VSPAERO_SETTINGS,
    _classify_vspaero_geometry_types,
    _reserve_vspaero_set,
    add_control_surface,
    configure_vspaero,
    geometry_set,
    set_control_deflections,
    vspaero_settings,
)
from vspkit_inspect import (  # noqa: F401
    api_hint,
    find_api,
    find_parms,
    help,
    model_summary,
)
from vspkit_components import (  # noqa: F401
    add_conformal,
    add_conformal_bay,
    add_duct,
    add_ducted_rotor,
    add_flow_duct,
    add_hinge,
    add_joint,
    add_loft_body,
    add_multi_wing,
    audit_geometry,
    geometry_readback,
    planar_slices,
    pose_joint,
)
from vspkit_configuration import (  # noqa: F401
    add_adv_link,
    add_mode,
    add_var_preset,
    adv_links,
    apply_var_preset,
    bind_vspaero_mode,
    modes,
    read_des,
    var_presets,
    write_des,
)
from vspkit_studies import study, trim  # noqa: F401
