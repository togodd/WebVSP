"""Native wing, multi-panel wing, and fuselage builders."""
from __future__ import annotations

import math
import re

from vspkit_airfoil import set_airfoil
from vspkit_bodies import (  # noqa: F401
    _bbox_readback,
    _descendants,
    _direct_children,
    _mirrored_bbox_readback,
    _xform_readback,
    add_boom,
    add_pod,
    add_prop,
    configure_actuator_disk,
    set_mass_props,
    translate_geometry,
)
from vspkit_core import (
    _api,
    _container_parm_map,
    _get,
    _get_many,
    _lookup_container_parm,
    _new_geometry,
    _parm,
    _parse_symmetry,
    _resolve_pose,
    _set,
    _set_many,
    _symmetry_mask,
    _unwrap_geom_id,
    _write_parm,
    vsp,
)

_END_CAP_OPTIONS = {
    'none': lambda: getattr(vsp, 'NO_END_CAP', 0),
    'flat': lambda: getattr(vsp, 'FLAT_END_CAP', 1),
    'round': lambda: getattr(vsp, 'ROUND_END_CAP', 2),
    'edge': lambda: getattr(vsp, 'EDGE_END_CAP', 3),
    'sharp': lambda: getattr(vsp, 'SHARP_END_CAP', 4),
    'point': lambda: getattr(vsp, 'POINT_END_CAP', 5),
    'round_ext_none': lambda: getattr(vsp, 'ROUND_EXT_END_CAP_NONE', 6),
    'round_ext_le': lambda: getattr(vsp, 'ROUND_EXT_END_CAP_LE', 7),
    'round_ext_te': lambda: getattr(vsp, 'ROUND_EXT_END_CAP_TE', 8),
    'round_ext_both': lambda: getattr(vsp, 'ROUND_EXT_END_CAP_BOTH', 9),
}
_END_CAP_FORCED_STRENGTH = {2: 1.0, 3: 0.0, 6: 1.0, 7: 1.0, 8: 1.0, 9: 1.0}


def _resolve_end_cap(cap, label, *, max_code=9, kind='WING'):
    if isinstance(cap, int) and not isinstance(cap, bool):
        code = cap
    else:
        key = str(cap).strip().lower()
        if key not in _END_CAP_OPTIONS:
            raise ValueError(f"{label} must be one of {sorted(_END_CAP_OPTIONS)} (got {cap!r})")
        code = int(_END_CAP_OPTIONS[key]())
    if not 0 <= code <= max_code:
        if max_code == 4:
            raise ValueError(
                f"{label} cap code {code} ({cap!r}) exceeds native {kind} limit 0..4 "
                f"(allowed: 'none'=0, 'flat'=1, 'round'=2, 'edge'=3, 'sharp'=4; "
                f"for a pointed nose/tail use station shape='point' and omit {label} or set {label}='none')"
            )
        raise ValueError(f"{label} cap code {code} ({cap!r}) exceeds native limit 0..{max_code}")
    return code


def _end_cap_parms(cap_min=None, cap_max=None, *, kind='WING', cap_tess=None):
    """Build native EndCap (name, group, value) tuples honoring Geom::UpdateEndCaps rules."""
    kind_u = str(kind).upper()
    max_code = 9 if kind_u == 'WING' else 4
    labels = ('cap_root', 'cap_tip') if kind_u == 'WING' else ('cap_min', 'cap_max')
    items = []
    tess_val = cap_tess
    for prefix, spec, label in (('CapUMin', cap_min, labels[0]), ('CapUMax', cap_max, labels[1])):
        if spec is None:
            continue
        if isinstance(spec, dict):
            code = _resolve_end_cap(spec.get('type', 'flat'), label, max_code=max_code, kind=kind_u)
            items.append((f'{prefix}Option', 'EndCap', code))
            if spec.get('tess') is not None:
                tess_val = spec['tess']
            if code in (0, 1):
                for bad in ('length', 'offset', 'strength', 'sweep'):
                    if spec.get(bad) is not None:
                        raise ValueError(f'{label}.{bad} is ignored by OpenVSP for none/flat end caps')
                continue
            if spec.get('length') is not None:
                items.append((f'{prefix}Length', 'EndCap', float(spec['length'])))
            if spec.get('offset') is not None:
                items.append((f'{prefix}Offset', 'EndCap', float(spec['offset'])))
            if spec.get('sweep') is not None:
                items.append((f'{prefix}SweepFlag', 'EndCap', 1.0 if spec['sweep'] else 0.0))
            if spec.get('strength') is not None:
                val = float(spec['strength'])
                forced = _END_CAP_FORCED_STRENGTH.get(code)
                if forced is not None and not math.isclose(val, forced, abs_tol=1e-6):
                    raise ValueError(
                        f'{label}.strength={val} is overwritten to {forced} by OpenVSP for cap code {code}; '
                        'use type="sharp" for custom cap strength'
                    )
                if forced is None:
                    items.append((f'{prefix}Strength', 'EndCap', val))
        else:
            items.append((f'{prefix}Option', 'EndCap', _resolve_end_cap(spec, label, max_code=max_code, kind=kind_u)))
    if tess_val is not None:
        if isinstance(tess_val, bool) or not isinstance(tess_val, int) or not 2 <= tess_val <= 51:
            raise ValueError('cap_tess (shared CapUMinTess) must be an integer in 2..51')
        items.append(('CapUMinTess', 'EndCap', float(tess_val)))
    return items


