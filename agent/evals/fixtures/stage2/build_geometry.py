# Generic test adapter: branches only on native component type, never configuration identity.
built={}
groups={role:[] for role in ('thin_lifting','thick_body','propulsor','internal_non_aero')}
metrics={'ids':{},'ratios':{},'ducts':[], 'scope':config['track'], 'source':config['source'], 'uncertainty':config['uncertainty']}
length=config['length_m']
for index,part in enumerate(parts):
    kind=part['vsp_geom_type']; name=part['id']; parent=built.get(part.get('parent_id'),{}).get('geom_id','')
    if kind=='FUSELAGE':
        r=vk.add_loft_body(name,length,[{'x':0.,'width':0.,'height':0.,'shape':'point'},
            {'x':length*.15,'width':length*.1,'height':length*.1},
            {'x':length*.7,'width':length*.09,'height':length*.09},
            {'x':length,'width':0.,'height':0.,'shape':'point'}])
        metrics['ratios']['body_length_m']=vk._get(r['geom_id'],'Length','Design')
    elif kind=='WING':
        primary=not metrics['ratios'].get('span_m')
        span=config['span_m'] if primary else config['span_m']*.4
        area=config['area_m2'] if primary else config['area_m2']*.2
        root=2*area/(span*1.2)
        r=vk.add_multi_wing(name,[{'span':span,'root_chord':root,'tip_chord':root*.2,'sweep_le_deg':config['sweep_deg'],'airfoil':'0006'}],x=length*(.4 if primary else .8))
        if primary:
            metrics['ratios']['span_m']=vk._get(r['geom_id'],'TotalSpan','WingGeom')
            metrics['ratios']['area_m2']=vk._get(r['geom_id'],'TotalArea','WingGeom')
    elif kind=='BODYOFREVOLUTION':
        r=vk.add_flow_duct(name,2.,chord=.8,position=(length*.5,0.,0.))
        metrics['ducts'].append({key:r[key] for key in ('geom_id','A0','Amin','Ae','sigma_geom')})
    elif kind=='STACK':
        r=vk.add_flow_duct(name,kind='STACK',length=length*.15,sections=[{'x':x,'width':length*.06,'height':length*.05} for x in [0.,length*.075,length*.15]],
            engine={'GeomIOType':2,'GeomInType':0,'GeomOutType':0,'InletFaceIndex':0,'InletLipIndex':0,'OutletFaceIndex':2,'OutletLipIndex':2})
    elif kind=='PROP':
        ducts=[value for value in built.values() if value.get('sigma_geom')]
        if ducts:
            r=vk.add_ducted_rotor(name,ducts[0],2*math.sqrt(ducts[0]['Amin']/math.pi)-.06,mode='disk',clearance_bounds=(.02,.04))
            metrics['tip_clearance_m']=r['radial_tip_clearance']
            metrics['rotor_diameter_m']=r['rotor_diameter']
        else:
            r=vk.add_prop(name,.8,x=length*.2+(index%2)*length*.5,y=(-1 if index%2 else 1)*1.5,normal=(0,0,1))
            vk._set(r['geom_id'],'PropMode','Design',vsp.PROP_DISK)
    elif kind=='HINGE':
        r=vk.add_joint(name,axis='y',poses_deg={'cruise':0.,'hover':90.})
    elif kind=='CONFORMAL':
        r=vk.add_conformal_bay(name,parent,offset=.01)
    else: raise ValueError('Unsupported generic matrix type '+kind)
    built[name]=r; metrics['ids'][name]=r['geom_id']; groups[part['aero_set_role']].append(r['geom_id'])
for role,members in groups.items():
    if members: vk._reserve_vspaero_set('stage2_'+role,members)
metrics['sets']=groups
if metrics['ratios'].get('span_m') and metrics['ratios'].get('body_length_m'):
    metrics['ratios']['span_length']=metrics['ratios']['span_m']/metrics['ratios']['body_length_m']
finish(config['id'],metrics)
