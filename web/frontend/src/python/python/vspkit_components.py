"""Generic native geometry components. Dimensions use the caller's native model units.

All receipts are native reads. BOR areas describe geometry, never propulsion.
COBRA is a procedural body (no native XSecSurf); editable loft sections belong to
FUSELAGE/STACK. Audits cover explicit pairs at discrete poses, not swept motion.
"""
from __future__ import annotations

import math
import re

from vspkit_aero import add_control_surface
from vspkit_airfoil import _xyz_rows
from vspkit_core import (
    _container_parm,
    _container_parm_map,
    _geom_type,
    _geometry_copies,
    _get,
    _lookup_container_parm,
    _new_geometry,
    _parm,
    _parse_symmetry,
    _resolve_pose,
    _set,
    _set_many,
    _unwrap_geom_id,
    _write_parm,
    vsp,
)
from vspkit_geometry import (
    _end_cap_parms,
    _mirrored_bbox_readback,
    add_prop,
    add_wing_panels,
    configure_actuator_disk,
)


def _finite(value, label, positive=False):
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or (positive and value <= 0):
        raise ValueError(label + ' must be finite' + (' and positive' if positive else ''))
    return float(value)


def _near(actual, expected, label):
    if not math.isfinite(actual) or not math.isclose(actual, expected, rel_tol=1e-6, abs_tol=1e-8):
        raise ValueError(f'{label} native readback {actual} != {expected}')
    return actual


def _new(kind, name, parent='', sym='none', rot_n=None):
    _, symmetry, axial_sym, axial_n = _parse_symmetry(sym, rot_n=rot_n)
    return _new_geometry(kind, name, parent, symmetry, axial_symmetry=axial_sym, rot_n=axial_n)


def _named(container, name):
    # A section/analysis has FindContainerParmIDs; geometry has GetGeomParmIDs.
    ids = vsp.FindContainerParmIDs(container)
    found = [p for p in ids if vsp.GetParmName(p) == name]
    if len(found) != 1:
        raise ValueError(f'Native parameter {name} has {len(found):d} matches; provide an unambiguous section/container')
    return found[0]


def _write(container, name, value):
    return _write_parm(_named(container, name), _finite(value, name))


def _parameters(container):
    return {vsp.GetParmName(p): vsp.GetParmVal(p) for p in vsp.FindContainerParmIDs(container)}


def fuselage_stations(geom, sample_count=32):
    """Read fuselage cross-sections as sampled points in the geometry-local frame.

    Returned coordinates come from OpenVSP ComputeXSecPnt and therefore reflect the
    native section shape and placement; they are not world coordinates. Use them to
    inspect candidate attachment stations, then verify proposed members with a full
    render and geometry/contact audit. This is read-only and does not call Update().
    """
    gid = _unwrap_geom_id(geom)
    if gid not in vsp.FindGeoms() or str(vsp.GetGeomTypeName(gid)).upper() != 'FUSELAGE':
        raise ValueError('fuselage_stations requires an existing native FUSELAGE geometry')
    if isinstance(sample_count, bool) or not isinstance(sample_count, int) or not 8 <= sample_count <= 128:
        raise ValueError('sample_count must be an integer in 8..128')
    surfaces = list(vsp.GetXSecSurfIDVec(gid))
    if not surfaces:
        raise ValueError('FUSELAGE has no native XSecSurf')

    def point_row(point):
        values = (float(point.x()), float(point.y()), float(point.z()))
        if not all(math.isfinite(value) for value in values):
            raise ValueError('Native fuselage section returned a non-finite coordinate')
        return [round(value, 6) for value in values]

    stations = []
    for surface_index, surf in enumerate(surfaces):
        for section_index in range(int(vsp.GetNumXSec(surf))):
            xsec = vsp.GetXSec(surf, section_index)
            points = [point_row(vsp.ComputeXSecPnt(xsec, i / sample_count)) for i in range(sample_count)]
            if not points:
                continue
            mins = [min(row[axis] for row in points) for axis in range(3)]
            maxs = [max(row[axis] for row in points) for axis in range(3)]
            lowest = min(points, key=lambda row: row[2])
            leftmost = min(points, key=lambda row: row[1])
            rightmost = max(points, key=lambda row: row[1])
            stations.append({
                'surface_index': surface_index,
                'section_index': section_index,
                'xsec_id': xsec,
                'shape': int(vsp.GetXSecShape(xsec)),
                'width': round(float(vsp.GetXSecWidth(xsec)), 6),
                'height': round(float(vsp.GetXSecHeight(xsec)), 6),
                'bounds_local': {'min': mins, 'max': maxs},
                'lower_surface_point_local': lowest,
                'leftmost_point_local': leftmost,
                'rightmost_point_local': rightmost,
                'sample_points_local': points,
            })
    if not stations:
        raise ValueError('FUSELAGE has no readable native cross-sections')
    return {
        'geom_id': gid,
        'coordinate_frame': 'geometry_local (not world coordinates)',
        'method': f'OpenVSP ComputeXSecPnt, {sample_count} uniformly spaced samples per closed section',
        'stations': stations,
    }


def geometry_readback(geom):
    """Native IDs, hierarchy, parameter catalogue and absolute per-surface bounds."""
    geom = _unwrap_geom_id(geom)
    rows = sorted(({'id': p, 'name': vsp.GetParmName(p), 'group': vsp.GetParmDisplayGroupName(p),
                    'value': vsp.GetParmVal(p)} for p in vsp.GetGeomParmIDs(geom)), key=lambda p: p['id'])
    boxes = [{'min': _xyz(vsp.GetGeomBBoxMin(geom, i, True)),
              'max': _xyz(vsp.GetGeomBBoxMax(geom, i, True))} for i in range(vsp.GetNumMainSurfs(geom))]
    return {
        'geom_id': geom, 'id': geom, 'name': vsp.GetGeomName(geom),
        'type': vsp.GetGeomTypeName(geom), 'parent': vsp.GetGeomParent(geom),
        'children': list(vsp.GetGeomChildren(geom)),
        'copies': _geometry_copies(geom),
        'bbox': _mirrored_bbox_readback(geom),
        'parameters': rows, 'bounding_boxes': boxes,
    }


def _xyz(vector):
    return _xyz_rows([vector])[0]


def _place(geom, xyz, rotation=None):
    if len(xyz) != 3:
        raise ValueError('position requires three coordinates')
    for axis, value in zip('XYZ', xyz, strict=False):
        _set(geom, axis + '_Rel_Location', 'XForm', _finite(value, 'position'))
    if rotation is not None:
        if len(rotation) != 3:
            raise ValueError('rotation requires three angles (rx, ry, rz) in degrees')
        for axis, value in zip('XYZ', rotation, strict=False):
            val = _finite(value, 'rotation')
            if val:
                _set(geom, axis + '_Rel_Rotation', 'XForm', val)


_BLEND_MODES = {
    'free': lambda: getattr(vsp, 'BLEND_FREE', 0),
    'angles': lambda: getattr(vsp, 'BLEND_ANGLES', 1),
    'match_in_le_trap': lambda: getattr(vsp, 'BLEND_MATCH_IN_LE_TRAP', 2),
    'match_in_te_trap': lambda: getattr(vsp, 'BLEND_MATCH_IN_TE_TRAP', 3),
    'match_out_le_trap': lambda: getattr(vsp, 'BLEND_MATCH_OUT_LE_TRAP', 4),
    'match_out_te_trap': lambda: getattr(vsp, 'BLEND_MATCH_OUT_TE_TRAP', 5),
    'match_in_angles': lambda: getattr(vsp, 'BLEND_MATCH_IN_ANGLES', 6),
    'match_le_angles': lambda: getattr(vsp, 'BLEND_MATCH_LE_ANGLES', 7),
}

_STACK_PRESETS = {
    'default': lambda: getattr(vsp, 'STACK_PRESET_DEFAULT', 0),
    'cylinder_endpts': lambda: getattr(vsp, 'STACK_PRESET_CYLINDER_ENDPTS', 1),
    'cylinder_endcaps': lambda: getattr(vsp, 'STACK_PRESET_CYLINDER_ENDCAPS', 2),
    'flowthru_outlip': lambda: getattr(vsp, 'STACK_PRESET_FLOWTHRU_OUTLIP_ORIG', 3),
    'flowthru_inlip': lambda: getattr(vsp, 'STACK_PRESET_FLOWTHRU_INLIP_ORIG', 4),
    'flowthru_mid': lambda: getattr(vsp, 'STACK_PRESET_FLOWTHRU_MID_ORIG', 5),
    'both_face_face': lambda: getattr(vsp, 'STACK_PRESET_BOTHFACEFACE', 6),
    'both_lip_face': lambda: getattr(vsp, 'STACK_PRESET_BOTHLIPFACE', 7),
    'both_face_lip': lambda: getattr(vsp, 'STACK_PRESET_BOTHFACELIP', 8),
    'both_lip_lip': lambda: getattr(vsp, 'STACK_PRESET_BOTHLIPLIP', 9),
    'out_face': lambda: getattr(vsp, 'STACK_PRESET_OUTFACE', 10),
    'out_lip': lambda: getattr(vsp, 'STACK_PRESET_OUTLIP', 11),
    'in_face': lambda: getattr(vsp, 'STACK_PRESET_INFACE', 12),
    'in_lip': lambda: getattr(vsp, 'STACK_PRESET_INLIP', 13),
    'flowpath_both': lambda: getattr(vsp, 'STACK_PRESET_FLOWPATH_BOTH', 14),
    'flowpath_in': lambda: getattr(vsp, 'STACK_PRESET_FLOWPATH_IN', 15),
    'flowpath_out': lambda: getattr(vsp, 'STACK_PRESET_FLOWPATH_OUT', 16),
}


def _side_quad(spec, fallback=(0.0, 0.0, 0.0, 0.0), label='skinning'):
    """Resolve scalar, 4-sequence [top, right, bottom, left], or side dict without -1e12 copy traps."""
    if isinstance(spec, (int, float)) and not isinstance(spec, bool):
        v = _finite(spec, label)
        return (v, v, v, v)
    if isinstance(spec, (list, tuple)) and len(spec) == 4:
        return tuple(_finite(v, label) for v in spec)
    if isinstance(spec, dict):
        names = ('top', 'right', 'bottom', 'left')
        unknown = set(spec) - set(names)
        if unknown:
            raise ValueError(f'{label} unknown side keys: {sorted(unknown)} (allowed: {names})')
        return tuple(
            _finite(spec[k], f'{label}.{k}') if k in spec else float(fallback[i])
            for i, k in enumerate(names)
        )
    raise ValueError(f'{label} requires a number, 4-tuple [top,right,bottom,left], or dict')