def set_airfoil_modifiers(geom_id, *, stations=None, te_close=None, te_trim=None, te_cap=None,
                          le_close=None, le_trim=None, le_cap=None):
    """Configure native XSecCurve TE/LE Close, Trim, and Cap airfoil modifiers on a WING.

    Example:
      vk.set_airfoil_modifiers(wing, te_close={'type': 'skew_both', 'thick_chord': 0.004})
      vk.set_airfoil_modifiers(wing, te_trim={'type': 'x', 'x_chord': 0.02}, te_cap={'type': 'round'})
    """
    from vspkit_core import _unwrap_geom_id
    gid = _unwrap_geom_id(geom_id)
    if str(_api('GetGeomTypeName')(gid)).upper() != 'WING':
        raise ValueError('set_airfoil_modifiers requires a native WING geometry')
    surf = _api('GetXSecSurf')(gid, 0)
    n_xsec = _api('GetNumXSec')(surf)
    if stations is None:
        idxs = list(range(n_xsec))
    else:
        idxs = [int(i) for i in stations]
        if not idxs or any(not 0 <= i < n_xsec for i in idxs):
            raise ValueError(f'stations must be within 0..{n_xsec - 1}')
    close_map = {
        'none': getattr(vsp, 'CLOSE_NONE', 0),
        'skew_low': getattr(vsp, 'CLOSE_SKEWLOW', 1),
        'low': getattr(vsp, 'CLOSE_SKEWLOW', 1),
        'lower': getattr(vsp, 'CLOSE_SKEWLOW', 1),
        'skew_up': getattr(vsp, 'CLOSE_SKEWUP', 2),
        'up': getattr(vsp, 'CLOSE_SKEWUP', 2),
        'upper': getattr(vsp, 'CLOSE_SKEWUP', 2),
        'skew_both': getattr(vsp, 'CLOSE_SKEWBOTH', 3),
        'both': getattr(vsp, 'CLOSE_SKEWBOTH', 3),
        'extrap': getattr(vsp, 'CLOSE_EXTRAP', 4),
    }
    trim_map = {
        'none': getattr(vsp, 'TRIM_NONE', 0),
        'x': getattr(vsp, 'TRIM_X', 1),
        'thick': getattr(vsp, 'TRIM_THICK', 2),
    }
    written = {}
    for idx in idxs:
        xs = _api('GetXSec')(surf, idx)
        prows = _container_parm_map(xs)
        pairs = []
        for edge, spec in (('TE', te_close), ('LE', le_close)):
            if not spec:
                continue
            if not isinstance(spec, dict):
                raise TypeError(f'{edge.lower()}_close must be a dict')
            raw_ct = spec.get('type', 'skew_both')
            if isinstance(raw_ct, bool):
                raise ValueError(f'{edge}_Close type cannot be bool')
            ctype = close_map.get(str(raw_ct).strip().lower()) if isinstance(raw_ct, str) else int(raw_ct)
            if ctype is None or not 0 <= ctype <= 4:
                raise ValueError(f'Unknown {edge}_Close type: {raw_ct!r} (allowed: {sorted(close_map)})')
            if ctype == 0 and ('thick_chord' in spec or 'thick' in spec):
                raise ValueError(f'{edge}_Close thick/thick_chord is ignored when type="none"')
            pairs.append((_lookup_container_parm(prows, f'{edge}_Close_Type', 'Close', xs), float(ctype)))
            if 'thick_chord' in spec:
                pairs.append((_lookup_container_parm(prows, f'{edge}_Close_AbsRel', 'Close', xs), float(getattr(vsp, 'REL', 1))))
                pairs.append((_lookup_container_parm(prows, f'{edge}_Close_Thick_Chord', 'Close', xs), float(spec['thick_chord'])))
            elif 'thick' in spec:
                pairs.append((_lookup_container_parm(prows, f'{edge}_Close_AbsRel', 'Close', xs), float(getattr(vsp, 'ABS', 0))))
                pairs.append((_lookup_container_parm(prows, f'{edge}_Close_Thick', 'Close', xs), float(spec['thick'])))
        for edge, spec in (('TE', te_trim), ('LE', le_trim)):
            if not spec:
                continue
            if not isinstance(spec, dict):
                raise TypeError(f'{edge.lower()}_trim must be a dict')
            has_x = 'x_chord' in spec or 'x' in spec
            has_t = 'thick_chord' in spec or 'thick' in spec
            default_tt = 'thick' if (has_t and not has_x) else 'x'
            raw_tt = spec.get('type', default_tt)
            if isinstance(raw_tt, bool):
                raise ValueError(f'{edge}_Trim type cannot be bool')
            ttype = trim_map.get(str(raw_tt).strip().lower()) if isinstance(raw_tt, str) else int(raw_tt)
            if ttype is None or not 0 <= ttype <= 2:
                raise ValueError(f'Unknown {edge}_Trim type: {raw_tt!r} (allowed: {sorted(trim_map)})')
            if ttype == 0 and (has_x or has_t):
                raise ValueError(f'{edge}_Trim x/thick parameters are ignored when type="none"')
            if ttype == 1 and has_t:
                raise ValueError(f'{edge}_Trim type="x" does not accept thick/thick_chord (use type="thick")')
            if ttype == 2 and has_x:
                raise ValueError(f'{edge}_Trim type="thick" does not accept x/x_chord (use type="x")')
            pairs.append((_lookup_container_parm(prows, f'{edge}_Trim_Type', 'Trim', xs), float(ttype)))
            if 'x_chord' in spec:
                pairs.append((_lookup_container_parm(prows, f'{edge}_Trim_AbsRel', 'Trim', xs), float(getattr(vsp, 'REL', 1))))
                pairs.append((_lookup_container_parm(prows, f'{edge}_Trim_X_Chord', 'Trim', xs), float(spec['x_chord'])))
            elif 'x' in spec:
                pairs.append((_lookup_container_parm(prows, f'{edge}_Trim_AbsRel', 'Trim', xs), float(getattr(vsp, 'ABS', 0))))
                pairs.append((_lookup_container_parm(prows, f'{edge}_Trim_X', 'Trim', xs), float(spec['x'])))
            if 'thick_chord' in spec:
                pairs.append((_lookup_container_parm(prows, f'{edge}_Trim_AbsRel', 'Trim', xs), float(getattr(vsp, 'REL', 1))))
                pairs.append((_lookup_container_parm(prows, f'{edge}_Trim_Thick_Chord', 'Trim', xs), float(spec['thick_chord'])))
            elif 'thick' in spec:
                pairs.append((_lookup_container_parm(prows, f'{edge}_Trim_AbsRel', 'Trim', xs), float(getattr(vsp, 'ABS', 0))))
                pairs.append((_lookup_container_parm(prows, f'{edge}_Trim_Thick', 'Trim', xs), float(spec['thick'])))
        for edge, spec in (('TE', te_cap), ('LE', le_cap)):
            if not spec:
                continue
            sdict = spec if isinstance(spec, dict) else {'type': spec}
            # VspCurve::Modify only implements FLAT(1), ROUND(2), EDGE(3), SHARP(4).
            cap_code = _resolve_end_cap(sdict.get('type', 'flat'), f'{edge.lower()}_cap', max_code=4)
            if cap_code == 0:
                raise ValueError(f'{edge}_Cap_Type requires flat, round, edge, or sharp (1..4)')
            if cap_code == 1:
                for bad in ('length', 'offset', 'strength'):
                    if sdict.get(bad) is not None:
                        raise ValueError(f'{edge.lower()}_cap.{bad} is overwritten by OpenVSP for type="flat"')
            elif sdict.get('strength') is not None:
                forced = _END_CAP_FORCED_STRENGTH.get(cap_code)
                sval = float(sdict['strength'])
                if forced is not None and not math.isclose(sval, forced, abs_tol=1e-6):
                    raise ValueError(
                        f'{edge.lower()}_cap.strength={sval} is overwritten to {forced} by OpenVSP for cap code {cap_code}; '
                        'use type="sharp" for custom strength'
                    )
            pairs.append((_lookup_container_parm(prows, f'{edge}_Cap_Type', 'Cap', xs), float(cap_code)))
            for k, pname in (('length', f'{edge}_Cap_Length'), ('offset', f'{edge}_Cap_Offset'), ('strength', f'{edge}_Cap_Strength')):
                if sdict.get(k) is not None and not (k == 'strength' and cap_code in _END_CAP_FORCED_STRENGTH):
                    pairs.append((_lookup_container_parm(prows, pname, 'Cap', xs), float(sdict[k])))
        if pairs:
            for pid, val in pairs:
                _write_parm(pid, val)
            written[idx] = {vsp.GetParmName(pid): vsp.GetParmVal(pid) for pid, _ in pairs}
    _api('Update')()
    return {'geom_id': gid, 'stations': written}

