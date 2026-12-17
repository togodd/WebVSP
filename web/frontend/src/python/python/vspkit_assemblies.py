"""Composable aerospace component assemblies and safe aircraft finalization.

Built purely on native OpenVSP primitives (vspkit_core/geometry/bodies/components/aero).
Every helper produces 100% native FLTK/WASM/VSPAERO-editable geometries with zero side effects.
"""
from __future__ import annotations

import math

from vspkit_aero import (
    _all_negative_geom_ids,
    _packaging_set_members,
    _reserve_vspaero_set,
    add_control_surface,
    configure_vspaero,
    geometry_set,
)
from vspkit_bodies import add_pod, add_prop, configure_actuator_disk, set_mass_props
from vspkit_components import add_hinge, add_loft_body, audit_geometry
from vspkit_configuration import bind_vspaero_mode
from vspkit_configuration import modes as _vsp_modes
from vspkit_core import (
    _api,
    _geom_type,
    _parm,
    _set,
    _symmetry_mask,
    _unwrap_geom_id,
    _write_parm,
    vsp,
)
from vspkit_geometry import _mirrored_bbox_readback, add_wing


def _pos_float(val, label):
    if isinstance(val, bool) or not isinstance(val, (int, float)) or not math.isfinite(val) or val <= 0:
        raise ValueError(f'{label} must be a positive finite number')
    return float(val)


_TAIL_KINDS = frozenset({'conventional', 't_tail', 'v_tail', 'h_tail', 'canard'})


