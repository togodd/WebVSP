"""Native VSPAERO setup, geometry set management, and control-surface helpers."""
from __future__ import annotations

import math
import re

from vspkit_core import (
    _api,
    _batch_active,
    _parm,
    _unwrap_geom_id,
    _vspaero_settings_id,
    _write_parm,
    _write_parms_many,
    vsp,
)

_VSPAERO_SETTINGS = (
    'Sref', 'bref', 'cref', 'Xcg', 'Ycg', 'Zcg', 'Vinf',
    'MachStart', 'BetaStart', 'ReCref', 'Rho', 'RefFlag', 'WakeNumIter',
    'm_FreezeWakeAtIteration', 'GeomSet', 'ThinGeomSet',
    'm_PropBladesMode', 'GroundEffectToggle', 'GroundEffect',
    'StallModel', 'Clo2D', 'CLMax2D', 'HoverRampFlag', 'HoverRamp',
    'ManualVrefFlag', 'Vref', 'Machref', 'FixedWakeFlag', 'Symmetry',
    'AutoTimeStepFlag', 'AutoTimeNumRevs', 'NumTimeSteps',
    'StartAveragingTimeStep', 'TimeStepSize', 'UseMode',
)
_VSPAERO_BY_NORMALIZED = {
    re.sub(r'[^a-z0-9]', '', name.lower()): name for name in _VSPAERO_SETTINGS
}
_VSPAERO_ALIASES = {
    'mach': 'MachStart', 'beta': 'BetaStart', 'betastart': 'BetaStart',
    'rec': 'ReCref', 'rec_ref': 'ReCref', 'reynolds': 'ReCref',
    'wake_iters': 'WakeNumIter', 'wakeiter': 'WakeNumIter', 'wakeiters': 'WakeNumIter',
    'freezewakeatiteration': 'm_FreezeWakeAtIteration',
    'freeze_wake_at_iteration': 'm_FreezeWakeAtIteration',
    'propbladesmode': 'm_PropBladesMode', 'prop_blades_mode': 'm_PropBladesMode',
    'geomset': 'GeomSet', 'geometry_set': 'GeomSet',
    'thin_geom_set': 'ThinGeomSet', 'ref': 'RefFlag',
    'use_mode': 'UseMode', 'usemode': 'UseMode',
}


