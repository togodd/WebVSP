points=[[.5,0,0],[0,.5,0],[-.5,0,0],[0,-.5,0],[.5,0,0]]
body=vk.add_loft_body('Mixed loft',3.,[{'x':0,'shape':'point'}, {'x':.7,'shape':'super_ellipse','width':1.,'height':.8},
    {'x':1.5,'shape':'general_fuse','width':1.,'height':.8}, {'x':2.3,'shape':'edit_curve','width':1.,'height':.8,
    'edit_curve':{'u':[0.,.25,.5,.75,1.],'points':points,'w':[1.]*5}}, {'x':3.,'shape':'point'}])
bay=vk.add_conformal_bay('Inset bay',body['geom_id'],offset=.04,u_range=(.2,.45))
outer,inner=body['bounding_boxes'][0],bay['bounding_boxes'][0]
assert all(outer['min'][i]-1e-8<=inner['min'][i]<=inner['max'][i]<=outer['max'][i]+1e-8 for i in range(3)), {'outer':outer,'inner':inner}
panels=[{'span':2.,'root_chord':1.2,'tip_chord':.8,'airfoil':{'type':'six_series','series':'63','tc':.06,'ideal_cl':0.,'a':1.}},
    {'span':1.,'root_chord':.8,'tip_chord':.4,'airfoil':{'type':'biconvex','tc':.04}},
    {'span':.6,'root_chord':.4,'tip_chord':.2,'airfoil':{'type':'wedge','tc':.03}}]
wing=vk.add_multi_wing('Multi-panel surface',panels,blends={1:{'InLEMode':vsp.BLEND_ANGLES,'OutLEMode':vsp.BLEND_ANGLES,'InTEMode':vsp.BLEND_ANGLES,'OutTEMode':vsp.BLEND_ANGLES}},
    controls=[{'name':'Mixed control','mode':'elevon'}])
# Keep all four thin families as actual stations in one saved native WING.
vk.set_airfoil(wing['geom_id'],{'type':'cst','upper':[.1,.15,.1],'lower':[-.1,-.15,-.1]},stations=[3])
assert len(wing['controls'][0]['groups'])==2
edge_audit=vk.audit_geometry(edge_pairs=[({'geom_id':wing['geom_id'],'uv':[[.1,.5],[.9,.5]]}, {'geom_id':wing['geom_id'],'uv':[[.1,0.],[.9,0.]]})])
assert len(edge_audit['edge_parallelism_deg'])==1 and 0 <= edge_audit['edge_parallelism_deg'][0] <= 90
finish('loft_wing_bay',{'body_id':body['geom_id'],'bay_id':bay['geom_id'],'wing_id':wing['geom_id'],'span':wing['span'],'area':wing['area'],
    'outer_bounds':outer,'bay_bounds':inner,'control_groups':wing['controls'][0]['groups'],'native_edge_audit':edge_audit})