def set_xsec_skinning(geom_id, index, *, continuity=None, curve_basis=None,
                      all_sym=None, tb_sym=None, rl_sym=None,
                      angles=None, strengths=None, slews=None, curvatures=None,
                      left=None, right=None, clear=False):
    """Configure native XSec skinning continuity, tangent angles, strengths, slews, and curvatures.

    Handles OpenVSP 3.55.0 Skinning rules cleanly:
    - Endpoints (index=0 / last) write via XSEC_BOTH_SIDES (OpenVSP PrepRibs reads Left parms on both ends).
    - Strength/Slew automatically ensure AngleSet is active so ValidateParms never silently wipes Strength.
    - Side dicts preserve unspecified sides via readback (avoiding the -1e12 top->right/bottom copy trap).
    - `clear=True` uses native two-pass `ClearSkinningByID`.
    """
    gid = _unwrap_geom_id(geom_id)
    if gid not in vsp.FindGeoms():
        raise ValueError(f'Unknown native geometry ID: {gid}')
    surf = vsp.GetXSecSurf(gid, 0)
    n_xsec = int(vsp.GetNumXSec(surf))
    idx = int(index)
    if not 0 <= idx < n_xsec:
        raise ValueError(f'XSec index {idx} out of range 0..{n_xsec - 1}')
    xs = vsp.GetXSec(surf, idx)
    is_endpoint = idx == 0 or idx == n_xsec - 1
    if clear:
        vsp.ClearSkinningByID(xs)
        vsp.Update()
        return {
            'geom_id': gid, 'index': idx, 'xsec_id': xs, 'cleared': True,
            'continuity': int(vsp.GetXSecContinuity(xs)),
        }
    prows = _container_parm_map(xs)
    if curve_basis is not None:
        _write_parm(_lookup_container_parm(prows, 'CurveBasis', 'XSec', xs), 1.0 if curve_basis else 0.0)
    if continuity is not None:
        if isinstance(continuity, bool):
            raise ValueError('continuity must be 0 (C0), 1 (C1), or 2 (C2)')
        if isinstance(continuity, str):
            c_norm = continuity.strip().upper()
            cmap = {'C0': 0, 'C1': 1, 'C2': 2, '0': 0, '1': 1, '2': 2}
            if c_norm not in cmap:
                raise ValueError('continuity must be 0 (C0), 1 (C1), or 2 (C2)')
            cx = cmap[c_norm]
        else:
            cx = int(continuity)
        if not 0 <= cx <= 2:
            raise ValueError('continuity must be 0 (C0), 1 (C1), or 2 (C2)')
        if is_endpoint and cx > 0:
            raise ValueError(
                f'OpenVSP forces Continuity=0 at nose/tail endpoint stations '
                f'(got continuity={cx} at xsec_index={idx} of 0..{n_xsec - 1}); '
                f'omit continuity or set continuity=0 on station 0 and station {n_xsec - 1}'
            )
        vsp.SetXSecContinuity(xs, cx)

    cur_cont = int(vsp.GetXSecContinuity(xs))
    # Dropping C1/C2 -> C0 leaves *LR*Eq flags set in OpenVSP XSec::ValidateParms, silently clobbering right side.
    if cur_cont == 0 and ((continuity is not None and cx == 0) or left is not None or right is not None):
        for side_p in ('Top', 'Right', 'Bottom', 'Left'):
            for eq_p in ('Angle', 'Strength', 'Slew', 'Curve'):
                pname = f'{side_p}LR{eq_p}Eq'
                for dg, pn, pid in prows:
                    if pn == pname and (dg == 'XSec' or dg.startswith('XSec_')):
                        vsp.SetParmVal(pid, 0.0)
                        break

    side_left = getattr(vsp, 'XSEC_LEFT_SIDE', 1)
    side_right = getattr(vsp, 'XSEC_RIGHT_SIDE', 2)
    side_both = getattr(vsp, 'XSEC_BOTH_SIDES', 0)
    requested_checks = []

    def _apply_side(side_code, spec, read_side):
        if not isinstance(spec, dict):
            raise TypeError('skinning side spec must be a dict with optional angles/strengths/slews/curvatures')
        eff_side = side_both if is_endpoint else side_code
        verify_side = side_left if is_endpoint else read_side
        cur_ang = list(vsp.GetXSecTanAngles(xs, read_side))
        cur_str = list(vsp.GetXSecTanStrengths(xs, read_side))
        cur_slw = list(vsp.GetXSecTanSlews(xs, read_side))
        cur_crv = list(vsp.GetXSecCurvatures(xs, read_side))
        # ValidateParms overwrites LStrengthSet/LSlewSet from LAngleSet; ensure AngleSet=1 whenever writing strength/slew.
        if spec.get('angles') is not None:
            t, r, b, l_v = _side_quad(spec['angles'], cur_ang, 'angles')
            vsp.SetXSecTanAngles(xs, eff_side, t, r, b, l_v)
            requested_checks.append(('angles', verify_side, (t, r, b, l_v)))
        elif spec.get('strengths') is not None or spec.get('slews') is not None:
            vsp.SetXSecTanAngles(xs, eff_side, cur_ang[0], cur_ang[1], cur_ang[2], cur_ang[3])
        if spec.get('strengths') is not None:
            t, r, b, l_v = _side_quad(spec['strengths'], cur_str, 'strengths')
            if min(t, r, b, l_v) < 0:
                raise ValueError('skinning strengths must be nonnegative')
            vsp.SetXSecTanStrengths(xs, eff_side, t, r, b, l_v)
            requested_checks.append(('strengths', verify_side, (t, r, b, l_v)))
        if spec.get('slews') is not None:
            t, r, b, l_v = _side_quad(spec['slews'], cur_slw, 'slews')
            vsp.SetXSecTanSlews(xs, eff_side, t, r, b, l_v)
            requested_checks.append(('slews', verify_side, (t, r, b, l_v)))
        if spec.get('curvatures') is not None:
            t, r, b, l_v = _side_quad(spec['curvatures'], cur_crv, 'curvatures')
            vsp.SetXSecCurvatures(xs, eff_side, t, r, b, l_v)
            requested_checks.append(('curvatures', verify_side, (t, r, b, l_v)))

    if left is not None or right is not None:
        if any(x is not None for x in (angles, strengths, slews, curvatures)):
            raise ValueError('Pass either shared angles/strengths/slews/curvatures OR separate left/right dicts, not both')
        if is_endpoint and right is not None:
            raise ValueError('Endpoint stations (index 0 or last) only use one side; pass angles/strengths or left={...}')
        if right is not None and cur_cont >= 1:
            raise ValueError('Separate right tangents require continuity=0 (C0); C1/C2 forces right == left')
        if left is not None:
            _apply_side(side_left, left, side_left)
        if right is not None:
            _apply_side(side_right, right, side_right)
    elif any(x is not None for x in (angles, strengths, slews, curvatures)):
        _apply_side(
            side_both,
            {'angles': angles, 'strengths': strengths, 'slews': slews, 'curvatures': curvatures},
            side_left,
        )

    for flag_val, pname in ((all_sym, 'AllSym'), (tb_sym, 'TBSym'), (rl_sym, 'RLSym')):
        if flag_val is not None:
            _write_parm(_lookup_container_parm(prows, pname, 'XSec', xs), 1.0 if flag_val else 0.0)
    vsp.Update()
    if not any(flag_val is True for flag_val in (all_sym, tb_sym, rl_sym)):
        getters = {
            'angles': vsp.GetXSecTanAngles,
            'strengths': vsp.GetXSecTanStrengths,
            'slews': vsp.GetXSecTanSlews,
            'curvatures': vsp.GetXSecCurvatures,
        }
        for kind_k, vside, expected in requested_checks:
            actual = [float(x) for x in getters[kind_k](xs, vside)]
            for av, ev in zip(actual, expected, strict=False):
                if not math.isclose(av, ev, rel_tol=1e-4, abs_tol=1e-4):
                    raise ValueError(
                        f'Skinning {kind_k} readback mismatch at station {idx} '
                        f'(side={vside}): requested {list(expected)}, got {actual}'
                    )
    return {
        'geom_id': gid, 'index': idx, 'xsec_id': xs,
        'continuity': int(vsp.GetXSecContinuity(xs)),
        'left_angles': [round(float(x), 4) for x in vsp.GetXSecTanAngles(xs, side_left)],
        'left_strengths': [round(float(x), 4) for x in vsp.GetXSecTanStrengths(xs, side_left)],
        'right_angles': [round(float(x), 4) for x in vsp.GetXSecTanAngles(xs, side_right)],
        'right_strengths': [round(float(x), 4) for x in vsp.GetXSecTanStrengths(xs, side_right)],
    }


def add_skin_spine(geom_id, w01, *, name=None, lr_sym=None, tb_sym=None, stations=None):
    """Add an OpenVSP 3.55.0 custom SkinSpine at curve parameter w01 in (0, 1) (not 0.25/0.5/0.75)."""
    gid = _unwrap_geom_id(geom_id)
    if gid not in vsp.FindGeoms():
        raise ValueError(f'Unknown native geometry ID: {gid}')
    w = _finite(w01, 'w01')
    if not (0.0 < w < 1.0) or any(math.isclose(w, s, abs_tol=1e-4) for s in (0.0, 0.25, 0.5, 0.75, 1.0)):
        raise ValueError('w01 must lie in (0, 1) and not collide with standard sides 0, 0.25, 0.5, 0.75, 1.0')
    spine_idx = int(vsp.AddSkinSpine(gid, w))
    if spine_idx < 0:
        raise ValueError(
            f'Native AddSkinSpine({gid}, {w}) failed (geometry type {_geom_type(gid)} may not support SkinSpine '
            'or w01 collides with an existing spine)'
        )
    if name:
        vsp.SetSkinSpineName(gid, spine_idx, str(name))
    surf = vsp.GetXSecSurf(gid, 0)
    n_xsec = int(vsp.GetNumXSec(surf))
    if lr_sym is not None or tb_sym is not None:
        for i in range(n_xsec):
            sid = vsp.GetSkinSpineID(vsp.GetXSec(surf, i), spine_idx)
            if lr_sym is not None:
                _write_parm(vsp.GetSkinSpineParm(sid, 'LRSym'), 1.0 if lr_sym else 0.0)
            if tb_sym is not None:
                _write_parm(vsp.GetSkinSpineParm(sid, 'TBSym'), 1.0 if tb_sym else 0.0)
    applied = {}
    for st_idx, spec in (stations or {}).items():
        i = int(st_idx)
        if not 0 <= i < n_xsec:
            raise ValueError(f'SkinSpine station index {i} out of range 0..{n_xsec - 1}')
        if not isinstance(spec, dict):
            raise TypeError(f'SkinSpine stations[{i}] must be a dict')
        xs = vsp.GetXSec(surf, i)
        sid = vsp.GetSkinSpineID(xs, spine_idx)
        if 'left' in spec or 'right' in spec:
            side_pairs = (('L', spec.get('left')), ('R', spec.get('right')))
        else:
            side_pairs = (('L', spec), ('R', spec))
        for prefix, side_spec in side_pairs:
            if not isinstance(side_spec, dict):
                continue
            if 'angle' in side_spec:
                _write_parm(vsp.GetSkinSpineParm(sid, f'{prefix}AngleSet'), 1.0)
                _write_parm(vsp.GetSkinSpineParm(sid, f'{prefix}Angle'), _finite(side_spec['angle'], 'angle'))
            if 'strength' in side_spec:
                _write_parm(vsp.GetSkinSpineParm(sid, f'{prefix}AngleSet'), 1.0)
                _write_parm(vsp.GetSkinSpineParm(sid, f'{prefix}Strength'), _finite(side_spec['strength'], 'strength'))
            if 'slew' in side_spec:
                _write_parm(vsp.GetSkinSpineParm(sid, f'{prefix}AngleSet'), 1.0)
                _write_parm(vsp.GetSkinSpineParm(sid, f'{prefix}Slew'), _finite(side_spec['slew'], 'slew'))
        applied[i] = sid
    vsp.Update()
    return {'geom_id': gid, 'spine_index': spine_idx, 'name': vsp.GetSkinSpineName(gid, spine_idx),
            'w01': w, 'stations': applied}


def convert_xsec_to_edit(geom_id, index=0, *, curve_type=None, sym=None):
    """Convert an existing XSec to XS_EDIT_CURVE and return normalized control points & u vector."""
    gid = _unwrap_geom_id(geom_id)
    if gid not in vsp.FindGeoms():
        raise ValueError(f'Unknown native geometry ID: {gid}')
    surf = vsp.GetXSecSurf(gid, 0)
    if not surf:
        raise ValueError(f'Geometry {gid} ({_geom_type(gid)}) has no editable XSecSurf')
    n_xsec = int(vsp.GetNumXSec(surf))
    idx = int(index)
    if not 0 <= idx < n_xsec:
        raise ValueError(f'XSec index {idx} out of range 0..{n_xsec - 1}')
    curve_types = {'linear': getattr(vsp, 'LINEAR', 0), 'pchip': getattr(vsp, 'PCHIP', 1), 'cedit': getattr(vsp, 'CEDIT', 2)}
    if curve_type is not None:
        ck = str(curve_type).strip().lower()
        if ck not in curve_types:
            raise ValueError(f'curve_type must be one of {sorted(curve_types)}')
    if sym is not None:
        smap = {'none': getattr(vsp, 'SYM_NONE', 0), 'rl': getattr(vsp, 'SYM_RL', 1)}
        sk = str(sym).strip().lower()
        if sk not in smap:
            raise ValueError('EditCurve sym must be "none" or "rl"')
    vsp.ConvertXSecToEdit(gid, idx)
    xs = vsp.GetXSec(vsp.GetXSecSurf(gid, 0), idx)
    if curve_type is not None:
        vsp.EditXSecConvertTo(xs, curve_types[str(curve_type).strip().lower()])
    if sym is not None:
        smap = {'none': getattr(vsp, 'SYM_NONE', 0), 'rl': getattr(vsp, 'SYM_RL', 1)}
        _write_parm(_container_parm(xs, 'SymType', 'XSecCurve'), float(smap[str(sym).strip().lower()]))
    vsp.Update()
    return {
        'geom_id': gid, 'index': idx, 'xsec_id': xs,
        'u': list(vsp.GetEditXSecUVec(xs)),
        'points': _xyz_rows(vsp.GetEditXSecCtrlVec(xs, True)),
    }


_CHEVRON_ALLOWED_KEYS = frozenset({
    'type', 'number', 'count', 'on_duty', 'off_duty', 'peak_radius', 'valley_radius',
    'all_sym', 'tb_sym', 'rl_sym', 'amplitude',
    'top_amplitude', 'bottom_amplitude', 'right_amplitude', 'left_amplitude',
    'top_angle', 'bottom_angle', 'right_angle', 'left_angle',
    'top_slew', 'bottom_slew', 'right_slew', 'left_slew',
})


def _apply_chevron(xsec_id, spec):
    """Apply native Chevron nozzle parms on an XSec, fixing upstream Left/RightAmplitude name swap."""
    if not isinstance(spec, dict):
        raise TypeError('chevron must be a dict')
    unknown = sorted(set(spec) - _CHEVRON_ALLOWED_KEYS)
    if unknown:
        hints = []
        if 'peak' in unknown or 'valley' in unknown:
            hints.append("use 'amplitude' (or top/bottom/left/right_amplitude) plus 'peak_radius'/'valley_radius', not 'peak'/'valley'")
        hint_str = f" ({'; '.join(hints)})" if hints else ""
        raise ValueError(f"Unknown chevron keys {unknown}{hint_str}; allowed: {sorted(_CHEVRON_ALLOWED_KEYS)}")
    if 'number' in spec and 'count' in spec and float(spec['number']) != float(spec['count']):
        raise ValueError("Pass either chevron 'number' or alias 'count', not conflicting values")
    type_map = {
        'none': getattr(vsp, 'CHEVRON_NONE', 0),
        'partial': getattr(vsp, 'CHEVRON_PARTIAL', 1),
        'full': getattr(vsp, 'CHEVRON_FULL', 2),
    }
    ctype = spec.get('type', 'full')
    if isinstance(ctype, bool):
        raise ValueError('chevron type cannot be bool')
    code = type_map.get(str(ctype).strip().lower()) if isinstance(ctype, str) else int(ctype)
    if code is None or not 0 <= code <= 2:
        raise ValueError(f'Unknown chevron type {ctype!r} (allowed: none, partial, full)')
    prows = _container_parm_map(xsec_id)
    _write_parm(_lookup_container_parm(prows, 'Chevron_Type', 'Chevron', xsec_id), float(code))
    num_val = spec['number'] if 'number' in spec else spec.get('count')
    if num_val is not None:
        _write_parm(_lookup_container_parm(prows, 'Number', 'Chevron', xsec_id), _finite(num_val, 'chevron.number', True))
    for k, pname in (
        ('on_duty', 'On_Duty'), ('off_duty', 'Off_Duty'),
        ('peak_radius', 'Peak_Radius'), ('valley_radius', 'Valley_Radius'),
    ):
        if k in spec:
            _write_parm(_lookup_container_parm(prows, pname, 'Chevron', xsec_id), _finite(spec[k], f'chevron.{k}'))

    has_bottom = any(k in spec for k in ('bottom_amplitude', 'bottom_angle', 'bottom_slew'))
    has_left = any(k in spec for k in ('left_amplitude', 'left_angle', 'left_slew'))
    has_right = any(k in spec for k in ('right_amplitude', 'right_angle', 'right_slew'))
    has_side = has_bottom or has_left or has_right

    # OpenVSP XSecCurve.cpp:2247-2297 initializes AllSym=TBSym=RLSym=1 and overwrites
    # Bottom/Right/Left amplitudes, angles, AND slews whenever those sym flags remain 1.
    all_sym_eff = bool(spec['all_sym']) if 'all_sym' in spec else (not has_side)
    tb_sym_eff = bool(spec['tb_sym']) if 'tb_sym' in spec else (not has_bottom)
    rl_sym_eff = bool(spec['rl_sym']) if 'rl_sym' in spec else (not has_left)
    _write_parm(_lookup_container_parm(prows, 'AllSym', 'Chevron', xsec_id), 1.0 if all_sym_eff else 0.0)
    if not all_sym_eff:
        _write_parm(_lookup_container_parm(prows, 'TBSym', 'Chevron', xsec_id), 1.0 if tb_sym_eff else 0.0)
        _write_parm(_lookup_container_parm(prows, 'RLSym', 'Chevron', xsec_id), 1.0 if rl_sym_eff else 0.0)

    if 'amplitude' in spec:
        amp = _finite(spec['amplitude'], 'chevron.amplitude')
        _write_parm(_lookup_container_parm(prows, 'TopAmplitude', 'Chevron', xsec_id), amp)
        if not all_sym_eff:
            if not tb_sym_eff:
                _write_parm(_lookup_container_parm(prows, 'BottomAmplitude', 'Chevron', xsec_id), amp)
            # Upstream XSecCurve.cpp:167-168 swaps LeftAmplitude (geometric right) & RightAmplitude (geometric left).
            _write_parm(_lookup_container_parm(prows, 'LeftAmplitude', 'Chevron', xsec_id), amp)
            if not rl_sym_eff:
                _write_parm(_lookup_container_parm(prows, 'RightAmplitude', 'Chevron', xsec_id), amp)
    # Upstream XSecCurve.cpp:167-168 swaps LeftAmplitude and RightAmplitude Parm registration!
    for k, pname in (
        ('top_amplitude', 'TopAmplitude'),
        ('bottom_amplitude', 'BottomAmplitude'),
        ('right_amplitude', 'LeftAmplitude'),
        ('left_amplitude', 'RightAmplitude'),
        ('top_angle', 'Top_Angle'),
        ('bottom_angle', 'Bottom_Angle'),
        ('right_angle', 'Right_Angle'),
        ('left_angle', 'Left_Angle'),
        ('top_slew', 'Top_Slew'),
        ('bottom_slew', 'Bottom_Slew'),
        ('right_slew', 'Right_Slew'),
        ('left_slew', 'Left_Slew'),
    ):
        if k in spec:
            _write_parm(_lookup_container_parm(prows, pname, 'Chevron', xsec_id), _finite(spec[k], f'chevron.{k}'))


