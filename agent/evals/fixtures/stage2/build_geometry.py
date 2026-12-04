"""Generic native fixture: component type, role, orientation and explicit parents only."""
import math


def ordered_parts(parts):
    nodes = {part['id']: part for part in parts}
    if len(nodes) != len(parts):
        raise ValueError('Duplicate logical component ID')
    result, active, done = [], set(), set()
    def visit(name):
        if name in active:
            raise ValueError('Topology parent cycle: ' + name)
        if name in done:
            return
        active.add(name)
        parent = nodes[name].get('parent_id')
        if parent is not None:
            if parent not in nodes:
                raise ValueError('Unknown parent ' + parent + ' for ' + name)
            visit(parent)
        active.remove(name)
        done.add(name)
        result.append(nodes[name])
    for name in nodes:
        visit(name)
    return result


def native_pose(geom):
    position = [vk._get(geom, a+'_Location', 'XForm') for a in 'XYZ']
    rotation = [vk._get(geom, a+'_Rotation', 'XForm') for a in 'XYZ']
    _, ry, rz = map(math.radians, rotation)
    return {'position_m': position, 'rotation_deg': rotation,
            'direction': [math.cos(ry)*math.cos(rz), math.cos(ry)*math.sin(rz), -math.sin(ry)]}


def build_geometry(config, parts, joints=()):
    # Resolve the entire graph before performing any native mutation.
    parts = ordered_parts(parts)
    built = {}
    groups = {role: [] for role in ('thin_lifting', 'thick_body', 'propulsor', 'internal_non_aero')}
    metrics = {'ids': {}, 'ratios': {}, 'ducts': [], 'scope': config['track'], 'source': config['source'],
               'uncertainty': config['uncertainty'], 'declared': parts, 'joints': list(joints),
               'blueprint_reads': config.get('blueprint_reads', None), 'poses': {}, 'rotors': {}}
    length = config['length_m']
    joint_defs = {j['node_id']: j for j in joints}
    for part in parts:
        kind, name = part['vsp_geom_type'], part['id']
        parent = built[part['parent_id']]['geom_id'] if part.get('parent_id') is not None else ''
        position = part.get('position_m', [0., 0., 0.])
        if kind == 'FUSELAGE':
            r = vk.add_loft_body(name, length, [{'x': 0., 'width': 0., 'height': 0., 'shape': 'point'},
                {'x': length*.15, 'width': length*.1, 'height': length*.1},
                {'x': length*.7, 'width': length*.09, 'height': length*.09},
                {'x': length, 'width': 0., 'height': 0., 'shape': 'point'}], parent=parent, position=position)
            metrics['ratios']['body_length_m'] = vk._get(r['geom_id'], 'Length', 'Design')
        elif kind == 'WING':
            primary = part['role'] in ('main_wing', 'lifting_surface') and part.get('span_scale', 1.) == 1.
            span = config['span_m']*part.get('span_scale', 1.)
            area = config['area_m2']*part.get('area_scale', 1.)
            root = 2*area/(span*1.2)
            vertical = part.get('orientation') == 'vertical' or part['role'] == 'vertical_tail'
            location = part.get('position_m', [length*(.4 if primary else .8), 0., 0.])
            r = vk.add_multi_wing(name, [{'span': span, 'root_chord': root, 'tip_chord': root*.2,
                'sweep_le_deg': config['sweep_deg'], 'airfoil': '0006'}], parent=parent,
                sym='none' if vertical else 'xz', rotate_x=90. if vertical else 0.,
                x=location[0], y=location[1], z=location[2], controls=part.get('controls', []))
            if primary:
                metrics['ratios']['span_m'] = vk._get(r['geom_id'], 'TotalSpan', 'WingGeom')
                metrics['ratios']['area_m2'] = vk._get(r['geom_id'], 'TotalArea', 'WingGeom')
        elif kind == 'BODYOFREVOLUTION':
            r = vk.add_flow_duct(name, 2., chord=.8, parent=parent, position=position)
            metrics['ducts'].append({'id': name, **{key: r[key] for key in ('geom_id', 'A0', 'Amin', 'Ae', 'sigma_geom')}})
        elif kind == 'STACK':
            r = vk.add_flow_duct(name, kind='STACK', length=length*.15, parent=parent,
                sections=[{'x': x, 'width': length*.06, 'height': length*.05} for x in [0., length*.075, length*.15]],
                engine={'GeomIOType': 2, 'GeomInType': 0, 'GeomOutType': 0, 'InletFaceIndex': 0,
                        'InletLipIndex': 0, 'OutletFaceIndex': 2, 'OutletLipIndex': 2})
        elif kind == 'PROP':
            # A ducted rotor belongs only to its declared BOR, never the first BOR in the model.
            if parent and vsp.GetGeomTypeName(parent).upper() == 'BODYOFREVOLUTION':
                duct = built[part['parent_id']]
                r = vk.add_ducted_rotor(name, duct, 2*math.sqrt(duct['Amin']/math.pi)-.06,
                                        mode='disk', clearance_bounds=(.02, .04))
                metrics['rotors'][name] = {key: r[key] for key in ('radial_tip_clearance', 'rotor_diameter', 'axial_location')}
                metrics['rotors'][name]['duct_id'] = part['parent_id']
                metrics['tip_clearance_m'] = r['radial_tip_clearance']
                metrics['rotor_diameter_m'] = r['rotor_diameter']
            else:
                r = vk.add_prop(name, .8, x=position[0], y=position[1], z=position[2],
                                normal=(0, 0, 1) if part.get('orientation') == 'lift' else (1, 0, 0))
                vk._set(r['geom_id'], 'PropMode', 'Design', vsp.PROP_DISK)
        elif kind == 'HINGE':
            joint = joint_defs.get(name)
            if joint is None:
                raise ValueError('HINGE requires explicit joint axis and discrete poses: ' + name)
            r = vk.add_joint(name, axis=joint['axis'], poses_deg=joint['poses_deg'], parent=parent, position=position)
            vk.pose_joint(r, next(iter(joint['poses_deg'])))
        elif kind == 'CONFORMAL':
            r = vk.add_conformal_bay(name, parent, offset=.01)
        else:
            raise ValueError('Unsupported generic matrix type ' + kind)
        geom = r['geom_id']
        if parent:
            vsp.SetGeomParent(geom, parent)
            if vsp.GetGeomParent(geom) != parent:
                raise ValueError('Native parent differs for ' + name)
            # Preserve BOR -> PROP ownership; attach every link, including joint descendants.
            for flag, value in [('Trans_Attach_Flag', vsp.ATTACH_TRANS_COMP), ('Rots_Attach_Flag', vsp.ATTACH_ROT_COMP)]:
                vk._set(geom, flag, 'Attach', value)
        built[name] = r
        metrics['ids'][name] = geom
        groups[part['aero_set_role']].append(geom)
    for role, members in groups.items():
        if members:
            vk._reserve_vspaero_set('stage2_'+role, members)
    metrics['sets'] = groups
    for joint in joints:
        name = joint['node_id']
        descendants = [p['id'] for p in parts if p['id'] != name and _descends(p['id'], name, parts)]
        record = {'geom_id': built[name]['geom_id'], 'axis': joint['axis'], 'poses_deg': joint['poses_deg'],
                  'children': {child: built[child]['geom_id'] for child in descendants}, 'readbacks': {}}
        for pose, angle in joint['poses_deg'].items():
            vk._set(built[name]['geom_id'], 'JointRotate', 'Hinge', angle)
            record['readbacks'][pose] = {child: native_pose(built[child]['geom_id']) for child in descendants}
            for child in descendants:
                if child in metrics['rotors']:
                    rotor = metrics['rotors'][child]
                    throat = vk._get(built[rotor['duct_id']]['geom_id'], 'Amin', 'Design')
                    diameter = vk._get(built[child]['geom_id'], 'Diameter', 'Design')
                    record['readbacks'][pose][child]['clearance_m'] = (2*math.sqrt(throat/math.pi)-diameter)/2
        metrics['poses'][name] = record
        vk._set(built[name]['geom_id'], 'JointRotate', 'Hinge', next(iter(joint['poses_deg'].values())))
    if metrics['ratios'].get('span_m') and metrics['ratios'].get('body_length_m'):
        metrics['ratios']['span_length'] = metrics['ratios']['span_m']/metrics['ratios']['body_length_m']
    return metrics


def _descends(child, ancestor, parts):
    parents = {p['id']: p.get('parent_id') for p in parts}
    while parents[child] is not None:
        child = parents[child]
        if child == ancestor:
            return True
    return False


if 'config' in globals():
    metrics = build_geometry(config, parts, joints)
    finish(config['id'], metrics)
