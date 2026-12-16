"""Native propulsion, pod/boom, mass-properties, and hierarchy translation helpers."""
from __future__ import annotations

import math

from vspkit_core import (
    _api,
    _batch_active,
    _geometry_copies,
    _get,
    _get_many,
    _new_geometry,
    _parm,
    _parse_symmetry,
    _parse_vec3,
    _resolve_pose,
    _set,
    _set_many,
    _symmetry_mask,
    _unwrap_geom_id,
    _write_parm,
    _write_parms_many,
    vsp,
)


def configure_actuator_disk(geom_id, rpm, ct, cp, *, hub_diameter=None):
    """Steady actuator disk; diameter, optional hub_diameter, rpm, ct, and cp use native VSPAERO conventions."""
    geom_id = _unwrap_geom_id(geom_id)
    if not all(isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v) for v in (rpm, ct, cp)) or rpm == 0:
        raise ValueError('Finite nonzero rpm and finite ct/cp required')
    _set(geom_id, 'PropMode', 'Design', vsp.PROP_DISK)
    vsp.Update()
    copies = _geometry_copies(geom_id)
    diameter = _get(geom_id, 'Diameter', 'Design')
    if diameter is None or not math.isfinite(diameter) or diameter <= 0:
        raise ValueError('Propeller geometry has no positive native diameter')
    values = {'RotorDiameter': diameter, 'RotorRPM': rpm, 'RotorCT': ct, 'RotorCP': cp}
    if hub_diameter is not None:
        if isinstance(hub_diameter, bool) or not isinstance(hub_diameter, (int, float)) or not math.isfinite(hub_diameter) or hub_diameter < 0 or hub_diameter >= diameter:
            raise ValueError('hub_diameter must be finite and in [0, diameter)')
    disk_ids = []
    first_actual = None
    for surf_idx in range(copies):
        disk = vsp.FindActuatorDiskByGeom(geom_id, surf_idx)
        if surf_idx == 0 and (not disk or vsp.GetActuatorDiskGeomID(disk) != geom_id):
            # If a prior finalize_aircraft narrowed VSPAERO GeomSet/ThinGeomSet to a custom set (>1),
            # add this PROP to that active set so OpenVSP VSPAEROMgr::UpdateRotorDisks creates the disk.
            from vspkit_core import _vspaero_settings_id
            vs_cid = _vspaero_settings_id()
            if vs_cid:
                first_user = int(getattr(vsp, 'SET_FIRST_USER', 3))
                added_to_set = False
                for spname in ('ThinGeomSet', 'GeomSet'):
                    spid = _api('FindParm')(vs_cid, spname, 'VSPAERO')
                    if spid:
                        sidx = int(round(float(_api('GetParmVal')(spid))))
                        if sidx >= first_user:
                            vsp.SetSetFlag(geom_id, sidx, True)
                            added_to_set = True
                if added_to_set:
                    vsp.Update()
                    disk = vsp.FindActuatorDiskByGeom(geom_id, surf_idx)
        if not disk or vsp.GetActuatorDiskGeomID(disk) != geom_id:
            if surf_idx == 0:
                raise ValueError('Native actuator disk was not created in the active geometry sets')
            raise ValueError(f'Native actuator disk for symmetric copy {surf_idx} was not created')
        actual = {}
        if hub_diameter is not None:
            # OpenVSP VSPAEROMgr::UpdateRotorDisks overwrites RotorHubDiameter from PropGeom unless AutoHubDiaFlag=0.
            auto_pid = vsp.FindParm(disk, 'AutoHubDiaFlag', 'Rotor')
            if auto_pid:
                _write_parm(auto_pid, 0.0)
            actual['RotorHubDiameter'] = _write_parm(_parm(disk, 'RotorHubDiameter', 'Rotor'), float(hub_diameter))
        for name, value in values.items():
            actual[name] = _write_parm(_parm(disk, name, 'Rotor'), value)
        if not math.isclose(actual['RotorDiameter'], diameter, rel_tol=1e-6, abs_tol=1e-9):
            raise ValueError('Actuator disk diameter did not match its propeller geometry')
        disk_ids.append(disk)
        if first_actual is None:
            first_actual = actual
    return {'disk_id': disk_ids[0], 'disk_ids': disk_ids, **(first_actual or {})}


