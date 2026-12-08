"""Generic native geometry components. Dimensions use the caller's native model units.

All receipts are native reads. BOR areas describe geometry, never propulsion.
COBRA is a procedural body (no native XSecSurf); editable loft sections belong to
FUSELAGE/STACK. Audits cover explicit pairs at discrete poses, not swept motion.
"""
from __future__ import annotations

import math
from vspkit_core import vsp


def _kit():
    import vspkit
    return vspkit


def _finite(value, label, positive=False):
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or (positive and value <= 0):
        raise ValueError(label + ' must be finite' + (' and positive' if positive else ''))
    return float(value)


def _near(actual, expected, label):
    if not math.isfinite(actual) or not math.isclose(actual, expected, rel_tol=1e-6, abs_tol=1e-8):
        raise ValueError('%s native readback %s != %s' % (label, actual, expected))
    return actual


def _new(kind, name, parent='', sym='none'):
    _, symmetry = _kit()._symmetry_mask(sym)
    return _kit()._new_geometry(kind, name, parent, symmetry)


def _named(container, name):
    # A section/analysis has FindContainerParmIDs; geometry has GetGeomParmIDs.
    ids = vsp.FindContainerParmIDs(container)
    found = [p for p in ids if vsp.GetParmName(p) == name]
    if len(found) != 1:
        raise ValueError('Native parameter %s has %d matches; provide an unambiguous section/container' % (name, len(found)))
    return found[0]


def _write(container, name, value):
    return _kit()._write_parm(_named(container, name), _finite(value, name))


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
    return _kit()._xyz_rows([vector])[0]


def _place(geom, xyz):
    if len(xyz) != 3:
        raise ValueError('position requires three coordinates')
    for axis, value in zip('XYZ', xyz):
        _kit()._set(geom, axis + '_Rel_Location', 'XForm', _finite(value, 'position'))