def add_control_surface(geom_id, name, u_start=0.2, u_end=0.8, chord_frac=0.25,
                        mode="pitch", group_name=None, cs_group=None, *, gains=None,
                        span_start=None, span_end=None, eta_start=None, eta_end=None):
    """Create a control SubSurf and bind it to one or two VSPAERO groups.

    Modes: 'pitch'/'elevator'/'flap', 'roll'/'aileron', 'yaw'/'rudder',
    'elevon'/'flaperon' (pitch+roll), 'ruddervator' (V-tail pitch+yaw).
    Accepts `u_start`/`u_end` (or aliases `span_start`/`span_end` or `eta_start`/`eta_end`).
    For multi-copy axial geometries (copies > 2, e.g. V-BAT cruciform vanes), pass explicit `gains=[...]` of length `copies`.
    """
    if span_start is not None:
        u_start = span_start
    elif eta_start is not None:
        u_start = eta_start
    if span_end is not None:
        u_end = span_end
    elif eta_end is not None:
        u_end = eta_end
    if not 0 <= u_start < u_end <= 1 or not 0 < chord_frac < 1:
        raise ValueError('Invalid control surface bounds')
    geom_id = _unwrap_geom_id(geom_id)
    aliases = {
        'elevator': 'pitch', 'aileron': 'roll', 'rudder': 'yaw',
        'flap': 'pitch', 'symmetric': 'pitch', 'antisymmetric': 'roll',
        'flaperon': 'elevon', 'vtail': 'ruddervator',
    }
    mode = aliases.get(str(mode).strip().lower(), str(mode).strip().lower())
    if mode not in ('pitch', 'roll', 'yaw', 'elevon', 'ruddervator'):
        raise ValueError('Unknown control mode')
    if mode in ('elevon', 'ruddervator') and cs_group is not None:
        raise ValueError(f'{mode} needs two new groups; do not pass cs_group')
    copies = vsp.GetTotalNumSurfs(geom_id) // vsp.GetNumMainSurfs(geom_id)
    if mode == 'ruddervator' and copies != 2:
        raise ValueError(f'ruddervator requires an XZ-symmetric 2-surface V-tail (found copies={copies})')
    if gains is not None:
        if mode in ('elevon', 'ruddervator'):
            raise ValueError('Explicit gains override applies to single-group modes only')
        if not isinstance(gains, (list, tuple)) or len(gains) != copies or any(
            isinstance(g, bool) or not isinstance(g, (int, float)) or not math.isfinite(g) for g in gains
        ):
            raise ValueError(f'gains must be a finite list of length {copies}')
    elif copies > 2:
        raise ValueError('Multiple symmetry planes need explicit gains=[...] of length ' + str(copies))
    ss = _api("AddSubSurf")(geom_id, vsp.SS_CONTROL, 0)
    vsp.SetSubSurfName(ss, name)
    eta_flag = _api("FindParm")(ss, 'EtaFlag', 'SS_Control')
    if eta_flag:
        _write_parm(eta_flag, 1.0)
        bounds = {'EtaStart': u_start, 'EtaEnd': u_end, 'Length_C_Start': chord_frac}
    else:
        bounds = {'UStart': u_start, 'UEnd': u_end, 'Length_C_Start': chord_frac}
    for key, value in bounds.items():
        _write_parm(_parm(ss, key, 'SS_Control'), value)
    label = group_name or name
    if mode == 'elevon':
        definitions = [('pitch', label), ('roll', label + '_Roll')]
    elif mode == 'ruddervator':
        definitions = [('pitch', label + '_Pitch'), ('yaw_anti', label + '_Yaw')]
    else:
        definitions = [(mode, label)]
    groups = []
    for role, group_label in definitions:
        group = cs_group or _api("AddVSPAEROControlSurfaceGroup")()
        for copy in range(copies):
            _api("AddSubSurfToCSGroup")(group, ss, copy)
        _api("SetVSPAEROControlGroupNameByID")(group_label, group)
        vsp.Update()
        applied_gains = []
        sym_flag = 0
        if copies == 2 and role == 'yaw':
            sp_parm = _api("FindParm")(geom_id, 'Sym_Planar_Flag', 'Sym')
            if sp_parm:
                sym_flag = int(round(float(_api("GetParmVal")(sp_parm))))
        for copy in range(copies):
            if gains is not None:
                gain = float(gains[copy])
            elif copies == 2 and role == 'yaw' and (sym_flag & getattr(vsp, 'SYM_XZ', 2)):
                # XZ-mirrored twin fins (H-tail / twin booms / canted twin fins) preserve HingeVec Z-sign
                # across the XZ mirror, so both rudders must deflect with the SAME sign for net yaw.
                gain = 1.0
            else:
                gain = -1 if copy == 1 and role not in ('roll', 'antisymmetric', 'yaw_anti') else 1
            _write_parm(_parm(group, f'Surf_{ss}_{copy:d}_Gain', 'ControlSurfaceGroup'), gain)
            applied_gains.append(gain)
        groups.append({'group_id': group, 'group_name': group_label, 'role': 'yaw' if role == 'yaw_anti' else role, 'gains': applied_gains})
    _api("Update")()
    first = groups[0]
    return {
        "geom_id": geom_id, "id": geom_id, "subsurface_id": ss,
        "group_id": first['group_id'], "group_name": first['group_name'],
        "mode": mode, "gains": first['gains'], "groups": groups,
        "u_start": u_start, "u_end": u_end, "chord_frac": chord_frac,
    }


def vspaero_settings(keys=None):
    """Read VSPAERO reference/CG/flight settings with native readback."""
    container = _vspaero_settings_id()
    if not container:
        if keys is None:
            return {}
        raise ValueError('VSPAERO settings container not found in this model')
    names = tuple(keys) if keys is not None else _VSPAERO_SETTINGS
    settings = {}
    for name in names:
        parm = _api("FindParm")(container, name, "VSPAERO")
        if parm:
            settings[name] = _api("GetParmVal")(parm)
    if not settings and keys is not None:
        raise ValueError('No requested VSPAERO settings exist in the native container')
    return settings


def _classify_vspaero_geometry_types(types, *, negative_ids=None):
    """Split native geometry types into thin lifting/propulsor surfaces and thick bodies.

    Any geometry in `negative_ids` (Negative_Volume_Flag or ENGINE_MODE_*_NEG_ONLY) is forced
    out of ThinGeomSet so thin VLM never generates degenerate cross-plates.
    """
    neg = set(negative_ids or ())
    thin, thick = [], []
    for geom_id, geom_type in types.items():
        if geom_id not in neg and str(geom_type).upper() in {'WING', 'PROP', 'PROPELLER', 'DISK'}:
            thin.append(geom_id)
        else:
            thick.append(geom_id)
    return thin, thick