_WING_PANEL_PARAMETER_NAMES = {
    'Span', 'ProjectedSpan', 'Area', 'Root_Chord', 'Tip_Chord', 'Avg_Chord',
    'Taper', 'Sweep', 'Sweep_Location', 'Dihedral', 'Twist',
}


def _wing_panel_parameters(geom_id):
    """Return compact native IDs for the controlling panel stations (XSec_1+)."""
    bulk = getattr(vsp, '_find_geom_parms', None)
    if callable(bulk):
        rows = bulk(geom_id, '')
        if rows is not None:
            panels = {}
            for row in rows:
                group = row.get('display_group') or ''
                name = row.get('name') or ''
                if re.fullmatch(r'XSec_([1-9][0-9]*)', group) and name in _WING_PANEL_PARAMETER_NAMES and row.get('active'):
                    panels.setdefault(group, {})[name] = {'id': row['id'], 'value': row['value']}
            return panels
    panels = {}
    for parm in _api('GetGeomParmIDs')(geom_id):
        group = _api('GetParmDisplayGroupName')(parm)
        match = re.fullmatch(r'XSec_([1-9][0-9]*)', group or '')
        name = _api('GetParmName')(parm)
        if not match or name not in _WING_PANEL_PARAMETER_NAMES:
            continue
        if not _api('GetParmActiveFlag')(parm):
            continue
        panels.setdefault(group, {})[name] = {'id': parm, 'value': _api('GetParmVal')(parm)}
    return panels


def _wing_tip_coords(x0, y0, z0, rotate_x_deg, panels, sym, geom_id=None):
    """Compute world-space wingtip LE/TE coordinates of the primary (+span) tip."""
    if geom_id:
        try:
            comp = _api('CompPnt01')
            p_le = comp(geom_id, 0, 1.0, 0.5)
            p_te = comp(geom_id, 0, 1.0, 0.0)
            from vspkit_bodies import _vec3_to_list
            le = _vec3_to_list(p_le)
            te = _vec3_to_list(p_te)
            if all(math.isfinite(v) for v in le + te):
                return [round(v, 4) for v in le], [round(v, 4) for v in te]
        except Exception:
            pass
    div = 2.0 if str(sym).strip().lower() in ('xz', 'xy', 'yz', 'x', 'y', 'z') else 1.0
    dx = 0.0
    dy_local = 0.0
    dz_local = 0.0
    for row in panels:
        half_span = float(row['span']) / div
        dihed = math.radians(float(row.get('dihedral_deg', 0.0)))
        sweep = math.radians(float(row.get('sweep_le_deg', 0.0)))
        dx += half_span * math.tan(sweep)
        dy_local += half_span * math.cos(dihed)
        dz_local += half_span * math.sin(dihed)
    rx = math.radians(float(rotate_x_deg))
    cos_r, sin_r = math.cos(rx), math.sin(rx)
    tip_x = float(x0) + dx
    tip_y = float(y0) + dy_local * cos_r - dz_local * sin_r
    tip_z = float(z0) + dy_local * sin_r + dz_local * cos_r
    tip_chord = float(panels[-1]['tip_chord'])
    return (
        [round(tip_x, 4), round(tip_y, 4), round(tip_z, 4)],
        [round(tip_x + tip_chord, 4), round(tip_y, 4), round(tip_z, 4)],
    )


def set_wing_incidence(geom_id, angle_deg):
    """Set absolute XForm/Y_Rel_Rotation in degrees for a horizontal wing or tail.

    This is rigid pitch in the attachment frame. Section twist and any parent
    rotations still contribute to the chord angle in world coordinates.
    """
    gid = _unwrap_geom_id(geom_id)
    if vsp.GetGeomTypeName(gid).lower() != 'wing':
        raise ValueError('set_wing_incidence requires a Wing geometry')
    before = _xform_readback(gid)
    _set(gid, 'Y_Rel_Rotation', 'XForm', angle_deg)
    after = _xform_readback(gid)
    for key, old in before.items():
        target = angle_deg if key == 'Y_Rel_Rotation' else old
        if not math.isclose(after[key], target, abs_tol=1e-8):
            raise ValueError(f'XForm/{key} expected {target}, got {after[key]}')
    return {'geom_id': gid, 'before': before, 'after': after}


def set_wing_area(geom_id, area):
    """Change TotalArea at fixed span by scaling all panel chords. Return native before/after readings.

    Native TotalAR uses projected span. span_squared_over_area uses the developed span.
    The operation keeps the existing sections, drivers and airfoils. Review linked geometry separately.
    """
    gid = _unwrap_geom_id(geom_id)
    if isinstance(area, bool) or not isinstance(area, (int, float)) or not math.isfinite(area) or area <= 0:
        raise ValueError('area must be finite and positive')
    if vsp.GetGeomTypeName(gid).lower() != 'wing':
        raise ValueError('set_wing_area requires a Wing geometry')
    groups = [f'XSec_{i}' for i in range(1, vsp.GetNumXSec(vsp.GetXSecSurf(gid, 0)))]
    totals = ('TotalArea', 'TotalSpan', 'TotalProjectedSpan', 'TotalChord', 'TotalAR', 'MAC')
    fields = ('Span', 'Root_Chord', 'Tip_Chord', 'Taper', 'Sweep', 'Sweep_Location', 'Dihedral', 'Twist')

    def read():
        values = _get_many(gid, [(k, 'WingGeom') for k in totals] + [(k, g) for g in groups for k in fields])
        for (group, name), value in values.items():
            if value is None or not math.isfinite(value):
                raise ValueError(f'Cannot read {group}/{name} on {gid}')
        return values

    before = read()
    # WingGeom::UpdateTotalArea scales spans too. UpdateTotalChord preserves each panel span.
    scale = area / before['WingGeom', 'TotalArea']
    _set(gid, 'TotalChord', 'WingGeom', before['WingGeom', 'TotalChord'] * scale)
    after = read()
    for (group, name), old in before.items():
        if name in ('TotalAR', 'MAC'):
            continue
        target = old * scale if name in ('TotalArea', 'TotalChord', 'Root_Chord', 'Tip_Chord') else old
        if not math.isclose(after[group, name], target, rel_tol=1e-7, abs_tol=1e-9):
            raise ValueError(f'{group}/{name} expected {target}, got {after[group, name]}')

    def summary(values):
        result = {k: values['WingGeom', k] for k in totals}
        result['span_squared_over_area'] = result['TotalSpan'] ** 2 / result['TotalArea']
        return result

    return {'geom_id': gid, 'before': summary(before), 'after': summary(after),
            'panels': {g: {k: after[g, k] for k in fields} for g in groups}}


