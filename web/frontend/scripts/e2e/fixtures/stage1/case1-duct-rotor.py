r=vk.add_flow_duct('Annular duct',2.,chord=.8,thickness_ratio=.08,position=(1.,2.,3.))
d=2*math.sqrt(r['Amin']/math.pi)-.06
p=vk.add_ducted_rotor('Blades',r,d,mode='blades',clearance_bounds=(.02,.04))
q=vk.add_ducted_rotor('Disk',r,d,mode='disk',clearance_bounds=(.02,.04),actuator_disk={'rpm':2500.,'ct':.1,'cp':.03})
assert abs(p['radial_tip_clearance']-.03)<1e-9
assert abs(q['radial_tip_clearance']-.03)<1e-9
# Both collision and excessive leakage gaps must fail before creating a PROP.
rejected=[]
for bad in [d+.1,d-.2]:
    before=set(vsp.FindGeoms())
    try: vk.add_ducted_rotor('Rejected',r,bad,clearance_bounds=(.02,.04))
    except ValueError as error:
        assert 'ROTOR_TIP_CLEARANCE' in str(error)
        rejected.append(str(error))
    else: raise AssertionError('Out-of-range rotor accepted')
    assert set(vsp.FindGeoms())==before
finish('duct_rotor',{'duct_id':r['geom_id'],'rotor_ids':[p['geom_id'],q['geom_id']],
    'A0':r['A0'],'Amin':r['Amin'],'Ae':r['Ae'],'sigma_geom':r['sigma_geom'],
    'radial_tip_clearance':p['radial_tip_clearance'],'axial_location':p['axial_location'],
    'negative_cases':rejected,'actuator_disk':q['actuator_disk']})