def _apply_chevron_to_stack(geom, chevron, *, has_explicit_outlet_lip=False):
    """Apply index-keyed or flat chevron spec to a STACK, avoiding STACK_LOOP closing & XS_POINT traps."""
    if not isinstance(chevron, dict) or not chevron:
        raise TypeError('chevron must be a non-empty dict or {station_idx: dict}')
    surf = vsp.GetXSecSurf(geom, 0)
    n_xs = int(vsp.GetNumXSec(surf))
    is_loop = int(round(_get(geom, 'OrderPolicy', 'Design') or 0)) == 1
    if all(isinstance(k, int) and not isinstance(k, bool) for k in chevron):
        for idx, cspec in chevron.items():
            if not 0 <= idx < n_xs:
                raise ValueError(f'chevron station index {idx} out of range 0..{n_xs - 1}')
            if is_loop and idx == n_xs - 1:
                raise ValueError(
                    f'Cannot apply chevron to STACK_LOOP closing station {idx} (copied from XSec_0); '
                    'target station 0 or the exhaust lip station instead.'
                )
            xs = vsp.GetXSec(surf, idx)
            if int(vsp.GetXSecShape(xs)) == int(vsp.XS_POINT):
                raise ValueError(f'Cannot apply chevron to XS_POINT station {idx}')
            _apply_chevron(xs, cspec)
        return
    # Flat dict: only query GetEngineOutletLipXSecID when EngineModel actually defines an outlet
    # (GeomIOType in {ENGINE_GEOM_INLET_OUTLET(2), ENGINE_GEOM_OUTLET(3)}) or caller bound outlet_lip,
    # because OpenVSP initializes m_EngineOutLipIndex=0 even when GeomIOType==NONE/INLET!
    target_xs = ''
    io_type = int(round(_get(geom, 'GeomIOType', 'EngineModel') or 0))
    has_engine_outlet = has_explicit_outlet_lip or io_type in (
        getattr(vsp, 'ENGINE_GEOM_INLET_OUTLET', 2),
        getattr(vsp, 'ENGINE_GEOM_OUTLET', 3),
    )
    get_out_lip = getattr(vsp, 'GetEngineOutletLipXSecID', None)
    if has_engine_outlet and callable(get_out_lip):
        cand = get_out_lip(geom)
        if cand and int(vsp.GetXSecShape(cand)) != int(vsp.XS_POINT):
            target_xs = cand
    if not target_xs:
        if is_loop:
            raise ValueError(
                'Flat chevron dict on a STACK_LOOP without an EngineModel outlet lip is ambiguous; '
                'pass {station_index: {...}} to select the nozzle lip station explicitly.'
            )
        last_xs = vsp.GetXSec(surf, n_xs - 1)
        if int(vsp.GetXSecShape(last_xs)) == int(vsp.XS_POINT):
            raise ValueError(
                f'Last station (index {n_xs - 1}) is XS_POINT and cannot carry chevrons; '
                'pass {station_index: {...}} for the desired non-point station.'
            )
        target_xs = last_xs
    _apply_chevron(target_xs, chevron)


def _aabb_gap(box_a, box_b):
    if not box_a or not box_b:
        return 0.0
    deltas = []
    for axis in range(3):
        d = max(0.0, box_a['min'][axis] - box_b['max'][axis], box_b['min'][axis] - box_a['max'][axis])
        deltas.append(d)
    return math.sqrt(sum(d * d for d in deltas))


def attach_to_surface(child, parent, *, mode='uv', u=None, w=None, l=None, m=0.5, n=0.5, eta=None,
                      r=None, s=0.5, t=0.5, u_01=True, l_01=True, rotate='comp',
                      offset=(0.0, 0.0, 0.0), rot_deg=None, mirror_with_parent=True,
                      allow_detached=False):
    """Parametrically attach a child geometry onto a parent surface (UV/LMN/EtaMN/RST/COMP).

    Defaults to `rotate='comp'` so pylons/nacelles/fairings on wings never twist 90 deg along span
    (unlike ATTACH_ROT_UV). When attaching onto a planar-mirrored parent (e.g., XZ-symmetric WING):
    - `mirror_with_parent=True` (default): mirrors the child about the parent's exact symmetry plane
      using `Sym_Ancestor = 0 if parent_anc == 0 else parent_anc + 1` and inheriting parent's
      `Sym_Ancestor_Origin_Flag` (preventing both single-side drops and the default `Sym_Ancestor=1`
      self-overlapping bug, even on offset parents or deep Fuselage->Wing->Pylon->Nacelle chains).
    - `mirror_with_parent=False`: clears child planar symmetry for single-side asymmetric mounts.
    - Guards against STACK station XDelta + attach_to_surface double-offset separation unless `allow_detached=True`.
    """
    cid = _unwrap_geom_id(child)
    pid = _unwrap_geom_id(parent)
    existing = set(vsp.FindGeoms())
    if not isinstance(cid, str) or not isinstance(pid, str) or cid not in existing or pid not in existing or cid == pid:
        raise ValueError('attach_to_surface requires two distinct existing native geometry IDs')
    trans_map = {
        'none': getattr(vsp, 'ATTACH_TRANS_NONE', 0),
        'comp': getattr(vsp, 'ATTACH_TRANS_COMP', 1),
        'uv': getattr(vsp, 'ATTACH_TRANS_UV', 2),
        'rst': getattr(vsp, 'ATTACH_TRANS_RST', 3),
        'lmn': getattr(vsp, 'ATTACH_TRANS_LMN', 4),
        'eta': getattr(vsp, 'ATTACH_TRANS_EtaMN', 5),
        'etamn': getattr(vsp, 'ATTACH_TRANS_EtaMN', 5),
    }
    rot_map = {
        'none': getattr(vsp, 'ATTACH_ROT_NONE', 0),
        'comp': getattr(vsp, 'ATTACH_ROT_COMP', 1),
        'uv': getattr(vsp, 'ATTACH_ROT_UV', 2),
        'rst': getattr(vsp, 'ATTACH_ROT_RST', 3),
        'lmn': getattr(vsp, 'ATTACH_ROT_LMN', 4),
        'eta': getattr(vsp, 'ATTACH_ROT_EtaMN', 5),
        'etamn': getattr(vsp, 'ATTACH_ROT_EtaMN', 5),
    }
    mkey = str(mode).strip().lower()
    rkey = str(rotate).strip().lower()
    if mkey not in trans_map:
        raise ValueError(f'Unknown attach mode {mode!r} (allowed: none, comp, uv, rst, lmn, eta)')
    if rkey not in rot_map:
        raise ValueError(f'Unknown attach rotate {rotate!r} (allowed: none, comp, uv, rst, lmn, eta)')
    ptype = _geom_type(pid)
    if (mkey in ('eta', 'etamn') or rkey in ('eta', 'etamn')) and ptype != 'WING':
        raise ValueError(f'Attach mode/rotate "eta" requires a WING parent (got {ptype}); use "lmn" or "uv" on bodies')

    vsp.SetGeomParent(cid, pid)
    if vsp.GetGeomParent(cid) != pid:
        raise ValueError('Native SetGeomParent readback mismatch')

    # OpenVSP attached children do NOT auto-mirror with a mirrored parent, and default Sym_Ancestor=1
    # mirrors a symmetric child about itself on one side! Inherit parent's exact symmetry plane
    # (Sym_Ancestor = 0 if parent is Global else parent_anc + 1, matching parent's Origin_Flag).
    raw_planar = _get(pid, 'Sym_Planar_Flag', 'Sym')
    parent_planar = 0 if raw_planar is None else int(round(raw_planar))
    sym_sync = 'unchanged'
    if parent_planar and mkey != 'none' and _geom_type(cid) != 'CONFORMAL':
        if mirror_with_parent:
            raw_anc = _get(pid, 'Sym_Ancestor', 'Sym')
            p_anc = 1 if raw_anc is None else int(round(raw_anc))
            c_anc = 0 if p_anc == 0 else p_anc + 1
            raw_orig = _get(pid, 'Sym_Ancestor_Origin_Flag', 'Sym')
            c_orig = 1.0 if raw_orig is None else float(int(round(raw_orig)))
            _set_many(cid, [
                ('Sym_Planar_Flag', 'Sym', float(parent_planar)),
                ('Sym_Ancestor', 'Sym', float(c_anc)),
                ('Sym_Ancestor_Origin_Flag', 'Sym', c_orig),
            ])
            sym_sync = f'mirrored_about_ancestor_{c_anc}'
        else:
            _set(cid, 'Sym_Planar_Flag', 'Sym', 0.0)
            sym_sync = 'cleared_single_side'

    parms = [
        ('Trans_Attach_Flag', 'Attach', float(trans_map[mkey])),
        ('Rots_Attach_Flag', 'Attach', float(rot_map[rkey])),
    ]
    if mkey == 'uv':
        u_val = 0.5 if u is None else _finite(u, 'u')
        w_val = 0.5 if w is None else _finite(w, 'w')
        parms.append(('U_01', 'Attach', 1.0 if u_01 else 0.0))
        parms.append(('U_Attach_Location' if u_01 else 'U_Attach_Location0N', 'Attach', u_val))
        # OpenVSP Attach group names the surface W parameter 'V_Attach_Location'.
        parms.append(('V_Attach_Location', 'Attach', w_val))
    elif mkey == 'lmn':
        l_val = 0.5 if l is None else _finite(l, 'l')
        parms.extend([
            ('L_01', 'Attach', 1.0 if l_01 else 0.0),
            ('L_Attach_Location' if l_01 else 'L_Attach_Location0Len', 'Attach', l_val),
            ('M_Attach_Location', 'Attach', _finite(m, 'm')),
            ('N_Attach_Location', 'Attach', _finite(n, 'n')),
        ])
    elif mkey in ('eta', 'etamn'):
        eta_val = 0.5 if eta is None else _finite(eta, 'eta')
        parms.extend([
            ('Eta_Attach_Location', 'Attach', eta_val),
            ('M_Attach_Location', 'Attach', _finite(m, 'm')),
            ('N_Attach_Location', 'Attach', _finite(n, 'n')),
        ])
    elif mkey == 'rst':
        r_val = 0.5 if r is None else _finite(r, 'r')
        parms.extend([
            ('R_01', 'Attach', 1.0),
            ('R_Attach_Location', 'Attach', r_val),
            ('S_Attach_Location', 'Attach', _finite(s, 's')),
            ('T_Attach_Location', 'Attach', _finite(t, 't')),
        ])
    _set_many(cid, parms)
    _place(cid, offset)
    if rot_deg is not None:
        if len(rot_deg) != 3:
            raise ValueError('rot_deg requires three angles (rx, ry, rz) in degrees')
        _set_many(cid, [
            (axis + '_Rel_Rotation', 'XForm', _finite(val, 'rot_deg'))
            for axis, val in zip('XYZ', rot_deg, strict=False)
        ])
    vsp.Update()
    if not allow_detached and mkey != 'none' and _geom_type(cid) == 'STACK':
        c_box = _mirrored_bbox_readback(cid)
        p_box = _mirrored_bbox_readback(pid)
        gap = _aabb_gap(c_box, p_box)
        if gap > 0.35:
            # Guard against STACK XSec_0 XDelta + attach_to_surface double-offset flying parts.
            x0_delta = None
            try:
                s0 = vsp.GetXSec(vsp.GetXSecSurf(cid, 0), 0)
                p_xd = vsp.FindParm(s0, 'XDelta', 'XSec')
                if p_xd:
                    x0_delta = float(vsp.GetParmVal(p_xd))
            except Exception:
                pass
            if x0_delta is not None and abs(x0_delta) > 0.2:
                vsp.SetGeomParent(cid, '')
                _set_many(cid, [('Trans_Attach_Flag', 'Attach', 0.0), ('Rots_Attach_Flag', 'Attach', 0.0)])
                vsp.Update()
                raise ValueError(
                    f'STACK double-offset detected on attach_to_surface: child STACK XSec_0 has XDelta={x0_delta:.3f} '
                    f'which stacked on top of parent attachment point, detaching child by {gap:.3f} units from parent! '
                    'Fix: start STACK stations at x=0.0 when using attach_to_surface, OR place at world position without '
                    'attach_to_surface, OR pass allow_detached=True if intentional.'
                )
    return {
        **geometry_readback(cid),
        'attached_to': pid,
        'mode': mkey,
        'rotate': rkey,
        'sym_sync': sym_sync,
        'total_surfaces': int(vsp.GetTotalNumSurfs(cid)),
        'copies': _geometry_copies(cid),
    }