def add_wing(name, span, area, taper=1.0, sweep_le_deg=0.0, dihedral_deg=0.0,
             twist_tip_deg=0.0, airfoil="2412", sym="xz", x=0.0, y=0.0, z=0.0,
             rotate_x=0.0, aspect=None, parent="", projected_span=None, *,
             position=None, rotation=None,
             root_twist_deg=None, twist_location=None, cap_root=None, cap_tip=None,
             cap_tess=None, tess_u=None, tess_w=None, rot_n=None, rotate_y=0.0, rotate_z=0.0,
             rotate_match_dihedral=None, correct_thickness=None, le_cluster=None, te_cluster=None,
             te_close=None, te_trim=None, te_cap=None):
    """Create a wing with native span/area, or set its projected span at fixed area.

    Supports planar ('none'|'xz'|'xy'|'yz') and axial rotational ('rot_x'|'rot_y'|'rot_z' with rot_n) symmetry,
    `x/y/z` or `position=(x,y,z)` + `rotate_x/y/z` or `rotation=(rx,ry,rz)`,
    optional root twist, twist pivot location, end caps (str or dict with type/length/offset/strength/sweep/tess),
    WingGeom clustering/dihedral flags, TE airfoil modifiers, and tessellation.
    """
    if span <= 0 or area <= 0 or taper < 0 or not all(math.isfinite(v) for v in (span, area, taper)):
        raise ValueError('Wing span and area must be positive; taper must be finite and nonnegative')
    if projected_span is not None and (not math.isfinite(projected_span) or projected_span <= 0):
        raise ValueError('projected_span must be finite and positive')
    if aspect is not None and projected_span is None and not math.isclose(aspect, span * span / area, rel_tol=1e-6):
        raise ValueError('aspect conflicts with span squared / area')
    (x, y, z), (rotate_x, rotate_y, rotate_z) = _resolve_pose(
        x, y, z, rotate_x, rotate_y, rotate_z, position=position, rotation=rotation,
    )
    sym, symmetry, axial_sym, axial_n = _parse_symmetry(sym, rot_n=rot_n)
    g = _new_geometry("WING", name, parent, symmetry, axial_symmetry=axial_sym, rot_n=axial_n)
    vsp.SetDriverGroup(g, 1, vsp.SPAN_WSECT_DRIVER, vsp.ROOTC_WSECT_DRIVER, vsp.TIPC_WSECT_DRIVER)
    planar_div = 2 if symmetry != 0 else 1
    root = 2 * area / (span * (1 + taper))
    panel_items = [
        ('Span', 'XSec_1', span / planar_div),
        ('Root_Chord', 'XSec_1', root), ('Tip_Chord', 'XSec_1', root * taper),
        ('Sweep_Location', 'XSec_1', 0), ('Sweep', 'XSec_1', sweep_le_deg),
        ('Dihedral', 'XSec_1', dihedral_deg), ('Twist', 'XSec_1', twist_tip_deg),
        ('X_Rel_Location', 'XForm', float(x)), ('Y_Rel_Location', 'XForm', float(y)),
        ('Z_Rel_Location', 'XForm', float(z)), ('X_Rel_Rotation', 'XForm', float(rotate_x)),
    ]
    if rotate_y:
        panel_items.append(('Y_Rel_Rotation', 'XForm', float(rotate_y)))
    if rotate_z:
        panel_items.append(('Z_Rel_Rotation', 'XForm', float(rotate_z)))
    if root_twist_deg is not None:
        panel_items.append(('Twist', 'XSec_0', float(root_twist_deg)))
    if twist_location is not None:
        panel_items.extend([('Twist_Location', 'XSec_0', float(twist_location)), ('Twist_Location', 'XSec_1', float(twist_location))])
    panel_items.extend(_end_cap_parms(cap_root, cap_tip, kind='WING', cap_tess=cap_tess))
    if rotate_match_dihedral is not None:
        # Upstream OpenVSP WingGeom Parm typo: RotateAirfoilMatchDideralFlag (missing 'h')
        panel_items.append(('RotateAirfoilMatchDideralFlag', 'WingGeom', 1.0 if rotate_match_dihedral else 0.0))
    if correct_thickness is not None:
        # Upstream OpenVSP WingGeom Parm typo: CorrectAirfoilthicknessFlag (lowercase 't')
        panel_items.append(('CorrectAirfoilthicknessFlag', 'WingGeom', 1.0 if correct_thickness else 0.0))
    if le_cluster is not None:
        panel_items.append(('LECluster', 'WingGeom', float(le_cluster)))
    if te_cluster is not None:
        panel_items.append(('TECluster', 'WingGeom', float(te_cluster)))
    if tess_u is not None:
        panel_items.append(('SectTess_U', 'XSec_1', int(tess_u)))
    if tess_w is not None:
        panel_items.append(('Tess_W', 'Shape', int(tess_w)))
    _set_many(g, panel_items)
    expected_native_mult = 2.0 if axial_sym else 1.0
    if projected_span is not None:
        native_projection = _get(g, 'TotalProjectedSpan', 'WingGeom')
        if not native_projection or native_projection <= 1e-9:
            raise ValueError('Wing has no usable native projected span')
        ratio = (projected_span * expected_native_mult) / native_projection
        span *= ratio
        root /= ratio
        if aspect is not None and not math.isclose(aspect, span * span / area, rel_tol=1e-6):
            raise ValueError('aspect conflicts with the final span squared / area')
        _set_many(g, [
            ('Span', 'XSec_1', span / planar_div),
            ('Root_Chord', 'XSec_1', root), ('Tip_Chord', 'XSec_1', root * taper),
        ])
    if airfoil:
        set_airfoil(g, airfoil)
    if te_close or te_trim or te_cap:
        set_airfoil_modifiers(g, te_close=te_close, te_trim=te_trim, te_cap=te_cap)
    _api("Update")()
    reads = _get_many(g, [
        ("TotalSpan", "WingGeom"), ("TotalProjectedSpan", "WingGeom"),
        ("TotalArea", "WingGeom"), ("TotalAR", "WingGeom"),
        ("Root_Chord", "XSec_1"), ("Tip_Chord", "XSec_1"), ("Taper", "XSec_1"),
    ])
    actual_span = reads[("WingGeom", "TotalSpan")]
    actual_projection = reads[("WingGeom", "TotalProjectedSpan")]
    actual_area = reads[("WingGeom", "TotalArea")]
    actual_ar = reads[("WingGeom", "TotalAR")]
    # OpenVSP WingGeom::ComputeTotalSpan/Area/ProjSpan multiplies single-side values by 2 whenever
    # GetSymFlag() != 0 (including axial symmetry where each of rot_n blades has span/area).
    if actual_span is None or abs(actual_span - span * expected_native_mult) > 1e-6 * max(1.0, span * expected_native_mult):
        raise ValueError(f"wing span readback {actual_span} != requested {span * expected_native_mult}")
    if actual_area is None or abs(actual_area - area * expected_native_mult) > 1e-6 * max(1.0, area * expected_native_mult):
        raise ValueError(f"wing area readback {actual_area} != requested {area * expected_native_mult}")
    if projected_span is not None and (actual_projection is None or not math.isclose(actual_projection, projected_span * expected_native_mult, rel_tol=1e-6)):
        raise ValueError(f"wing projected span readback {actual_projection} != requested {projected_span * expected_native_mult}")
    tip_le, tip_te = _wing_tip_coords(
        x, y, z, rotate_x,
        [{'span': span, 'sweep_le_deg': sweep_le_deg, 'dihedral_deg': dihedral_deg,
          'tip_chord': reads[("XSec_1", "Tip_Chord")]}],
        sym,
        geom_id=g,
    )
    return {
        "geom_id": g, "id": g, "name": name,
        "span": span if axial_sym else actual_span,
        "projected_span": (actual_projection / expected_native_mult) if (axial_sym and actual_projection is not None) else actual_projection,
        "parent": vsp.GetGeomParent(g),
        "area": area if axial_sym else actual_area,
        "aspect_ratio": (actual_ar / expected_native_mult) if (axial_sym and actual_ar is not None) else actual_ar,
        **({"copies": axial_n, "total_copies_area": area * axial_n} if axial_sym and axial_n else {}),
        "root_chord": reads[("XSec_1", "Root_Chord")],
        "tip_chord": reads[("XSec_1", "Tip_Chord")],
        "taper": reads[("XSec_1", "Taper")],
        "tip_le_xyz": tip_le, "tip_te_xyz": tip_te,
        "bbox": _mirrored_bbox_readback(g),
        "drivers": ["Span", "Root_Chord", "Tip_Chord"],
        "panel_parms": _wing_panel_parameters(g),
    }