def add_prop(name, diameter, blades=2, x=0.0, y=0.0, z=0.0, normal=(1, 0, 0),
             rpm=None, ct=None, cp=None, sym="none", parent="", *,
             position=None, rotation=None, rotate_x=0.0, rotate_y=0.0, rotate_z=0.0,
             beta34=None, feather=None, reverse=False, precone=None, hub_diameter=None, rot_n=None):
    """Create a propeller with a parent-local normal, optional symmetry ('none'|'xz'|'rot_*'), blade pitch/feather/reverse/precone, and optional actuator disk."""
    if not math.isfinite(diameter) or diameter <= 0 or not isinstance(blades, int) or blades < 1:
        raise ValueError('Positive diameter and integer blade count required')
    if any(v is not None for v in (rpm, ct, cp)) and any(v is None for v in (rpm, ct, cp)):
        raise ValueError('Actuator disk requires explicit rpm, ct and cp together')
    axis = {'x': (1, 0, 0), 'y': (0, 1, 0), 'z': (0, 0, 1)}.get(normal.lower()) if isinstance(normal, str) else normal
    if not isinstance(axis, (list, tuple)) or len(axis) != 3:
        raise ValueError('Propeller normal must be one of x/y/z or a three-value vector')
    nx, ny, nz = (float(value) for value in axis)
    if not all(math.isfinite(v) for v in (nx, ny, nz)) or nx * nx + ny * ny + nz * nz == 0:
        raise ValueError('A finite nonzero propeller normal is required')
    (px, py, pz), (rx, ry, rz) = _resolve_pose(x, y, z, rotate_x, rotate_y, rotate_z, position=position, rotation=rotation)
    _, symmetry, axial_sym, axial_n = _parse_symmetry(sym, rot_n=rot_n)
    g = _new_geometry("PROP", name, parent, symmetry, axial_symmetry=axial_sym, rot_n=axial_n)
    base_ry = -math.degrees(math.atan2(nz, math.hypot(nx, ny)))
    base_rz = math.degrees(math.atan2(ny, nx))
    items = [
        ("Diameter", "Design", float(diameter)),
        ("NumBlade", "Design", int(blades)),
        ("Y_Rel_Rotation", "XForm", ry if (rotation is not None or rotate_y) else base_ry),
        ("Z_Rel_Rotation", "XForm", rz if (rotation is not None or rotate_z) else base_rz),
    ]
    if rx:
        items.append(("X_Rel_Rotation", "XForm", rx))
    if beta34 is not None:
        items.append(("Beta34", "Design", float(beta34)))
    if feather is not None:
        items.append(("Feather", "Design", float(feather)))
    if reverse:
        items.append(("ReverseFlag", "Design", 1.0))
    if precone is not None:
        items.append(("Precone", "Design", float(precone)))
    for key, value in (("X_Rel_Location", px), ("Y_Rel_Location", py), ("Z_Rel_Location", pz)):
        if value:
            items.append((key, "XForm", value))
    _set_many(g, items)
    _api("Update")()
    result = {"geom_id": g, "id": g, "name": name, "copies": _geometry_copies(g), "bbox": _mirrored_bbox_readback(g)}
    if rpm is not None:
        result['actuator_disk'] = configure_actuator_disk(g, rpm, ct, cp, hub_diameter=hub_diameter)
    return result