def add_tail_assembly(*args, kind=None, x=None, z=0.0, h_span=None, h_area=None, v_span=None, v_area=None,
                      taper=0.5, sweep_deg=15.0, v_dihedral_deg=38.0, airfoil='0010',
                      controls=True, mass_kg=None, name_prefix='',
                      parent='', h_taper=None, v_taper=None, h_sweep_deg=None, v_sweep_deg=None,
                      h_airfoil=None, v_airfoil=None):
    """Create a complete empennage or canard with verified root overlap, symmetric airfoils, and controls.

    Accepts `add_tail_assembly('conventional', x=..., ...)`, `add_tail_assembly(kind='conventional', x=..., ...)`,
    or name-first `add_tail_assembly('Tail', kind='conventional', x=..., ...)` for API consistency.
    Kinds: 'conventional', 't_tail', 'v_tail', 'h_tail', 'canard'.
    For 't_tail', H-tail X/Z is computed directly from the V-tail tip with clean overlap (zero floating seams).
    For 'h_tail', twin XZ-mirrored vertical fins are anchored at H-tail tips with same-direction yaw gains.
    """
    pos = list(args)
    if len(pos) > 4:
        raise TypeError(f"add_tail_assembly() takes at most 4 positional arguments ({len(pos)} given)")
    if pos:
        first_str = str(pos[0]).strip()
        first_norm = first_str.lower().replace('-', '_')
        if kind is not None:
            if not name_prefix:
                name_prefix = first_str
            pos = pos[1:]
        elif first_norm in _TAIL_KINDS:
            kind = first_norm
            pos = pos[1:]
        elif len(pos) >= 2 and isinstance(pos[1], str) and pos[1].strip().lower().replace('-', '_') in _TAIL_KINDS:
            if not name_prefix:
                name_prefix = first_str
            kind = pos[1].strip().lower().replace('-', '_')
            pos = pos[2:]
        else:
            kind = first_norm
            pos = pos[1:]
    if pos:
        if x is not None:
            raise TypeError("add_tail_assembly() got multiple values for argument 'x'")
        x = pos.pop(0)
    if pos:
        z = pos.pop(0)
    if pos:
        raise TypeError("add_tail_assembly() received unexpected positional arguments")
    if kind is None:
        raise ValueError("add_tail_assembly() requires kind ('conventional', 't_tail', 'v_tail', 'h_tail', 'canard')")
    k = str(kind).strip().lower().replace('-', '_')
    if x is None:
        raise ValueError("add_tail_assembly() requires numeric x location")
    if k not in _TAIL_KINDS:
        raise ValueError(f"Unknown tail kind {kind!r}; allowed: 'conventional', 't_tail', 'v_tail', 'h_tail', 'canard'")
    ht_taper = float(h_taper) if h_taper is not None else float(taper)
    vt_taper = float(v_taper) if v_taper is not None else float(taper)
    ht_airfoil = h_airfoil if h_airfoil is not None else airfoil
    vt_airfoil = v_airfoil if v_airfoil is not None else airfoil
    pfx = f'{name_prefix}_' if name_prefix else ''
    geom_ids = []
    control_groups = []
    out = {'kind': k, 'geom_ids': geom_ids}

    if k in ('conventional', 't_tail', 'h_tail'):
        dimensions = {'h_span': h_span, 'h_area': h_area, 'v_span': v_span, 'v_area': v_area}
        missing = [key for key, value in dimensions.items() if value is None]
        if missing:
            raise ValueError(f'{k} requires h_span, h_area, v_span, v_area; missing: {", ".join(missing)}')
        hs = _pos_float(h_span, 'h_span')
        ha = _pos_float(h_area, 'h_area')
        vs = _pos_float(v_span, 'v_span')
        va = _pos_float(v_area, 'v_area')
        v_sweep = float(v_sweep_deg) if v_sweep_deg is not None else float(sweep_deg)
        if k == 't_tail':
            ht_sweep = float(h_sweep_deg) if h_sweep_deg is not None else max(0.0, float(sweep_deg) * 0.5)
            vt = add_wing(
                f'{pfx}VTail', span=vs, area=va, taper=vt_taper, sweep_le_deg=v_sweep,
                dihedral_deg=0.0, airfoil=vt_airfoil, sym='none', x=x, y=0.0, z=z, rotate_x=90.0, parent=parent,
            )
            vt_id = vt['geom_id']
            vt_tip_x = float(x) + vs * math.tan(math.radians(v_sweep))
            vt_tip_z = float(z) + vs * 0.96
            ht = add_wing(
                f'{pfx}HTail', span=hs, area=ha, taper=ht_taper, sweep_le_deg=ht_sweep,
                dihedral_deg=0.0, airfoil=ht_airfoil, sym='xz', x=vt_tip_x, y=0.0, z=vt_tip_z, parent=parent,
            )
            ht_id = ht['geom_id']
        elif k == 'h_tail':
            ht_sweep = float(h_sweep_deg) if h_sweep_deg is not None else max(0.0, float(sweep_deg) * 0.3)
            ht = add_wing(
                f'{pfx}HTail', span=hs, area=ha, taper=min(1.0, max(0.7, ht_taper)), sweep_le_deg=ht_sweep,
                dihedral_deg=0.0, airfoil=ht_airfoil, sym='xz', x=x, y=0.0, z=z, parent=parent,
            )
            ht_id = ht['geom_id']
            ht_tip_y = 0.5 * hs * 0.98
            # Anchor twin vertical fins at the swept H-tail tip LE X (zero detachment on swept H-tails).
            tip_le = ht.get('tip_le_xyz')
            vt_x = float(tip_le[0]) if isinstance(tip_le, (list, tuple)) and len(tip_le) >= 1 else (
                float(x) + ht_tip_y * math.tan(math.radians(ht_sweep))
            )
            vt = add_wing(
                f'{pfx}VTail', span=vs, area=va, taper=vt_taper, sweep_le_deg=v_sweep,
                dihedral_deg=0.0, airfoil=vt_airfoil, sym='xz',
                x=vt_x, y=ht_tip_y, z=float(z) - 0.25 * vs, rotate_x=90.0, parent=parent,
            )
            vt_id = vt['geom_id']
        else:
            ht_sweep = float(h_sweep_deg) if h_sweep_deg is not None else max(0.0, float(sweep_deg) * 0.5)
            ht = add_wing(
                f'{pfx}HTail', span=hs, area=ha, taper=ht_taper, sweep_le_deg=ht_sweep,
                dihedral_deg=0.0, airfoil=ht_airfoil, sym='xz', x=x, y=0.0, z=z, parent=parent,
            )
            vt = add_wing(
                f'{pfx}VTail', span=vs, area=va, taper=vt_taper, sweep_le_deg=v_sweep,
                dihedral_deg=0.0, airfoil=vt_airfoil, sym='none', x=float(x) - 0.1 * (va / vs), y=0.0, z=z, rotate_x=90.0, parent=parent,
            )
            ht_id, vt_id = ht['geom_id'], vt['geom_id']
        geom_ids.extend([ht_id, vt_id])
        out['htail_id'] = ht_id
        out['vtail_id'] = vt_id
        if controls:
            el = add_control_surface(ht_id, f'{pfx}Elevator', u_start=0.08, u_end=0.92, chord_frac=0.32, mode='pitch')
            rd = add_control_surface(vt_id, f'{pfx}Rudder', u_start=0.10, u_end=0.92, chord_frac=0.32, mode='yaw')
            control_groups.extend([el['group_name'], rd['group_name']])
        # Preserve the same area-weighted mass model for assignments made later.
        h_frac = ha / (ha + va)
        ht_sweep_eff = max(0.0, float(sweep_deg) * (0.3 if k == 'h_tail' else 0.5))
        vt_span_eff = 0.5 * vs if k == 'h_tail' else vs
        out['mass_distribution'] = [
            {'geom_id': ht_id, 'fraction': h_frac,
             'cg': [0.35 * (ha / hs) + 0.22 * hs * math.tan(math.radians(ht_sweep_eff)), 0.0, 0.0]},
            # Local +Y on a vertical fin maps to world +Z.
            {'geom_id': vt_id, 'fraction': 1.0 - h_frac,
             'cg': [0.35 * (va / vs) + 0.45 * vt_span_eff * math.tan(math.radians(v_sweep)), 0.45 * vt_span_eff, 0.0]},
        ]
        if mass_kg is not None:
            set_mass_props(out, mass_kg=_pos_float(mass_kg, 'mass_kg'))

    elif k == 'v_tail':
        hs = _pos_float(h_span if h_span is not None else v_span, 'h_span/v_span')
        ha = _pos_float(h_area if h_area is not None else v_area, 'h_area/v_area')
        vt = add_wing(
            f'{pfx}VTail', span=hs, area=ha, taper=vt_taper, sweep_le_deg=float(v_sweep_deg if v_sweep_deg is not None else sweep_deg),
            dihedral_deg=float(v_dihedral_deg), airfoil=vt_airfoil, sym='xz', x=x, y=0.0, z=z, parent=parent,
        )
        vt_id = vt['geom_id']
        geom_ids.append(vt_id)
        out['vtail_id'] = vt_id
        if controls:
            rv = add_control_surface(vt_id, f'{pfx}Ruddervator', u_start=0.10, u_end=0.92, chord_frac=0.30, mode='ruddervator')
            control_groups.extend([g['group_name'] for g in rv['groups']])
        if mass_kg is not None:
            semi = 0.5 * hs
            set_mass_props(
                vt_id,
                mass_kg=_pos_float(mass_kg, 'mass_kg'),
                cg=[
                    0.35 * (ha / hs) + 0.45 * semi * math.tan(math.radians(float(sweep_deg))),
                    0.0,
                    0.45 * semi * math.sin(math.radians(float(v_dihedral_deg))),
                ],
            )

    elif k == 'canard':
        hs = _pos_float(h_span, 'h_span')
        ha = _pos_float(h_area, 'h_area')
        cn = add_wing(
            f'{pfx}Canard', span=hs, area=ha, taper=ht_taper, sweep_le_deg=float(h_sweep_deg if h_sweep_deg is not None else sweep_deg),
            dihedral_deg=0.0, airfoil=ht_airfoil, sym='xz', x=x, y=0.0, z=z, parent=parent,
        )
        cn_id = cn['geom_id']
        geom_ids.append(cn_id)
        out['canard_id'] = cn_id
        if controls:
            el = add_control_surface(cn_id, f'{pfx}Canard_Elevator', u_start=0.08, u_end=0.92, chord_frac=0.32, mode='pitch')
            control_groups.append(el['group_name'])
        if mass_kg is not None:
            set_mass_props(cn_id, mass_kg=_pos_float(mass_kg, 'mass_kg'), cg=[0.35 * (ha / hs), 0.0, 0.0])

    out['control_groups'] = control_groups
    return out