_WING_PANEL_ALLOWED_KEYS = frozenset({
    'span', 'semi_span', 'root_chord', 'tip_chord', 'sweep_le_deg', 'dihedral_deg', 'twist_deg',
    'twist_location', 'tess_u', 'in_cluster', 'out_cluster', 'rotate_match_dihedral', 'airfoil',
})
_WING_PANEL_KEY_HINTS = {
    'sweep': 'sweep_le_deg',
    'sweep_deg': 'sweep_le_deg',
    'dihedral': 'dihedral_deg',
    'twist': 'twist_deg',
}


def add_wing_panels(name, panels, sym="xz", x=0.0, y=0.0, z=0.0, rotate_x=0.0, parent="", *,
                    position=None, rotation=None,
                    root_twist_deg=None, twist_location=None, cap_root=None, cap_tip=None,
                    cap_tess=None, tess_u=None, tess_w=None, rot_n=None, rotate_y=0.0, rotate_z=0.0,
                    rotate_match_dihedral=None, correct_thickness=None,
                    relative_dihedral=None, relative_twist=None,
                    le_cluster=None, te_cluster=None, te_close=None, te_trim=None, te_cap=None):
    """Create a multi-panel wing from contiguous trapezoids and verify its planform.

    Each panel MUST be a dict with `semi_span` (per-side panel span, recommended for `sym='xz'`) OR `span`
    (FULL-SPAN across both mirrored sides when `sym='xz'`, i.e. `sum(span) == TotalSpan` and `span == 2 * semi_span`):
    `{"semi_span": 2.0, "root_chord": 1.0, "tip_chord": 0.6, "sweep_le_deg": 0.0, "dihedral_deg": 0.0, "twist_deg": 0.0, "airfoil": "2412"}`.
    Optional per-panel keys (applied to XSec_1+): `in_cluster`, `out_cluster`, `rotate_match_dihedral`, `twist_location`, `tess_u`.
    Accepts `x/y/z` or `position=(x,y,z)`, `rotate_x/y/z` or `rotation=(rx,ry,rz)`.
    Optional wing-level kwargs: `root_twist_deg`, `twist_location`, `cap_root`, `cap_tip`, `cap_tess`, `rotate_match_dihedral`,
    `correct_thickness`, `relative_dihedral`, `relative_twist`, `le_cluster`, `te_cluster`, `te_close`, `te_trim`, `te_cap`.
    """
    if not isinstance(panels, (list, tuple)) or not 1 <= len(panels) <= 16:
        raise ValueError('panels must contain 1..16 trapezoids')
    (x, y, z), (rotate_x, rotate_y, rotate_z) = _resolve_pose(
        x, y, z, rotate_x, rotate_y, rotate_z, position=position, rotation=rotation,
    )
    sym, symmetry, axial_sym, axial_n = _parse_symmetry(sym, rot_n=rot_n)
    planar_div = 2 if symmetry != 0 else 1
    rows = []
    for index, panel in enumerate(panels):
        if not isinstance(panel, dict):
            raise ValueError(
                f'panel {index:d} must be a dict like {{"semi_span": 2.0, "root_chord": 1.0, "tip_chord": 0.6, '
                f'"sweep_le_deg": 0.0, "dihedral_deg": 0.0, "twist_deg": 0.0, "airfoil": "2412"}}, got {type(panel).__name__}: {panel!r}'
            )
        unknown_keys = sorted(set(panel) - _WING_PANEL_ALLOWED_KEYS)
        if unknown_keys:
            hints = [f"{k!r} -> {_WING_PANEL_KEY_HINTS[k]!r}" for k in unknown_keys if k in _WING_PANEL_KEY_HINTS]
            hint_str = f" (did you mean: {', '.join(hints)}?)" if hints else ""
            raise ValueError(
                f"panel {index:d} has unknown keys {unknown_keys}{hint_str}; "
                f"allowed keys: {sorted(_WING_PANEL_ALLOWED_KEYS)}"
            )
        has_span = 'span' in panel
        has_semi = 'semi_span' in panel
        if has_span and has_semi:
            raise ValueError(f'panel {index:d} cannot specify both span and semi_span; pass only one')
        if not has_span and not has_semi:
            raise ValueError(f'panel {index:d} needs numeric semi_span (per-side) or span (full-span), plus root_chord and tip_chord')
        try:
            raw_span = float(panel['semi_span']) * planar_div if has_semi else float(panel['span'])
            span, root, tip = raw_span, float(panel['root_chord']), float(panel['tip_chord'])
        except (KeyError, TypeError, ValueError) as exc:
            raise ValueError(f'panel {index:d} needs numeric semi_span/span, root_chord and tip_chord') from exc
        if min(span, root, tip) <= 0 or not all(math.isfinite(v) for v in (span, root, tip)):
            raise ValueError(f'panel {index:d} dimensions must be finite and positive')
        values = {
            'span': span, 'root_chord': root, 'tip_chord': tip,
            'sweep_le_deg': float(panel.get('sweep_le_deg', 0.0)),
            'dihedral_deg': float(panel.get('dihedral_deg', 0.0)),
            'twist_deg': float(panel.get('twist_deg', 0.0)),
            'twist_location': panel.get('twist_location', twist_location),
            'tess_u': panel.get('tess_u', tess_u),
            'in_cluster': panel.get('in_cluster'),
            'out_cluster': panel.get('out_cluster'),
            'rotate_match_dihedral': panel.get('rotate_match_dihedral'),
            'airfoil': panel.get('airfoil', '2412'),
        }
        if not all(math.isfinite(values[key]) for key in ('sweep_le_deg', 'dihedral_deg', 'twist_deg')):
            raise ValueError(f'panel {index:d} angles must be finite')
        if rows and not math.isclose(rows[-1]['tip_chord'], root, rel_tol=1e-6, abs_tol=1e-8):
            raise ValueError(f'panel {index:d} root_chord {root} does not match previous tip_chord {rows[-1]["tip_chord"]}')
        rows.append(values)
    span = sum(row['span'] for row in rows)
    area = sum(row['span'] * (row['root_chord'] + row['tip_chord']) / 2.0 for row in rows)
    g = _new_geometry("WING", name, parent, symmetry, axial_symmetry=axial_sym, rot_n=axial_n)
    surf = _api("GetXSecSurf")(g, 0)
    while _api("GetNumXSec")(surf) < len(rows) + 1:
        _api("InsertXSec")(g, 1, vsp.XS_FOUR_SERIES)
        surf = _api("GetXSecSurf")(g, 0)
    for index in range(len(rows)):
        _api("SetDriverGroup")(g, index + 1, vsp.SPAN_WSECT_DRIVER,
                               vsp.ROOTC_WSECT_DRIVER, vsp.TIPC_WSECT_DRIVER)
    if any(row['rotate_match_dihedral'] is False for row in rows):
        if rotate_match_dihedral is True:
            raise ValueError(
                'Conflicting rotate_match_dihedral: wing-level True overrides per-panel False in OpenVSP'
            )
        if rotate_match_dihedral is None:
            rotate_match_dihedral = False
            # Preserve OpenVSP's default matched-dihedral behavior on sibling panels that omitted the key.
            for row in rows:
                if row['rotate_match_dihedral'] is None:
                    row['rotate_match_dihedral'] = True
    all_parms = []
    if relative_dihedral is not None:
        all_parms.append(('RelativeDihedralFlag', 'WingGeom', 1.0 if relative_dihedral else 0.0))
    if relative_twist is not None:
        all_parms.append(('RelativeTwistFlag', 'WingGeom', 1.0 if relative_twist else 0.0))
    if rotate_match_dihedral is not None:
        all_parms.append(('RotateAirfoilMatchDideralFlag', 'WingGeom', 1.0 if rotate_match_dihedral else 0.0))
    if correct_thickness is not None:
        all_parms.append(('CorrectAirfoilthicknessFlag', 'WingGeom', 1.0 if correct_thickness else 0.0))
    if le_cluster is not None:
        all_parms.append(('LECluster', 'WingGeom', float(le_cluster)))
    if te_cluster is not None:
        all_parms.append(('TECluster', 'WingGeom', float(te_cluster)))
    if root_twist_deg is not None:
        all_parms.append(('Twist', 'XSec_0', float(root_twist_deg)))
    if twist_location is not None:
        all_parms.append(('Twist_Location', 'XSec_0', float(twist_location)))
    for index, row in enumerate(rows):
        grp = f'XSec_{index + 1:d}'
        all_parms.extend([
            ('Span', grp, row['span'] / planar_div),
            ('Root_Chord', grp, row['root_chord']),
            ('Tip_Chord', grp, row['tip_chord']),
            ('Sweep_Location', grp, 0),
            ('Sweep', grp, row['sweep_le_deg']),
            ('Dihedral', grp, row['dihedral_deg']),
            ('Twist', grp, row['twist_deg']),
        ])
        if row['twist_location'] is not None:
            all_parms.append(('Twist_Location', grp, float(row['twist_location'])))
        if row['tess_u'] is not None:
            all_parms.append(('SectTess_U', grp, int(row['tess_u'])))
        if row['in_cluster'] is not None:
            all_parms.append(('InCluster', grp, float(row['in_cluster'])))
        if row['out_cluster'] is not None:
            all_parms.append(('OutCluster', grp, float(row['out_cluster'])))
        if row['rotate_match_dihedral'] is not None:
            all_parms.append(('RotateMatchDideralFlag', grp, 1.0 if row['rotate_match_dihedral'] else 0.0))
    all_parms.extend([
        ('X_Rel_Location', 'XForm', float(x)), ('Y_Rel_Location', 'XForm', float(y)),
        ('Z_Rel_Location', 'XForm', float(z)), ('X_Rel_Rotation', 'XForm', float(rotate_x)),
    ])
    if rotate_y:
        all_parms.append(('Y_Rel_Rotation', 'XForm', float(rotate_y)))
    if rotate_z:
        all_parms.append(('Z_Rel_Rotation', 'XForm', float(rotate_z)))
    all_parms.extend(_end_cap_parms(cap_root, cap_tip, kind='WING', cap_tess=cap_tess))
    if tess_w is not None:
        all_parms.append(('Tess_W', 'Shape', int(tess_w)))
    _set_many(g, all_parms)
    for index, row in enumerate(rows + [rows[-1]]):
        if row['airfoil']:
            set_airfoil(g, row['airfoil'], stations=[index])
    if te_close or te_trim or te_cap:
        set_airfoil_modifiers(g, te_close=te_close, te_trim=te_trim, te_cap=te_cap)
    _api("Update")()
    reads = _get_many(g, [("TotalSpan", "WingGeom"), ("TotalArea", "WingGeom"), ("TotalAR", "WingGeom")])
    actual_span = reads[("WingGeom", "TotalSpan")]
    actual_area = reads[("WingGeom", "TotalArea")]
    actual_ar = reads[("WingGeom", "TotalAR")]
    expected_native_mult = 2.0 if axial_sym else 1.0
    if actual_span is None or abs(actual_span - span * expected_native_mult) > 1e-6 * max(1.0, span * expected_native_mult):
        raise ValueError(f"multi-panel span readback {actual_span} != requested {span * expected_native_mult}")
    if actual_area is None or abs(actual_area - area * expected_native_mult) > 1e-6 * max(1.0, area * expected_native_mult):
        raise ValueError(f"multi-panel area readback {actual_area} != requested {area * expected_native_mult}")
    tip_le, tip_te = _wing_tip_coords(x, y, z, rotate_x, rows, sym, geom_id=g)
    return {
        "geom_id": g, "id": g, "name": name,
        "span": span if axial_sym else actual_span,
        "area": area if axial_sym else actual_area,
        "aspect_ratio": (actual_ar / expected_native_mult) if (axial_sym and actual_ar is not None) else actual_ar,
        **({"copies": axial_n, "total_copies_area": area * axial_n} if axial_sym and axial_n else {}),
        "panels": len(rows),
        "tip_le_xyz": tip_le, "tip_te_xyz": tip_te,
        "bbox": _mirrored_bbox_readback(g),
        "panel_parms": _wing_panel_parameters(g),
    }