def set_negative_volume(geom_id, enabled=True):
    """Toggle OpenVSP Negative_Volume_Flag (group 'Negative_Volume_Props') for CSG duct/cavity cutting.

    Raises if EngineModel/GeomIOType != ENGINE_GEOM_NONE because GeomEngine overrides Negative_Volume_Flag.
    """
    gid = _unwrap_geom_id(geom_id)
    if gid not in vsp.FindGeoms():
        raise ValueError(f'Unknown native geometry ID: {gid}')
    io_type = _get(gid, 'GeomIOType', 'EngineModel')
    if enabled and io_type is not None and int(round(io_type)) != getattr(vsp, 'ENGINE_GEOM_NONE', 0):
        raise ValueError(
            'OpenVSP ignores Negative_Volume_Flag whenever EngineModel/GeomIOType != ENGINE_GEOM_NONE; '
            'use EngineModel InletModeType/OutletModeType = *_NEG or *_NEG_ONLY instead, or set GeomIOType=0.'
        )
    _set(gid, 'Negative_Volume_Flag', 'Negative_Volume_Props', 1.0 if enabled else 0.0)
    vsp.Update()
    cfd_type = int(vsp.GetGeomVSPSurfCfdType(gid, 0)) if vsp.GetNumMainSurfs(gid) > 0 else None
    return {
        'geom_id': gid,
        'negative_volume': bool(enabled),
        'cfd_type': cfd_type,
        'note': 'Negative cutters must protrude slightly past outer skin at open ends for clean CompGeom CSG.',
    }


def add_stack_preset(name, preset='flowthru_inlip', *, parent='', position=None, rotation=None,
                     x=0.0, y=0.0, z=0.0, rotate_x=0.0, rotate_y=0.0, rotate_z=0.0,
                     sym='none', rot_n=None, engine=None, chevron=None, tess_u=None, tess_w=None):
    """Create a native STACK initialized via OpenVSP InitStackPreset (flow-through nacelle/inlet/nozzle)."""
    pos, rot = _resolve_pose(x, y, z, rotate_x, rotate_y, rotate_z, position=position, rotation=rotation)
    if isinstance(preset, int) and not isinstance(preset, bool):
        code = preset
        if not 0 <= code <= 16:
            raise ValueError(f'stack preset code {code} out of range 0..16')
    else:
        pk = str(preset).strip().lower()
        if pk not in _STACK_PRESETS:
            raise ValueError(f'Unknown stack preset {preset!r} (allowed: {sorted(_STACK_PRESETS)})')
        code = int(_STACK_PRESETS[pk]())
    geom = _new('STACK', name, parent, sym, rot_n=rot_n)
    vsp.InitStackPreset(geom, code)
    if tess_u is not None:
        surf = vsp.GetXSecSurf(geom, 0)
        for i in range(1, int(vsp.GetNumXSec(surf))):
            _set(geom, 'SectTess_U', f'XSec_{i:d}', int(tess_u))
    if tess_w is not None:
        _set(geom, 'Tess_W', 'Shape', int(tess_w))
    for key, val in (engine or {}).items():
        _set(geom, key, 'EngineModel', val)
    if chevron:
        _apply_chevron_to_stack(geom, chevron)
    _place(geom, pos, rot if any(rot) else None)
    vsp.Update()
    return {
        **geometry_readback(geom),
        'preset': preset,
        'preset_code': code,
        'num_xsec': int(vsp.GetNumXSec(vsp.GetXSecSurf(geom, 0))),
        'engine_stations': {
            vsp.GetParmName(p): vsp.GetParmVal(p)
            for p in vsp.GetGeomParmIDs(geom)
            if vsp.GetParmDisplayGroupName(p) == 'EngineModel'
        },
    }


def add_subsurface(geom_id, kind='rectangle', *, name=None, surf_index=0, u=0.5, w=0.5,
                   u_length=0.2, w_length=0.2, theta=0.0, test_type='inside',
                   const_type=None, const_val=None,
                   intersect_geom=None, register_wavedrag_flow=False, parameters=None):
    """Add a native SubSurface (rectangle, ellipse, line, finite_line, intersect) and optional WaveDrag flow tag."""
    gid = _unwrap_geom_id(geom_id)
    existing = set(vsp.FindGeoms())
    if gid not in existing:
        raise ValueError(f'Unknown native geometry ID: {gid}')
    ss_types = {
        'line': getattr(vsp, 'SS_LINE', 0),
        'rectangle': getattr(vsp, 'SS_RECTANGLE', 1),
        'ellipse': getattr(vsp, 'SS_ELLIPSE', 2),
        'finite_line': getattr(vsp, 'SS_FINITE_LINE', 5),
        'intersect': getattr(vsp, 'SS_INTERSECT', 7),
    }
    kk = str(kind).strip().lower()
    if kk not in ss_types:
        raise ValueError(f'Unknown subsurface kind {kind!r} (allowed: {sorted(ss_types)})')
    test_map = {'inside': 0.0, 'outside': 1.0, 'none': 2.0, 'gt': 0.0, 'lt': 1.0}
    tk = str(test_type).strip().lower()
    if tk not in test_map:
        raise ValueError('test_type must be inside, outside, gt, lt, or none')
    if kk in ('rectangle', 'ellipse'):
        u_f, w_f = _finite(u, 'u'), _finite(w, 'w')
        ul_f, wl_f = _finite(u_length, 'u_length', True), _finite(w_length, 'w_length', True)
        th_f = _finite(theta, 'theta')
    elif kk == 'line':
        cmap = {'u': 0.0, 'w': 1.0}
        ck = str(const_type).strip().lower() if const_type is not None else None
        if ck is not None and ck not in cmap:
            raise ValueError('const_type for line subsurface must be "u" or "w"')
        cval_f = _finite(const_val, 'const_val') if const_val is not None else None
    elif kk == 'intersect':
        if not intersect_geom:
            raise ValueError('kind="intersect" requires intersect_geom=<geom_id>')
        igid = _unwrap_geom_id(intersect_geom)
        if igid not in existing or igid == gid:
            raise ValueError('intersect_geom must be a distinct existing native geometry ID')

    ss_id = vsp.AddSubSurf(gid, int(ss_types[kk]), int(surf_index))
    if not ss_id:
        raise ValueError(f'Native AddSubSurf({gid}, {kk!r}, surf_index={surf_index}) failed')
    try:
        if name:
            vsp.SetSubSurfName(ss_id, str(name))
        prows = _container_parm_map(ss_id)
        if kk in ('rectangle', 'ellipse'):
            grp = 'SS_Rectangle' if kk == 'rectangle' else 'SS_Ellipse'
            for pname, val in (
                ('Center_U', u_f), ('Center_W', w_f),
                ('U_Length', ul_f), ('W_Length', wl_f),
                ('Theta', th_f), ('Test_Type', test_map[tk]),
            ):
                _write_parm(_lookup_container_parm(prows, pname, grp, ss_id), val)
        elif kk == 'line':
            if ck is not None:
                _write_parm(_lookup_container_parm(prows, 'Const_Line_Type', 'SubSurface', ss_id), cmap[ck])
            if cval_f is not None:
                _write_parm(_lookup_container_parm(prows, 'Value_01', 'SubSurface', ss_id), 1.0)
                _write_parm(_lookup_container_parm(prows, 'Const_Line_Value', 'SubSurface', ss_id), cval_f)
            _write_parm(_lookup_container_parm(prows, 'Test_Type', 'SubSurface', ss_id), test_map[tk])
        elif kk == 'intersect':
            vsp.SetIntersectSubSurfGeomID(ss_id, igid)
            vsp.IntersectSubSurf(ss_id)
        for key, val in (parameters or {}).items():
            _write(ss_id, key, val)
        if register_wavedrag_flow:
            vsp.AddWaveDragFlowSubSurf(ss_id)
        vsp.Update()
    except Exception:
        vsp.DeleteSubSurf(gid, ss_id)
        raise
    return {
        'geom_id': gid, 'subsurface_id': ss_id, 'kind': kk,
        'name': vsp.GetSubSurfName(ss_id),
        'register_wavedrag_flow': bool(register_wavedrag_flow),
    }


_LOFT_SECTION_ALLOWED_KEYS = frozenset({
    'x', 'y', 'z', 'y_delta', 'z_delta', 'width', 'height', 'shape',
    'rx', 'ry', 'rz', 'cluster', 'sect_tess_u', 'skinning',
    'parameters', 'edit_curve', 'file_points',
    'n', 'm', 'super_n', 'super_m', 'radius',
})