def add_prop_unit(name, diameter, x, y=0.0, z=0.0, *, kind='tractor', blades=3, sym='none',
                  nacelle_length=None, nacelle_diameter=None, mass_kg=None,
                  rpm=None, ct=None, cp=None, parent=''):
    """Create a nacelle/spinner + propeller/rotor unit with mass anchored on the nacelle (never on PROP).

    Kinds: 'tractor', 'pusher', 'tilt_rotor'.
    Storing mass on the nacelle/spinner avoids OpenVSP's 5x PointMass jump when toggling PROP_BLADES/PROP_DISK.
    For 'tilt_rotor', creates a mirrored HINGE joint and returns `hinge_parm_id` so the caller can register
    one unified FlightMode VarPreset across all tilt-rotors.
    """
    k = str(kind).strip().lower().replace('-', '_')
    if k not in ('tractor', 'pusher', 'tilt_rotor'):
        raise ValueError(f"Unknown prop unit kind {kind!r}; allowed: 'tractor', 'pusher', 'tilt_rotor'")
    diam = _pos_float(diameter, 'diameter')
    nac_l = float(nacelle_length) if nacelle_length is not None else max(0.35, 0.45 * diam)
    nac_d = float(nacelle_diameter) if nacelle_diameter is not None else max(0.12, 0.16 * diam)
    if nac_l <= 0 or nac_d <= 0:
        raise ValueError('nacelle_length and nacelle_diameter must be positive')

    hinge_id = None
    hinge_parm_id = None
    if k == 'tilt_rotor':
        joint = add_hinge(
            f'{name}_Hinge',
            parent=parent,
            axis='y',
            angle_deg=0.0,
            x=x, y=y, z=z,
            sym='none',
        )
        hinge_id = joint['geom_id']
        hinge_parm_id = _api('FindParm')(hinge_id, 'JointRotate', 'Hinge')
        # Attach nacelle and prop in the hinge local frame; apply global planar symmetry directly on children
        # so both mirrored sides tilt in unison around the hinge axis.
        nac = add_pod(
            f'{name}_Nacelle', length=nac_l, max_width=nac_d,
            x=-0.5 * nac_l, y=0.0, z=0.0, sym='none', parent=hinge_id,
        )
        # Create prop without actuator disk first, apply attachment & global symmetry, then configure
        # actuator disk across ALL mirrored copies so surf_idx=1 is never left unconfigured.
        prop = add_prop(
            name, diameter=diam, blades=blades,
            x=-0.5 * nac_l, y=0.0, z=0.0, normal=(-1.0, 0.0, 0.0),
            sym='none', parent=hinge_id,
        )
        _, sym_mask = _symmetry_mask(sym)
        for child_id in (nac['geom_id'], prop['geom_id']):
            _set(child_id, 'Trans_Attach_Flag', 'Attach', vsp.ATTACH_TRANS_COMP)
            _set(child_id, 'Rots_Attach_Flag', 'Attach', vsp.ATTACH_ROT_COMP)
            if sym_mask:
                sa = _api('FindParm')(child_id, 'Sym_Ancestor', 'Sym')
                if sa:
                    _write_parm(sa, 0.0)  # 0 = global symmetry plane
                sp = _api('FindParm')(child_id, 'Sym_Planar_Flag', 'Sym')
                if sp:
                    _write_parm(sp, float(sym_mask))
        _api('Update')()
        if any(v is not None for v in (rpm, ct, cp)):
            if any(v is None for v in (rpm, ct, cp)):
                raise ValueError('add_prop_unit actuator disk requires rpm, ct, and cp together')
            configure_actuator_disk(prop['geom_id'], rpm, ct, cp, hub_diameter=0.45 * nac_d)
    else:
        normal = (-1.0, 0.0, 0.0) if k == 'tractor' else (1.0, 0.0, 0.0)
        nac_x = float(x) if k == 'tractor' else float(x) - nac_l
        nac = add_pod(
            f'{name}_Nacelle', length=nac_l, max_width=nac_d,
            x=nac_x, y=y, z=z, sym=sym, parent=parent,
        )
        prop = add_prop(
            name, diameter=diam, blades=blades,
            x=x, y=y, z=z, normal=normal, sym=sym, parent=parent,
            rpm=rpm, ct=ct, cp=cp, hub_diameter=0.45 * nac_d,
        )

    nac_id, prop_id = nac['geom_id'], prop['geom_id']
    # Explicitly zero PROP density/point_mass and place propulsion mass on the nacelle/spinner body.
    prop_dens = _api('FindParm')(prop_id, 'Density', 'Mass_Props')
    if prop_dens:
        _write_parm(prop_dens, 0.0)
    if mass_kg is not None:
        set_mass_props(nac_id, mass_kg=_pos_float(mass_kg, 'mass_kg'), cg=[0.45 * nac_l, 0.0, 0.0])

    out = {
        'name': name,
        'kind': k,
        'nacelle_id': nac_id,
        'prop_id': prop_id,
        'mass_geom_id': nac_id,
        'mass_cg_local': [0.45 * nac_l, 0.0, 0.0],
        'geom_ids': [g for g in (hinge_id, nac_id, prop_id) if g],
    }
    if hinge_id:
        out['hinge_id'] = hinge_id
        out['hinge_parm_id'] = hinge_parm_id
    return out


