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
    _get,
    _new_geometry,
    _parse_symmetry,
    _set,
    _write_parm,
    vsp,
)
from vspkit_geometry import add_prop, add_wing_panels, configure_actuator_disk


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


def geometry_readback(geom):
    """Native IDs, hierarchy, parameter catalogue and absolute per-surface bounds."""
    rows = sorted(({'id': p, 'name': vsp.GetParmName(p), 'group': vsp.GetParmDisplayGroupName(p),
                    'value': vsp.GetParmVal(p)} for p in vsp.GetGeomParmIDs(geom)), key=lambda p: p['id'])
    boxes = [{'min': _xyz(vsp.GetGeomBBoxMin(geom, i, True)),
              'max': _xyz(vsp.GetGeomBBoxMax(geom, i, True))} for i in range(vsp.GetNumMainSurfs(geom))]
    return {'geom_id': geom, 'type': vsp.GetGeomTypeName(geom), 'parent': vsp.GetGeomParent(geom),
            'children': list(vsp.GetGeomChildren(geom)), 'parameters': rows, 'bounding_boxes': boxes}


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


def add_loft_body(name, length=None, sections=None, kind='FUSELAGE', *, parent='',
                  position=(0, 0, 0), rotation=None, parameters=None, loop=False, sym='none', rot_n=None):
    """FUSELAGE/STACK station loft, or native procedural COBRA parameters.

    Each entry in `sections` MUST be a dict (NOT a tuple):
    `[{"x": 0.0, "width": 0.0, "height": 0.0, "shape": "point"}, {"x": 2.0, "width": 1.2, "height": 1.2, "z": -0.05, "shape": "ellipse"}, {"x": 10.0, "width": 0.0, "height": 0.0, "shape": "point"}]`.
    Supported shapes: point, circle, ellipse, super_ellipse, rounded_rect, general_fuse, edit_curve.
    Optional per-station keys: y/z (FUSELAGE centerline offsets), y_delta/z_delta (STACK), rx/ry/rz (deg),
    parameters={native_name: value}, edit_curve={u, points, w, curve_type?:'linear'|'pchip'|'cedit'}.
    Stations must start at x=0 and end at x=length (except a closed STACK loop).
    """
    kind = str(kind).upper()
    if kind not in {'FUSELAGE', 'STACK', 'COBRA'}:
        raise ValueError('kind must be FUSELAGE, STACK or COBRA')
    if kind == 'COBRA':
        if sections is not None or loop or length is not None:
            raise ValueError('Native COBRA has no editable XSecSurf/Length; use parameters XradN/XlenA or a FUSELAGE/STACK loft')
        geom = _new(kind, name, parent, sym, rot_n=rot_n)
        for key, value in (parameters or {}).items():
            _set(geom, key, 'Design', value)
        _place(geom, position, rotation)
        return geometry_readback(geom)
    length = _finite(length, 'length', True)
    if not isinstance(sections, (list, tuple)) or not 2 <= len(sections) <= 32:
        raise ValueError('sections requires 2..32 native station dicts')
    shapes = {
        'point': vsp.XS_POINT,
        'circle': vsp.XS_CIRCLE,
        'ellipse': vsp.XS_ELLIPSE,
        'super_ellipse': vsp.XS_SUPER_ELLIPSE,
        'rounded_rect': vsp.XS_ROUNDED_RECTANGLE,
        'general_fuse': vsp.XS_GENERAL_FUSE,
        'edit_curve': vsp.XS_EDIT_CURVE,
    }
    shape_aliases = {'round': 'rounded_rect', 'round_rect': 'rounded_rect', 'rect': 'rounded_rect'}
    rows = []
    for idx, row in enumerate(sections):
        if not isinstance(row, dict):
            raise TypeError(
                f'add_loft_body sections[{idx:d}] must be a dict like '
                f'{{"x": 0.0, "width": 0.8, "height": 0.8, "shape": "ellipse"}}, got {type(row).__name__}: {row!r}'
            )
        if 'x' not in row:
            raise ValueError(f'add_loft_body sections[{idx:d}] is missing required key "x" (keys: {sorted(row)})')
        shape = row.get('shape', 'ellipse')
        if isinstance(shape, int):
            shape = next((key for key, val in shapes.items() if val == shape), None)
        elif isinstance(shape, str):
            shape = shape_aliases.get(shape.strip().lower(), shape.strip().lower())
        if shape not in shapes:
            raise ValueError(f'Unsupported loft shape {shape!r} (allowed: {sorted(shapes)})')
        x = _finite(row['x'], 'station x')
        if not 0 <= x <= length:
            raise ValueError('station x outside length')
        width = _finite(row.get('width', 0), 'width', shape != 'point')
        height = _finite(row.get('height', 0), 'height', shape != 'point')
        if shape == 'circle' and not math.isclose(width, height, rel_tol=1e-4, abs_tol=1e-5):
            shape = 'ellipse'
        if kind == 'FUSELAGE' and rows and x <= rows[-1]['x']:
            raise ValueError('FUSELAGE stations require increasing x')
        rows.append({**row, 'x': x, 'shape': shape, 'width': width, 'height': height})
    if rows[0]['x'] != 0 or (not loop and rows[-1]['x'] != length):
        raise ValueError('Loft stations must start at 0 and end at length (except a closed STACK loop)')
    if loop and (kind != 'STACK' or any(rows[0][key] != rows[-1][key] for key in ('x','width','height','shape'))):
        raise ValueError('STACK loop must close to the first station')
    geom = _new(kind, name, parent, sym, rot_n=rot_n)
    if kind == 'FUSELAGE':
        _set(geom, 'Length', 'Design', length)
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
    previous = 0
    curve_types = {
        'linear': getattr(vsp, 'LINEAR', 0),
        'pchip': getattr(vsp, 'PCHIP', 1),
        'cedit': getattr(vsp, 'CEDIT', 2),
    }
    for index, row in enumerate(rows):
        vsp.ChangeXSecShape(surface, index, shapes[row['shape']])
        section = vsp.GetXSec(surface, index)
        if vsp.GetXSecShape(section) != shapes[row['shape']]:
            raise ValueError('Native station shape differs')
        for key, value in row.get('parameters', {}).items():
            _write(section, key, value)
        if kind == 'FUSELAGE':
            _write(section, 'XLocPercent', row['x']/length)
            if row.get('y'):
                _write(section, 'YLocPercent', _finite(row['y'], 'station y') / length)
            if row.get('z'):
                _write(section, 'ZLocPercent', _finite(row['z'], 'station z') / length)
        else:
            for key, value in [('XDelta', row['x']-previous), ('YDelta', row.get('y_delta',0)), ('ZDelta', row.get('z_delta',0))]:
                _write(section, key, value)
        for rot_key, parm_name in (('rx', 'XRotate'), ('ry', 'YRotate'), ('rz', 'ZRotate')):
            if row.get(rot_key):
                _write(section, parm_name, _finite(row[rot_key], f'station {rot_key}'))
        if row['shape'] == 'edit_curve' and row.get('edit_curve'):
            curve = row['edit_curve']
            u, pts, weights = curve['u'], curve['points'], curve['w']
            ctype_key = str(curve.get('curve_type', 'linear')).strip().lower()
            if ctype_key not in curve_types:
                raise ValueError(f'Unsupported edit_curve curve_type {ctype_key!r} (allowed: linear, pchip, cedit)')
            if not 4 <= len(u) <= 128 or len(u) != len(pts) or len(u) != len(weights):
                raise ValueError('Editable curve requires 4..128 matched u/points/w')
            if u[0] != 0 or u[-1] != 1 or any(a >= b for a,b in zip(u,u[1:],strict=False)) or pts[0] != pts[-1]:
                raise ValueError('Editable curve must be closed with increasing normalized u')
            vsp.EditXSecConvertTo(section, curve_types[ctype_key])
            vec_pts = [vsp.vec3d(float(p[0]), float(p[1]), float(p[2])) for p in pts]
            vsp.SetEditXSecPnts(section, u, vec_pts, weights)
            actual = _xyz_rows(vsp.GetEditXSecCtrlVec(section, True))
            if ctype_key == 'linear':
                if len(actual) != len(pts):
                    raise ValueError('Native editable point count differs')
                for a,b in zip(actual,pts, strict=False):
                    for av,bv in zip(a,b, strict=False): _near(av,bv,'editable point')
            elif not actual:
                raise ValueError('Native editable curve returned no control points')
        if row['shape'] != 'point':
            vsp.SetXSecWidthHeight(section, row['width'], row['height'])
            vsp.Update()
            _near(vsp.GetXSecWidth(section), row['width'], 'section width')
            _near(vsp.GetXSecHeight(section), row['height'], 'section height')
        stations.append({'id': section, 'shape': vsp.GetXSecShape(section),
                         'width': vsp.GetXSecWidth(section), 'height': vsp.GetXSecHeight(section),
                         'x': row['x']})
        previous = row['x']
    if kind == 'STACK':
        _set(geom, 'OrderPolicy', 'Design', 1 if loop else 0)
    for key, value in (parameters or {}).items(): _set(geom,key,'Design',value)
    _place(geom, position, rotation)
    return {**geometry_readback(geom), 'stations': stations, 'loop': bool(loop)}