def _assign_assembly_mass(receipt, mass_kg):
    """Apply the builder's split once; each part still verifies its native copies."""
    parts = receipt['mass_distribution']
    ids = receipt['geom_ids']
    if not isinstance(mass_kg, (int, float)) or isinstance(mass_kg, bool) or not math.isfinite(mass_kg) or mass_kg <= 0:
        raise ValueError('Assembly mass_kg must be finite and positive')
    if (not isinstance(parts, list) or not parts or not all(isinstance(p, dict) for p in parts)
            or [p.get('geom_id') for p in parts] != ids or len(set(ids)) != len(ids)
            or not set(ids).issubset(vsp.FindGeoms())):
        raise ValueError('Mass distribution must name each existing assembly member exactly once')
    fractions = [p.get('fraction') for p in parts]
    if (not all(isinstance(f, (int, float)) and not isinstance(f, bool) and 0 < f <= 1 for f in fractions)
            or not math.isclose(sum(fractions), 1.0)):
        raise ValueError('Assembly mass fractions must be positive and sum to one')
    for part in parts:
        _parse_vec3(part.get('cg'), 'mass distribution local cg')
    rows = [set_mass_props(p['geom_id'], mass_kg=mass_kg * p['fraction'], cg=p['cg']) for p in parts]
    return {'geom_ids': ids, 'parts': rows, 'total_point_mass': sum(row['total_point_mass'] for row in rows)}