_FUSELAGE_SECTION_ALLOWED_KEYS = frozenset({'x', 'width', 'height', 'y', 'z', 'shape'})


def _fuselage_sections(length, sections):
    if not isinstance(sections, (list, tuple)) or not 2 <= len(sections) <= 64:
        raise ValueError('sections must contain 2..64 control stations')
    shapes = {'point', 'circle', 'ellipse', 'super_ellipse', 'rounded_rect'}
    aliases = {'round': 'rounded_rect', 'round_rect': 'rounded_rect', 'rect': 'rounded_rect'}
    rows = []
    for index, section in enumerate(sections):
        if not isinstance(section, dict):
            raise ValueError(
                f'section {index:d} must be a dict like {{"x": 0.0, "width": 0.8, "height": 0.8, "shape": "ellipse"}}, got {type(section).__name__}: {section!r}'
            )
        unknown_keys = sorted(set(section) - _FUSELAGE_SECTION_ALLOWED_KEYS)
        if unknown_keys:
            raise ValueError(
                f'fuselage section {index:d} has unknown keys {unknown_keys}; '
                f'allowed keys: {sorted(_FUSELAGE_SECTION_ALLOWED_KEYS)} '
                '(for skinning/edit_curve/parameters/cluster/rx/ry/rz use vk.add_loft_body)'
            )
        shape = aliases.get(str(section.get('shape', 'ellipse')).lower(), str(section.get('shape', 'ellipse')).lower())
        if shape not in shapes:
            raise ValueError(f'Unknown fuselage section shape {shape!r}')
        try:
            x = float(section['x'])
            width = float(section.get('width', 0.0))
            height = float(section.get('height', 0.0))
            y_off = float(section.get('y', 0.0))
            z_off = float(section.get('z', 0.0))
        except (KeyError, TypeError, ValueError) as exc:
            raise ValueError(f'section {index:d} needs numeric x and optional width/height/y/z') from exc
        if not math.isfinite(x) or x < 0 or x > length or not math.isfinite(y_off) or not math.isfinite(z_off):
            raise ValueError(f'section {index:d} x must be within 0..length and y/z finite')
        if shape != 'point' and (width <= 0 or height <= 0 or not math.isfinite(width) or not math.isfinite(height)):
            raise ValueError(f'section {index:d} needs positive finite width and height')
        if rows and x <= rows[-1]['x']:
            raise ValueError('fuselage sections must have increasing x')
        rows.append({'x': x, 'width': width, 'height': height, 'y': y_off, 'z': z_off, 'shape': shape})
    if rows[0]['x'] != 0 or not math.isclose(rows[-1]['x'], length, rel_tol=0, abs_tol=1e-9):
        raise ValueError('fuselage sections must start at x=0 and end at x=length')
    return rows


