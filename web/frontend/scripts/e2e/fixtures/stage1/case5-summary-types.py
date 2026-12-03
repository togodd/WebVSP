cobra=vk.add_loft_body('Procedural body',kind='COBRA',parameters={'NoseULSymm':0,'AftULSymm':0,'XradN':1.4,'XlenA':2.,'YradN':.6,'ZradNL':.4,'YradA':.4,'ZradAL':.3})
try: vk.add_loft_body('Invalid COBRA stations',kind='COBRA',length=3.,sections=[])
except ValueError as error: assert 'no editable XSecSurf' in str(error)
else: raise AssertionError('Procedural COBRA accepted fictitious XSecSurf')
gear=vsp.AddGeom('GEAR','')
assert gear in vsp.FindGeoms()
bogies=list(vsp.GetAllBogies(gear))
if not bogies:
    bogie=vsp.CreateAndAddBogie(gear)
    assert bogie in vsp.GetAllBogies(gear)
else: bogie=bogies[0]
vsp.Update()
print('GEAR_BOGIES',len(vsp.GetAllBogies(gear)))
finish('summary_types',{'cobra_id':cobra['geom_id'],'gear_id':gear,'bogie_id':bogie})