def set_mass_props(geom_id, mass_kg=None, density=None, mass_area=None, cg=None,
                   shell=False, inertia=None):
    """Set stored point or distributed mass and verify every native readback.

    A tail assembly receipt with mass_kg alone reuses its builder distribution; custom CGs require individual parts.
    IMPORTANT: OpenVSP `CGx/CGy/CGz` are in the COMPONENT LOCAL frame (offsets from the
    component's `X_Rel_Location / Y_Rel_Location / Z_Rel_Location`), NOT world coordinates!
    Example: for a wing placed at `x=6.0` with chord `3.0 m`, pass `cg=[1.2, 0.0, 0.0]`
    (world X = 6.0 + 1.2 = 7.2 m), NEVER `cg=[7.2, 0.0, 0.0]`.
    Pass `mass_kg` for whole-component PointMass (split automatically across symmetry copies),
    or `density` / `mass_area` for distributed mass. `cg` accepts `[x, y, z]` or `{"x", "y", "z"}` in native model units.
    If `cg` is omitted, the existing local CG is preserved and returned from native readback.
    """
    if isinstance(geom_id, dict) and 'geom_ids' in geom_id:
        ids = geom_id['geom_ids']
        if 'mass_distribution' in geom_id and cg is None and density is None and mass_area is None and inertia is None and not shell:
            return _assign_assembly_mass(geom_id, mass_kg)
        if geom_id.get('mass_geom_id'):
            # Prop unit receipts declare the nacelle as their single mass anchor.
            if geom_id['mass_geom_id'] not in ids:
                raise ValueError('Mass anchor must belong to its assembly')
            if cg is None and mass_kg is not None:
                cg = geom_id.get('mass_cg_local')
            geom_id = geom_id['mass_geom_id']
        elif isinstance(ids, (list, tuple)) and len(ids) == 1:
            geom_id = ids[0]
        elif not geom_id.get('geom_id'):
            raise ValueError(
                'set_mass_props needs one geometry, not an assembly. Pass mass_kg= to the '
                'assembly builder (e.g. add_tail_assembly), or allocate the total among '
                'receipt["geom_ids"] using a separate LOCAL cg per part. Do not repeat the total.'
            )
    geom_id = _unwrap_geom_id(geom_id)
    copies = _geometry_copies(geom_id)
    # OpenVSP MassProp instantiates one PointMass per total surface copy (GetTotalNumSurfs),
    # including BOTH symmetry mirrors AND multi-blade Propeller blades (e.g. 5 blades x XZ = 10).
    total_surfs = _api('GetTotalNumSurfs')(geom_id)
    mass_copies = total_surfs if isinstance(total_surfs, int) and total_surfs >= 1 else copies
    if isinstance(mass_kg, bool) or mass_kg is not None and (
        not isinstance(mass_kg, (int, float)) or not math.isfinite(mass_kg) or mass_kg <= 0
    ):
        raise ValueError('mass_kg must be a positive finite component mass')
    if density is not None and mass_kg is not None:
        raise ValueError('Use either whole-component mass_kg or distributed density, not both')
    if mass_area is not None and (mass_kg is not None or density is not None):
        raise ValueError('mass_area is mutually exclusive with mass_kg and density')
    if density is None and mass_area is None and mass_kg is None:
        raise ValueError('Provide mass_kg, density or mass_area')
    if mass_kg is None and shell and mass_area is None:
        raise ValueError('shell=True requires mass_area; Volume density uses shell=False')
    if mass_area is not None:
        shell = True
    for label, value in (('density', density), ('mass_area', mass_area)):
        if value is not None and (isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or value <= 0):
            raise ValueError(f'{label} must be a positive finite native value')
    requests = {}
    if mass_kg is not None:
        requests.update(PointMass=mass_kg / mass_copies, Density=0.0, Mass_Area=0.0, Shell_Flag=0.0)
    elif density is not None:
        requests.update(PointMass=0.0, Density=density, Shell_Flag=1.0 if shell else 0.0)
    else:
        requests.update(PointMass=0.0, Mass_Area=mass_area, Shell_Flag=1.0)
    if cg is not None:
        vec = [cg.get(axis) for axis in ('x', 'y', 'z')] if isinstance(cg, dict) else cg
        if not isinstance(vec, (list, tuple)) or len(vec) != 3 or any(isinstance(i, bool) or not isinstance(i, (int, float)) or not math.isfinite(i) for i in vec):
            raise ValueError('cg needs three finite native values')
        for axis, item in zip(('x', 'y', 'z'), vec, strict=False):
            requests['CG' + axis] = float(item)
    if inertia is not None:
        names = ('Ixx', 'Iyy', 'Izz', 'Ixy', 'Ixz', 'Iyz')
        if isinstance(inertia, dict) and set(inertia) != set(names):
            raise ValueError('inertia needs Ixx,Iyy,Izz,Ixy,Ixz,Iyz')
        vals = [inertia[name] for name in names] if isinstance(inertia, dict) else inertia
        if not isinstance(vals, (list, tuple)) or len(vals) != 6 or any(isinstance(i, bool) or not isinstance(i, (int, float)) or not math.isfinite(i) for i in vals):
            raise ValueError('inertia needs Ixx,Iyy,Izz,Ixy,Ixz,Iyz')
        requests.update(dict(zip(names, (float(item) for item in vals), strict=False)))
    if _batch_active():
        written = _set_many(geom_id, [(n, 'Mass_Props', v) for n, v in requests.items()])
        actual = {n: written[('Mass_Props', n)] for n in requests}
    else:
        parameters = {name: _parm(geom_id, name, 'Mass_Props') for name in requests}
        actuals = _write_parms_many([(parm, requests[name]) for name, parm in parameters.items()])
        actual = dict(zip(parameters.keys(), actuals, strict=False))
    cg_names = ('CGx', 'CGy', 'CGz')
    if cg is None:
        cg_readback = _get_many(geom_id, [(name, 'Mass_Props') for name in cg_names])
    else:
        cg_readback = {('Mass_Props', name): actual.get(name) for name in cg_names}
    cg_local = [cg_readback.get(('Mass_Props', name)) for name in cg_names]
    if any(type(value) not in (int, float) or not math.isfinite(value) for value in cg_local):
        raise ValueError('Unable to read back all three local CG coordinates from native Mass_Props')
    cg_local = [float(value) for value in cg_local]
    warnings = []
    try:
        x_rel = float(_api('GetParmVal')(_parm(geom_id, 'X_Rel_Location', 'XForm')))
        y_rel = float(_api('GetParmVal')(_parm(geom_id, 'Y_Rel_Location', 'XForm')))
        if x_rel > 0.8 and cg_local[0] > 0.7 * x_rel and abs(cg_local[0] - x_rel) < max(1.0, 0.35 * x_rel):
            warnings.append(
                f'WARNING: CGx={cg_local[0]:.3f} is close to X_Rel_Location={x_rel:.3f}; '
                f'OpenVSP CGx is a LOCAL offset from X_Rel_Location, so world X will be ~{x_rel + cg_local[0]:.3f}!'
            )
        if copies == 1 and abs(y_rel + cg_local[1]) > 0.1:
            warnings.append(
                f'WARNING: Component lateral CG (Y_Rel_Location={y_rel:.3f} + CGy={cg_local[1]:.3f}) has copies=1 '
                '(no XZ mirror); full mass is placed on one side only, shifting lateral Y_CG! Pass sym="xz" if paired.'
            )
    except Exception:
        pass
    cg_warning = ' '.join(warnings) if warnings else None
    out = {
        'geom_id': geom_id, 'copies': copies, 'point_mass_copies': mass_copies,
        'point_mass_per_copy': actual.get('PointMass'),
        'total_point_mass': actual.get('PointMass', 0.0) * mass_copies,
        'density': actual.get('Density'), 'mass_area': actual.get('Mass_Area'),
        'shell': bool(actual.get('Shell_Flag', 0)),
        'cg': cg_local,
        'cg_frame': 'local_component_offset',
        'units': 'Native model mass and length units; component mass is divided across all native MassProp surface copies (symmetry + prop blades).',
    }
    if cg_warning:
        out['cg_warning'] = cg_warning
    return out