def add_multi_wing(name, panels, *, blends=None, controls=None, parent='', **placement):
    """One WING with multiple panels, native BlendWingSect modes and control groups.

    Each item in `panels` must be a dict: `{"span": 4.0, "root_chord": 1.0, "tip_chord": 0.7, "sweep_le_deg": 2.0, "dihedral_deg": 3.0, "twist_deg": 0.0, "airfoil": "2412"}` (contiguous tip_chord == next root_chord).
    `blends` maps station index to `{In/Out}{LE/TE}{Mode/Sweep/Dihedral/Strength}`.
    `controls` is a list of dicts matching `add_control_surface` kwargs.
    """
    result = add_wing_panels(name, panels, parent=parent, **placement)
    geom = result['geom_id']
    for index, values in (blends or {}).items():
        if not 0 <= int(index) <= len(panels): raise ValueError('Blend station out of range')
        if not isinstance(values, dict):
            raise TypeError(f'add_multi_wing blends[{index!r}] must be a dict, got {type(values).__name__}')
        for key,value in values.items():
            if key not in {side+edge+suffix for side in ('In','Out') for edge in ('LE','TE') for suffix in ('Mode','Sweep','Dihedral','Strength')}:
                raise ValueError('Unknown BlendWingSect parameter ' + key)
            _set(geom, key, f'XSec_{int(index):d}', value)
    bound = []
    for idx, row in enumerate(controls or []):
        if not isinstance(row, dict):
            raise TypeError(f'add_multi_wing controls[{idx:d}] must be a dict of add_control_surface kwargs, got {type(row).__name__}')
        bound.append(add_control_surface(geom, **row))
    return {**result, 'readback': geometry_readback(geom), 'controls': bound,
            'set_scope': 'one native WING geom_id; cannot split BlendWingSect into sets'}