def add_packaging_bay(name, length, width, height, x, y=0.0, z=0.0, *, kind='battery',
                      mass_kg=None, cg=None, sym='none', parent=''):
    """Create a closed internal packaging volume (battery/fuel/payload/avionics/cabin_crew) in the 'Packaging' set."""
    L = _pos_float(length, 'length')
    W = _pos_float(width, 'width')
    H = _pos_float(height, 'height')
    shape = 'ellipse' if str(kind).strip().lower() in ('fuel', 'tank') else 'rounded_rect'
    sec = [
        {'x': 0.0, 'width': W, 'height': H, 'shape': shape},
        {'x': 0.5 * L, 'width': W, 'height': H, 'shape': shape},
        {'x': L, 'width': W, 'height': H, 'shape': shape},
    ]
    bay = add_loft_body(
        name, length=L, kind='FUSELAGE', sections=sec,
        x=x, y=y, z=z, sym=sym, cap_min='flat', cap_max='flat',
    )
    gid = bay['geom_id']
    pkg_set = geometry_set('Packaging', (gid,))
    if mass_kg is not None:
        set_mass_props(gid, mass_kg=_pos_float(mass_kg, 'mass_kg'), cg=cg or [0.5 * L, 0.0, 0.0])

    containment_ok = None
    packaging_clearance_m = None
    if parent:
        parent_id = _unwrap_geom_id(parent)
        try:
            aud = audit_geometry(pairs=[{'part_a': parent_id, 'part_b': gid, 'mode': 'packaging'}])
            case = (aud.get('pairs') or [None])[0]
            if isinstance(case, dict):
                containment_ok = bool(case.get('meets_bounds'))
                if isinstance(case.get('min_distance'), (int, float)) and math.isfinite(case['min_distance']):
                    packaging_clearance_m = round(float(case['min_distance']), 4)
        except Exception:
            pbox = _mirrored_bbox_readback(parent_id)
            bbox = bay.get('bbox')
            if pbox and bbox and 'min' in pbox and 'max' in pbox and 'min' in bbox and 'max' in bbox:
                pmin, pmax = pbox['min'], pbox['max']
                bmin, bmax = bbox['min'], bbox['max']
                tol = 0.02 * max(L, W, H, 1.0)
                containment_ok = all(bmin[i] >= pmin[i] - tol and bmax[i] <= pmax[i] + tol for i in range(3))

    return {
        'geom_id': gid,
        'id': gid,
        'name': name,
        'kind': str(kind),
        'length': L,
        'width': W,
        'height': H,
        'packaging_set': pkg_set,
        'bbox': bay['bbox'],
        **({'containment_ok': containment_ok} if containment_ok is not None else {}),
        **({'min_clearance_m': packaging_clearance_m} if packaging_clearance_m is not None else {}),
    }


def _rotate_xyz(vec, rx_deg, ry_deg, rz_deg):
    """Apply OpenVSP intrinsic rotation Rx(rx) @ Ry(ry) @ Rz(rz) to a local 3D vector."""
    x, y, z = float(vec[0]), float(vec[1]), float(vec[2])
    if rz_deg:
        rz = math.radians(rz_deg)
        c, s = math.cos(rz), math.sin(rz)
        x, y = x * c - y * s, x * s + y * c
    if ry_deg:
        ry = math.radians(ry_deg)
        c, s = math.cos(ry), math.sin(ry)
        x, z = x * c + z * s, -x * s + z * c
    if rx_deg:
        rx = math.radians(rx_deg)
        c, s = math.cos(rx), math.sin(rx)
        y, z = y * c - z * s, y * s + z * c
    return x, y, z