def add_pod(name, length, max_width=None, x=0.0, y=0.0, z=0.0, sym="none", parent="", *,
            diameter=None, position=None, rotation=None, rotate_x=0.0, rotate_y=0.0, rotate_z=0.0):
    """Create a native streamlined pod with optional symmetry ('none'|'xz') and parent-relative pose.

    Accepts either `max_width` or `diameter`, and either `x/y/z` or `position=(x,y,z)` plus optional `rotation=(rx,ry,rz)`.
    """
    if max_width is None and diameter is not None:
        max_width = diameter
    elif max_width is not None and diameter is not None and not math.isclose(float(max_width), float(diameter), rel_tol=1e-6):
        raise ValueError('Conflicting max_width and diameter; pass only one')
    if max_width is None or any(not math.isfinite(float(value)) or float(value) <= 0 for value in (length, max_width)):
        raise ValueError('Pod length and max_width/diameter must be finite and positive')
    (px, py, pz), (rx, ry, rz) = _resolve_pose(x, y, z, rotate_x, rotate_y, rotate_z, position=position, rotation=rotation)
    _, symmetry = _symmetry_mask(sym)
    g = _new_geometry("POD", name, parent, symmetry)
    # Upstream OpenVSP PodGeom::UpdateSurf() computes rad = len / FineRatio and revolves rad,
    # so actual max diameter = 2 * rad = 2 * len / FineRatio.
    fine_ratio = 2.0 * float(length) / float(max_width)
    if fine_ratio < 1.0 or fine_ratio > 1000.0:
        raise ValueError(
            f"Pod length/diameter out of OpenVSP FineRatio bounds [1, 1000] "
            f"(computed FineRatio={fine_ratio:.3f} for length={length}, diameter={max_width}; require diameter <= 2*length)"
        )
    items = [("Length", "Design", float(length)), ("FineRatio", "Design", fine_ratio)]
    for key, value in (
        ("X_Rel_Location", px), ("Y_Rel_Location", py), ("Z_Rel_Location", pz),
        ("X_Rel_Rotation", rx), ("Y_Rel_Rotation", ry), ("Z_Rel_Rotation", rz),
    ):
        if value:
            items.append((key, "XForm", value))
    _set_many(g, items)
    _api("Update")()
    return {"geom_id": g, "id": g, "name": name, "copies": _geometry_copies(g), "bbox": _mirrored_bbox_readback(g)}