def add_loft_body(name, length=None, sections=None, kind='FUSELAGE', *, parent='',
                  position=None, rotation=None, x=0.0, y=0.0, z=0.0,
                  rotate_x=0.0, rotate_y=0.0, rotate_z=0.0,
                  parameters=None, loop=False, sym='none', rot_n=None,
                  order_policy=None, cap_min=None, cap_max=None, cap_tess=None, tess_w=None):
    """FUSELAGE/STACK station loft with Skinning/EditCurve/EndCap/Cluster, or native COBRA parameters.

    For station lofts, omitted length is the maximum local station x (not the last point on a loop).
    Each entry in `sections` MUST be a dict (NOT a tuple):
    `[{"x": 0.0, "width": 0.0, "height": 0.0, "shape": "point"}, {"x": 2.0, "width": 1.2, "height": 1.2, "z": -0.05, "shape": "ellipse"}, {"x": 10.0, "width": 0.0, "height": 0.0, "shape": "point"}]`.
    Accepts `position=(x,y,z)` or `x/y/z` and `rotation=(rx,ry,rz)` or `rotate_x/y/z`.
    Supported shapes: point, circle, ellipse, super_ellipse, rounded_rect, general_fuse, edit_curve, file_fuse.
    Optional per-station keys: y/z (FUSELAGE), y_delta/z_delta (STACK), rx/ry/rz (deg),
    cluster=(fwd, aft) (index >= 1), sect_tess_u (index >= 1), skinning={continuity: 0|1|2|'C0'|'C1'|'C2', curve_basis, angles, strengths, slews, left, right},
    parameters={native_name: value} (e.g. super_ellipse uses Super_M, Super_N), edit_curve={u, points, corner_radii?, r_vec?, sym?:'none'|'rl', curve_type?:'linear'|'pchip'|'cedit'},
    file_points=[[x, y, z], ...] (clockwise Right->Bottom->Left->Top->Right for shape='file_fuse').
    End caps cap_min/cap_max on FUSELAGE/STACK accept 'none'|'flat'|'round'|'edge'|'sharp' (0..4); omit when station 0/last is shape='point'.
    """
    pos, rot = _resolve_pose(x, y, z, rotate_x, rotate_y, rotate_z, position=position, rotation=rotation)
    rot_eff = rot if any(rot) else None
    kind = str(kind).upper()
    if kind not in {'FUSELAGE', 'STACK', 'COBRA'}:
        raise ValueError('kind must be FUSELAGE, STACK or COBRA')
    if kind == 'COBRA':
        if sections is not None or loop or length is not None:
            raise ValueError('Native COBRA has no editable XSecSurf/Length; use parameters XradN/XlenA or a FUSELAGE/STACK loft')
        geom = _new(kind, name, parent, sym, rot_n=rot_n)
        for key, value in (parameters or {}).items():
            _set(geom, key, 'Design', value)
        _place(geom, pos, rot_eff)
        return geometry_readback(geom)
    if not isinstance(sections, (list, tuple)) or not 2 <= len(sections) <= 32:
        raise ValueError('sections requires 2..32 native station dicts')
    if length is None:
        if not all(isinstance(row, dict) and 'x' in row for row in sections):
            raise ValueError('Inferring length requires station dicts with local x coordinates')
        length = max(_finite(row['x'], 'station x') for row in sections)
    length = _finite(length, 'length', True)
    shapes = {
        'point': vsp.XS_POINT,
        'circle': vsp.XS_CIRCLE,
        'ellipse': vsp.XS_ELLIPSE,
        'super_ellipse': vsp.XS_SUPER_ELLIPSE,
        'rounded_rect': vsp.XS_ROUNDED_RECTANGLE,
        'general_fuse': vsp.XS_GENERAL_FUSE,
        'file_fuse': getattr(vsp, 'XS_FILE_FUSE', 6),
        'edit_curve': vsp.XS_EDIT_CURVE,
    }
    shape_aliases = {'round': 'rounded_rect', 'round_rect': 'rounded_rect', 'rect': 'rounded_rect'}
    eff_policy = str(order_policy).strip().lower() if order_policy is not None else ('loop' if loop else None)
    if eff_policy == 'loop':
        loop = True
    if kind == 'FUSELAGE' and eff_policy is not None and eff_policy not in ('monotonic', 'loop', 'free'):
        raise ValueError('FUSELAGE order_policy must be monotonic, loop, or free')
    if kind == 'STACK' and eff_policy is not None and eff_policy not in ('free', 'loop'):
        raise ValueError('STACK order_policy must be free or loop')
    rows = []
    for idx, row in enumerate(sections):
        if not isinstance(row, dict):
            raise TypeError(
                f'add_loft_body sections[{idx:d}] must be a dict like '
                f'{{"x": 0.0, "width": 0.8, "height": 0.8, "shape": "ellipse"}}, got {type(row).__name__}: {row!r}'
            )
        if 'x' not in row:
            raise ValueError(f'add_loft_body sections[{idx:d}] is missing required key "x" (keys: {sorted(row)})')
        unknown_sec_keys = sorted(set(row) - _LOFT_SECTION_ALLOWED_KEYS)
        if unknown_sec_keys:
            raise ValueError(
                f'add_loft_body sections[{idx:d}] has unknown keys {unknown_sec_keys}; '
                f'allowed keys: {sorted(_LOFT_SECTION_ALLOWED_KEYS)}'
            )
        shape = row.get('shape', 'ellipse')
        if isinstance(shape, int) and not isinstance(shape, bool):
            shape = next((key for key, val in shapes.items() if val == shape), None)
        elif isinstance(shape, str):
            shape = shape_aliases.get(shape.strip().lower(), shape.strip().lower())
        if shape not in shapes:
            raise ValueError(f'Unsupported loft shape {shape!r} (allowed: {sorted(shapes)})')
        x = _finite(row['x'], 'station x')
        if not 0 <= x <= length:
            raise ValueError('station x outside length')
        width = _finite(row.get('width', 0), 'width', shape not in ('point', 'file_fuse'))
        height = _finite(row.get('height', 0), 'height', shape not in ('point', 'file_fuse'))
        if shape == 'file_fuse':
            if width < 0 or height < 0:
                raise ValueError('file_fuse width and height must be nonnegative')
            if (width > 0) != (height > 0):
                raise ValueError('file_fuse requires both positive width and height, or omit both to keep raw file_points scale')
        if shape == 'circle' and not math.isclose(width, height, rel_tol=1e-4, abs_tol=1e-5):
            shape = 'ellipse'
        if kind == 'FUSELAGE' and eff_policy not in ('loop', 'free') and rows and x <= rows[-1]['x']:
            raise ValueError('FUSELAGE monotonic stations require increasing x (pass order_policy="free" or "loop" otherwise)')
        rows.append({**row, 'x': x, 'shape': shape, 'width': width, 'height': height})
    if kind == 'FUSELAGE' and eff_policy == 'loop':
        if not (math.isclose(rows[0]['x'], length, abs_tol=1e-6) and math.isclose(rows[-1]['x'], length, abs_tol=1e-6)):
            raise ValueError('FUSELAGE order_policy="loop" requires first and last station at x == length (OpenVSP FUSE_LOOP locks both ends to XLocPercent=1.0)')
    elif eff_policy != 'free':
        if rows[0]['x'] != 0 or (not loop and rows[-1]['x'] != length):
            raise ValueError('Loft stations must start at 0 and end at length (except a closed loop or free policy)')
    if loop and any(rows[0][key] != rows[-1][key] for key in ('x', 'width', 'height', 'shape')):
        raise ValueError('Closed loop loft must close to the first station')
    geom = _new(kind, name, parent, sym, rot_n=rot_n)
    if kind == 'FUSELAGE':
        _set(geom, 'Length', 'Design', length)
        # Apply FUSE_FREE before writing stations so non-monotonic XLocPercent values aren't clamped;
        # defer FUSE_LOOP until after writing stations so EnforceOrder doesn't clamp XSec_last prematurely.
        if eff_policy in ('monotonic', 'free'):
            _set(geom, 'OrderPolicy', 'Design', 2.0 if eff_policy == 'free' else 0.0)
        elif eff_policy == 'loop':
            _set(geom, 'OrderPolicy', 'Design', 2.0)
    surface = vsp.GetXSecSurf(geom, 0)
    while vsp.GetNumXSec(surface) > len(rows):
        vsp.CutXSec(geom, vsp.GetNumXSec(surface)-1)
        surface = vsp.GetXSecSurf(geom, 0)
    while vsp.GetNumXSec(surface) < len(rows):
        vsp.InsertXSec(geom, max(0, vsp.GetNumXSec(surface)-2), vsp.XS_ELLIPSE)
        surface = vsp.GetXSecSurf(geom, 0)
    if vsp.GetNumXSec(surface) != len(rows):
        raise ValueError('Native station count differs')
    stations = []
    warnings = []
    previous = rows[0]['x'] if kind == 'STACK' and eff_policy == 'free' else 0.0
    curve_types = {
        'linear': getattr(vsp, 'LINEAR', 0),
        'pchip': getattr(vsp, 'PCHIP', 1),
        'cedit': getattr(vsp, 'CEDIT', 2),
    }
    # Propagate super_ellipse curve exponents passed in body-level `parameters`
    # as per-section defaults (Super_M/Super_N live on XS_SUPER_ELLIPSE XSecs, never body Design).
    body_params = dict(parameters or {})
    default_se_params = {}
    for se_key in ('Super_M', 'Super_N', 'Super_MaxWidthLoc'):
        if se_key in body_params:
            default_se_params[se_key] = body_params.pop(se_key)
    for index, row in enumerate(rows):
        vsp.ChangeXSecShape(surface, index, shapes[row['shape']])
        section = vsp.GetXSec(surface, index)
        if vsp.GetXSecShape(section) != shapes[row['shape']]:
            raise ValueError('Native station shape differs')
        # Upstream FuselageGeom initializes XSec_0/last with +-45 deg, 0.75 strength skinning tangents
        # meant for pointed ends; clear them on non-point stations so box/ellipse/open-end lofts do not
        # balloon outward by ~0.3536 m. Explicit per-station `skinning` is still applied afterward.
        if kind == 'FUSELAGE' and row['shape'] != 'point' and hasattr(vsp, 'ResetXSecSkinParms'):
            vsp.ResetXSecSkinParms(section)
        params_eff = dict(row.get('parameters') or {})
        row_shape = row['shape']
        if row_shape == 'super_ellipse':
            n_val = row.get('super_n', row.get('n'))
            m_val = row.get('super_m', row.get('m'))
            if n_val is not None:
                params_eff.setdefault('Super_N', _finite(n_val, 'super_ellipse n', True))
                if m_val is None:
                    params_eff.setdefault('Super_M', _finite(n_val, 'super_ellipse m', True))
            if m_val is not None:
                params_eff.setdefault('Super_M', _finite(m_val, 'super_ellipse m', True))
            for se_key, se_val in default_se_params.items():
                params_eff.setdefault(se_key, _finite(se_val, f'super_ellipse {se_key}', se_key != 'Super_MaxWidthLoc'))
        elif row_shape == 'rounded_rect':
            max_r = 0.45 * min(row['width'], row['height'])
            if row.get('radius') is not None:
                req_r = _finite(row['radius'], 'rounded_rect radius')
                params_eff.setdefault('RoundRectXSec_Radius', min(max(0.0, req_r), max_r) if max_r > 0 else 0.0)
            elif 'RoundRectXSec_Radius' in params_eff:
                req_r = _finite(params_eff['RoundRectXSec_Radius'], 'rounded_rect radius')
                params_eff['RoundRectXSec_Radius'] = min(max(0.0, req_r), max_r) if max_r > 0 else 0.0
            else:
                # OpenVSP defaults RoundRectXSec_Radius to 0.2 m, which inverts/collapses sections < 0.4 m.
                params_eff['RoundRectXSec_Radius'] = min(0.2, 0.15 * min(row['width'], row['height']))
        for key, value in params_eff.items():
            _write(section, key, value)
        if kind == 'FUSELAGE':
            _write(section, 'XLocPercent', row['x']/length)
            if row.get('y'):
                _write(section, 'YLocPercent', _finite(row['y'], 'station y') / length)
            if row.get('z'):
                _write(section, 'ZLocPercent', _finite(row['z'], 'station z') / length)
        else:
            x_delta = row['x'] if index == 0 else (row['x'] - previous)
            for key, value in [('XDelta', x_delta), ('YDelta', row.get('y_delta', 0)), ('ZDelta', row.get('z_delta', 0))]:
                _write(section, key, value)
        for rot_key, parm_name in (('rx', 'XRotate'), ('ry', 'YRotate'), ('rz', 'ZRotate')):
            if row.get(rot_key):
                _write(section, parm_name, _finite(row[rot_key], f'station {rot_key}'))
        if row.get('cluster') is not None:
            if index == 0:
                raise ValueError('FwdCluster/AftCluster only take effect on XSec_1+ (not index 0)')
            cl = row['cluster']
            if not isinstance(cl, (list, tuple)) or len(cl) != 2:
                raise ValueError('station cluster must be a 2-tuple (fwd_cluster, aft_cluster)')
            prows = _container_parm_map(section)
            _write_parm(_lookup_container_parm(prows, 'FwdCluster', 'XSec', section), _finite(cl[0], 'fwd_cluster', True))
            _write_parm(_lookup_container_parm(prows, 'AftCluster', 'XSec', section), _finite(cl[1], 'aft_cluster', True))
        if row.get('sect_tess_u') is not None:
            if index == 0:
                raise ValueError('SectTess_U only takes effect on XSec_1+ (not index 0)')
            _write_parm(_container_parm(section, 'SectTess_U', 'XSec'), float(int(row['sect_tess_u'])))
        if row['shape'] == 'file_fuse' and row.get('file_points'):
            fpts = row['file_points']
            if not isinstance(fpts, (list, tuple)) or len(fpts) < 5:
                raise ValueError('file_fuse file_points requires >= 5 closed CW XY-plane points (Right->Bottom->Left->Top->Right)')
            vec_pts = [vsp.vec3d(float(p[0]), float(p[1]), float(p[2]) if len(p) > 2 else 0.0) for p in fpts]
            err_before = int(vsp.GetNumTotalErrors()) if callable(getattr(vsp, 'GetNumTotalErrors', None)) else None
            vsp.SetXSecPnts(section, vec_pts)
            if err_before is not None and int(vsp.GetNumTotalErrors()) > err_before:
                raise ValueError(
                    f'Native SetXSecPnts rejected sections[{index}].file_points; '
                    'points must form a closed XY-plane section ordered Right->Bottom->Left->Top->Right.'
                )
        if row['shape'] == 'edit_curve' and row.get('edit_curve'):
            curve = row['edit_curve']
            u, raw_pts = curve['u'], curve['points']
            pts = [[float(p[0]), float(p[1]), float(p[2]) if len(p) > 2 else 0.0] for p in raw_pts]
            if 'corner_radii' in curve:
                radii = [_finite(r, 'corner_radii') for r in curve['corner_radii']]
            elif 'r_vec' in curve:
                radii = [_finite(r, 'r_vec') for r in curve['r_vec']]
            elif 'w' in curve:
                radii = [_finite(r, 'w') for r in curve['w']]
                if radii and all(math.isclose(r, 1.0, abs_tol=1e-6) for r in radii):
                    warnings.append(
                        f'sections[{index}].edit_curve["w"] is deprecated and maps to corner_radii (NOT NURBS weights); '
                        'all-1.0 values fillet every corner by 1.0 unit—pass corner_radii=[0.0]*N for sharp knots.'
                    )
                else:
                    warnings.append(f'sections[{index}].edit_curve["w"] is deprecated; rename to corner_radii.')
            else:
                radii = [0.0] * len(u)
            if any(r < 0.0 for r in radii):
                raise ValueError('edit_curve corner_radii must be nonnegative')
            ctype_key = str(curve.get('curve_type', 'linear')).strip().lower()
            if ctype_key not in curve_types:
                raise ValueError(f'Unsupported edit_curve curve_type {ctype_key!r} (allowed: linear, pchip, cedit)')
            if not 4 <= len(u) <= 128 or len(u) != len(pts) or len(u) != len(radii):
                raise ValueError('Editable curve requires 4..128 matched u/points/corner_radii')
            if ctype_key == 'cedit' and (len(pts) - 1) % 3 != 0:
                raise ValueError(f'edit_curve curve_type="cedit" requires 3k+1 control points (got {len(pts)})')
            if u[0] != 0 or u[-1] != 1 or any(a >= b for a, b in zip(u, u[1:], strict=False)) or pts[0] != pts[-1]:
                raise ValueError('Editable curve must be closed with increasing normalized u')
            # Default SymType on newly created XS_EDIT_CURVE is SYM_RL (discards 0.25<u<0.75!).
            # Unless caller explicitly asks for 'rl', use SYM_NONE when full-perimeter points are supplied.
            sym_req = curve.get('sym')
            if sym_req is None:
                has_left = any(0.25 < float(uv) < 0.75 for uv in u)
                sym_code = getattr(vsp, 'SYM_NONE', 0) if has_left else getattr(vsp, 'SYM_RL', 1)
            else:
                smap = {'none': getattr(vsp, 'SYM_NONE', 0), 'rl': getattr(vsp, 'SYM_RL', 1)}
                sk = str(sym_req).strip().lower()
                if sk not in smap:
                    raise ValueError('edit_curve sym must be "none" or "rl"')
                sym_code = smap[sk]
            _write_parm(_container_parm(section, 'SymType', 'XSecCurve'), float(sym_code))
            vsp.EditXSecConvertTo(section, curve_types[ctype_key])
            vec_pts = [vsp.vec3d(p[0], p[1], p[2]) for p in pts]
            vsp.SetEditXSecPnts(section, [float(v) for v in u], vec_pts, radii)
            actual = _xyz_rows(vsp.GetEditXSecCtrlVec(section, True))
            if ctype_key == 'linear' and sym_code == getattr(vsp, 'SYM_NONE', 0):
                if len(actual) != len(pts):
                    raise ValueError('Native editable point count differs')
                for a, b in zip(actual, pts, strict=False):
                    for av, bv in zip(a, b, strict=False):
                        _near(av, bv, 'editable point')
            elif not actual:
                raise ValueError('Native editable curve returned no control points')
        if row['shape'] != 'point' and (row['shape'] != 'file_fuse' or (row['width'] > 0 and row['height'] > 0)):
            vsp.SetXSecWidthHeight(section, row['width'], row['height'])
            vsp.Update()
            _near(vsp.GetXSecWidth(section), row['width'], 'section width')
            _near(vsp.GetXSecHeight(section), row['height'], 'section height')
        stations.append({'id': section, 'shape': vsp.GetXSecShape(section),
                         'width': vsp.GetXSecWidth(section), 'height': vsp.GetXSecHeight(section),
                         'x': row['x']})
        previous = row['x']
    # Apply loop OrderPolicy AFTER all stations are written so EnforceOrder never clamps deltas/XLoc prematurely.
    if kind == 'FUSELAGE' and eff_policy == 'loop':
        _set(geom, 'OrderPolicy', 'Design', 1.0)
    elif kind == 'STACK':
        _set(geom, 'OrderPolicy', 'Design', 1.0 if (eff_policy == 'loop' or loop) else 0.0)
    # Apply inline per-station skinning AFTER all XSecs exist so Continuity/ValidateParms sees full loft.
    for index, row in enumerate(rows):
        if row.get('skinning'):
            set_xsec_skinning(geom, index, **row['skinning'])
    eff_cap_min = 'none' if (rows[0]['shape'] == 'point' and isinstance(cap_min, str) and cap_min.strip().lower() == 'point') else cap_min
    eff_cap_max = 'none' if (rows[-1]['shape'] == 'point' and isinstance(cap_max, str) and cap_max.strip().lower() == 'point') else cap_max
    cap_items = _end_cap_parms(eff_cap_min, eff_cap_max, kind=kind, cap_tess=cap_tess)
    if cap_items:
        _set_many(geom, cap_items)
    if tess_w is not None:
        # OpenVSP quantizes Fuselage/Stack Tess_W to 4*k+1 or 8*k+1 (e.g. 36 -> 41, 48 -> 49); accept snapped readback cleanly.
        req_tw = max(5, int(round(_finite(tess_w, 'tess_w', True))))
        pid_tw = vsp.GetParm(geom, 'Tess_W', 'Shape')
        if not pid_tw:
            raise ValueError('Missing native Shape/Tess_W parameter')
        vsp.SetParmVal(pid_tw, float(req_tw))
        vsp.Update()
        got_tw = vsp.GetParmVal(pid_tw)
        if not math.isfinite(got_tw) or got_tw < 5.0 or abs(got_tw - req_tw) > 8.0:
            raise ValueError(f'native readback mismatch for Shape/Tess_W: requested {req_tw}, got {got_tw}')
    for key, value in body_params.items():
        _set(geom, key, 'Design', value)
    _place(geom, pos, rot_eff)
    vsp.Update()
    out = {**geometry_readback(geom), 'stations': stations, 'loop': bool(loop)}
    if warnings:
        out['warnings'] = warnings
    return out