_FUSELAGE_PRESETS = {
    'ga_cabin': (
        (0.00, 0.00, 0.00, 0.00, 'point'),
        (0.06, 0.48, 0.44, -0.02, 'ellipse'),
        (0.16, 0.80, 0.72, -0.03, 'super_ellipse'),
        (0.28, 0.98, 0.96, 0.02, 'super_ellipse'),
        (0.45, 1.00, 1.00, 0.04, 'super_ellipse'),
        (0.62, 0.92, 0.88, 0.04, 'super_ellipse'),
        (0.78, 0.62, 0.60, 0.06, 'ellipse'),
        (0.92, 0.30, 0.34, 0.08, 'ellipse'),
        (1.00, 0.08, 0.12, 0.09, 'ellipse'),
    ),
    'uav_slender': (
        (0.00, 0.00, 0.00, 0.00, 'point'),
        (0.08, 0.45, 0.42, 0.00, 'ellipse'),
        (0.22, 0.86, 0.84, 0.00, 'ellipse'),
        (0.40, 1.00, 1.00, 0.00, 'ellipse'),
        (0.62, 0.92, 0.92, 0.00, 'ellipse'),
        (0.80, 0.64, 0.64, 0.02, 'ellipse'),
        (0.94, 0.30, 0.30, 0.03, 'ellipse'),
        (1.00, 0.12, 0.12, 0.04, 'ellipse'),
    ),
    'evtol_cabin': (
        (0.00, 0.00, 0.00, 0.00, 'point'),
        (0.08, 0.56, 0.50, -0.02, 'ellipse'),
        (0.20, 0.90, 0.84, -0.04, 'super_ellipse'),
        (0.36, 1.00, 1.00, -0.04, 'super_ellipse'),
        (0.56, 0.98, 0.98, -0.03, 'super_ellipse'),
        (0.74, 0.78, 0.80, 0.02, 'super_ellipse'),
        (0.88, 0.44, 0.50, 0.08, 'ellipse'),
        (1.00, 0.12, 0.16, 0.12, 'ellipse'),
    ),
    'transport': (
        (0.00, 0.00, 0.00, -0.04, 'point'),
        (0.04, 0.52, 0.50, -0.03, 'ellipse'),
        (0.11, 0.88, 0.88, -0.01, 'ellipse'),
        (0.20, 1.00, 1.00, 0.00, 'circle'),
        (0.74, 1.00, 1.00, 0.00, 'circle'),
        (0.86, 0.76, 0.78, 0.04, 'ellipse'),
        (0.95, 0.38, 0.42, 0.08, 'ellipse'),
        (1.00, 0.10, 0.12, 0.10, 'ellipse'),
    ),
    'supersonic': (
        (0.00, 0.00, 0.00, 0.00, 'point'),
        (0.12, 0.36, 0.34, 0.00, 'ellipse'),
        (0.26, 0.70, 0.68, 0.02, 'ellipse'),
        (0.42, 0.96, 0.94, 0.03, 'super_ellipse'),
        (0.58, 1.00, 0.96, 0.02, 'super_ellipse'),
        (0.76, 0.92, 0.88, 0.01, 'ellipse'),
        (0.90, 0.72, 0.70, 0.00, 'ellipse'),
        (1.00, 0.52, 0.52, 0.00, 'circle'),
    ),
}