def add_strut_between(name, start, end, diameter, parent=""):
    """Add a streamlined structural member whose centerline runs from start to end.

    `start` and `end` are finite XYZ points in the parent coordinate frame (world
    coordinates when parent is omitted). OpenVSP POD geometry grows from its origin
    along local +X; this helper computes the required native XForm rotation so callers
    do not have to guess Euler angles. The returned receipt contains native world-space
    surface endpoint readback; root-level requests are checked against it before return.
    Parent-attached requests report their resulting world points but still need the full
    model/contact audit. This is conceptual support geometry, not structural sizing.
    """
    if not isinstance(start, (list, tuple)) or len(start) != 3 or not isinstance(end, (list, tuple)) or len(end) != 3:
        raise ValueError('start and end must each contain three finite coordinates')
    a = [float(value) if not isinstance(value, bool) else float('nan') for value in start]
    b = [float(value) if not isinstance(value, bool) else float('nan') for value in end]
    if not all(math.isfinite(value) for value in a + b):
        raise ValueError('start and end must each contain three finite coordinates')
    d = float(diameter) if not isinstance(diameter, bool) else float('nan')
    if not math.isfinite(d) or d <= 0:
        raise ValueError('diameter must be a finite positive value in model units')
    delta = [b[i] - a[i] for i in range(3)]
    length = math.sqrt(sum(value * value for value in delta))
    if not math.isfinite(length) or length <= 1e-8:
        raise ValueError('strut endpoints must be distinct')
    if d > 2.0 * length:
        raise ValueError('strut diameter cannot exceed twice its centerline length')
    transverse = math.hypot(delta[1], delta[2])
    # Geom::ComposeModelMatrix post-multiplies Rx * Ry * Rz, and a POD's
    # centerline is local +X. Choose Rz=0, then solve Rx * Ry * (+X) = delta/length.
    # A rotation about X alone cannot pitch the POD axis; the previous formula
    # silently left every strut horizontal in Z.
    rotate_x = math.degrees(math.atan2(delta[1], -delta[2])) if transverse > 1e-10 else 0.0
    rotate_y = math.degrees(math.atan2(transverse, delta[0]))
    rotate_z = 0.0
    receipt = add_pod(
        name, length=length, diameter=d, x=a[0], y=a[1], z=a[2],
        sym='none', parent=parent, rotate_x=rotate_x, rotate_y=rotate_y, rotate_z=rotate_z,
    )
    expected = {key: float(value) for key, value in zip(('X_Rel_Location', 'Y_Rel_Location', 'Z_Rel_Location'), a, strict=True)}
    expected.update({'X_Rel_Rotation': rotate_x, 'Y_Rel_Rotation': rotate_y, 'Z_Rel_Rotation': rotate_z})
    actual = _xform_readback(receipt['geom_id'])
    for key, value in expected.items():
        if not math.isclose(float(actual[key]), value, rel_tol=1e-7, abs_tol=1e-7):
            raise ValueError(f'Strut native pose readback mismatch for {key}: requested {value}, got {actual[key]}')
    surface_points = _api('CompVecPnt01')(receipt['geom_id'], 0, [0.0, 1.0], [0.0, 0.0])
    if len(surface_points) != 2:
        raise ValueError('Strut native centerline endpoint readback returned an incomplete result')
    actual_start, actual_end = (_vec3_to_list(point) for point in surface_points)
    if not parent:
        for label, requested, readback in (('start', a, actual_start), ('end', b, actual_end)):
            if any(not math.isclose(got, want, rel_tol=1e-7, abs_tol=1e-5) for got, want in zip(readback, requested, strict=True)):
                raise ValueError(f'Strut native centerline {label} mismatch: requested {requested}, got {readback}')
    receipt.update({
        'start': [round(value, 6) for value in a],
        'end': [round(value, 6) for value in b],
        'centerline_length': round(length, 6),
        'diameter': round(d, 6),
        'rotation_deg': {'X': round(rotate_x, 6), 'Y': round(rotate_y, 6), 'Z': round(rotate_z, 6)},
        'centerline_readback_world': {'start': [round(value, 9) for value in actual_start], 'end': [round(value, 9) for value in actual_end]},
        'endpoint_verification': 'native surface endpoints match requested world coordinates' if not parent else 'native world endpoints read back; parent-frame equivalence not asserted',
        'endpoint_semantics': 'requested parent-frame centerline endpoints; verify geometric contact in the full-model audit',
    })
    return receipt