def add_loft_body(name, length=None, sections=None, kind='FUSELAGE', *, parent='',
                  position=(0, 0, 0), parameters=None, loop=False, sym='none'):
    """FUSELAGE/STACK station loft, or native procedural COBRA parameters.

    Each entry in `sections` MUST be a dict (NOT a tuple):
    `[{"x": 0.0, "width": 0.0, "height": 0.0, "shape": "point"}, {"x": 2.0, "width": 1.2, "height": 1.2, "shape": "ellipse"}, {"x": 10.0, "width": 0.0, "height": 0.0, "shape": "point"}]`.
    Supported shapes: ellipse, super_ellipse, general_fuse, edit_curve, point.
    Optional per-station keys: parameters={native_name: value}, edit_curve={u,points,w}.
    Stations must start at x=0 and end at x=length (except a closed STACK loop).
    """
    kind = str(kind).upper()
    if kind not in {'FUSELAGE', 'STACK', 'COBRA'}:
        raise ValueError('kind must be FUSELAGE, STACK or COBRA')
    if kind == 'COBRA':
        if sections is not None or loop or length is not None:
            raise ValueError('Native COBRA has no editable XSecSurf/Length; use parameters XradN/XlenA or a FUSELAGE/STACK loft')
        geom = _new(kind, name, parent, sym)
        for key, value in (parameters or {}).items():
            _kit()._set(geom, key, 'Design', value)
        _place(geom, position)
        return geometry_readback(geom)
    length = _finite(length, 'length', True)
    if not isinstance(sections, (list, tuple)) or not 2 <= len(sections) <= 32:
        raise ValueError('sections requires 2..32 native station dicts')
    shapes = {name: getattr(vsp, 'XS_' + name.upper()) for name in
              ('ellipse', 'super_ellipse', 'general_fuse', 'edit_curve', 'point')}
    rows = []
    for idx, row in enumerate(sections):
        if not isinstance(row, dict):
            raise TypeError(
                'add_loft_body sections[%d] must be a dict like '
                '{"x": 0.0, "width": 0.8, "height": 0.8, "shape": "ellipse"}, got %s: %r'
                % (idx, type(row).__name__, row)
            )
        if 'x' not in row:
            raise ValueError('add_loft_body sections[%d] is missing required key "x" (keys: %s)' % (idx, sorted(row)))
        shape = row.get('shape', 'ellipse')
        if isinstance(shape, int):
            shape = next((key for key, val in shapes.items() if val == shape), None)
        if shape not in shapes:
            raise ValueError('Unsupported loft shape %r (allowed: %s)' % (shape, sorted(shapes)))
        x = _finite(row['x'], 'station x')
        if not 0 <= x <= length:
            raise ValueError('station x outside length')
        width = _finite(row.get('width', 0), 'width', shape != 'point')
        height = _finite(row.get('height', 0), 'height', shape != 'point')
        if kind == 'FUSELAGE' and rows and x <= rows[-1]['x']:
            raise ValueError('FUSELAGE stations require increasing x')
        rows.append({**row, 'x': x, 'shape': shape, 'width': width, 'height': height})
    if rows[0]['x'] != 0 or (not loop and rows[-1]['x'] != length):
        raise ValueError('Loft stations must start at 0 and end at length (except a closed STACK loop)')
    if loop and (kind != 'STACK' or any(rows[0][key] != rows[-1][key] for key in ('x','width','height','shape'))):
        raise ValueError('STACK loop must close to the first station')
    geom = _new(kind, name, parent, sym)
    if kind == 'FUSELAGE':
        _kit()._set(geom, 'Length', 'Design', length)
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
    for index, row in enumerate(rows):
        vsp.ChangeXSecShape(surface, index, shapes[row['shape']])
        section = vsp.GetXSec(surface, index)
        if vsp.GetXSecShape(section) != shapes[row['shape']]:
            raise ValueError('Native station shape differs')
        for key, value in row.get('parameters', {}).items():
            _write(section, key, value)
        if kind == 'FUSELAGE':
            _write(section, 'XLocPercent', row['x']/length)
        else:
            for key, value in [('XDelta', row['x']-previous), ('YDelta', row.get('y_delta',0)), ('ZDelta', row.get('z_delta',0))]:
                _write(section, key, value)
        if row['shape'] == 'edit_curve' and row.get('edit_curve'):
            curve = row['edit_curve']
            u, pts, weights = curve['u'], curve['points'], curve['w']
            if not 4 <= len(u) <= 128 or len(u) != len(pts) or len(u) != len(weights):
                raise ValueError('Editable curve requires 4..128 matched u/points/w')
            if u[0] != 0 or u[-1] != 1 or any(a >= b for a,b in zip(u,u[1:])) or pts[0] != pts[-1]:
                raise ValueError('Editable curve must be closed with increasing normalized u')
            vsp.EditXSecConvertTo(section, vsp.LINEAR)
            vec_pts = [vsp.vec3d(float(p[0]), float(p[1]), float(p[2])) for p in pts]
            vsp.SetEditXSecPnts(section, u, vec_pts, weights)
            actual = _kit()._xyz_rows(vsp.GetEditXSecCtrlVec(section, True))
            if len(actual) != len(pts):
                raise ValueError('Native editable point count differs')
            for a,b in zip(actual,pts):
                for av,bv in zip(a,b): _near(av,bv,'editable point')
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
        _kit()._set(geom, 'OrderPolicy', 'Design', 1 if loop else 0)
    for key, value in (parameters or {}).items(): _kit()._set(geom,key,'Design',value)
    _place(geom, position)
    return {**geometry_readback(geom), 'stations': stations, 'loop': bool(loop)}