def add_fuselage(name, length, max_width=None, max_height=None, x=0.0, y=0.0, z=0.0,
                 nose_type='point', tail_type='point', sections=None, sym='none', parent="", *,
                 width=None, height=None, preset=None, cap_min=None, cap_max=None,
                 position=None, rotation=None, rotate_x=0.0, rotate_y=0.0, rotate_z=0.0):
    """Create a native fuselage with aerodynamic presets, custom loft sections, and watertight end caps.

    Pass `(length, max_width, max_height)` (or `width=..., height=...`, optionally `preset='ga_cabin'|'uav_slender'|'evtol_cabin'|'transport'|'supersonic'`),
    OR pass `sections` as a list of dicts starting at x=0 and ending at x=length.
    `nose_type` and `tail_type` are retained for compatibility and must remain `"point"`;
    define other terminal shapes on the first/last `sections` stations.
    Non-point end stations are automatically flat-capped (`cap_max='flat'`) to prevent open edges unless `cap_max='none'`.
    """
    if width is not None:
        if max_width is not None and not math.isclose(float(width), float(max_width), rel_tol=1e-9, abs_tol=1e-9):
            raise ValueError('Pass either max_width or width, not conflicting values')
        max_width = width
    if height is not None:
        if max_height is not None and not math.isclose(float(height), float(max_height), rel_tol=1e-9, abs_tol=1e-9):
            raise ValueError('Pass either max_height or height, not conflicting values')
        max_height = height
    if nose_type != 'point' or tail_type != 'point':
        raise ValueError(
            'nose_type and tail_type only accept "point" for compatibility. '
            'For non-point ends, set shape/width/height on the first or last station in sections; '
            'non-point terminal sections are automatically flat-capped.'
        )
    if length <= 0 or (sections is None and (max_width is None) != (max_height is None)) or any(
        v is not None and (not math.isfinite(v) or v <= 0) for v in (length, max_width, max_height)
    ):
        raise ValueError('Fuselage dimensions must be positive; supply both width and height')
    if preset is not None:
        pkey = str(preset).strip().lower()
        if pkey not in _FUSELAGE_PRESETS:
            raise ValueError(f'Unknown fuselage preset {preset!r}; allowed: {sorted(_FUSELAGE_PRESETS)}')
        if sections is not None:
            raise ValueError('Pass either preset or sections, not both')
        if max_width is None or max_height is None:
            raise ValueError('Fuselage preset requires both max_width and max_height')
        sections = [
            {
                'x': length * xf,
                'width': max_width * wf,
                'height': max_height * hf,
                'z': max_height * zf,
                'shape': sh,
            }
            for xf, wf, hf, zf, sh in _FUSELAGE_PRESETS[pkey]
        ]
    (px, py, pz), (rx, ry, rz) = _resolve_pose(
        x, y, z, rotate_x, rotate_y, rotate_z, position=position, rotation=rotation,
    )
    pose_items = [
        (k, "XForm", v)
        for k, v in (
            ("X_Rel_Location", px), ("Y_Rel_Location", py), ("Z_Rel_Location", pz),
            ("X_Rel_Rotation", rx), ("Y_Rel_Rotation", ry), ("Z_Rel_Rotation", rz),
        )
        if v
    ]
    if sections is None and max_width is not None and max_height is not None:
        profile = (
            (0.0, 0.0, 'point'), (0.05, 0.47, 'ellipse'),
            (0.125, 0.70, 'ellipse'), (0.225, 0.87, 'ellipse'),
            (0.325, 0.95, 'ellipse'), (0.4375, 1.0, 'ellipse'),
            (0.5625, 1.0, 'ellipse'), (0.725, 0.92, 'ellipse'),
            (0.8625, 0.70, 'ellipse'), (0.95, 0.43, 'rounded_rect'),
            (1.0, 0.07, 'rounded_rect'),
        )
        sections = [{'x': length * f, 'width': max_width * s, 'height': max_height * s, 'shape': sh}
                    for f, s, sh in profile]
    rows = _fuselage_sections(length, sections) if sections is not None else None
    _, symmetry = _symmetry_mask(sym)
    g = _new_geometry("FUSELAGE", name, parent, symmetry)
    _set(g, "Length", "Design", float(length))
    surf = _api("GetXSecSurf")(g, 0)
    if rows is not None:
        while _api("GetNumXSec")(surf) > len(rows):
            _api("CutXSec")(g, _api("GetNumXSec")(surf) - 1)
            surf = _api("GetXSecSurf")(g, 0)
        while _api("GetNumXSec")(surf) < len(rows):
            _api("InsertXSec")(g, max(0, _api("GetNumXSec")(surf) - 2), vsp.XS_ELLIPSE)
            surf = _api("GetXSecSurf")(g, 0)
        shapes = {'point': vsp.XS_POINT, 'circle': vsp.XS_CIRCLE, 'ellipse': vsp.XS_ELLIPSE,
                  'super_ellipse': vsp.XS_SUPER_ELLIPSE, 'rounded_rect': vsp.XS_ROUNDED_RECTANGLE}
        for index, row in enumerate(rows):
            shape_key = row['shape']
            if shape_key == 'circle' and not math.isclose(row['width'], row['height'], rel_tol=1e-4, abs_tol=1e-5):
                shape_key = 'ellipse'
            _api("ChangeXSecShape")(surf, index, shapes[shape_key])
            section = _api("GetXSec")(surf, index)
            if shape_key != 'point' and hasattr(vsp, 'ResetXSecSkinParms'):
                _api("ResetXSecSkinParms")(section)
            _write_parm(_parm(section, 'XLocPercent', 'XSec'), row['x'] / length)
            if row.get('y'):
                _write_parm(_parm(section, 'YLocPercent', 'XSec'), row['y'] / length)
            if row.get('z'):
                _write_parm(_parm(section, 'ZLocPercent', 'XSec'), row['z'] / length)
            if shape_key != 'point':
                _api("SetXSecWidthHeight")(section, row['width'], row['height'])
                if shape_key == 'rounded_rect':
                    max_r = 0.45 * min(row['width'], row['height'])
                    req_r = row.get('radius')
                    eff_r = (
                        min(max(0.0, float(req_r)), max_r)
                        if req_r is not None
                        else min(0.2, 0.15 * min(row['width'], row['height']))
                    )
                    r_pid = _api("FindParm")(section, 'RoundRectXSec_Radius', 'XSecCurve')
                    if r_pid:
                        _write_parm(r_pid, eff_r)
                got_w, got_h = vsp.GetXSecWidth(section), vsp.GetXSecHeight(section)
                if not math.isclose(got_w, row['width'], rel_tol=1e-4, abs_tol=1e-5) or not math.isclose(got_h, row['height'], rel_tol=1e-4, abs_tol=1e-5):
                    raise ValueError(
                        f"Fuselage section {index} ({shape_key}) readback mismatch: "
                        f"expected=({row['width']}, {row['height']}) got=({got_w:.4f}, {got_h:.4f})"
                    )
        # Watertight end caps: auto flat-cap non-point ends unless explicitly disabled; never cap XS_POINT.
        def _is_none_cap(val):
            return val is None or val == 0 or (isinstance(val, str) and val.strip().lower() in ('none', 'point'))

        eff_cap_min = cap_min if cap_min is not None else ('flat' if rows[0]['shape'] != 'point' else None)
        eff_cap_max = cap_max if cap_max is not None else ('flat' if rows[-1]['shape'] != 'point' else None)
        if rows[0]['shape'] == 'point':
            if not _is_none_cap(eff_cap_min):
                raise ValueError('cap_min cannot be applied when station 0 is shape="point"')
            eff_cap_min = None
        if rows[-1]['shape'] == 'point':
            if not _is_none_cap(eff_cap_max):
                raise ValueError('cap_max cannot be applied when the last station is shape="point"')
            eff_cap_max = None
        cap_items = _end_cap_parms(eff_cap_min, eff_cap_max, kind='FUSELAGE')
        if cap_items:
            _set_many(g, cap_items)
        if pose_items:
            _set_many(g, pose_items)
        _api("Update")()
        return {
            "geom_id": g, "id": g, "name": name,
            "length": _get(g, "Length", "Design"), "sections": len(rows),
            "bbox": _mirrored_bbox_readback(g),
        }
    count = _api("GetNumXSec")(surf)
    for index in range(1, count - 1):
        section = _api("GetXSec")(surf, index)
        if max_width and max_height:
            _api("SetXSecWidthHeight")(section, float(max_width), float(max_height))
            if not math.isclose(vsp.GetXSecWidth(section), max_width) or not math.isclose(vsp.GetXSecHeight(section), max_height):
                raise ValueError('Fuselage section readback mismatch')
    if pose_items:
        _set_many(g, pose_items)
    _api("Update")()
    return {"geom_id": g, "id": g, "name": name, "length": _get(g, "Length", "Design"), "bbox": _mirrored_bbox_readback(g)}