def _all_negative_geom_ids(geom_ids):
    """Return IDs of geometries whose main surfaces are all CFD_NEGATIVE."""
    cfd_neg = getattr(vsp, 'CFD_NEGATIVE', 1)
    get_cfd = getattr(vsp, 'GetGeomVSPSurfCfdType', None)
    get_n = getattr(vsp, 'GetNumMainSurfs', None)
    out = set()
    for gid in geom_ids:
        used_cfd_query = False
        if callable(get_cfd) and callable(get_n):
            try:
                n_main = int(get_n(gid))
                if n_main > 0:
                    used_cfd_query = True
                    if all(int(get_cfd(gid, s)) == cfd_neg for s in range(n_main)):
                        out.add(gid)
            except Exception:
                used_cfd_query = False
        if not used_cfd_query:
            flag = _api("FindParm")(gid, "Negative_Volume_Flag", "Negative_Volume_Props")
            if flag and _api("GetParmVal")(flag) > 0.5:
                out.add(gid)
    return out


def _packaging_set_members():
    """Find any user geometry set named 'Packaging' (case-insensitive) for Inside-Out isolation."""
    first = getattr(vsp, 'SET_FIRST_USER', 3)
    try:
        n_sets = int(vsp.GetNumSets())
    except Exception:
        return None, set()
    for idx in range(first, n_sets):
        if str(vsp.GetSetName(idx)).strip().lower() == 'packaging':
            return idx, set(vsp.GetGeomSetAtIndex(idx))
    return None, set()


def geometry_set(name, members=()):
    """Find or allocate a named user set and add geometry IDs without removing members."""
    return _reserve_vspaero_set(name, members, exact=False)


def _reserve_vspaero_set(name, members, *, exact=True):
    names = [vsp.GetSetName(index) for index in range(vsp.GetNumSets())]
    members = {_unwrap_geom_id(item) for item in members}
    first = vsp.SET_FIRST_USER
    if not isinstance(name, str) or not name.strip() or name in names[:first]:
        raise ValueError('A nonempty user geometry set name is required')
    if members - set(vsp.FindGeoms()):
        raise ValueError('Set members must be existing geometry IDs')
    matches = [index for index in range(first, len(names)) if names[index] == name]
    if len(matches) > 1:
        raise ValueError('Ambiguous geometry set name: ' + name)
    if matches:
        index = matches[0]
        previous = set(vsp.GetGeomSetAtIndex(index))
        if not exact or members == previous:
            for geom_id in sorted(members - previous):
                vsp.SetSetFlag(geom_id, index, True)
            if set(vsp.GetGeomSetAtIndex(index)) != members | previous:
                raise ValueError('Geometry set membership did not read back')
            return index
    if exact:
        index = next((index for index in range(first, len(names))
                      if names[index].startswith(name + '_')
                      and set(vsp.GetGeomSetAtIndex(index)) == members), None)
        if index is not None:
            return index
    index = next((index for index in range(first, len(names))
                  if names[index] == f'Set_{index - first:d}'
                  and not vsp.GetGeomSetAtIndex(index)), None)
    if index is None:
        raise ValueError('No unused native user set slot for ' + name)
    if name in names:
        name = next(candidate for suffix in range(2, len(names) + 2)
                    if (candidate := f'{name}_{suffix:d}') not in names)
    vsp.SetSetName(index, name)
    for geom_id in sorted(members):
        vsp.SetSetFlag(geom_id, index, True)
    vsp.Update()
    actual = set(vsp.GetGeomSetAtIndex(index))
    if vsp.GetSetName(index) != name or actual != members:
        raise ValueError(f'Native geometry set {name} did not read back exactly')
    return index