def planar_slices(geom_ids, count=9, axis=(1,0,0), measure_duct=False):
    """Native tessellated PlanarSlice estimate; never a STACK native area parameter."""
    if not isinstance(count, int) or not 2 <= count <= 200 or len(axis) != 3 or not any(axis):
        raise ValueError('Slice count requires 2..200 and a nonzero axis')
    if not all(isinstance(v, (int,float)) and math.isfinite(v) for v in axis):
        raise ValueError('Slice axis must be finite')
    ids = set(geom_ids)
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


def add_flow_duct(name, diameter=None, *, kind='BODYOFREVOLUTION', chord=1., thickness_ratio=.08,
                  angle_deg=0., camber=0.0, camber_loc=0.4, airfoil=None, sections=None, length=None,
                  loop=False, engine=None, slice_count=None, parent='', position=(0,0,0),
                  rotation=None, sym='none'):
    kind = kind.upper()
    if kind == 'STACK':
        result = add_loft_body(name,length,sections,kind='STACK',loop=loop,parent=parent,position=position,rotation=rotation,sym=sym)
        geom = result['geom_id']
        for key,value in (engine or {}).items(): _set(geom,key,'EngineModel',value)
        result['engine_stations'] = {vsp.GetParmName(p): vsp.GetParmVal(p) for p in vsp.GetGeomParmIDs(geom)
                                     if vsp.GetParmDisplayGroupName(p) == 'EngineModel'}
        if slice_count is not None: result['area_estimate'] = planar_slices([geom],slice_count,measure_duct=loop)
        result['area_scope'] = 'No native A0/Amin/Ae on STACK; only explicit PlanarSlice estimates.'
        return result
    if kind not in {'BOR','BODYOFREVOLUTION'}: raise ValueError('Duct kind must be BOR or STACK')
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
    _place(geom,position,rotation)
    vsp.Update()
    read = {key:_get(geom,key,'Design') for key in ('Diameter','Angle','Mode','A0','Amin','Ae','AminW')}
    if not all(math.isfinite(v) for v in read.values()) or min(read[k] for k in ('A0','Amin','Ae')) <= 0:
        raise ValueError('BOR flowthrough must have positive finite native passage areas')
    return {**geometry_readback(geom), **read, 'sigma_geom':read['Ae']/read['Amin'],
            'area_scope':'native BOR geometry only; not sigma_duct or a propulsion prediction'}