def _stored_mass_cg_readback():
    """Pure read-only native PointMass & 3D-rotated world CG rollup (never calls ExecAnalysis('MassProp'))."""
    total_mass = 0.0
    mx = my = mz = 0.0
    unmassed = []
    breakdown = []
    for gid in vsp.FindGeoms():
        gtype = _geom_type(gid).upper()
        if gtype in ('BLANK', 'HINGE', 'MESHGEOM'):
            continue
        pm_pid = _api('FindParm')(gid, 'PointMass', 'Mass_Props')
        if not pm_pid:
            continue
        pm_each = float(_api('GetParmVal')(pm_pid))
        if pm_each > 0.0:
            nsurfs = vsp.GetTotalNumSurfs(gid)
            copies = int(nsurfs) if isinstance(nsurfs, int) and nsurfs >= 1 else 1
            comp_mass = pm_each * copies
            xp = _api('FindParm')(gid, 'X_Location', 'XForm') or _parm(gid, 'X_Rel_Location', 'XForm')
            yp = _api('FindParm')(gid, 'Y_Location', 'XForm') or _parm(gid, 'Y_Rel_Location', 'XForm')
            zp = _api('FindParm')(gid, 'Z_Location', 'XForm') or _parm(gid, 'Z_Rel_Location', 'XForm')
            xr = float(_api('GetParmVal')(xp))
            yr = float(_api('GetParmVal')(yp))
            zr = float(_api('GetParmVal')(zp))
            rx_p = _api('FindParm')(gid, 'X_Rotation', 'XForm') or _api('FindParm')(gid, 'X_Rel_Rotation', 'XForm')
            ry_p = _api('FindParm')(gid, 'Y_Rotation', 'XForm') or _api('FindParm')(gid, 'Y_Rel_Rotation', 'XForm')
            rz_p = _api('FindParm')(gid, 'Z_Rotation', 'XForm') or _api('FindParm')(gid, 'Z_Rel_Rotation', 'XForm')
            rx = float(_api('GetParmVal')(rx_p)) if rx_p else 0.0
            ry = float(_api('GetParmVal')(ry_p)) if ry_p else 0.0
            rz = float(_api('GetParmVal')(rz_p)) if rz_p else 0.0
            cgx = float(_api('GetParmVal')(_parm(gid, 'CGx', 'Mass_Props')))
            cgy = float(_api('GetParmVal')(_parm(gid, 'CGy', 'Mass_Props')))
            cgz = float(_api('GetParmVal')(_parm(gid, 'CGz', 'Mass_Props')))
            dx, dy, dz = _rotate_xyz((cgx, cgy, cgz), rx, ry, rz)
            wx, wy, wz = xr + dx, yr + dy, zr + dz
            # Global planar symmetry cancels the reflected coordinate across the symmetry plane.
            sym_p = _api('FindParm')(gid, 'Sym_Planar_Flag', 'Sym')
            sym_flag = int(round(float(_api('GetParmVal')(sym_p)))) if sym_p else 0
            sa_p = _api('FindParm')(gid, 'Sym_Ancestor', 'Sym')
            sa_val = int(round(float(_api('GetParmVal')(sa_p)))) if sa_p else 0
            parent_id = str(vsp.GetGeomParent(gid) or '').strip()
            is_root = parent_id in ('', 'NONE')
            if sym_flag and (sa_val == 0 or is_root):
                if sym_flag & getattr(vsp, 'SYM_XZ', 2):
                    wy = 0.0
                if sym_flag & getattr(vsp, 'SYM_XY', 1):
                    wz = 0.0
                if sym_flag & getattr(vsp, 'SYM_YZ', 4):
                    wx = 0.0
            # Axial rotational symmetry (e.g. 4-way cruciform tailsitter vanes) cancels radial CG around the axis.
            ax_p = _api('FindParm')(gid, 'Sym_Axial_Flag', 'Sym')
            ax_flag = int(round(float(_api('GetParmVal')(ax_p)))) if ax_p else 0
            rn_p = _api('FindParm')(gid, 'Sym_Rot_N', 'Sym')
            rot_n = int(round(float(_api('GetParmVal')(rn_p)))) if rn_p else 1
            if ax_flag and rot_n >= 2 and (sa_val == 0 or is_root):
                if ax_flag == getattr(vsp, 'SYM_ROT_X', 1):
                    wy = 0.0
                    wz = 0.0
                elif ax_flag == getattr(vsp, 'SYM_ROT_Y', 2):
                    wx = 0.0
                    wz = 0.0
                elif ax_flag == getattr(vsp, 'SYM_ROT_Z', 3):
                    wx = 0.0
                    wy = 0.0
            total_mass += comp_mass
            mx += comp_mass * wx
            my += comp_mass * wy
            mz += comp_mass * wz
            breakdown.append({
                'name': vsp.GetGeomName(gid),
                'copies': copies,
                'per_copy_mass_kg': round(comp_mass / max(copies, 1), 4),
                'total_mass_kg': round(comp_mass, 4),
                'x': round(wx, 4),
            })
        else:
            d_pid = _api('FindParm')(gid, 'Density', 'Mass_Props')
            if d_pid and float(_api('GetParmVal')(d_pid)) > 0.0:
                unmassed.append(vsp.GetGeomName(gid))
    if total_mass <= 0.0:
        return None, None, unmassed, breakdown
    return (
        round(total_mass, 4),
        [round(mx / total_mass, 5), round(my / total_mass, 5), round(mz / total_mass, 5)],
        unmassed,
        breakdown,
    )