def configure_vspaero(mode=None, **values):
    """Configure normalized VSPAERO settings and verify native readback."""
    container = _vspaero_settings_id()
    requests = {}
    explicit_sets = set()
    selected = None
    if mode is not None:
        selected = str(mode).strip().lower().replace('-', '_')
        modes = {
            'vlm': {'GeomSet': -1.0, 'ThinGeomSet': 0.0},
            'thin': {'GeomSet': -1.0, 'ThinGeomSet': 0.0},
            'hybrid': {'GeomSet': -1.0, 'ThinGeomSet': 0.0},
            'panel': {'GeomSet': 0.0, 'ThinGeomSet': -1.0},
            'thick': {'GeomSet': 0.0, 'ThinGeomSet': -1.0},
        }
        if selected not in modes:
            raise ValueError("VSPAERO mode must be 'vlm', 'hybrid' or 'panel'")
        requests.update(modes[selected])
    for key, value in values.items():
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
            raise ValueError(f'VSPAERO setting {key} needs a finite numeric value')
        normalized = re.sub(r'[^a-z0-9]', '', str(key).lower())
        canonical = _VSPAERO_ALIASES.get(str(key).lower(), _VSPAERO_BY_NORMALIZED.get(normalized))
        if canonical is None:
            raise ValueError('VSPAERO setting not found: {}. Available: {}'.format(key, ', '.join(_VSPAERO_SETTINGS)))
        if canonical in requests and canonical not in {'GeomSet', 'ThinGeomSet'} and not math.isclose(requests[canonical], float(value)):
            raise ValueError(f'Conflicting VSPAERO values for {canonical}')
        if canonical in {'GeomSet', 'ThinGeomSet'}:
            explicit_sets.add(canonical)
        requests[canonical] = float(value)
    if not requests:
        raise ValueError('Provide at least one VSPAERO setting or mode')
    geometry_sets = None
    automatic_sets = {}
    thin, thick = [], []
    pkg_set_idx, pkg_members = _packaging_set_members()
    negative_ids = set()
    excluded_packaging = []
    if selected in {'vlm', 'thin', 'hybrid', 'panel', 'thick'} and not explicit_sets:
        all_geoms = list(vsp.FindGeoms())
        excluded_packaging = [gid for gid in all_geoms if gid in pkg_members]
        external_geoms = [gid for gid in all_geoms if gid not in pkg_members]
        negative_ids = _all_negative_geom_ids(external_geoms)
        if selected in {'vlm', 'thin', 'hybrid'}:
            types = {geom_id: vsp.GetGeomTypeName(geom_id) for geom_id in external_geoms}
            thin, thick = _classify_vspaero_geometry_types(types, negative_ids=negative_ids)
            if not thin:
                raise ValueError(
                    "VSPAERO lifting-surface modes require at least one WING; use mode='panel' "
                    'or provide explicit geometry sets for a thick-only model')
            if thick or excluded_packaging:
                automatic_sets['ThinGeomSet'] = ('WebVSP_VLM_Thin', thin)
                if selected == 'hybrid' and thick:
                    automatic_sets['GeomSet'] = ('WebVSP_VLM_Thick', thick)
            else:
                geometry_sets = {'strategy': 'thin_only', 'thin': {'set': 0, 'geometries': thin}}
        elif selected in {'panel', 'thick'}:
            thick = external_geoms
            if excluded_packaging:
                if not external_geoms:
                    raise ValueError('All geometries belong to the Packaging set; add external OML geometry first')
                automatic_sets['GeomSet'] = ('WebVSP_External_OML', external_geoms)
    if mode is not None and not automatic_sets and requests.get('GeomSet') == requests.get('ThinGeomSet'):
        requests['GeomSet' if selected in {'vlm', 'thin', 'hybrid'} else 'ThinGeomSet'] = -1.0
    if _batch_active() and hasattr(vsp, '_batch_execute'):
        req_names = list(requests.keys())
        pids = vsp._batch_execute([
            {'op': 'live_parm_find', 'container_id': container, 'key': f'VSPAERO\x1f{n}'}
            for n in req_names
        ])
        parameters = {}
        for n, pid in zip(req_names, pids, strict=False):
            if not pid:
                raise ValueError(f'native parameter not found: VSPAERO/{n}')
            parameters[n] = pid
        lims = vsp._batch_execute([{'op': 'live_parm_limits', 'parm_id': pid} for pid in pids])
        for n, lim in zip(req_names, lims, strict=False):
            lower, upper = lim['lower'], lim['upper']
            value = requests[n]
            if value < lower or value > upper:
                raise ValueError(f'VSPAERO {n}={value} is outside native limits {lower}..{upper}')
    else:
        parameters = {name: _parm(container, name, 'VSPAERO') for name in requests}
        for name, parm in parameters.items():
            lower = _api("GetParmLowerLimit")(parm)
            upper = _api("GetParmUpperLimit")(parm)
            value = requests[name]
            if value < lower or value > upper:
                raise ValueError(f'VSPAERO {name}={value} is outside native limits {lower}..{upper}')
    set_keys = ('GeomSet', 'ThinGeomSet')
    excluded_disks = []
    if requests.keys() & set(set_keys):
        needed = tuple(k for k in set_keys if k not in requests and k not in automatic_sets)
        current = vspaero_settings(needed) if needed else {}
        members = set()
        for key in set_keys:
            if key in automatic_sets:
                members.update(automatic_sets[key][1])
                continue
            index = requests[key] if key in requests else current[key]
            if index != int(index) or not vsp.SET_NONE <= index < vsp.GetNumSets():
                raise ValueError(f'VSPAERO {key} requires an existing native set index or SET_NONE')
            if index != vsp.SET_NONE:
                members.update(vsp.GetGeomSetAtIndex(int(index)))
        disk_geoms = {vsp.GetActuatorDiskGeomID(disk) for disk in vsp.GetActuatorDiskIDVec()}
        excluded = disk_geoms - members
        if excluded and not explicit_sets:
            names = ', '.join(sorted(vsp.GetGeomName(geom) for geom in excluded))
            raise ValueError(f'VSPAERO set selection would remove existing actuator disks: {names}. '
                             'Include their geometries in an explicit analysis set.')
        if excluded:
            excluded_disks = sorted(vsp.GetGeomName(geom) for geom in excluded)
    for key, (name, members) in automatic_sets.items():
        requests[key] = _reserve_vspaero_set(name, members)
    if automatic_sets:
        if selected in {'panel', 'thick'}:
            geometry_sets = {
                'strategy': 'panel_external_oml',
                'thick': {'set': requests['GeomSet'], 'geometries': thick},
                'external_oml_set': int(requests['GeomSet']),
                'excluded_thick_bodies': [],
                'reason': 'Auto-excluded internal Packaging set from panel GeomSet.',
                'thin': {'set': requests['ThinGeomSet'], 'geometries': []},
            }
        else:
            geometry_sets = {
                'strategy': 'hybrid' if selected == 'hybrid' else 'thin_only',
                'thick': {'set': requests['GeomSet'], 'geometries': thick if selected == 'hybrid' else []},
                'excluded_thick_bodies': [] if selected == 'hybrid' else thick,
                'reason': ('Explicit thick/thin potential-flow coupling.' if selected == 'hybrid'
                           else 'Thick-body parasite drag requires ParasiteDrag; use hybrid for coupling.'),
                'thin': {'set': requests['ThinGeomSet'], 'geometries': thin},
            }
    if geometry_sets is not None or excluded_packaging or negative_ids or excluded_disks:
        geometry_sets = dict(geometry_sets or {'strategy': selected or 'explicit'})
        if excluded_packaging:
            geometry_sets['excluded_packaging'] = excluded_packaging
            geometry_sets['packaging_set'] = pkg_set_idx
        if excluded_disks:
            geometry_sets['excluded_actuator_disks'] = excluded_disks
        if negative_ids:
            geometry_sets['negative_volume_geoms'] = sorted(negative_ids)
            geometry_sets['parasite_drag_note'] = (
                'Negative-volume / *_NEG_ONLY cutters are excluded from ThinGeomSet; '
                'for external-only ParasiteDrag CD0, pass an External_OML set excluding internal cutters.'
            )
    actuals = _write_parms_many([(parm, requests[name]) for name, parm in parameters.items()])
    written = dict(zip(parameters.keys(), actuals, strict=False))
    if mode is not None:
        written['mode'] = selected
    if geometry_sets is not None:
        written['geometry_sets'] = geometry_sets
    return written


def set_control_deflections(angles):
    """Apply simultaneous group-ID or unique group-name commands, in degrees."""
    groups = vsp.GetControlSurfaceGroupIDVec()
    resolved = {}
    for key, value in angles.items():
        matches = [g for g in groups if g == key or vsp.GetVSPAEROControlGroupNameByID(g) == key]
        if len(matches) != 1:
            raise ValueError(f'Control group ID/name must resolve uniquely: {key}')
        if matches[0] in resolved:
            raise ValueError('Duplicate command for the same control group')
        resolved[matches[0]] = value
    for value in resolved.values():
        if isinstance(value, bool) or not isinstance(value, (float, int)) or not math.isfinite(value) or abs(value) > 90:
            raise ValueError('Control command must be finite degrees within +/-90')
    pairs = [(_parm(group, 'DeflectionAngle', 'ControlSurfaceGroup'), value) for group, value in resolved.items()]
    _write_parms_many(pairs)
    return resolved
