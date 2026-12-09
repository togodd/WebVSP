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
    _get,
    _get_many,
    _new_geometry,
    _parm,
    _parse_symmetry,
    _set,
    _set_many,
    _symmetry_mask,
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
}


def _resolve_end_cap(cap, label):
    if isinstance(cap, int) and not isinstance(cap, bool):
        return cap
    key = str(cap).strip().lower()
    if key not in _END_CAP_OPTIONS:
        raise ValueError(f"{label} must be one of {sorted(_END_CAP_OPTIONS)} (got {cap!r})")
    return _END_CAP_OPTIONS[key]()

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


def add_wing(name, span, area, taper=1.0, sweep_le_deg=0.0, dihedral_deg=0.0,
             twist_tip_deg=0.0, airfoil="2412", sym="xz", x=0.0, y=0.0, z=0.0,
             rotate_x=0.0, aspect=None, parent="", projected_span=None, *,
             root_twist_deg=None, twist_location=None, cap_root=None, cap_tip=None,
             tess_u=None, tess_w=None, rot_n=None, rotate_y=0.0, rotate_z=0.0):
    """Create a wing with native span/area, or set its projected span at fixed area.

    Supports planar ('none'|'xz'|'xy'|'yz') and axial rotational ('rot_x'|'rot_y'|'rot_z' with rot_n) symmetry,
    optional root twist, twist pivot location, end caps ('none'|'flat'|'round'|'edge'|'sharp'|'point'), and tessellation.
    """
    if span <= 0 or area <= 0 or taper < 0 or not all(math.isfinite(v) for v in (span, area, taper)):
        raise ValueError('Wing span and area must be positive; taper must be finite and nonnegative')
    if projected_span is not None and (not math.isfinite(projected_span) or projected_span <= 0):
        raise ValueError('projected_span must be finite and positive')
    if aspect is not None and projected_span is None and not math.isclose(aspect, span * span / area, rel_tol=1e-6):
        raise ValueError('aspect conflicts with span squared / area')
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
    if cap_root is not None:
        panel_items.append(('CapUMinOption', 'EndCap', _resolve_end_cap(cap_root, 'cap_root')))
    if cap_tip is not None:
        panel_items.append(('CapUMaxOption', 'EndCap', _resolve_end_cap(cap_tip, 'cap_tip')))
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