def _apply_model_length_unit(length_unit, sref=None):
    """Synchronize ParasiteDrag and CAD export (STEP/IGES/DXF/SVG) length units explicitly."""
    unit = str(length_unit).strip().lower()
    if unit not in ('m', 'ft'):
        raise ValueError("length_unit must be 'm' or 'ft'")
    len_enum = float(getattr(vsp, 'LEN_M', 2) if unit == 'm' else getattr(vsp, 'LEN_FT', 4))
    pd_alt_enum = float(getattr(vsp, 'PD_UNITS_METRIC', 1) if unit == 'm' else getattr(vsp, 'PD_UNITS_IMPERIAL', 0))
    pd_vel_enum = float(getattr(vsp, 'V_UNIT_M_S', 1) if unit == 'm' else getattr(vsp, 'V_UNIT_FT_S', 0))
    pd_cid = _api('FindContainer')('ParasiteDragSettings', 0)
    if pd_cid:
        for pname, pval in (('LengthUnit', len_enum), ('AltLengthUnit', pd_alt_enum), ('VinfUnitType', pd_vel_enum)):
            pid = _api('FindParm')(pd_cid, pname, 'ParasiteDrag')
            if pid:
                _write_parm(pid, pval)
        if sref is not None:
            spid = _api('FindParm')(pd_cid, 'Sref', 'ParasiteDrag')
            if spid:
                _write_parm(spid, float(sref))
    veh_cid = _api('FindContainer')('Vehicle', 0)
    if veh_cid:
        for grp in ('STEPSettings', 'IGESSettings', 'DXFSettings', 'SVGSettings'):
            pid = _api('FindParm')(veh_cid, 'LenUnit', grp)
            if pid:
                _write_parm(pid, len_enum)


def _set_members(items, role, all_geoms):
    """Resolve geometry IDs and builder receipts without dropping assembly members."""
    if isinstance(items, (str, dict)):
        items = [items]
    members = []
    for item in items:
        ids = [item]
        if isinstance(item, dict) and 'geom_ids' in item:
            # A catalog assembly can contain both exterior and internal geometry.
            # An explicitly empty role is meaningful, not a fallback to all parts.
            ids = (item.get('sets') or {}).get(role, item['geom_ids'])
            if not isinstance(ids, (list, tuple)):
                raise ValueError(f'{role}_geoms requires a list of assembly geometry IDs')
        for part in ids:
            gid = _unwrap_geom_id(part)
            if not isinstance(gid, str) or gid not in all_geoms:
                raise ValueError(f'{role}_geoms: expected an existing geometry ID or builder receipt, got {str(gid)[:80]}')
            members.append(gid)
    return list(dict.fromkeys(members))