add_boom = add_pod


def _direct_children(geom_id):
    geom_id = _unwrap_geom_id(geom_id)
    try:
        return [str(child) for child in (_api('GetGeomChildren')(geom_id) or [])]
    except Exception:
        return []


def _descendants(geom_id):
    geom_id = _unwrap_geom_id(geom_id)
    result, pending, seen = [], list(_direct_children(geom_id)), set()
    while pending:
        child = pending.pop(0)
        if child in seen:
            raise ValueError(f'Native geometry hierarchy contains a cycle at {child}')
        seen.add(child)
        result.append(child)
        pending.extend(_direct_children(child))
    return result


def _xform_readback(geom_id):
    geom_id = _unwrap_geom_id(geom_id)
    names = ('X_Rel_Location', 'Y_Rel_Location', 'Z_Rel_Location',
             'X_Rel_Rotation', 'Y_Rel_Rotation', 'Z_Rel_Rotation')
    reads = _get_many(geom_id, [(n, 'XForm') for n in names])
    return {n: reads[('XForm', n)] for n in names}


def _vec3_to_list(vec):
    if hasattr(vec, 'x') and hasattr(vec, 'y') and hasattr(vec, 'z'):
        return [
            float(vec.x() if callable(vec.x) else vec.x),
            float(vec.y() if callable(vec.y) else vec.y),
            float(vec.z() if callable(vec.z) else vec.z),
        ]
    return [float(vec[0]), float(vec[1]), float(vec[2])]


def _bbox_readback(geom_id):
    geom_id = _unwrap_geom_id(geom_id)
    try:
        lower = _api('GetGeomBBoxMin')(geom_id, 0, True)
        upper = _api('GetGeomBBoxMax')(geom_id, 0, True)
        return {'min': _vec3_to_list(lower),
                'max': _vec3_to_list(upper), 'scope': 'main_surface_0'}
    except Exception:
        return None


def _mirrored_bbox_readback(geom_id):
    """Compact world AABB rounded to 4 decimals across all native surfaces (blades + symmetry copies)."""
    geom_id = _unwrap_geom_id(geom_id)
    try:
        total_surfs = int(_api('GetTotalNumSurfs')(geom_id))
    except Exception:
        total_surfs = 0
    if total_surfs >= 1:
        lo = [float('inf'), float('inf'), float('inf')]
        hi = [float('-inf'), float('-inf'), float('-inf')]
        got_any = False
        for surf_idx in range(total_surfs):
            try:
                s_lo = _vec3_to_list(_api('GetGeomBBoxMin')(geom_id, surf_idx, True))
                s_hi = _vec3_to_list(_api('GetGeomBBoxMax')(geom_id, surf_idx, True))
                for axis in range(3):
                    lo[axis] = min(lo[axis], s_lo[axis])
                    hi[axis] = max(hi[axis], s_hi[axis])
                got_any = True
            except Exception:
                continue
        if got_any and all(math.isfinite(v) for v in lo + hi):
            return {'min': [round(v, 4) for v in lo], 'max': [round(v, 4) for v in hi]}
    bb = _bbox_readback(geom_id)
    if not bb:
        return None
    lo, hi = list(bb['min']), list(bb['max'])
    try:
        sym = int(round(float(_get(geom_id, 'Sym_Planar_Flag', 'Sym') or 0)))
    except Exception:
        sym = 0
    if sym & int(getattr(vsp, 'SYM_XZ', 2)):
        lo[1], hi[1] = min(lo[1], -hi[1]), max(hi[1], -lo[1])
    if sym & int(getattr(vsp, 'SYM_XY', 1)):
        lo[2], hi[2] = min(lo[2], -hi[2]), max(hi[2], -lo[2])
    if sym & int(getattr(vsp, 'SYM_YZ', 4)):
        lo[0], hi[0] = min(lo[0], -hi[0]), max(hi[0], -lo[0])
    return {'min': [round(v, 4) for v in lo], 'max': [round(v, 4) for v in hi]}