def add_multi_wing(name, panels=None, *, sections=None, blends=None, controls=None, parent='', **placement):
    """One WING with multiple panels, validated BlendWingSect modes and control groups.

    Each item in `panels` (or alias `sections`) must be a dict: `{"span": 4.0, "root_chord": 1.0, "tip_chord": 0.7, "sweep_le_deg": 2.0, "dihedral_deg": 3.0, "twist_deg": 0.0, "airfoil": "2412"}`.
    `blends` maps station index to `{In/Out}{LE/TE}{Mode/Sweep/Dihedral/Strength}` (Mode accepts int 0..7 or string e.g. 'angles', 'match_in_le_trap', 'match_in_angles').
    Validates OpenVSP BlendWingSect dependency rules and detects any silent ValidateParms mode downgrade.
    `controls` is a list of dicts matching `add_control_surface` kwargs.
    """
    if panels is None and sections is not None:
        panels = sections
    elif panels is not None and sections is not None:
        raise ValueError('Pass either panels or alias sections, not both')
    if panels is None:
        raise ValueError('add_multi_wing requires panels=[...]')
    result = add_wing_panels(name, panels, parent=parent, **placement)
    geom = result['geom_id']
    n_panels = len(panels)
    valid_keys = {side + edge + suffix for side in ('In', 'Out') for edge in ('LE', 'TE') for suffix in ('Mode', 'Sweep', 'Dihedral', 'Strength')}
    blend_warnings = []
    mode_requests = {}
    for index, values in (blends or {}).items():
        idx = int(index)
        if not 0 <= idx <= n_panels:
            raise ValueError('Blend station out of range')
        if not isinstance(values, dict):
            raise TypeError(f'add_multi_wing blends[{index!r}] must be a dict, got {type(values).__name__}')
        grp = f'XSec_{idx:d}'
        # Write Mode parms BEFORE Sweep/Dihedral/Strength so OpenVSP enables angle drivers first.
        mode_items = []
        val_items = []
        for key, value in values.items():
            if key not in valid_keys:
                raise ValueError('Unknown BlendWingSect parameter ' + key)
            if key.endswith('Mode'):
                if isinstance(value, bool):
                    raise ValueError(f'BlendWingSect {key} cannot be bool')
                if isinstance(value, str):
                    mk = value.strip().lower()
                    if mk not in _BLEND_MODES:
                        raise ValueError(f'Unknown BlendWingSect mode {value!r} (allowed: {sorted(_BLEND_MODES)})')
                    code = int(_BLEND_MODES[mk]())
                else:
                    code = int(value)
                if not 0 <= code <= 7:
                    raise ValueError(f'BlendWingSect {key}={code} out of range 0..7')
                if idx == 0 and key.startswith('In') and code != 0:
                    raise ValueError(f'Root station XSec_0 forces {key}=BLEND_FREE (0)')
                if idx == n_panels and key.startswith('Out') and code != 0:
                    raise ValueError(f'Tip station XSec_{n_panels} forces {key}=BLEND_FREE (0)')
                mode_items.append((key, code))
                mode_requests[(idx, key)] = code
            else:
                fval = _finite(value, key)
                if key.endswith('Strength') and fval > 1.5:
                    blend_warnings.append(f'XSec_{idx}/{key}={fval} > 1.5 may cause S-curve self-intersection')
                val_items.append((key, fval))
        for key, code in mode_items:
            vsp.SetParmVal(_parm(geom, key, grp), float(code))
        vsp.Update()
        for key, fval in val_items:
            _set(geom, key, grp, fval)
    if mode_requests:
        vsp.Update()
        for (idx, key), req_code in mode_requests.items():
            actual = int(round(_get(geom, key, f'XSec_{idx:d}') or 0))
            if actual != req_code:
                raise ValueError(
                    f'BlendWingSect XSec_{idx}/{key} was silently downgraded by OpenVSP from {req_code} to {actual}. '
                    'Note: MATCH_IN_ANGLES/MATCH_LE_ANGLES require upstream BLEND_ANGLES (1), NOT MATCH_*_TRAP.'
                )
    bound = []
    for idx, row in enumerate(controls or []):
        if not isinstance(row, dict):
            raise TypeError(f'add_multi_wing controls[{idx:d}] must be a dict of add_control_surface kwargs, got {type(row).__name__}')
        bound.append(add_control_surface(geom, **row))
    out = {**result, 'readback': geometry_readback(geom), 'controls': bound,
           'set_scope': 'one native WING geom_id; cannot split BlendWingSect into sets'}
    if blend_warnings:
        out['blend_warnings'] = blend_warnings
    return out


def planar_slices(geom_ids, count=9, axis=(1,0,0), measure_duct=False):
    """Native tessellated PlanarSlice estimate; never a STACK native area parameter."""
    if not isinstance(count, int) or not 2 <= count <= 200 or len(axis) != 3 or not any(axis):
        raise ValueError('Slice count requires 2..200 and a nonzero axis')
    if not all(isinstance(v, (int,float)) and math.isfinite(v) for v in axis):
        raise ValueError('Slice axis must be finite')
    ids = {_unwrap_geom_id(item) for item in geom_ids}
    if not ids or ids - set(vsp.FindGeoms()): raise ValueError('Invalid slice geometry IDs')
    # Use an existing user set temporarily; restore membership and generated mesh geoms.
    index = vsp.GetNumSets()-1
    before = set(vsp.GetGeomSetAtIndex(index))
    geoms = set(vsp.FindGeoms())
    try:
        for geom in geoms:
            vsp.SetSetFlag(geom,index,geom in ids)
            if vsp.GetSetFlag(geom,index) != (geom in ids): raise ValueError('Native slice set differs')
        vsp.SetAnalysisInputDefaults('PlanarSlice')
        for key,values in {'Set':[index],'NumSlices':[count],'AutoBoundFlag':[1],'MeasureDuct':[int(measure_duct)],'UseModeFlag':[0]}.items():
            vsp.SetIntAnalysisInput('PlanarSlice',key,values)
            if list(vsp.GetIntAnalysisInput('PlanarSlice',key)) != values: raise ValueError('Native slice input differs')
        vsp.SetVec3dAnalysisInput('PlanarSlice','Norm',[vsp.vec3d(float(axis[0]), float(axis[1]), float(axis[2]))])
        actual_axis = _xyz(vsp.GetVec3dAnalysisInput('PlanarSlice','Norm')[0])
        for a,b in zip(actual_axis,axis, strict=False): _near(a,b,'slice axis')
        rid = vsp.ExecAnalysis('PlanarSlice')
        area = list(vsp.GetDoubleResults(rid,'Slice_Area'))
        positions = list(vsp.GetDoubleResults(rid,'Slice_Loc'))
        if len(area) != count or len(positions) != count or any(not math.isfinite(v) or v < 0 for v in area):
            raise ValueError('Native PlanarSlice returned invalid area distribution')
        return {'result_id':rid,'locations':positions,'areas':area,'method':'native_PlanarSlice_tessellated_estimate',
                'axis':list(axis),'measure_duct':bool(measure_duct)}
    finally:
        for geom in set(vsp.FindGeoms())-geoms: vsp.DeleteGeom(geom)
        for geom in geoms:
            vsp.SetSetFlag(geom,index,geom in before)
            if vsp.GetSetFlag(geom,index) != (geom in before): raise ValueError('Slice set restoration differs')


def add_flow_duct(name, diameter=None, *, kind='BODYOFREVOLUTION', chord=None, thickness_ratio=.08,
                  angle_deg=0., camber=0.0, camber_loc=0.4, airfoil=None, sections=None, length=None,
                  loop=False, engine=None, engine_xsecs=None, chevron=None,
                  order_policy=None, cap_min=None, cap_max=None, cap_tess=None, tess_w=None,
                  slice_count=None, parent='', position=None, rotation=None,
                  x=0.0, y=0.0, z=0.0, rotate_x=0.0, rotate_y=0.0, rotate_z=0.0, sym='none'):
    """Create a flow-through BODYOFREVOLUTION shroud or multi-station STACK inlet/nozzle duct.

    For kind='STACK', pass `sections=[{"x": 0.0, "shape": "circle"|"ellipse"|"rounded_rect", "width": ..., "height": ...}, ...]`
    (optional `length` inferred from sections), `loop=True` for closed annular nacelles, `engine_xsecs={inlet_face|inlet_lip|outlet_face|outlet_lip: idx}`,
    and optional `chevron={"number": 8, "amplitude": 0.08, "peak_radius": 0.02, "valley_radius": 0.02}` for serrated stealth/acoustic nozzles.
    Accepts `position=(x,y,z)` or `x/y/z`, and `rotation=(rx,ry,rz)` or `rotate_x/y/z`.
    For kind='BODYOFREVOLUTION', pass `diameter`, `chord` (default 1.0, or alias `length`), `thickness_ratio`, and optional NACA/CST `airfoil`.
    """
    pos, rot = _resolve_pose(x, y, z, rotate_x, rotate_y, rotate_z, position=position, rotation=rotation)
    rot_eff = rot if any(rot) else None
    kind = kind.upper()
    if kind == 'STACK':
        result = add_loft_body(
            name, length, sections, kind='STACK', loop=loop, parent=parent,
            position=pos, rotation=rot_eff, sym=sym, order_policy=order_policy,
            cap_min=cap_min, cap_max=cap_max, cap_tess=cap_tess, tess_w=tess_w,
        )
        geom = result['geom_id']
        for key, value in (engine or {}).items():
            _set(geom, key, 'EngineModel', value)
        if engine_xsecs:
            if not isinstance(engine_xsecs, dict):
                raise TypeError('engine_xsecs must be a dict mapping inlet_face/inlet_lip/outlet_face/outlet_lip to station index or xsec_id')
            surf = vsp.GetXSecSurf(geom, 0)
            n_xs = int(vsp.GetNumXSec(surf))
            xsec_setters = {
                'inlet_face': (vsp.SetEngineInletFaceXSecID, getattr(vsp, 'GetEngineInletFaceXSecID', None)),
                'inlet_lip': (vsp.SetEngineInletLipXSecID, getattr(vsp, 'GetEngineInletLipXSecID', None)),
                'outlet_face': (vsp.SetEngineOutletFaceXSecID, getattr(vsp, 'GetEngineOutletFaceXSecID', None)),
                'outlet_lip': (vsp.SetEngineOutletLipXSecID, getattr(vsp, 'GetEngineOutletLipXSecID', None)),
            }
            for role, ref in engine_xsecs.items():
                if role not in xsec_setters:
                    raise ValueError(f'Unknown engine_xsecs role {role!r} (allowed: {sorted(xsec_setters)})')
                if isinstance(ref, int) and not isinstance(ref, bool):
                    if not 0 <= ref < n_xs:
                        raise ValueError(f'engine_xsecs[{role!r}] index {ref} out of range 0..{n_xs - 1}')
                    xs_id = vsp.GetXSec(surf, ref)
                else:
                    xs_id = str(ref)
                setter, getter = xsec_setters[role]
                setter(geom, xs_id)
                if callable(getter) and getter(geom) != xs_id:
                    raise ValueError(f'Native engine_xsecs[{role!r}] readback mismatch for XSec {xs_id!r}')
        if chevron:
            _apply_chevron_to_stack(geom, chevron, has_explicit_outlet_lip='outlet_lip' in (engine_xsecs or {}))
        if engine or engine_xsecs or chevron:
            vsp.Update()
        result['engine_stations'] = {vsp.GetParmName(p): vsp.GetParmVal(p) for p in vsp.GetGeomParmIDs(geom)
                                     if vsp.GetParmDisplayGroupName(p) == 'EngineModel'}
        if slice_count is not None:
            result['area_estimate'] = planar_slices([geom], slice_count, measure_duct=loop)
        result['area_scope'] = 'No native A0/Amin/Ae on STACK; only explicit PlanarSlice estimates.'
        return result
    if kind not in {'BOR','BODYOFREVOLUTION'}: raise ValueError('Duct kind must be BOR or STACK')
    if length is not None and chord is not None:
        raise ValueError('Pass either chord or length for BODYOFREVOLUTION, not both')
    if chord is None:
        chord = length if length is not None else 1.0
    diameter = _finite(diameter,'diameter',True)
    _finite(chord,'chord',True); _finite(thickness_ratio,'thickness_ratio',True)
    geom = _new('BODYOFREVOLUTION',name,parent,sym)
    for key,value in [('Mode',vsp.BOR_FLOWTHROUGH),('Diameter',diameter),('Angle',angle_deg)]:
        _set(geom,key,'Design',value)
    if isinstance(airfoil, dict):
        if 'upper' not in airfoil or 'lower' not in airfoil:
            raise ValueError("BOR CST airfoil dict requires 'upper' and 'lower' coefficient lists")
        upper = [_finite(c, 'cst upper') for c in airfoil['upper']]
        lower = [_finite(c, 'cst lower') for c in airfoil['lower']]
        if not upper or not lower:
            raise ValueError('BOR CST airfoil requires non-empty upper and lower coefficient lists')
        vsp.ChangeBORXSecShape(geom, vsp.XS_CST_AIRFOIL)
        if vsp.GetBORXSecShape(geom) != vsp.XS_CST_AIRFOIL:
            raise ValueError('BOR CST airfoil profile differs')
        vsp.SetBORUpperCST(geom, len(upper) - 1, upper)
        vsp.SetBORLowerCST(geom, len(lower) - 1, lower)
        _write(geom, 'Chord', chord)
    else:
        vsp.ChangeBORXSecShape(geom,vsp.XS_FOUR_SERIES)
        if vsp.GetBORXSecShape(geom) != vsp.XS_FOUR_SERIES: raise ValueError('BOR profile differs')
        eff_camber, eff_camber_loc, eff_tc = _finite(camber, 'camber'), _finite(camber_loc, 'camber_loc'), thickness_ratio
        if airfoil is not None:
            m = re.fullmatch(r'(?:naca[\s_-]*)?(\d{4})', str(airfoil).strip(), re.I) if isinstance(airfoil, str) else None
            if not m:
                raise ValueError(
                    f"Unsupported BOR duct airfoil {airfoil!r}; pass a 4-digit NACA code (e.g. '2412') "
                    "or CST dict {'upper': [...], 'lower': [...]}."
                )
            digits = m.group(1)
            eff_camber = int(digits[0]) / 100.0
            eff_camber_loc = (int(digits[1]) / 10.0) if int(digits[1]) > 0 else 0.4
            eff_tc = int(digits[2:]) / 100.0
        for key,value in [('Chord',chord),('ThickChord',eff_tc),('Camber',eff_camber)]:
            _write(geom,key,value)
        if abs(eff_camber) > 1e-9:
            _write(geom, 'CamberLoc', eff_camber_loc)
    _place(geom, pos, rot_eff)
    vsp.Update()
    read = {key:_get(geom,key,'Design') for key in ('Diameter','Angle','Mode','A0','Amin','Ae','AminW')}
    if not all(math.isfinite(v) for v in read.values()) or min(read[k] for k in ('A0','Amin','Ae')) <= 0:
        raise ValueError('BOR flowthrough must have positive finite native passage areas')
    return {**geometry_readback(geom), **read, 'sigma_geom':read['Ae']/read['Amin'],
            'area_scope':'native BOR geometry only; not sigma_duct or a propulsion prediction'}