def add_multi_wing(name, panels, *, blends=None, controls=None, parent='', **placement):
    """One WING with multiple panels, native BlendWingSect modes and control groups.

    Each item in `panels` must be a dict: `{"span": 4.0, "root_chord": 1.0, "tip_chord": 0.7, "sweep_le_deg": 2.0, "dihedral_deg": 3.0, "twist_deg": 0.0, "airfoil": "2412"}` (contiguous tip_chord == next root_chord).
    `blends` maps station index to `{In/Out}{LE/TE}{Mode/Sweep/Dihedral/Strength}`.
    `controls` is a list of dicts matching `add_control_surface` kwargs.
    """
    result = _kit().add_wing_panels(name, panels, parent=parent, **placement)
    geom = result['geom_id']
    for index, values in (blends or {}).items():
        if not 0 <= int(index) <= len(panels): raise ValueError('Blend station out of range')
        if not isinstance(values, dict):
            raise TypeError('add_multi_wing blends[%r] must be a dict, got %s' % (index, type(values).__name__))
        for key,value in values.items():
            if key not in {side+edge+suffix for side in ('In','Out') for edge in ('LE','TE') for suffix in ('Mode','Sweep','Dihedral','Strength')}:
                raise ValueError('Unknown BlendWingSect parameter ' + key)
            _kit()._set(geom, key, 'XSec_%d' % int(index), value)
    bound = []
    for idx, row in enumerate(controls or []):
        if not isinstance(row, dict):
            raise TypeError('add_multi_wing controls[%d] must be a dict of add_control_surface kwargs, got %s' % (idx, type(row).__name__))
        bound.append(_kit().add_control_surface(geom, **row))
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
        for a,b in zip(actual_axis,axis): _near(a,b,'slice axis')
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
                  angle_deg=0., sections=None, length=None, loop=False, engine=None,
                  slice_count=None, parent='', position=(0,0,0), sym='none'):
    kind = kind.upper()
    if kind == 'STACK':
        result = add_loft_body(name,length,sections,kind='STACK',loop=loop,parent=parent,position=position,sym=sym)
        geom = result['geom_id']
        for key,value in (engine or {}).items(): _kit()._set(geom,key,'EngineModel',value)
        result['engine_stations'] = {vsp.GetParmName(p): vsp.GetParmVal(p) for p in vsp.GetGeomParmIDs(geom)
                                     if vsp.GetParmDisplayGroupName(p) == 'EngineModel'}
        if slice_count is not None: result['area_estimate'] = planar_slices([geom],slice_count,measure_duct=loop)
        result['area_scope'] = 'No native A0/Amin/Ae on STACK; only explicit PlanarSlice estimates.'
        return result
    if kind not in {'BOR','BODYOFREVOLUTION'}: raise ValueError('Duct kind must be BOR or STACK')
    diameter = _finite(diameter,'diameter',True)
    _finite(chord,'chord',True); _finite(thickness_ratio,'thickness_ratio',True)
    geom = _new('BODYOFREVOLUTION',name,parent,sym)
    vsp.ChangeBORXSecShape(geom,vsp.XS_FOUR_SERIES)
    if vsp.GetBORXSecShape(geom) != vsp.XS_FOUR_SERIES: raise ValueError('BOR profile differs')
    for key,value in [('Mode',vsp.BOR_FLOWTHROUGH),('Diameter',diameter),('Angle',angle_deg)]:
        _kit()._set(geom,key,'Design',value)
    for key,value in [('Chord',chord),('ThickChord',thickness_ratio),('Camber',0)]: _write(geom,key,value)
    _place(geom,position)
    vsp.Update()
    read = {key:_kit()._get(geom,key,'Design') for key in ('Diameter','Angle','Mode','A0','Amin','Ae','AminW')}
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
                     clearance_bounds=(.005,.1), actuator_disk=None):
    geom = duct['geom_id'] if isinstance(duct,dict) else duct
    if vsp.GetGeomTypeName(geom).upper() != 'BODYOFREVOLUTION': raise ValueError('A native BOR duct is required')
    if _kit()._get(geom,'Mode','Design') != vsp.BOR_FLOWTHROUGH: raise ValueError('Duct must be BOR_FLOWTHROUGH')
    amin = _kit()._get(geom,'Amin','Design')
    throat_diameter = 2*math.sqrt(amin/math.pi)
    diameter = _finite(diameter,'rotor diameter',True)
    if actuator_disk is not None and mode != 'disk': raise ValueError('ActuatorDisk requires mode=disk')
    if mode not in {'blades','disk'} or len(clearance_bounds) != 2 or not 0 <= clearance_bounds[0] < clearance_bounds[1]:
        raise ValueError('Invalid rotor mode or radial tip clearance bounds')
    clearance = (throat_diameter-diameter)/2
    if not clearance_bounds[0] <= clearance <= clearance_bounds[1]:
        raise ValueError('ROTOR_TIP_CLEARANCE: %s outside %s (native throat geometry)' % (clearance,clearance_bounds))
    # Native BOR curve starts at the trailing edge. W*4 is native curve t.
    w = _kit()._get(geom,'AminW','Design') if axial_fraction is None else _finite(axial_fraction,'axial fraction')
    if not 0 <= w <= 1: raise ValueError('axial_fraction must be in [0,1]')
    _near(w,_kit()._get(geom,'AminW','Design'),'rotor station must match native BOR throat AminW')
    point = _xyz(vsp.ComputeBORXSecPnt(geom,w))
    # ComputeBORXSecPnt returns the unshifted section in its local XY plane.
    angle = math.radians(_kit()._get(geom,'Angle','Design'))
    axial = point[0]*math.cos(angle)-point[1]*math.sin(angle)
    prop = _kit().add_prop(name,diameter,blades=blades)
    rotor = prop['geom_id']
    vsp.SetGeomParent(rotor,geom)
    if vsp.GetGeomParent(rotor) != geom: raise ValueError('Rotor parent differs')
    _kit()._set(rotor,'Trans_Attach_Flag','Attach',vsp.ATTACH_TRANS_COMP)
    _kit()._set(rotor,'Rots_Attach_Flag','Attach',vsp.ATTACH_ROT_COMP)
    _place(rotor,(axial,0,0))
    _kit()._set(rotor,'PropMode','Design',vsp.PROP_DISK if mode == 'disk' else vsp.PROP_BLADES)
    actual = _kit()._get(rotor,'Diameter','Design')
    _near(actual,diameter,'rotor diameter')
    disk = _kit().configure_actuator_disk(rotor,**actuator_disk) if actuator_disk is not None else None
    return {**geometry_readback(rotor),'throat_diameter':throat_diameter,'rotor_diameter':actual,
            'radial_tip_clearance':(throat_diameter-actual)/2,'clearance_bounds':list(clearance_bounds),
            'axial_location':axial,'actuator_disk':disk,'clearance_scope':'coaxial rotor in BOR throat; native model length units'}