def translate_geometry(geom_id, dx=0.0, dy=0.0, dz=0.0, include_details=False):
    """Translate one native geometry and report attached descendants unchanged in topology."""
    geom_id = _unwrap_geom_id(geom_id)
    if geom_id not in set(_api('FindGeoms')()):
        raise ValueError('translate_geometry needs a geom_id from model_summary/FindGeoms')
    deltas = {'X_Rel_Location': float(dx), 'Y_Rel_Location': float(dy), 'Z_Rel_Location': float(dz)}
    if not all(math.isfinite(value) for value in deltas.values()):
        raise ValueError('Translation values must be finite')
    if not any(deltas.values()):
        raise ValueError('Provide a nonzero translation')
    try:
        parent = str(_api('GetGeomParent')(geom_id) or '')
    except Exception:
        parent = ''
    descendants = _descendants(geom_id)
    topology = {child: _direct_children(child) for child in descendants}
    before = {child: {'xform': _xform_readback(child), 'bbox': _bbox_readback(child)} for child in descendants}
    requested, parameters = {}, {}
    for name, delta in deltas.items():
        parameter = _parm(geom_id, name, 'XForm')
        current = _api('GetParmVal')(parameter)
        if not isinstance(current, (int, float)) or not math.isfinite(current):
            raise ValueError(f'Native {name} is not a finite translation')
        requested[name] = current + delta
        parameters[name] = parameter
    actuals = _write_parms_many([(p, requested[n]) for n, p in parameters.items()])
    actual = dict(zip(parameters.keys(), actuals, strict=False))
    try:
        after_parent = str(_api('GetGeomParent')(geom_id) or '')
    except Exception:
        after_parent = ''
    if parent != after_parent or topology != {child: _direct_children(child) for child in descendants}:
        raise ValueError('Native geometry topology changed during translation')
    expected_bbox_delta = [float(dx), float(dy), float(dz)]
    descendant_rows = []
    for child in descendants:
        after = {'xform': _xform_readback(child), 'bbox': _bbox_readback(child)}
        before_bbox, after_bbox = before[child]['bbox'], after['bbox']
        followed, actual_delta = None, None
        if before_bbox and after_bbox:
            actual_delta = [after_bbox['min'][axis] - before_bbox['min'][axis] for axis in range(3)]
            followed = all(math.isclose(actual_delta[axis], expected_bbox_delta[axis], rel_tol=1e-6, abs_tol=1e-7) for axis in range(3))
        row = {'geom_id': child, 'bbox_delta': actual_delta, 'followed_parent': followed}
        if include_details:
            row.update(before=before[child], after=after)
        descendant_rows.append(row)
    followed_rows = [row for row in descendant_rows if row['followed_parent'] is True]
    unfollowed_ids = [row['geom_id'] for row in descendant_rows if row['followed_parent'] is not True]
    return {
        'geom_id': geom_id, 'requested_delta': {'x': float(dx), 'y': float(dy), 'z': float(dz)},
        'location': actual, 'parent_id': parent, 'descendant_geometries': followed_rows,
        'followed_count': len(followed_rows), 'unfollowed_descendant_ids': unfollowed_ids,
        'descendant_policy': (
            'Only listed descendant_geometries followed the native translation. '
            'unfollowed_descendant_ids retained their native transforms and must not be moved manually.'
        ),
        'topology_preserved': True,
    }