def add_wing_panels(name, panels, sym="xz", x=0.0, y=0.0, z=0.0, rotate_x=0.0, parent="", *,
                    root_twist_deg=None, twist_location=None, cap_root=None, cap_tip=None,
                    tess_u=None, tess_w=None, rot_n=None, rotate_y=0.0, rotate_z=0.0):
    """Create a multi-panel wing from contiguous trapezoids and verify its planform.

    Each panel MUST be a dict: `{"span": 4.0, "root_chord": 1.0, "tip_chord": 0.6, "sweep_le_deg": 0.0, "dihedral_deg": 0.0, "twist_deg": 0.0, "airfoil": "2412"}`.
    `span` is total panel span (split across sym="xz" automatically); adjacent panels must match tip_chord == next root_chord.
    Optional wing-level kwargs: `root_twist_deg`, `twist_location`, `cap_root`, `cap_tip`, `tess_u`, `tess_w`, `rot_n`, `rotate_y`, `rotate_z`.
    """
    if not isinstance(panels, (list, tuple)) or not 1 <= len(panels) <= 16:
        raise ValueError('panels must contain 1..16 trapezoids')
    sym, symmetry, axial_sym, axial_n = _parse_symmetry(sym, rot_n=rot_n)
    planar_div = 2 if symmetry != 0 else 1
    rows = []
    for index, panel in enumerate(panels):
        if not isinstance(panel, dict):
            raise ValueError(
                f'panel {index:d} must be a dict like {{"span": 4.0, "root_chord": 1.0, "tip_chord": 0.6, '
                f'"sweep_le_deg": 0.0, "dihedral_deg": 0.0, "twist_deg": 0.0, "airfoil": "2412"}}, got {type(panel).__name__}: {panel!r}'
            )
        try:
            span, root, tip = (float(panel[key]) for key in ('span', 'root_chord', 'tip_chord'))
        except (KeyError, TypeError, ValueError) as exc:
            raise ValueError(f'panel {index:d} needs numeric span, root_chord and tip_chord') from exc
        if min(span, root, tip) <= 0 or not all(math.isfinite(v) for v in (span, root, tip)):
            raise ValueError(f'panel {index:d} dimensions must be finite and positive')
        values = {
            'span': span, 'root_chord': root, 'tip_chord': tip,
            'sweep_le_deg': float(panel.get('sweep_le_deg', 0.0)),
            'dihedral_deg': float(panel.get('dihedral_deg', 0.0)),
            'twist_deg': float(panel.get('twist_deg', 0.0)),
            'twist_location': panel.get('twist_location', twist_location),
            'tess_u': panel.get('tess_u', tess_u),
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
    all_parms = []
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
    all_parms.extend([
        ('X_Rel_Location', 'XForm', float(x)), ('Y_Rel_Location', 'XForm', float(y)),
        ('Z_Rel_Location', 'XForm', float(z)), ('X_Rel_Rotation', 'XForm', float(rotate_x)),
    ])
    if rotate_y:
        all_parms.append(('Y_Rel_Rotation', 'XForm', float(rotate_y)))
    if rotate_z:
        all_parms.append(('Z_Rel_Rotation', 'XForm', float(rotate_z)))
    if cap_root is not None:
        all_parms.append(('CapUMinOption', 'EndCap', _resolve_end_cap(cap_root, 'cap_root')))
    if cap_tip is not None:
        all_parms.append(('CapUMaxOption', 'EndCap', _resolve_end_cap(cap_tip, 'cap_tip')))
    if tess_w is not None:
        all_parms.append(('Tess_W', 'Shape', int(tess_w)))
    _set_many(g, all_parms)
    for index, row in enumerate(rows + [rows[-1]]):
        if row['airfoil']:
            set_airfoil(g, row['airfoil'], stations=[index])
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


def add_fuselage(name, length, max_width=None, max_height=None, x=0.0, y=0.0, z=0.0,
                 nose_type='point', tail_type='point', sections=None, sym='none', parent=""):
    """Create a native fuselage with optional loft sections and a parent-relative pose.

    Pass `(length, max_width, max_height)` to auto-build an 11-station streamlined fuselage,
    OR pass `sections` as a list of dicts (NOT tuples) starting at x=0 and ending at x=length:
    `[{"x": 0.0, "shape": "point"}, {"x": 2.0, "width": 1.2, "height": 1.3, "z": -0.05, "shape": "super_ellipse"}, {"x": 10.0, "shape": "point"}]`.
    Optional `y` and `z` shift each station centerline in model units (`YLocPercent`/`ZLocPercent`).
    Shapes: point, circle, ellipse, super_ellipse, rounded_rect.
    """
    if nose_type != 'point' or tail_type != 'point':
        raise ValueError('Use native station editing for non-point nose/tail shapes')
    if length <= 0 or (sections is None and (max_width is None) != (max_height is None)) or any(
        v is not None and (not math.isfinite(v) or v <= 0) for v in (length, max_width, max_height)
    ):
        raise ValueError('Fuselage dimensions must be positive; supply both width and height')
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
            _write_parm(_parm(section, 'XLocPercent', 'XSec'), row['x'] / length)
            if row.get('y'):
                _write_parm(_parm(section, 'YLocPercent', 'XSec'), row['y'] / length)
            if row.get('z'):
                _write_parm(_parm(section, 'ZLocPercent', 'XSec'), row['z'] / length)
            if shape_key != 'point':
                _api("SetXSecWidthHeight")(section, row['width'], row['height'])
                got_w, got_h = vsp.GetXSecWidth(section), vsp.GetXSecHeight(section)
                if not math.isclose(got_w, row['width'], rel_tol=1e-4, abs_tol=1e-5) or not math.isclose(got_h, row['height'], rel_tol=1e-4, abs_tol=1e-5):
                    raise ValueError(
                        f"Fuselage section {index} ({shape_key}) readback mismatch: "
                        f"expected=({row['width']}, {row['height']}) got=({got_w:.4f}, {got_h:.4f})"
                    )
        pose = [(k, "XForm", float(v)) for k, v in (("X_Rel_Location", x), ("Y_Rel_Location", y), ("Z_Rel_Location", z)) if v]
        if pose:
            _set_many(g, pose)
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
    pose = [(k, "XForm", float(v)) for k, v in (("X_Rel_Location", x), ("Y_Rel_Location", y), ("Z_Rel_Location", z)) if v]
    if pose:
        _set_many(g, pose)
    _api("Update")()
    return {"geom_id": g, "id": g, "name": name, "length": _get(g, "Length", "Design"), "bbox": _mirrored_bbox_readback(g)}
