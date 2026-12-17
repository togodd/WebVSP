"""High-level native OpenVSP helpers shared by the console, isolated Worker, and Native Sidecar.

Thin stable facade re-exporting cohesive submodules (core, airfoil, geometry,
aero, inspect, components, configuration, studies). Every write is followed by
native readback verification.
"""
from __future__ import annotations

import inspect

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
    apply_airfoil_preset,
    set_airfoil,
)
from vspkit_airfoil_presets import (  # noqa: F401
    AIRFOIL_PRESETS,
    get_airfoil_preset,
    list_airfoil_presets,
)
from vspkit_assemblies import (  # noqa: F401
    add_packaging_bay,
    add_prop_unit,
    add_tail_assembly,
    finalize_aircraft,
)
from vspkit_bodies import add_strut_between  # noqa: F401
from vspkit_catalog import (  # noqa: F401
    COMPONENT_CATALOG,
    add_belly_fairing,
    add_bemt_prop,
    add_canopy,
    add_human_crew,
    add_landing_gear,
    add_s_duct_inlet,
    add_standard_payload,
    add_turbofan_nacelle_pylon,
    add_winglet,
    get_component,
    insert_component,
    insert_vsp3_component,
    list_components,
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
    add_skin_spine,
    add_stack_preset,
    add_subsurface,
    attach_to_surface,
    audit_geometry,
    convert_xsec_to_edit,
    fuselage_stations,
    geometry_readback,
    planar_slices,
    pose_joint,
    set_negative_volume,
    set_xsec_skinning,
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
from vspkit_core import (  # noqa: F401
    _api,
    _batch_active,
    _geom_type,
    _geometry_copies,
    _get,
    _get_many,
    _new_geometry,
    _parm,
    _parse_symmetry,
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
from vspkit_core import (
    _openvsp as vsp,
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
    set_airfoil_modifiers,
    set_mass_props,
    set_wing_area,
    set_wing_incidence,
    translate_geometry,
)
from vspkit_inspect import (  # noqa: F401
    api_hint,
    find_parms,
    inspect_model,
    model_summary,
)
from vspkit_studies import study, trim  # noqa: F401

_VSPKIT_MODULES = frozenset({
    'vspkit',
    'vspkit_core',
    'vspkit_airfoil',
    'vspkit_airfoil_coords',
    'vspkit_airfoil_presets',
    'vspkit_catalog',
    'vspkit_geometry',
    'vspkit_bodies',
    'vspkit_aero',
    'vspkit_inspect',
    'vspkit_components',
    'vspkit_configuration',
    'vspkit_studies',
    'vspkit_assemblies',
})


def find_api(keyword=""):
    text = str(keyword).lower()
    native = {name for name in dir(vsp) if not name.startswith("_") and text in name.lower()}
    helpers = {
        'vk.' + name for name, value in globals().items()
        if callable(value) and not name.startswith('_')
        and getattr(value, '__module__', '') in _VSPKIT_MODULES and text in name.lower()
    }
    return sorted(native | helpers)


def help(name=None):
    """Return actual helper signatures; use the modeling skill for worked examples."""
    functions = {
        key: value for key, value in globals().items()
        if callable(value) and not key.startswith('_')
        and getattr(value, '__module__', '') in _VSPKIT_MODULES and key != 'help'
    }
    if name is not None:
        key = str(name).removeprefix('vk.')
        if key not in functions:
            raise ValueError('Unknown helper; available: ' + ', '.join(sorted(functions)))
        value = functions[key]
        return {'signature': 'vk.' + key + str(inspect.signature(value)), 'description': inspect.getdoc(value)}
    return {
        'usage': 'Call vk.help("name") for one signature. Use the openvsp-native-modeling skill for component assembly patterns.',
        'helpers': sorted(functions),
        'count': len(functions),
    }
