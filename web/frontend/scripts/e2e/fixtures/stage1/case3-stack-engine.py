rows=[{'x':0.,'width':1.,'height':.8,'shape':'super_ellipse'}, {'x':1.,'width':1.,'height':.8,'shape':'general_fuse'}, {'x':2.,'width':1.,'height':.8,'shape':'ellipse'}]
s=vk.add_flow_duct('Non-circular engine stations',kind='STACK',length=2.,sections=rows,
    engine={'GeomIOType':2,'GeomInType':0,'GeomOutType':0,'InletFaceIndex':0,'InletLipIndex':0,'OutletFaceIndex':2,'OutletLipIndex':2},slice_count=7)
assert len(s['area_estimate']['areas'])==7 and max(s['area_estimate']['areas'])>0
assert 'Amin' not in s and s['engine_stations']['OutletFaceIndex']==2
# Closed native STACK_LOOP wall: outside -> inside -> original first section.
loop=vk.add_flow_duct('Loop wall',kind='STACK',length=2.,loop=True,position=(0,3,0),sections=[
    {'x':0.,'width':1.2,'height':1.2}, {'x':2.,'width':1.2,'height':1.2},
    {'x':2.,'width':1.,'height':1.}, {'x':0.,'width':1.,'height':1.}, {'x':0.,'width':1.2,'height':1.2}])
assert loop['loop'] and vk._get(loop['geom_id'],'OrderPolicy','Design')==1
finish('stack_engine',{'geom_id':s['geom_id'],'engine_stations':s['engine_stations'],'area_estimate':s['area_estimate'],'loop_geom_id':loop['geom_id']})