def add_duct(name, diameter, length=None, parent="", geom_type="BODYOFREVOLUTION", x=0.0, y=0.0, z=0.0, sym="none"):
    """Create a flowthrough BOR or closed annular STACK in native model units.

    Diameter is the BOR baseline diameter or the STACK outer diameter.
    Length is the axial chord; it defaults to half the diameter.
    """
    diameter = _finite(diameter, 'duct diameter', True)
    length = diameter / 2 if length is None else _finite(length, 'duct length', True)
    kind = geom_type.upper()
    if kind in ('BODYOFREVOLUTION', 'BOR'):
        result = add_flow_duct(name, diameter, chord=length, parent=parent, position=(x,y,z), sym=sym)
        _near(result['Diameter'], diameter, 'duct diameter')
        _near(vsp.GetParmVal(_named(result['geom_id'], 'Chord')), length, 'duct axial chord')
        return result
    if kind != 'STACK':
        raise ValueError('geom_type must be BODYOFREVOLUTION or STACK')
    inner = diameter * .9
    sections = [{'x': station, 'width': size, 'height': size}
                for station, size in ((0, diameter), (length, diameter), (length, inner), (0, inner), (0, diameter))]
    result = add_flow_duct(name, kind='STACK', sections=sections, length=length, loop=True,
                           parent=parent, position=(x,y,z), sym=sym)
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
    if hub_diameter is not None and actuator_disk is None:
        raise ValueError("hub_diameter on add_ducted_rotor requires mode='disk' with actuator_disk={...}")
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
    prop = add_prop(name,diameter,blades=blades,reverse=reverse)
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


def add_hinge(name, parent="", axis="y", angle_deg=0.0, x=0.0, y=0.0, z=0.0, sym="none"):
    """Create a native rotational joint in the parent frame with a measured pose."""
    if axis not in ('x', 'y', 'z') or not -360 <= _finite(angle_deg, 'hinge angle') <= 360:
        raise ValueError('Hinge requires x/y/z and an angle within ±360 degrees')
    geom = _new('HINGE', name, parent, sym)
    direction = 'xyz'.index(axis)
    _set(geom, 'SecondaryDir', 'Hinge', 2 if axis == 'y' else 1)
    _set(geom, 'PrimaryDir', 'Hinge', direction)
    _place(geom, (x, y, z))
    _set(geom, 'JointRotate', 'Hinge', angle_deg)
    vsp.Update()
    return {'geom_id': geom, 'id': geom, 'name': name, 'parent': vsp.GetGeomParent(geom),
            'axis': 'xyz'[int(_near(_get(geom, 'PrimaryDir', 'Hinge'), direction, 'hinge axis'))],
            'angle_deg': _near(_get(geom, 'JointRotate', 'Hinge'), angle_deg, 'hinge angle')}