def add_hinge(name, parent="", axis="y", angle_deg=0.0, x=0.0, y=0.0, z=0.0, sym="none"):
    """Create a native rotational joint in the parent frame with a measured pose."""
    if axis not in ('x', 'y', 'z') or not -360 <= _finite(angle_deg, 'hinge angle') <= 360:
        raise ValueError('Hinge requires x/y/z and an angle within ±360 degrees')
    geom = _new('HINGE', name, parent, sym)
    direction = 'xyz'.index(axis)
    _kit()._set(geom, 'SecondaryDir', 'Hinge', 2 if axis == 'y' else 1)
    _kit()._set(geom, 'PrimaryDir', 'Hinge', direction)
    _place(geom, (x, y, z))
    _kit()._set(geom, 'JointRotate', 'Hinge', angle_deg)
    vsp.Update()
    return {'geom_id': geom, 'id': geom, 'name': name, 'parent': vsp.GetGeomParent(geom),
            'axis': 'xyz'[int(_near(_kit()._get(geom, 'PrimaryDir', 'Hinge'), direction, 'hinge axis'))],
            'angle_deg': _near(_kit()._get(geom, 'JointRotate', 'Hinge'), angle_deg, 'hinge angle')}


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
        _kit()._set(child,'Trans_Attach_Flag','Attach',vsp.ATTACH_TRANS_COMP)
        _kit()._set(child,'Rots_Attach_Flag','Attach',vsp.ATTACH_ROT_COMP)
    result = {'geom_id':geom,'axis':axis,'poses_deg':dict(poses_deg)}
    result['poses'] = {pose:pose_joint(result,pose) for pose in poses_deg}
    return {**geometry_readback(geom),**result}


def pose_joint(joint, pose):
    if pose not in joint['poses_deg']: raise ValueError('Unknown discrete joint pose')
    _kit()._set(joint['geom_id'],'JointRotate','Hinge',joint['poses_deg'][pose])
    return {'angle_deg':_kit()._get(joint['geom_id'],'JointRotate','Hinge'),
            'children':[geometry_readback(child) for child in vsp.GetGeomChildren(joint['geom_id'])]}


def add_conformal(name, parent, offset=0.05):
    """Create a native inward-offset envelope with the parent's surface topology."""
    return _conformal(name, parent, offset, None)


def add_conformal_bay(name, parent, offset=.05, u_range=(.2,.8)):
    """Create a native inward-offset envelope trimmed to the requested U interval."""
    if parent not in vsp.FindGeoms() or not 0 <= u_range[0] < u_range[1] < 1 or _finite(offset,'offset') <= 0:
        raise ValueError('Internal bay requires a native parent, positive native inward offset and 0 <= u_min < u_max < 1')
    return _conformal(name, parent, offset, u_range)


def _conformal(name, parent, offset, u_range):
    if parent not in vsp.FindGeoms() or _finite(offset, 'offset') <= 0:
        raise ValueError('Conformal geometry requires an existing parent and a positive inward offset')
    geom = _new('CONFORMAL',name,parent)
    _kit()._set(geom, 'Offset', 'Design', offset)
    if u_range is not None:
        for key,value in [('UTrimMin',u_range[0]),('UTrimMax',u_range[1]),('UTrimFlag',1)]:
            _kit()._set(geom,key,'Design',value)
    readback = geometry_readback(geom)
    outer = geometry_readback(parent)['bounding_boxes']
    if not readback['bounding_boxes'] or len(readback['bounding_boxes']) != len(outer):
        raise ValueError('CONFORMAL_ENVELOPE: no matching native parent/bay surfaces')
    for box, parent_box in zip(readback['bounding_boxes'], outer):
        if not all(parent_box['min'][i]-1e-7 <= box['min'][i] <= box['max'][i] <= parent_box['max'][i]+1e-7 for i in range(3)):
            raise ValueError('CONFORMAL_ENVELOPE: native reskin exceeds parent bounding box; adjust inset/trim or audit containment')
    return {**readback,'offset':_kit()._get(geom,'Offset','Design'),
            'scope':'native inset CONFORMAL envelope; no usable-volume/structure claim'}