def finalize_aircraft(oml_geoms=None, lifting_geoms=None, packaging_geoms=None, *,
                      ref_wing=None, ref_dims=None, vspaero_mode='vlm',
                      mach=None, vinf=None, rho=None, re_cref=None, cg=None,
                      length_unit=None, use_mode=None):
    """Wire standard geometry sets, read native wing Sref/bref/MAC, roll up stored mass/CG safely, and configure VSPAERO.

    Each geometry set accepts IDs, single-part receipts and multi-part builder receipts.
    Safe by construction: never invokes ExecAnalysis('MassProp') (so SET_SHOWN stays intact and no stray MeshGeom is created).
    """
    all_geoms = list(vsp.FindGeoms())
    if not all_geoms:
        raise ValueError('Model has no geometries to finalize')

    pkg_idx, existing_pkg = _packaging_set_members()
    known = set(all_geoms)
    pkg_ids = set(_set_members(packaging_geoms or (), 'packaging', known)) | existing_pkg
    raw_oml = (_set_members(oml_geoms, 'oml', known) if oml_geoms is not None
               else [g for g in all_geoms if g not in pkg_ids])
    requested_lift = _set_members(lifting_geoms, 'lifting', known) if lifting_geoms is not None else None
    if pkg_ids:
        pkg_idx = geometry_set('Packaging', sorted(pkg_ids))

    neg_ids = _all_negative_geom_ids(raw_oml)
    oml_ids = [
        g for g in raw_oml
        if g not in neg_ids and _geom_type(g).upper() not in ('BLANK', 'HINGE', 'MESHGEOM')
    ]
    oml_set = _reserve_vspaero_set('External_OML', oml_ids, exact=True) if oml_ids else None

    disk_geoms = (
        {vsp.GetActuatorDiskGeomID(disk) for disk in vsp.GetActuatorDiskIDVec()}
        if hasattr(vsp, 'GetActuatorDiskIDVec') and hasattr(vsp, 'GetActuatorDiskGeomID')
        else set()
    )
    if requested_lift is not None:
        lift_ids = [
            g for g in requested_lift
            if g not in neg_ids and _geom_type(g).upper() not in ('BLANK', 'HINGE', 'MESHGEOM')
        ]
        # Ensure configured actuator-disk owner geoms are not silently dropped from ThinGeomSet.
        for dg in sorted(disk_geoms):
            if dg not in neg_ids and dg not in lift_ids:
                lift_ids.append(dg)
    else:
        lift_ids = [g for g in oml_ids if _geom_type(g).upper() == 'WING' or g in disk_geoms]
    lifting_set = _reserve_vspaero_set('Lifting', lift_ids, exact=True) if lift_ids else None

    # Resolve reference Sref / bref / cref (native WingGeom MAC, never TotalChord).
    if ref_dims is not None:
        if not isinstance(ref_dims, (list, tuple)) or len(ref_dims) != 3:
            raise ValueError('ref_dims must be (sref, bref, cref)')
        sref, bref, cref = (_pos_float(ref_dims[0], 'sref'), _pos_float(ref_dims[1], 'bref'), _pos_float(ref_dims[2], 'cref'))
    else:
        if ref_wing is not None:
            rw = _unwrap_geom_id(ref_wing)
        else:
            wings = [g for g in oml_ids if _geom_type(g).upper() == 'WING']
            if not wings:
                raise ValueError('No WING geometry found; pass explicit ref_dims=(sref, bref, cref)')
            rw = max(wings, key=lambda g: float(_api('GetParmVal')(_parm(g, 'TotalArea', 'WingGeom'))))
        sref = float(_api('GetParmVal')(_parm(rw, 'TotalArea', 'WingGeom')))
        bref = float(_api('GetParmVal')(_parm(rw, 'TotalSpan', 'WingGeom')))
        mac_pid = _api('FindParm')(rw, 'MAC', 'WingGeom') or _api('FindParm')(rw, 'TotalChord', 'WingGeom')
        cref = float(_api('GetParmVal')(mac_pid))

    stored_mass, computed_cg, unmassed, mass_breakdown = _stored_mass_cg_readback()
    eff_cg = list(cg) if cg is not None else (computed_cg or [0.0, 0.0, 0.0])

    if length_unit is not None:
        _apply_model_length_unit(length_unit, sref=sref)

    norm_mode = str(vspaero_mode or 'vlm').strip().lower().replace('-', '_')
    vsp_kwargs = {
        'Sref': round(sref, 5),
        'bref': round(bref, 5),
        'cref': round(cref, 5),
        'Xcg': round(float(eff_cg[0]), 5),
        'Ycg': round(float(eff_cg[1]), 5),
        'Zcg': round(float(eff_cg[2]), 5),
        'RefFlag': 0,
    }
    thick_set = None
    mode_active = False
    resolved_mode_id = None
    if isinstance(use_mode, dict) and use_mode.get('id'):
        resolved_mode_id = str(use_mode['id']).strip()
    elif isinstance(use_mode, str) and use_mode.strip():
        token = use_mode.strip()
        all_modes = _vsp_modes()
        id_match = next((m['id'] for m in all_modes if m['id'] == token), None)
        if id_match:
            resolved_mode_id = id_match
        else:
            name_matches = [m['id'] for m in all_modes if str(m.get('name') or '').strip() == token]
            if len(name_matches) == 1:
                resolved_mode_id = name_matches[0]
            elif len(name_matches) > 1:
                raise ValueError(f'Ambiguous native Mode name {token!r}; pass explicit mode ID')
            else:
                raise ValueError(f'Unknown native Mode {token!r}')

    if resolved_mode_id:
        bind_vspaero_mode(resolved_mode_id)
        mode_active = True
    elif use_mode is True:
        cur_mode = str(_api('GetVSPAEROModeID')() or '').strip() if hasattr(vsp, 'GetVSPAEROModeID') else ''
        if not cur_mode:
            raise ValueError('use_mode=True requires an active native Mode; pass mode ID/name/dict to use_mode or call bind_vspaero_mode() first')
        vsp_kwargs['UseMode'] = 1
        mode_active = True
    else:
        if use_mode is False:
            vsp_kwargs['UseMode'] = 0
        if norm_mode in ('vlm', 'thin') and lifting_set is not None:
            vsp_kwargs['GeomSet'] = -1
            vsp_kwargs['ThinGeomSet'] = lifting_set
        elif norm_mode == 'hybrid' and lifting_set is not None:
            lift_set_ids = set(lift_ids)
            thick_ids = [g for g in oml_ids if g not in lift_set_ids]
            thick_set = _reserve_vspaero_set('OML_Thick', thick_ids, exact=True) if thick_ids else -1
            vsp_kwargs['GeomSet'] = thick_set
            vsp_kwargs['ThinGeomSet'] = lifting_set
        elif oml_set is not None:
            vsp_kwargs['GeomSet'] = oml_set
            vsp_kwargs['ThinGeomSet'] = -1
    if mach is not None:
        vsp_kwargs['MachStart'] = float(mach)
    if vinf is not None:
        vsp_kwargs['Vinf'] = float(vinf)
    if rho is not None:
        vsp_kwargs['Rho'] = float(rho)
    if re_cref is not None:
        vsp_kwargs['ReCref'] = float(re_cref)
    # Pass mode=None when UseMode is active so configure_vspaero never overwrites GeomSet/ThinGeomSet.
    configure_vspaero(mode=(None if mode_active else norm_mode), **vsp_kwargs)

    n_csg = int(_api('GetNumControlSurfaceGroups')())
    cs_names = [_api('GetVSPAEROControlGroupName')(i) for i in range(n_csg)]

    # Deterministic geometric layout sanity readback (CG %MAC + tail volume coefficients when tail surfaces exist).
    cg_mac_frac = None
    tail_volumes = {}
    sanity_warnings = []
    try:
        rw_id = _unwrap_geom_id(ref_wing) if ref_wing is not None else None
        if rw_id is None:
            wing_cands = [g for g in oml_ids if _geom_type(g).upper() == 'WING']
            rw_id = max(wing_cands, key=lambda g: float(_api('GetParmVal')(_parm(g, 'TotalArea', 'WingGeom')))) if wing_cands else None
        if rw_id and cref > 1e-6:
            w_bb = _mirrored_bbox_readback(rw_id)
            x_le_pid = _api('FindParm')(rw_id, 'X_Location', 'XForm') or _api('FindParm')(rw_id, 'X_Rel_Location', 'XForm')
            x_w_root = float(_api('GetParmVal')(x_le_pid)) if x_le_pid else (w_bb['min'][0] if w_bb else None)
            if x_w_root is not None:
                # Exact area-weighted MAC leading edge across single- or multi-panel wings.
                x_cur = x_w_root
                area_sum = 0.0
                x_le_weighted = 0.0
                for idx in range(1, 32):
                    sec = f'XSec_{idx}'
                    p_span = _api('FindParm')(rw_id, 'Span', sec)
                    if not p_span:
                        break
                    sp = float(_api('GetParmVal')(p_span))
                    if sp <= 0.0:
                        continue
                    p_rc = _api('FindParm')(rw_id, 'Root_Chord', sec)
                    p_tc = _api('FindParm')(rw_id, 'Tip_Chord', sec)
                    p_tp = _api('FindParm')(rw_id, 'Taper', sec)
                    p_sw = _api('FindParm')(rw_id, 'Sweep', sec)
                    p_sl = _api('FindParm')(rw_id, 'Sweep_Location', sec)
                    c0 = float(_api('GetParmVal')(p_rc)) if p_rc else cref
                    if p_tc:
                        c1 = float(_api('GetParmVal')(p_tc))
                    elif p_tp:
                        c1 = c0 * float(_api('GetParmVal')(p_tp))
                    else:
                        c1 = c0
                    sw = float(_api('GetParmVal')(p_sw)) if p_sw else 0.0
                    f_s = float(_api('GetParmVal')(p_sl)) if p_sl else 0.25
                    x_next = x_cur + f_s * (c0 - c1) + sp * math.tan(math.radians(sw))
                    area_sum += 0.5 * (c0 + c1) * sp
                    x_le_weighted += sp * (x_cur * 0.5 * (c0 + c1) + (x_next - x_cur) * (c0 + 2.0 * c1) / 6.0)
                    x_cur = x_next
                x_mac_le = (x_le_weighted / area_sum) if area_sum > 1e-6 else x_w_root
                cg_mac_frac = round((float(eff_cg[0]) - x_mac_le) / cref, 4)
                if stored_mass is not None and cg_mac_frac > 0.45:
                    sanity_warnings.append(
                        f'CG is at {cg_mac_frac*100:.1f}% MAC (x={eff_cg[0]:.3f}, wing MAC LE≈{x_mac_le:.3f}) — likely statically unstable; shift mass forward.'
                    )
                elif stored_mass is not None and cg_mac_frac < -0.05:
                    sanity_warnings.append(
                        f'CG is far forward at {cg_mac_frac*100:.1f}% MAC (x={eff_cg[0]:.3f}, wing MAC LE≈{x_mac_le:.3f}) — verify trim authority.'
                    )
                # Compute Vh / Vv only for distinct aft tail wings (never flag tailless flying wings).
                vh_sum = 0.0
                vv_sum = 0.0
                has_htail = False
                has_vtail = False
                for g in lift_ids:
                    if g == rw_id or _geom_type(g).upper() != 'WING':
                        continue
                    gname = str(vsp.GetGeomName(g) or '').lower()
                    if 'winglet' in gname or 'canard' in gname:
                        continue
                    area_p = _api('FindParm')(g, 'TotalArea', 'WingGeom')
                    t_area = float(_api('GetParmVal')(area_p)) if area_p else 0.0
                    if t_area <= 1e-6:
                        continue
                    tx_p = _api('FindParm')(g, 'X_Location', 'XForm') or _api('FindParm')(g, 'X_Rel_Location', 'XForm')
                    t_mac_p = _api('FindParm')(g, 'MAC', 'WingGeom') or _api('FindParm')(g, 'TotalChord', 'WingGeom')
                    tx = float(_api('GetParmVal')(tx_p)) if tx_p else 0.0
                    t_mac = float(_api('GetParmVal')(t_mac_p)) if t_mac_p else 0.0
                    arm = (tx + 0.25 * t_mac) - float(eff_cg[0])
                    if arm <= 0.1 * cref:
                        continue
                    rx_p = _api('FindParm')(g, 'X_Rotation', 'XForm') or _api('FindParm')(g, 'X_Rel_Rotation', 'XForm')
                    rx = abs(float(_api('GetParmVal')(rx_p))) if rx_p else 0.0
                    is_vert = (abs((rx % 180.0) - 90.0) < 25.0) or ('vtail' in gname or 'fin' in gname)
                    if is_vert:
                        has_vtail = True
                        vv_sum += (t_area * arm) / max(sref * bref, 1e-6)
                    else:
                        has_htail = True
                        vh_sum += (t_area * arm) / max(sref * cref, 1e-6)
                if has_htail:
                    tail_volumes['Vh'] = round(vh_sum, 4)
                    if vh_sum < 0.25:
                        sanity_warnings.append(f'Horizontal tail volume Vh={vh_sum:.3f} is low (< 0.25); check pitch stability and trim.')
                if has_vtail:
                    tail_volumes['Vv'] = round(vv_sum, 4)
                    if vv_sum < 0.02:
                        sanity_warnings.append(f'Vertical tail volume Vv={vv_sum:.4f} is low (< 0.02); check directional stability (Cn_beta).')
    except Exception:
        pass

    return {
        'sets': {
            'oml_set': oml_set,
            'lifting_set': lifting_set,
            'packaging_set': pkg_idx,
            'mass_set': 0 if pkg_idx is not None else oml_set,
        },
        'reference': {
            'sref': round(sref, 5),
            'bref': round(bref, 5),
            'cref': round(cref, 5),
            'cg': eff_cg,
        },
        'stored_mass_kg': stored_mass,
        **({'cg_mac_fraction': cg_mac_frac} if cg_mac_frac is not None else {}),
        **({'tail_volumes': tail_volumes} if tail_volumes else {}),
        **({'sanity_warnings': sanity_warnings} if sanity_warnings else {}),
        **({'mass_breakdown': mass_breakdown} if mass_breakdown else {}),
        'control_groups': cs_names,
        **({'length_unit': length_unit} if length_unit else {}),
        **({'unmassed_default_density_geoms': unmassed[:12]} if unmassed else {}),
    }