def add_duct(name, diameter, length=None, parent="", geom_type="BODYOFREVOLUTION", x=0.0, y=0.0, z=0.0, sym="none", *,
             position=None, rotation=None, rotate_x=0.0, rotate_y=0.0, rotate_z=0.0):
    """Create a flowthrough BOR or closed annular STACK in native model units.

    Diameter is the BOR baseline diameter or the STACK outer diameter.
    Length is the axial chord; it defaults to half the diameter.
    """
    pos, rot = _resolve_pose(x, y, z, rotate_x, rotate_y, rotate_z, position=position, rotation=rotation)
    rot_eff = rot if any(rot) else None
    diameter = _finite(diameter, 'duct diameter', True)
    length = diameter / 2 if length is None else _finite(length, 'duct length', True)
    kind = geom_type.upper()
    if kind in ('BODYOFREVOLUTION', 'BOR'):
        result = add_flow_duct(name, diameter, chord=length, parent=parent, position=pos, rotation=rot_eff, sym=sym)
        _near(result['Diameter'], diameter, 'duct diameter')
        _near(vsp.GetParmVal(_named(result['geom_id'], 'Chord')), length, 'duct axial chord')
        return result
    if kind != 'STACK':
        raise ValueError('geom_type must be BODYOFREVOLUTION or STACK')
    inner = diameter * .9
    sections = [{'x': station, 'width': size, 'height': size}
                for station, size in ((0, diameter), (length, diameter), (length, inner), (0, inner), (0, diameter))]
    result = add_flow_duct(name, kind='STACK', sections=sections, length=length, loop=True,
                           parent=parent, position=pos, rotation=rot_eff, sym=sym)
    return result


def add_ducted_rotor(name, duct, diameter, *, mode='blades', blades=3, axial_fraction=None,
                     axial_offset=0.0, hub_diameter=None, reverse=False,
                     clearance_bounds=(.005,.1), actuator_disk=None):
    geom = duct['geom_id'] if isinstance(duct,dict) else duct
    if vsp.GetGeomTypeName(geom).upper() != 'BODYOFREVOLUTION': raise ValueError('A native BOR duct is required')
    if _get(geom,'Mode','Design') != vsp.BOR_FLOWTHROUGH: raise ValueError('Duct must be BOR_FLOWTHROUGH')
    amin = _get(geom,'Amin','Design')
    throat_diameter = 2*math.sqrt(amin/math.pi)
    diameter = _finite(diameter,'rotor diameter',True)
    if actuator_disk is not None and mode != 'disk': raise ValueError('ActuatorDisk requires mode=disk')
    if mode not in {'blades','disk'} or len(clearance_bounds) != 2 or not 0 <= clearance_bounds[0] < clearance_bounds[1]:
        raise ValueError('Invalid rotor mode or radial tip clearance bounds')
    clearance = (throat_diameter-diameter)/2
    if not clearance_bounds[0] <= clearance <= clearance_bounds[1]:
        raise ValueError(f'ROTOR_TIP_CLEARANCE: {clearance} outside {clearance_bounds} (native throat geometry)')
    # Native BOR curve starts at the trailing edge. Default places rotor at throat AminW;
    # explicit axial_fraction in [0,1] or axial_offset allows coaxial / mid-duct placement.
    w = _get(geom,'AminW','Design') if axial_fraction is None else _finite(axial_fraction,'axial fraction')
    if not 0 <= w <= 1: raise ValueError('axial_fraction must be in [0,1]')
    point = _xyz(vsp.ComputeBORXSecPnt(geom,w))
    # ComputeBORXSecPnt returns the unshifted section in its local XY plane.
    angle = math.radians(_get(geom,'Angle','Design'))
    axial = point[0]*math.cos(angle)-point[1]*math.sin(angle) + _finite(axial_offset, 'axial_offset')
    prop = add_prop(name,diameter,blades=blades,reverse=reverse,hub_diameter=hub_diameter)
    rotor = prop['geom_id']
    vsp.SetGeomParent(rotor,geom)
    if vsp.GetGeomParent(rotor) != geom: raise ValueError('Rotor parent differs')
    _set(rotor,'Trans_Attach_Flag','Attach',vsp.ATTACH_TRANS_COMP)
    _set(rotor,'Rots_Attach_Flag','Attach',vsp.ATTACH_ROT_COMP)
    _place(rotor,(axial,0,0))
    _set(rotor,'PropMode','Design',vsp.PROP_DISK if mode == 'disk' else vsp.PROP_BLADES)
    actual = _get(rotor,'Diameter','Design')
    _near(actual,diameter,'rotor diameter')
    disk_kwargs = dict(actuator_disk) if actuator_disk is not None else None
    if disk_kwargs is not None and hub_diameter is not None and 'hub_diameter' not in disk_kwargs:
        disk_kwargs['hub_diameter'] = hub_diameter
    disk = configure_actuator_disk(rotor,**disk_kwargs) if disk_kwargs is not None else None
    return {**geometry_readback(rotor),'throat_diameter':throat_diameter,'rotor_diameter':actual,
            'radial_tip_clearance':(throat_diameter-actual)/2,'clearance_bounds':list(clearance_bounds),
            'axial_location':axial,'actuator_disk':disk,'clearance_scope':'coaxial rotor in BOR duct; native model length units'}


def add_hinge(name, parent="", axis="y", angle_deg=0.0, x=0.0, y=0.0, z=0.0, sym="none", *,
              position=None, rotation=None, rotate_x=0.0, rotate_y=0.0, rotate_z=0.0):
    """Create a native rotational joint in the parent frame with a measured pose."""
    if axis not in ('x', 'y', 'z') or not -360 <= _finite(angle_deg, 'hinge angle') <= 360:
        raise ValueError('Hinge requires x/y/z and an angle within ±360 degrees')
    pos, rot = _resolve_pose(x, y, z, rotate_x, rotate_y, rotate_z, position=position, rotation=rotation)
    geom = _new('HINGE', name, parent, sym)
    direction = 'xyz'.index(axis)
    _set(geom, 'SecondaryDir', 'Hinge', 2 if axis == 'y' else 1)
    _set(geom, 'PrimaryDir', 'Hinge', direction)
    _place(geom, pos, rot if any(rot) else None)
    _set(geom, 'JointRotate', 'Hinge', angle_deg)
    vsp.Update()
    return {'geom_id': geom, 'id': geom, 'name': name, 'parent': vsp.GetGeomParent(geom),
            'axis': 'xyz'[int(_near(_get(geom, 'PrimaryDir', 'Hinge'), direction, 'hinge axis'))],
            'angle_deg': _near(_get(geom, 'JointRotate', 'Hinge'), angle_deg, 'hinge angle')}


def add_joint(name, *, axis='y', poses_deg=None, parent='', position=None, rotation=None,
              x=0.0, y=0.0, z=0.0, rotate_x=0.0, rotate_y=0.0, rotate_z=0.0, children=None, sym='none'):
    poses_deg = poses_deg or {'cruise':0.}
    if axis not in 'xyz' or len(axis) != 1 or not 1 <= len(poses_deg) <= 16:
        raise ValueError('Joint requires x/y/z axis and 1..16 discrete poses')
    for value in poses_deg.values():
        if not -360 <= _finite(value,'joint angle') <= 360: raise ValueError('Joint angle outside native limits')
    pos, rot = _resolve_pose(x, y, z, rotate_x, rotate_y, rotate_z, position=position, rotation=rotation)
    geom = add_hinge(name, parent, axis, 0., position=pos, rotation=(rot if any(rot) else None), sym=sym)['geom_id']
    for raw_child in children or []:
        child = _unwrap_geom_id(raw_child)
        vsp.SetGeomParent(child,geom)
        if vsp.GetGeomParent(child) != geom: raise ValueError('Joint child parent differs')
        _set(child,'Trans_Attach_Flag','Attach',vsp.ATTACH_TRANS_COMP)
        _set(child,'Rots_Attach_Flag','Attach',vsp.ATTACH_ROT_COMP)
    result = {'geom_id':geom,'axis':axis,'poses_deg':dict(poses_deg)}
    result['poses'] = {pose:pose_joint(result,pose) for pose in poses_deg}
    return {**geometry_readback(geom),**result}


def pose_joint(joint, pose):
    if pose not in joint['poses_deg']: raise ValueError('Unknown discrete joint pose')
    _set(joint['geom_id'],'JointRotate','Hinge',joint['poses_deg'][pose])
    return {'angle_deg':_get(joint['geom_id'],'JointRotate','Hinge'),
            'children':[geometry_readback(child) for child in vsp.GetGeomChildren(joint['geom_id'])]}


def add_conformal(name, parent, offset=0.05):
    """Create a native inward-offset envelope with the parent's surface topology."""
    parent = _unwrap_geom_id(parent)
    return _conformal(name, parent, offset, None)


def add_conformal_bay(name, parent, offset=.05, u_range=(.2,.8), *, v1_trim=None, v2_trim=None, trim_type='u'):
    """Create a native inward-offset envelope trimmed to the requested U (or L/Eta) and optional V1/V2 intervals."""
    parent = _unwrap_geom_id(parent)
    if not isinstance(parent, str) or parent not in vsp.FindGeoms() or _finite(offset, 'offset') <= 0:
        raise ValueError('Internal bay requires a native parent and positive native inward offset')
    if not isinstance(u_range, (list, tuple)) or len(u_range) != 2:
        raise ValueError('u_range must be a 2-tuple (min, max)')
    u0, u1 = _finite(u_range[0], 'u_range[0]'), _finite(u_range[1], 'u_range[1]')
    ttype = str(trim_type).strip().lower()
    if ttype in ('u', 'l') and not (0.0 <= u0 < u1 <= 0.9999):
        raise ValueError('u_range requires 0 <= min < max <= 0.9999 for trim_type="u" or "l"')
    if ttype == 'eta':
        if str(vsp.GetGeomTypeName(parent)).upper() != 'WING':
            raise ValueError('trim_type="eta" is only valid on a WING parent')
        if not (u0 < u1):
            raise ValueError('u_range requires min < max for trim_type="eta"')
    return _conformal(name, parent, offset, (u0, u1), v1_trim=v1_trim, v2_trim=v2_trim, trim_type=ttype)


def _conformal(name, parent, offset, u_range, *, v1_trim=None, v2_trim=None, trim_type='u'):
    if parent not in vsp.FindGeoms() or _finite(offset, 'offset') <= 0:
        raise ValueError('Conformal geometry requires an existing parent and a positive inward offset')
    geom = _new('CONFORMAL',name,parent)
    _set(geom, 'Offset', 'Design', offset)
    if u_range is not None:
        ttype = str(trim_type).strip().lower()
        trim_map = {
            'u': (getattr(vsp, 'U_TRIM', 0), 'UTrimMin', 'UTrimMax'),
            'l': (getattr(vsp, 'L_TRIM', 1), 'LTrimMin', 'LTrimMax'),
            'eta': (getattr(vsp, 'ETA_TRIM', 2), 'EtaTrimMin', 'EtaTrimMax'),
        }
        if ttype not in trim_map:
            raise ValueError(f'Unsupported trim_type {trim_type!r} (allowed: u, l, eta)')
        tcode, min_parm, max_parm = trim_map[ttype]
        # Upstream OpenVSP 3.55.0 Parm names spell Flag as "Falg" (ConformalGeom.cpp:51-52).
        if ttype != 'u':
            _set(geom, 'UMinTrimTypeFalg', 'Design', tcode)
            _set(geom, 'UMaxTrimTypeFalg', 'Design', tcode)
        for key,value in [(min_parm,u_range[0]),(max_parm,u_range[1]),('UTrimFlag',1)]:
            _set(geom,key,'Design',value)
    for flag_name, beg_name, end_name, span_pair in (
        ('V1TrimFlag', 'V1TrimBegin', 'V1TrimEnd', v1_trim),
        ('V2TrimFlag', 'V2TrimBegin', 'V2TrimEnd', v2_trim),
    ):
        if span_pair is not None:
            if len(span_pair) != 2 or not all(0.0 <= _finite(v, flag_name) <= 1.0 for v in span_pair):
                raise ValueError(f'{flag_name} requires (begin, end) in [0, 1]')
            _set(geom, beg_name, 'Design', float(span_pair[0]))
            _set(geom, end_name, 'Design', float(span_pair[1]))
            _set(geom, flag_name, 'Design', 1)
    readback = geometry_readback(geom)
    outer = geometry_readback(parent)['bounding_boxes']
    if not readback['bounding_boxes'] or len(readback['bounding_boxes']) != len(outer):
        raise ValueError('CONFORMAL_ENVELOPE: no matching native parent/bay surfaces')
    for box, parent_box in zip(readback['bounding_boxes'], outer, strict=False):
        if not all(parent_box['min'][i]-1e-7 <= box['min'][i] <= box['max'][i] <= parent_box['max'][i]+1e-7 for i in range(3)):
            raise ValueError('CONFORMAL_ENVELOPE: native reskin exceeds parent bounding box; adjust inset/trim or audit containment')
    return {**readback,'offset':_get(geom,'Offset','Design'),
            'scope':'native inset CONFORMAL envelope; no usable-volume/structure claim'}


