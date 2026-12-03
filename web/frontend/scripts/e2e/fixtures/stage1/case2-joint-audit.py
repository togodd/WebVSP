body=vk.add_loft_body('Moving body',2.,[{'x':0,'shape':'point'},{'x':.5,'width':.3,'height':.3},{'x':1.5,'width':.3,'height':.3},{'x':2.,'shape':'point'}])
obstacle=vk.add_loft_body('Fixed body',2.,[{'x':0,'shape':'point'},{'x':.5,'width':.3,'height':.3},{'x':1.5,'width':.3,'height':.3},{'x':2.,'shape':'point'}],position=(4.,0.,0.))
joint=vk.add_joint('Tilt joint',axis='y',children=[body['geom_id']],poses_deg={'hover':90.,'cruise':0.})
audit=vk.audit_geometry(pairs=[{'part_a':body['geom_id'],'part_b':obstacle['geom_id'],'min_clearance':1.}],joints=[joint],sample_poses=['hover','cruise'],
    edge_pairs=[([[0,0,0],[1,0,0]],[[0,1,0],[1,1,0]]),([[0,0,0],[1,0,0]],[[0,0,0],[1,1,0]])])
assert len(audit['pairs'])==2 and all(p['meets_bounds'] for p in audit['pairs'])
assert audit['edge_parallelism_deg'][0]==0.
assert abs(audit['edge_parallelism_deg'][1]-45.)<1e-10
assert joint['poses']['hover']['children'][0]['bounding_boxes']!=joint['poses']['cruise']['children'][0]['bounding_boxes']
try: vk.audit_geometry(joints=[joint],sample_poses=['unknown'])
except ValueError: pass
else: raise AssertionError('Unknown pose accepted')
finish('joint_audit',{'joint_id':joint['geom_id'],'poses':{pose:{'angle_deg':data['angle_deg'],'bounds':data['children'][0]['bounding_boxes']}for pose,data in joint['poses'].items()},'audit':audit})