def _pair_analysis(a,b):
    case = vsp.AddGeometryAnalysis()
    try:
        for key,value in [('PrimaryType',vsp.GEOM_TARGET),('SecondaryType',vsp.GEOM_TARGET),('IntererenceCheckType',vsp.EXTERNAL_INTERFERENCE)]:
            _write(case,key,value)
        vsp.SetGeometryAnalysisPrimaryGeomID(case,a)
        vsp.SetGeometryAnalysisSecondaryGeomID(case,b)
        if vsp.GetGeometryAnalysisPrimaryGeomID(case) != a or vsp.GetGeometryAnalysisSecondaryGeomID(case) != b:
            raise ValueError('Native interference pair differs')
        vsp.SetAnalysisInputDefaults('GeometryAnalysis')
        vsp.SetStringAnalysisInput('GeometryAnalysis','CaseID',[case])
        if list(vsp.GetStringAnalysisInput('GeometryAnalysis','CaseID')) != [case]: raise ValueError('Native case input differs')
        rid = vsp.ExecAnalysis('GeometryAnalysis')
        distance = list(vsp.GetDoubleResults(rid,'Min_Dist'))
        interference = list(vsp.GetIntResults(rid,'Interference'))
        if len(distance) != 1 or not math.isfinite(distance[0]) or not interference:
            raise ValueError('Native interference analysis returned no verified clearance')
        return {'result_id':rid,'min_distance':distance[0],'interference':bool(interference[0]),'method':'native_GeometryAnalysis_tessellated_3d'}
    finally:
        vsp.DeleteGeometryAnalysis(case)


def audit_geometry(pairs=None, *, joints=None, sample_poses=None, slices=None, edge_pairs=None):
    """Native 3D pair audits at discrete poses, optional native slices and edge angles.

    pairs: {part_a,part_b,min_clearance,max_clearance?}; joints: joint receipts.
    edge_pairs: pairs of [start_xyz,end_xyz] segments, or native endpoint refs
    {geom_id, surface_index, uv:[[u0,w0],[u1,w1]]}; compares endpoint secants.
    """
    joints, poses = joints or [], sample_poses or ['cruise']
    if not 1 <= len(poses) <= 16 or len(pairs or []) > 32: raise ValueError('Audit budget is 16 poses / 32 pairs')
    for joint in joints:
        if any(pose not in joint['poses_deg'] for pose in poses): raise ValueError('Unknown audit sample pose')
    existing = set(vsp.FindGeoms())
    for pair in pairs or []:
        if pair['part_a'] == pair['part_b'] or {pair['part_a'],pair['part_b']}-existing:
            raise ValueError('Audit requires two distinct native geometry IDs')
    original = {j['geom_id']:_kit()._get(j['geom_id'],'JointRotate','Hinge') for j in joints}
    cases = []
    try:
        for pose in poses:
            for joint in joints: pose_joint(joint,pose)
            for pair in pairs or []:
                result = _pair_analysis(pair['part_a'],pair['part_b'])
                low,high = pair.get('min_clearance',0),pair.get('max_clearance',math.inf)
                cases.append({**result,'pose':pose,'part_a':pair['part_a'],'part_b':pair['part_b'],
                              'meets_bounds':not result['interference'] and low <= result['min_distance'] <= high})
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
            u,v = [[_finite(q-p,'edge coordinate') for p,q in zip(line[0],line[1])] for line in (a,b)]
            nu,nv = math.sqrt(sum(x*x for x in u)),math.sqrt(sum(x*x for x in v))
            if len(u) != 3 or len(v) != 3 or not nu or not nv: raise ValueError('Nonzero 3D feature edges required')
            angles.append(math.degrees(math.acos(min(1,max(0,abs(sum(x*y for x,y in zip(u,v))/(nu*nv)))))))
        distributions = [planar_slices(**request) for request in (slices or [])]
        return {'sample_poses':list(poses),'pairs':cases,'area_distributions':distributions,
                'edge_parallelism_deg':angles,'edge_scope':'native surface endpoint secants or supplied 3D segments; not full curved-edge coincidence','scope':'discrete poses and explicit pairs only; no continuous collision proof'}
    finally:
        for geom,angle in original.items(): _kit()._set(geom,'JointRotate','Hinge',angle)