_PAIR_CHECK_MODES = {
    'external': lambda: getattr(vsp, 'EXTERNAL_INTERFERENCE', 0),
    'packaging': lambda: getattr(vsp, 'PACKAGING_INTERFERENCE', 1),
    'swept_volume': lambda: getattr(vsp, 'LINEAR_SWEPT_VOLUME_ANALYSIS', 12),
}
_EXTENT_TYPES = {
    'forward_inf': lambda: getattr(vsp, 'EXTENT_FORWARD_INF', 0),
    'reverse_inf': lambda: getattr(vsp, 'EXTENT_REVERSE_INF', 1),
    'forward_finite': lambda: getattr(vsp, 'EXTENT_FORWARD_FINITE', 2),
    'finite': lambda: getattr(vsp, 'EXTENT_FORWARD_FINITE', 2),
    'reverse_finite': lambda: getattr(vsp, 'EXTENT_REVERSE_FINITE', 3),
    'slider_full': lambda: getattr(vsp, 'EXTENT_SLIDER_FULL', 4),
    'slider_before': lambda: getattr(vsp, 'EXTENT_SLIDER_BEFORE', 5),
    'slider_after': lambda: getattr(vsp, 'EXTENT_SLIDER_AFTER', 6),
}
_GENERAL_CHECK_MODES = {
    'ground_clearance': lambda: getattr(vsp, 'PLANE_STATIC_DISTANCE_INTERFERENCE', 3),
    'tail_strike': lambda: getattr(vsp, 'PLANE_2PT_ANGLE_INTERFERENCE', 4),
    'tipback': lambda: getattr(vsp, 'GEAR_CG_TIPBACK_ANALYSIS', 5),
    'tipover': lambda: getattr(vsp, 'GEAR_TIPOVER_ANALYSIS', 8),
    'risk_angle': lambda: getattr(vsp, 'RISK_ANGLE', 14),
    'visibility': lambda: getattr(vsp, 'VISIBLE_AT_SURF_ANALYSIS', 13),
}


def _pair_analysis(a, b, mode='external', *, disp=None, extent='forward_inf'):
    mode_key = str(mode or 'external').strip().lower()
    if mode_key not in _PAIR_CHECK_MODES:
        raise ValueError(f'Unknown pair check mode {mode!r} (allowed: {sorted(_PAIR_CHECK_MODES)})')
    case = vsp.AddGeometryAnalysis()
    try:
        for key,value in [
            ('PrimaryType',vsp.GEOM_TARGET),
            ('SecondaryType',vsp.GEOM_TARGET),
            # Upstream OpenVSP 3.55.0 Parm spelling: IntererenceCheckType (missing 'f').
            ('IntererenceCheckType', _PAIR_CHECK_MODES[mode_key]()),
        ]:
            _write(case,key,value)
        if mode_key == 'swept_volume':
            ext_key = str(extent or 'forward_inf').strip().lower()
            if ext_key not in _EXTENT_TYPES:
                raise ValueError(f'Unknown swept_volume extent {extent!r}')
            _write(case, 'ExtentType', _EXTENT_TYPES[ext_key]())
            if disp is not None:
                if len(disp) != 3:
                    raise ValueError('swept_volume disp requires (dx, dy, dz)')
                for axis_key, val in zip(('DispX', 'DispY', 'DispZ'), disp, strict=False):
                    _write(case, axis_key, _finite(val, axis_key))
        vsp.SetGeometryAnalysisPrimaryGeomID(case,a)
        vsp.SetGeometryAnalysisSecondaryGeomID(case,b)
        if vsp.GetGeometryAnalysisPrimaryGeomID(case) != a or vsp.GetGeometryAnalysisSecondaryGeomID(case) != b:
            raise ValueError('Native interference pair differs')
        vsp.SetAnalysisInputDefaults('GeometryAnalysis')
        vsp.SetStringAnalysisInput('GeometryAnalysis','CaseID',[case])
        if list(vsp.GetStringAnalysisInput('GeometryAnalysis','CaseID')) != [case]: raise ValueError('Native case input differs')
        rid = vsp.ExecAnalysis('GeometryAnalysis')
        avail = set(vsp.GetAllDataNames(rid))
        distance = list(vsp.GetDoubleResults(rid,'Min_Dist')) if 'Min_Dist' in avail else []
        interference = list(vsp.GetIntResults(rid,'Interference')) if 'Interference' in avail else []
        vol = list(vsp.GetDoubleResults(rid, 'InterferenceVol')) if 'InterferenceVol' in avail else []
        if not interference and not distance:
            raise ValueError(f'Native GeometryAnalysis ({mode_key}) returned no interference or distance result')
        out = {
            'result_id': rid,
            'mode': mode_key,
            'min_distance': float(distance[0]) if distance and math.isfinite(distance[0]) else 0.0,
            'interference': bool(interference[0]) if interference else False,
            **({'interference_volume': float(vol[0])} if vol and math.isfinite(vol[0]) else {}),
            'method': 'native_GeometryAnalysis_tessellated_3d',
        }
        if mode_key == 'packaging' and out['interference']:
            try:
                ba = _mirrored_bbox_readback(a)
                bb = _mirrored_bbox_readback(b)
                if all(bb['min'][i] <= ba['min'][i] and ba['max'][i] <= bb['max'][i] for i in range(3)):
                    out['note'] = (
                        'part_a bounding box lies strictly inside part_b — in OpenVSP mode="packaging", '
                        'part_a MUST be the OUTER container (e.g. Fuselage) and part_b MUST be the INNER component! '
                        'Swap part_a and part_b to check containment.'
                    )
            except Exception:
                pass
        return out
    finally:
        vsp.DeleteGeometryAnalysis(case)


def _general_geometry_check(spec, existing_geoms):
    mode_key = str(spec.get('mode', '')).strip().lower()
    if mode_key not in _GENERAL_CHECK_MODES:
        raise ValueError(f'Unknown geometry check mode {mode_key!r} (allowed: {sorted(_GENERAL_CHECK_MODES)})')
    case = vsp.AddGeometryAnalysis()
    try:
        _write(case, 'IntererenceCheckType', _GENERAL_CHECK_MODES[mode_key]())
        if spec.get('primary_geom_id'):
            pid = _unwrap_geom_id(spec['primary_geom_id'])
            if not isinstance(pid, str) or pid not in existing_geoms:
                raise ValueError(f'Unknown primary_geom_id: {pid}')
            _write(case, 'PrimaryType', vsp.GEOM_TARGET)
            vsp.SetGeometryAnalysisPrimaryGeomID(case, pid)
        elif spec.get('primary_set') is not None:
            _write(case, 'PrimaryType', getattr(vsp, 'SET_TARGET', 0))
            _write(case, 'PrimarySet', int(spec['primary_set']))
        if spec.get('secondary_geom_id'):
            sid = _unwrap_geom_id(spec['secondary_geom_id'])
            if not isinstance(sid, str) or sid not in existing_geoms:
                raise ValueError(f'Unknown secondary_geom_id: {sid}')
            _write(case, 'SecondaryType', vsp.GEOM_TARGET)
            vsp.SetGeometryAnalysisSecondaryGeomID(case, sid)
        elif spec.get('secondary_set') is not None:
            _write(case, 'SecondaryType', getattr(vsp, 'SET_TARGET', 0))
            _write(case, 'SecondarySet', int(spec['secondary_set']))
        elif spec.get('secondary_z_ground') is not None:
            _write(case, 'SecondaryType', getattr(vsp, 'Z_TARGET', 3))
            _write(case, 'SecondaryZGround', _finite(spec['secondary_z_ground'], 'secondary_z_ground'))
        for parm_name, val in (spec.get('parameters') or {}).items():
            _write(case, parm_name, val)
        vsp.SetAnalysisInputDefaults('GeometryAnalysis')
        vsp.SetStringAnalysisInput('GeometryAnalysis', 'CaseID', [case])
        rid = vsp.ExecAnalysis('GeometryAnalysis')
        if not rid:
            raise ValueError(f'Native GeometryAnalysis ({mode_key}) returned no result ID')
        out_fields = {}
        for dname in vsp.GetAllDataNames(rid):
            dtype = vsp.GetResultsType(rid, dname)
            if dtype == vsp.DOUBLE_DATA:
                vals = list(vsp.GetDoubleResults(rid, dname))
                if len(vals) == 1 and math.isfinite(vals[0]):
                    out_fields[dname] = float(vals[0])
                elif 2 <= len(vals) <= 3 and all(math.isfinite(v) for v in vals):
                    out_fields[dname] = [float(v) for v in vals]
            elif dtype == vsp.INT_DATA:
                vals = list(vsp.GetIntResults(rid, dname))
                if len(vals) == 1:
                    out_fields[dname] = int(vals[0])
                elif 2 <= len(vals) <= 3:
                    out_fields[dname] = [int(v) for v in vals]
            elif dtype == vsp.STRING_DATA:
                vals = list(vsp.GetStringResults(rid, dname))
                if len(vals) == 1:
                    out_fields[dname] = vals[0]
        if not out_fields:
            raise ValueError(f'Native GeometryAnalysis ({mode_key}) returned no inspectable fields')
        return {'result_id': rid, 'mode': mode_key, 'fields': out_fields}
    finally:
        vsp.DeleteGeometryAnalysis(case)


def audit_geometry(pairs=None, *, joints=None, sample_poses=None, slices=None, edge_pairs=None, checks=None):
    """Native 3D pair audits (external, packaging, swept_volume) at discrete poses, general GeometryAnalysis checks, slices and edge angles.

    pairs: {part_a, part_b, min_clearance?, max_clearance?, mode?:'external'|'packaging'|'swept_volume', disp?:(dx,dy,dz), extent?};
    For mode='packaging', part_a MUST be the OUTER container (e.g. Fuselage) and part_b the INNER component to verify containment.
    checks: [{mode:'tipover'|'tipback'|'tail_strike'|'ground_clearance'|'risk_angle'|'visibility', primary_geom_id|primary_set, secondary_geom_id|secondary_set|secondary_z_ground, parameters?}];
    joints: joint receipts; edge_pairs: pairs of [start_xyz,end_xyz] segments or native UV endpoint refs.
    """
    if isinstance(pairs, dict):
        pairs = [pairs]
    if isinstance(checks, dict):
        checks = [checks]
    joints, poses = joints or [], sample_poses or ['cruise']
    if not 1 <= len(poses) <= 16 or len(pairs or []) > 32 or len(checks or []) > 16:
        raise ValueError('Audit budget is 16 poses / 32 pairs / 16 checks')
    for joint in joints:
        if any(pose not in joint['poses_deg'] for pose in poses): raise ValueError('Unknown audit sample pose')
    existing = set(vsp.FindGeoms())
    norm_pairs = []
    for pair in pairs or []:
        if not isinstance(pair, dict):
            raise TypeError(f'audit_geometry pairs entries must be dicts, got {type(pair).__name__}')
        raw_a = pair['part_a'] if 'part_a' in pair else pair.get('a')
        raw_b = pair['part_b'] if 'part_b' in pair else pair.get('b')
        pa = _unwrap_geom_id(raw_a)
        pb = _unwrap_geom_id(raw_b)
        if not isinstance(pa, str) or not isinstance(pb, str) or pa == pb or {pa, pb} - existing:
            raise ValueError('Audit requires two distinct native geometry IDs (keys part_a/part_b or a/b)')
        norm_pairs.append({**pair, 'part_a': pa, 'part_b': pb})
    original = {j['geom_id']:_get(j['geom_id'],'JointRotate','Hinge') for j in joints}
    cases = []
    general_results = []
    try:
        for pose in poses:
            for joint in joints: pose_joint(joint,pose)
            for pair in norm_pairs:
                result = _pair_analysis(
                    pair['part_a'],
                    pair['part_b'],
                    mode=pair.get('mode', 'external'),
                    disp=pair.get('disp'),
                    extent=pair.get('extent', 'forward_inf'),
                )
                low,high = pair.get('min_clearance',0),pair.get('max_clearance',math.inf)
                meets = (not result['interference']) if result['mode'] in ('packaging', 'swept_volume') else (
                    not result['interference'] and low <= result['min_distance'] <= high
                )
                cases.append({**result,'pose':pose,'part_a':pair['part_a'],'part_b':pair['part_b'],
                              'meets_bounds':meets})
            for spec in checks or []:
                general_results.append({**_general_geometry_check(spec, existing), 'pose': pose})
        angles = []
        def endpoints(line):
            if not isinstance(line, dict):
                if len(line) != 2 or any(len(point) != 3 for point in line):
                    raise ValueError('Feature edge requires two 3D endpoints')
                return line
            geom = _unwrap_geom_id(line['geom_id'])
            surface = line.get('surface_index', 0)
            if geom not in existing or not isinstance(surface, int) or not 0 <= surface < vsp.GetNumMainSurfs(geom):
                raise ValueError('Invalid native feature surface')
            uv = line['uv']
            if len(uv) != 2 or any(len(point) != 2 or any(not 0 <= _finite(q,'surface UV') <= 1 for q in point) for point in uv):
                raise ValueError('Native feature UV endpoints require [0,1]')
            return [_xyz(vsp.CompPnt01(geom, surface, u, w)) for u,w in uv]
        for a,b in edge_pairs or []:
            a,b = endpoints(a),endpoints(b)
            u,v = [[_finite(q-p,'edge coordinate') for p,q in zip(line[0],line[1],strict=False)] for line in (a,b)]
            nu,nv = math.sqrt(sum(x*x for x in u)),math.sqrt(sum(x*x for x in v))
            if len(u) != 3 or len(v) != 3 or not nu or not nv: raise ValueError('Nonzero 3D feature edges required')
            angles.append(math.degrees(math.acos(min(1,max(0,abs(sum(x*y for x,y in zip(u,v, strict=False))/(nu*nv)))))))
        distributions = [planar_slices(**request) for request in (slices or [])]
        out = {'sample_poses':list(poses),'pairs':cases,'area_distributions':distributions,
               'edge_parallelism_deg':angles,'edge_scope':'native surface endpoint secants or supplied 3D segments; not full curved-edge coincidence','scope':'discrete poses and explicit pairs only; no continuous collision proof'}
        if general_results:
            out['checks'] = general_results
        return out
    finally:
        for geom,angle in original.items(): _set(geom,'JointRotate','Hinge',angle)