def add_joint(name, *, axis='y', poses_deg=None, parent='', position=(0,0,0), children=None, sym='none'):
    poses_deg = poses_deg or {'cruise':0.}
    if axis not in 'xyz' or len(axis) != 1 or not 1 <= len(poses_deg) <= 16:
        raise ValueError('Joint requires x/y/z axis and 1..16 discrete poses')
    for value in poses_deg.values():
        if not -360 <= _finite(value,'joint angle') <= 360: raise ValueError('Joint angle outside native limits')
    geom = add_hinge(name, parent, axis, 0., *position, sym=sym)['geom_id']
    for child in children or []:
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
    parent = parent['geom_id'] if isinstance(parent, dict) and isinstance(parent.get('geom_id'), str) else parent
    return _conformal(name, parent, offset, None)


def add_conformal_bay(name, parent, offset=.05, u_range=(.2,.8), *, v1_trim=None, v2_trim=None, trim_type='u'):
    """Create a native inward-offset envelope trimmed to the requested U (or L/Eta) and optional V1/V2 intervals."""
    parent = parent['geom_id'] if isinstance(parent, dict) and isinstance(parent.get('geom_id'), str) else parent
    if parent not in vsp.FindGeoms() or _finite(offset, 'offset') <= 0:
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
        return {
            'result_id': rid,
            'mode': mode_key,
            'min_distance': float(distance[0]) if distance and math.isfinite(distance[0]) else 0.0,
            'interference': bool(interference[0]) if interference else False,
            **({'interference_volume': float(vol[0])} if vol and math.isfinite(vol[0]) else {}),
            'method': 'native_GeometryAnalysis_tessellated_3d',
        }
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
            raw_pid = spec['primary_geom_id']
            pid = raw_pid['geom_id'] if isinstance(raw_pid, dict) and isinstance(raw_pid.get('geom_id'), str) else raw_pid
            if pid not in existing_geoms:
                raise ValueError(f'Unknown primary_geom_id: {pid}')
            _write(case, 'PrimaryType', vsp.GEOM_TARGET)
            vsp.SetGeometryAnalysisPrimaryGeomID(case, pid)
        elif spec.get('primary_set') is not None:
            _write(case, 'PrimaryType', getattr(vsp, 'SET_TARGET', 0))
            _write(case, 'PrimarySet', int(spec['primary_set']))
        if spec.get('secondary_geom_id'):
            raw_sid = spec['secondary_geom_id']
            sid = raw_sid['geom_id'] if isinstance(raw_sid, dict) and isinstance(raw_sid.get('geom_id'), str) else raw_sid
            if sid not in existing_geoms:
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
    checks: [{mode:'tipover'|'tipback'|'tail_strike'|'ground_clearance'|'risk_angle'|'visibility', primary_geom_id|primary_set, secondary_geom_id|secondary_set|secondary_z_ground, parameters?}];
    joints: joint receipts; edge_pairs: pairs of [start_xyz,end_xyz] segments or native UV endpoint refs.
    """
    joints, poses = joints or [], sample_poses or ['cruise']
    if not 1 <= len(poses) <= 16 or len(pairs or []) > 32 or len(checks or []) > 16:
        raise ValueError('Audit budget is 16 poses / 32 pairs / 16 checks')
    for joint in joints:
        if any(pose not in joint['poses_deg'] for pose in poses): raise ValueError('Unknown audit sample pose')
    existing = set(vsp.FindGeoms())
    norm_pairs = []
    for pair in pairs or []:
        pa = pair['part_a']['geom_id'] if isinstance(pair['part_a'], dict) and isinstance(pair['part_a'].get('geom_id'), str) else pair['part_a']
        pb = pair['part_b']['geom_id'] if isinstance(pair['part_b'], dict) and isinstance(pair['part_b'].get('geom_id'), str) else pair['part_b']
        if pa == pb or {pa, pb} - existing:
            raise ValueError('Audit requires two distinct native geometry IDs')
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
            geom = line['geom_id']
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
