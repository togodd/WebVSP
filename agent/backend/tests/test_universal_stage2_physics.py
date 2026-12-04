"""Independent SI references, never aircraft-specific performance claims."""
from copy import deepcopy
import math

import numpy as np
import pytest
from pydantic import ValidationError

from app.engineering.domain.mission import MissionSpec, MissionSegmentSpec, HardConstraint
from app.engineering.domain.propulsion import PropulsionNetwork
from app.engineering.domain.mass import MassCgModel
from app.engineering.domain.adapters import from_legacy, to_legacy
from app.engineering.physics_models import (DuctedFanInput,VortexLiftInput,MassCgInput,ControlAllocationInput,
    NetworkInput,NetworkMissionInput)
from app.engineering.physics import ducted_fan,vortex_lift,mass_cg,control_allocation,PhysicsError
from app.engineering.propulsion_network import propulsion_network
from app.engineering.network_mission import close_network_mission
from app.agent3.atmosphere import standard_atmosphere


def hybrid_network():
    return {'sources':[
        {'id':'battery','kind':'battery','specific_energy_wh_kg':250.,'usable_fraction':.9,'reserve_fraction':.1,'max_c_rate':2.,'source':'generic 250 Wh/kg fixture'},
        {'id':'fuel','kind':'avgas','reserve_fraction':.1,'source':'generic constant BSFC fixture'}],
        'nodes':[{'id':'motor','kind':'electric_motor','efficiency':.8,'rated_power_w':100000.,'source':'constant 80% conversion fixture'},
                 {'id':'engine','kind':'piston_engine','efficiency':.3,'rated_power_w':100000.,'bsfc_kg_kwh':.3,'source':'0.3 kg/kWh shaft-output fixture'},
                 {'id':'shaft','kind':'gearbox','efficiency':1.,'rated_power_w':200000.,'source':'lossless shaft fixture'}],
        'propulsors':[{'id':'prop','kind':'open_prop','disk_area_m2':1.,'figure_of_merit':.8}],
        'edges':[{'from_id':a,'to_id':b,'transmission_efficiency':1.}for a,b in [('battery','motor'),('motor','shaft'),('fuel','engine'),('engine','shaft'),('shaft','prop')]]}


def hybrid_mission():
    return NetworkMissionInput(source='independent 10 kW 1 h constant-output reference',mission={
        'objective':'generic prescribed hybrid closure','payload_kg':10.,'takeoff_mode':'ctol',
        'segments':[{'id':'cruise','mode':'prescribed','duration_s':3600.,'altitude_start_m':0.,'power_split':{'battery':.5,'fuel':.5}}]},
        network=hybrid_network(),segment_models={'cruise':{'source':'prescribed 10 kW independent load','prescribed_shaft_power_w':10000.}},
        initial_mtow_kg=150.,empty_mass_kg=100.,empty_mass_source='fixed installed mass fixture',initial_energy_masses_kg={'battery':35.,'fuel':3.},maximum_mtow_kg=1000.,step_s=30.)


@pytest.mark.parametrize('changes',[{'altitude_start_m':50001.},{'duration_s':None},{'power_split':{'a':.6,'b':.6}},
    {'power_split':{'a':float('nan')}},{'mode':'hover','speed_mps':10.},{'speed_mps':10.,'distance_m':1000.,'duration_s':50.}])
def test_invalid_mission_segments_rejected(changes):
    with pytest.raises(ValidationError):
        MissionSegmentSpec.model_validate({'id':'s','mode':'prescribed','duration_s':10.,'altitude_start_m':0.,**changes})


def test_units_payload_and_ranges():
    with pytest.raises(ValidationError,match='Unit'):
        HardConstraint(metric='ceiling_m',op='<=',value=50000.,unit='ft',source='user')
    with pytest.raises(ValidationError,match='range'):
        HardConstraint(metric='span_limit_m',op='range',value=[3.,2.],unit='m',source='user')
    with pytest.raises(ValidationError,match='dropped payload'):
        MissionSpec(objective='fixture',payload_kg=1.,takeoff_mode='vtol',segments=[{'id':'s','mode':'hover','duration_s':1.,'altitude_start_m':0.,'payload_drop_kg':2.}])


def test_network_cycle_dangling_unfed_and_efficiency_rejections():
    base=hybrid_network()
    for edit,match in [
        (lambda n:n['edges'].append({'from_id':'shaft','to_id':'motor','transmission_efficiency':1.}),'DAG'),
        (lambda n:n['edges'].append({'from_id':'missing','to_id':'shaft','transmission_efficiency':1.}),'unknown'),
        (lambda n:n['edges'].pop(),'upstream'),
        (lambda n:n['nodes'][0].update(efficiency=1.1),'less than or equal'),
        (lambda n:n.update(failure_cases=[{'id':'oei','failed_node_ids':['missing'],'required_mode':'cruise'}]),'unknown')]:
        raw=deepcopy(base);edit(raw)
        with pytest.raises(ValidationError,match=match): PropulsionNetwork.model_validate(raw)
    raw=deepcopy(base);raw['edges']=[e for e in raw['edges']if e['from_id']!='battery']
    with pytest.raises(ValidationError,match='not supplied'): PropulsionNetwork.model_validate(raw)


def test_ducted_1d_independent_disk_limit_and_loss_reference():
    a=DuctedFanInput(source='actuator disk analytical reference',thrust_n=1000.,density_kg_m3=1.225,disk_area_m2=2.,sigma_duct=.5,
        figure_of_merit=.8,tip_clearance_ratio=.02,clearance_loss_per_ratio=2.)
    r=ducted_fan(a)
    # sigma_duct=.5 exactly reduces to the open actuator disk induced velocity.
    independent=1000.*math.sqrt(1000./(2*1.225*2.))
    assert r['ideal_power_w']==pytest.approx(independent,rel=1e-14)
    assert r['shaft_power_w']==pytest.approx(independent/(.8*.96),rel=1e-14)
    assert r['evidence_item']['validity']['fidelity']=='ducted_1d_momentum'
    assert 'internal_viscous_CFD' in r['evidence_item']['validity']['missing_evidence']
    with pytest.raises(ValidationError): DuctedFanInput.model_validate({**a.model_dump(),'sigma_geom':2.})


def test_hybrid_fuel_and_battery_mass_close_together_against_constant_load():
    r=close_network_mission(hybrid_mission())
    # Half of 10 kW at the shaft. Electricity: 5 kW / .8 * 1 h; fuel: 5 kW*.3 kg/kWh*1h.
    battery=6250./(250.*.9*.9);fuel=1.5/.9
    assert r['converged'] and r['propulsion_feasible']
    assert r['source_energy_wh']['battery']==pytest.approx(6250.,rel=1e-12)
    assert r['source_fuel_burn_kg']['fuel']==pytest.approx(1.5,rel=1e-12)
    assert r['energy_masses_kg']['battery']==pytest.approx(battery,abs=1e-5)
    assert r['energy_masses_kg']['fuel']==pytest.approx(fuel,abs=1e-5)
    assert r['mtow_kg']==pytest.approx(110.+battery+fuel,abs=1e-5)
    assert r['final_mass_kg']==pytest.approx(r['mtow_kg']-1.5,abs=1e-8)  # Battery retains its mass.


def test_power_limit_peak_duration_and_oei_are_not_silently_accepted():
    raw=hybrid_network();raw['sources'][0].update(mass_kg=1.,peak_c_rate=10.,max_peak_duration_s=10.)
    raw['sources'][1]['mass_kg']=10.
    a=NetworkInput(source='rate fixture',network=raw,demands={'prop':1000.},power_split={'battery':1.},duration_s=5.)
    assert not propulsion_network(a)['feasible']
    assert propulsion_network(a.model_copy(update={'use_peak_power':True}))['feasible']
    assert not propulsion_network(a.model_copy(update={'use_peak_power':True,'duration_s':20.}))['feasible']
    raw['failure_cases']=[{'id':'oei','failed_node_ids':['motor'],'required_mode':'cruise'}]
    a=NetworkInput(source='failure fixture',network=raw,demands={'prop':1000.},power_split={'battery':1.},failure_case_id='oei')
    r=propulsion_network(a)
    assert not r['feasible'] and r['unmet_terminal_demand']['prop']==1000.


def test_payload_drop_high_altitude_and_afterburner_dual_state():
    a=hybrid_mission(); a.mission.segments[0].payload_drop_kg=5.
    r=close_network_mission(a)
    assert r['segments'][0]['initial_mass_kg']-r['segments'][0]['final_mass_kg']==pytest.approx(6.5,abs=1e-8)
    rho=standard_atmosphere(50000.)['density_kg_m3']
    assert 0<rho<.002
    net={'sources':[{'id':'fuel','kind':'jet_fuel','mass_kg':100.,'source':'fuel fixture'}],
         'nodes':[{'id':'jet','kind':'turbojet','rated_thrust_n':1000.,'afterburner_thrust_n':2000.,'tsfc_kg_n_s':.00002,'afterburner_tsfc_kg_n_s':.00004,'source':'generic dry/AB fixture'}],
         'propulsors':[{'id':'nozzle','kind':'jet_nozzle'}],
         'edges':[{'from_id':a,'to_id':b,'transmission_efficiency':1.}for a,b in [('fuel','jet'),('jet','nozzle')]]}
    a=NetworkInput(source='generic jet reference',network=net,demands={'nozzle':1500.},duration_s=10.,altitude_m=50000.)
    assert not propulsion_network(a)['feasible']
    after=propulsion_network(a.model_copy(update={'afterburner':True}))
    assert after['feasible'] and after['fuel_burn_kg']==pytest.approx(.6)


def test_mass_cg_parallel_axis_envelope_and_structural_reference():
    model=MassCgModel(items=[
        {'id':'fixed','category':'structure','mass_kg':10.,'cg_xyz_m':[0.,0.,0.],'method':'user_fixed','source':'point mass reference'},
        {'id':'payload','category':'payload','mass_kg':2.,'cg_xyz_m':[3.,0.,0.],'method':'user_fixed','source':'point mass reference','droppable':True},
        {'id':'fuel','category':'energy_fuel','mass_kg':2.,'cg_xyz_m':[-1.,0.,0.],'method':'user_fixed','source':'point mass reference','consumable':True}])
    a=MassCgInput(source='point masses and explicit beam fixture',model=model,penalty={'root_bending_moment_nm':1000.,'aspect_ratio':8.,'load_factor':2.,'reference_ar':4.,'ar_exponent':1.,'kg_per_nm':.001,'cg_xyz_m':[0.,0.,0.],'source':'linear coefficient fixture'})
    r=mass_cg(a);rows={p['case']:p for p in r['model']['envelope']}
    assert r['structural_penalty_kg']==4.
    assert rows['mtow']['mass_kg']==18.
    assert rows['mtow']['cg_xyz_m'][0]==pytest.approx(4/18)
    # Independent raw second moment: 2*3² + 2*(-1)² - total_mass*CG².
    assert rows['mtow']['inertia_body_kg_m2'][1][1]==pytest.approx(20.-18.*(4/18)**2)
    assert rows['aft_most']['cg_xyz_m'][0]==pytest.approx(-2/16)
    assert rows['fwd_most']['cg_xyz_m'][0]==pytest.approx(6/16)
    assert set(rows)=={'empty','mtow','zero_fuel','payload_dropped','fwd_most','aft_most'}
    assert 'structural_FEM' in r['evidence_item']['validity']['missing_evidence']


def test_control_allocation_independent_6_by_8_solution_and_saturation_rejection():
    # Six independent axes plus two redundant force channels: minimum norm is known exactly.
    matrix=np.column_stack([np.eye(6),np.eye(6)[:,0],np.eye(6)[:,1]])
    effectors=[{'id':str(i),'kind':['aero_surface','differential_thrust','thrust_vector','tilt_angle'][i%4],
        'column':matrix[:,i].tolist(),'max_abs_command':10.,'unit':'frac','drag_cost_n_per_command2':1.}for i in range(8)]
    a=ControlAllocationInput(source='identity plus duplicate channels reference',effectors=effectors,demand=[2.,4.,1.,2.,3.,4.],axis_weights=[1.]*6,static_margin=-.02,stability_mode='rss',open_loop_growth_rate_s_inv=.2)
    r=control_allocation(a)
    assert list(r['commands'].values())==pytest.approx([1.,2.,1.,2.,3.,4.,1.,2.],abs=1e-12)
    assert r['weighted_max_residual']<1e-12
    assert r['trim_drag_cost_n']==pytest.approx(40.)
    assert r['stability']['natural_static_stability']=='unstable'
    assert r['stability']['open_loop_doubling_time_s']==pytest.approx(math.log(2)/.2)
    with pytest.raises(PhysicsError,match='INFEASIBLE'):
        control_allocation(a.model_copy(update={'demand':[200.]*6}))


def test_polhamus_against_independent_polynomial_trig_reference():
    r=vortex_lift(VortexLiftInput(source='Polhamus suction analogy coefficient fixture',alpha_deg=30.,sweep_deg=70.,k_p=2.,k_v=3.,max_valid_alpha_deg=25.))
    assert r['cl_potential']==pytest.approx(.75,rel=1e-14)
    assert r['cl_vortex']==pytest.approx(3*math.sqrt(3)/8,rel=1e-14)
    assert r['evidence_item']['validity']['out_of_domain_warnings']
    assert 'vortex_breakdown' in r['evidence_item']['validity']['missing_evidence']


def test_native_stage_refuses_to_integrate_without_resolved_aero():
    a=hybrid_mission().model_copy(update={'stage':'native'})
    with pytest.raises(ValueError,match='native aero'): close_network_mission(a)


def test_legacy_adapter_roundtrip_preserves_all_settings():
    from app.engineering.mission import MissionInput
    a=MissionInput(initial_mtow_kg=20.,payload_kg=1.,empty_mass_kg=10.,maximum_mtow_kg=100.,empty_mass_source='fixture',
        propulsion={'e':{'kind':'electric','efficiency':.8,'rated_power_w':10000.,'density_lapse_exponent':0.,'mach_lapse_coefficient':0.,'source':'fixture'}},
        segments=[{'name':'power','mode':'prescribed','duration_s':10.,'altitude_m':50000.,'propulsion_ref':'e','shaft_power_w':100.,'source':'fixture'}],battery_specific_energy_wh_kg=250.)
    spec,network=from_legacy(a)
    assert to_legacy(spec,network).model_dump()==a.model_dump()
    changed=network.model_copy(deep=True);changed.nodes[0].efficiency=.7
    with pytest.raises(ValueError,match='original network'): to_legacy(spec,changed)


# Synthetic receipts exercise provenance rejection, not native aerodynamic performance.
from tests.test_universal_slice_a_vision import service as service


def save_receipt(service,snapshot,analysis,data,sha=None):
    import json
    receipt={'analysis':analysis,'snapshot_sha256':sha or snapshot.content_hash,'data':data}
    return service.design.save('native_analysis_json',json.dumps(receipt).encode(),
        {'source_ref':snapshot.id,'snapshot_sha256':receipt['snapshot_sha256']})


def test_public_physics_dispatch_contract_and_owned_artifact(service):
    from app.agent3.tools_impl import build_registry
    from app.agent3.model_tools import resolve_call
    from app.agent3.models import ToolCall
    registry=build_registry(service.runtime,'p')
    def call(method,parameters):
        return registry.execute(resolve_call(registry,ToolCall(name='flight_mechanics',arguments={
            'action':'physics','method':method,'parameters':parameters})),service.runtime._thread_id)
    schema=call('contract',{'capability':'physics.ducted_fan'})
    assert schema.ok and 'sigma_duct' in schema.data['schema']['properties']
    parameters=dict(source='generic momentum fixture',thrust_n=100.,density_kg_m3=1.225,disk_area_m2=1.,sigma_duct=1.,figure_of_merit=.8,tip_clearance_ratio=.01,clearance_loss_per_ratio=1.)
    result=call('ducted_fan',parameters)
    assert result.ok,result.error
    artifact=service.design.project_artifact(result.data['artifact_ref'],'engineering_physics_json')
    assert artifact.content_hash==result.data['artifact_sha256']
    forged=call('ducted_fan',{**parameters,'snapshot_sha256':'a'*64})
    assert not forged.ok and 'snapshot_ref' in forged.error
    extra=call('ducted_fan',{**parameters,'sigma_geom':2.})
    assert not extra.ok


def test_native_physics_validates_all_receipts_before_integrating(service,monkeypatch):
    from app.agent3.design import physics_tool
    from app.agent3.design.limits import _CANDIDATE_TYPE
    from tests.test_multidisciplinary import inputs
    snapshot=service.design.save(_CANDIDATE_TYPE,b'owned frozen fixture',{})
    _,sweep=inputs()
    receipt=save_receipt(service,snapshot,'vspaero_sweep',sweep['data'])
    a=hybrid_mission().model_dump();a.update(stage='native',initial_mtow_kg=150.)
    a['mission']['segments'][0].update(mode='wing_cruise',speed_mps=30.,duration_s=10.)
    a['segment_models']['cruise']={'source':'native receipt fixture', 'wing_area_m2':10.,'aero_evidence':{
        'sweep_ref':receipt.id,'length_unit':'m','solver_density_unit':'kg_m3','method':'vspaero_total','decomposition_source':'synthetic provenance contract fixture'}}
    a.pop('snapshot_sha256');a['snapshot_ref']=snapshot.id
    observed=[]
    real=physics_tool.close_network_mission
    def integration(parsed,*,native_verified=False):
        assert native_verified and parsed.segment_models['cruise'].polar
        assert parsed.segment_models['cruise'].aero_evidence is None
        observed.append('integrated')
        return real(parsed,native_verified=native_verified)
    monkeypatch.setattr(physics_tool,'close_network_mission',integration)
    result=physics_tool.execute(service.design,physics_tool.PhysicsInput(method='mission',parameters=a))
    assert observed==['integrated'] and result['native_coupling'][0]['snapshot_sha256']==snapshot.content_hash
    observed.clear()
    wrong=save_receipt(service,snapshot,'vspaero_sweep',sweep['data'],sha='a'*64)
    a['segment_models']['cruise']['aero_evidence']['sweep_ref']=wrong.id
    with pytest.raises(ValueError,match='source snapshot'): physics_tool.execute(service.design,physics_tool.PhysicsInput(method='mission',parameters=a))
    assert not observed
    sweep['data']['sweepInputs']['Vinf']=99.
    mismatch=save_receipt(service,snapshot,'vspaero_sweep',sweep['data'])
    a['segment_models']['cruise']['aero_evidence']['sweep_ref']=mismatch.id
    with pytest.raises(ValueError,match='mismatch'): physics_tool.execute(service.design,physics_tool.PhysicsInput(method='mission',parameters=a))
    assert not observed
    other=service.design.save(_CANDIDATE_TYPE,b'different frozen fixture',{})
    valid_other=save_receipt(service,other,'vspaero_sweep',sweep['data'])
    a['segment_models']['cruise']['aero_evidence']['sweep_ref']=valid_other.id
    with pytest.raises(ValueError,match='differs from frozen'): physics_tool.execute(service.design,physics_tool.PhysicsInput(method='mission',parameters=a))
    assert not observed


def test_native_mass_uses_owned_receipt_tensor_and_snapshot(service):
    from app.agent3.design.physics_tool import execute,PhysicsInput
    from app.agent3.design.limits import _CANDIDATE_TYPE
    snapshot=service.design.save(_CANDIDATE_TYPE,b'mass frozen fixture',{})
    native=save_receipt(service,snapshot,'comp_mass',{'length_unit':'m','mass_properties':{
        'mass_kg':10.,'cg':[2.,0.,1.],'inertia_kg_length2':dict(Ixx=1.,Iyy=2.,Izz=3.,Ixy=0.,Ixz=0.,Iyz=0.)}})
    parameters={'source':'native aggregate + fixed item fixture','native_mass_ref':native.id,'snapshot_ref':snapshot.id,
        'model':{'items':[dict(id='fixed',category='systems',mass_kg=1.,cg_xyz_m=[0.,0.,0.],method='user_fixed',source='point mass fixture')]}}
    result=execute(service.design,PhysicsInput(method='mass_cg',parameters=parameters))
    item=next(i for i in result['model']['items'] if i['method']=='native_comp_mass')
    assert item['cg_xyz_m']==[-2.,0.,-1.]
    assert result['model']['snapshot_sha256']==snapshot.content_hash
    parameters['model']['items'][0]['method']='native_comp_mass'
    with pytest.raises(ValueError,match='owned native_mass_ref'): execute(service.design,PhysicsInput(method='mass_cg',parameters=parameters))


def test_nonorthogonal_bounded_allocation_matches_independent_stationary_point():
    a=ControlAllocationInput(source='two coupled orthogonal channels with active bound',effectors=[
        dict(id='a',kind='aero_surface',column=[1.,1.,0.,0.,0.,0.],max_abs_command=1.,unit='deg'),
        dict(id='b',kind='thrust_vector',column=[1.,-1.,0.,0.,0.,0.],max_abs_command=3.,unit='deg')],
        demand=[3.,1.,0.,0.,0.,0.],axis_weights=[1.]*6,require_trim=False)
    result=control_allocation(a)
    # Minimize (a+b-3)^2+(a-b-1)^2: unconstrained a=2,b=1; constrain a=1 => b=1.
    assert result['commands']==pytest.approx({'a':1.,'b':1.},abs=1e-12)
    assert result['force_moment_residual']==pytest.approx([-1.,-1.,0.,0.,0.,0.])
    assert not result['feasible']


def test_redundant_channels_with_active_bound_keep_minimum_norm_split():
    # 3 axes, 5 effectors: duplicated x and y channels. The first x channel is
    # tight at 0.5, so its twin carries 2.5; the free y pair splits 2.0 equally.
    matrix=np.array([[1.,1.,0.,0.,0.],[0.,0.,1.,0.,1.],[0.,0.,0.,1.,0.],
                     [0.,0.,0.,0.,0.],[0.,0.,0.,0.,0.],[0.,0.,0.,0.,0.]])
    effectors=[
        dict(id='x0',kind='aero_surface',column=matrix[:,0].tolist(),max_abs_command=.5,unit='frac'),
        dict(id='x1',kind='differential_thrust',column=matrix[:,1].tolist(),max_abs_command=10.,unit='frac'),
        dict(id='y0',kind='thrust_vector',column=matrix[:,2].tolist(),max_abs_command=10.,unit='frac'),
        dict(id='z0',kind='tilt_angle',column=matrix[:,3].tolist(),max_abs_command=10.,unit='frac'),
        dict(id='y1',kind='thrust_vector',column=matrix[:,4].tolist(),max_abs_command=10.,unit='frac')]
    a=ControlAllocationInput(source='redundant channels with one active bound',effectors=effectors,
        demand=[3.,2.,1.,0.,0.,0.],axis_weights=[1.]*6,require_trim=False)
    result=control_allocation(a)
    reduced=np.delete(matrix,0,axis=1)
    reference=[.5,*np.linalg.lstsq(reduced,np.array([3.,2.,1.,0.,0.,0.])-matrix[:,0]*.5,rcond=None)[0]]
    assert list(result['commands'].values())==pytest.approx(reference,abs=1e-12)
    assert list(result['commands'].values())==pytest.approx([.5,2.5,1.,1.,1.],abs=1e-12)
    assert result['force_moment_residual']==pytest.approx([0.]*6,abs=1e-12)


def test_parallel_paths_cap_ambiguity_and_deep_cycle_rejection():
    from app.engineering.propulsion_network import active_paths
    raw=hybrid_network()
    raw['edges'].append({'from_id':'battery','to_id':'shaft','transmission_efficiency':1.})
    network=PropulsionNetwork.model_validate(raw)
    a=NetworkInput(source='ambiguous parallel path fixture',network=network,demands={'prop':1000.},
        power_split={'battery':1.},duration_s=10.)
    with pytest.raises(ValueError,match='Ambiguous parallel source path'): propulsion_network(a)
    raw['edges'].append({'from_id':'battery','to_id':'engine','transmission_efficiency':1.})
    network=PropulsionNetwork.model_validate(raw)
    paths=active_paths(network,'prop',set())
    assert len(paths['battery'])==2  # Third path is never enumerated.
    raw=hybrid_network()
    raw['nodes'].append({'id':'extra','kind':'gearbox','rated_power_w':1000.,'efficiency':.9,'source':'deep cycle fixture'})
    raw['edges'] += [{'from_id':'shaft','to_id':'extra','transmission_efficiency':1.},
                     {'from_id':'extra','to_id':'motor','transmission_efficiency':1.}]
    with pytest.raises(ValidationError,match='DAG'): PropulsionNetwork.model_validate(raw)


def test_topology_parent_cycle_and_deep_chain_use_networkx():
    import networkx as nx
    from app.engineering.domain.topology import TopologyGraph
    def part(name,parent=None):
        return {'id':name,'role':'structural_boom','vsp_geom_type':'POD','parent_id':parent,'aero_set_role':'internal_non_aero'}
    graph=TopologyGraph(locked_packs=[],parts=[part('root'),part('mid','root'),part('tip','mid')])
    assert len(graph.parts)==3
    with pytest.raises(ValidationError,match='Topology parent cycle'):
        TopologyGraph(locked_packs=[],parts=[part('a','c'),part('b','a'),part('c','b')])
    from app.engineering.domain.propulsion import nx as domain_nx
    assert domain_nx is nx


def test_scipy_and_networkx_back_the_replaced_algorithms(monkeypatch):
    import networkx
    import scipy.ndimage
    import scipy.optimize
    import app.engineering.physics as physics
    import app.engineering.propulsion_network as propulsion_network_module
    import app.engineering.vision as vision
    assert physics.lsq_linear is scipy.optimize.lsq_linear
    assert vision.binary_fill_holes is scipy.ndimage.binary_fill_holes
    assert propulsion_network_module.nx is networkx
    calls=[]
    real=physics.lsq_linear
    def counted(*args,**kwargs):
        calls.append(1)
        return real(*args,**kwargs)
    monkeypatch.setattr(physics,'lsq_linear',counted)
    tight=ControlAllocationInput(source='active bound uses scipy',effectors=[
        dict(id='a',kind='aero_surface',column=[1.,1.,0.,0.,0.,0.],max_abs_command=1.,unit='deg'),
        dict(id='b',kind='thrust_vector',column=[1.,-1.,0.,0.,0.,0.],max_abs_command=3.,unit='deg')],
        demand=[3.,1.,0.,0.,0.,0.],axis_weights=[1.]*6,require_trim=False)
    assert control_allocation(tight)['commands']==pytest.approx({'a':1.,'b':1.},abs=1e-12)
    assert calls
    calls.clear()
    redundant=ControlAllocationInput(source='interior solution skips bounded solver',effectors=[
        dict(id=f'e{i}',kind='aero_surface',column=column,max_abs_command=10.,unit='frac')
        for i,column in enumerate(np.eye(6,dtype=float).tolist()+np.eye(6,dtype=float)[:,:2].T.tolist())],
        demand=[1.,2.,3.,4.,5.,6.],axis_weights=[1.]*6,require_trim=False)
    redundant_result=control_allocation(redundant)
    assert not calls and redundant_result['weighted_max_residual']<1e-12


def test_polar_interpolation_matches_linear_reference_and_rejects_outside_range():
    from app.engineering.mission import Segment, _cd
    from app.engineering.network_mission import _polar_cd
    from app.engineering.physics_models import SegmentPhysics
    points=[{'cl':0.,'cd':.02},{'cl':.5,'cd':.03},{'cl':1.,'cd':.06}]
    segment=Segment(name='polar',mode='wing',duration_s=10.,altitude_m=0.,propulsion_ref='p',speed_mps=30.,
        wing_area_m2=10.,polar=points,source='linear polar fixture')
    model=SegmentPhysics(source='linear polar fixture',polar=points)
    for cl,expected in [(0.,.02),(.25,.025),(.5,.03),(.75,.045),(1.,.06)]:
        assert _cd(segment,cl)==pytest.approx(expected,rel=1e-15)
        assert _polar_cd(model,cl)==pytest.approx(expected,rel=1e-15)
    with pytest.raises(ValueError,match='polar coverage'): _cd(segment,1.1)
    with pytest.raises(ValueError,match='polar coverage'): _polar_cd(model,-.1)


def test_unresolved_or_failed_hard_constraints_do_not_report_closed():
    a=hybrid_mission()
    a.mission.constraints=[HardConstraint(metric='mtow_kg',op='<=',value=120.,unit='kg',source='user')]
    result=close_network_mission(a)
    assert result['converged'] and result['status']=='infeasible_or_unclosed'
    assert result['constraint_checks'][0]['passed'] is False
    a.mission.constraints=[HardConstraint(metric='ceiling_m',op='>=',value=50000.,unit='m',source='user')]
    result=close_network_mission(a)
    assert result['constraint_checks'][0]['passed'] is None
    assert result['evidence_item']['validity']['out_of_domain_warnings']


def test_peak_budget_cannot_be_reset_by_splitting_contiguous_segments():
    a=hybrid_mission().model_dump()
    a['network']['sources'][0].update(mass_kg=1.,max_c_rate=2.,peak_c_rate=10.,max_peak_duration_s=10.)
    a['network']['sources'][1]['mass_kg']=1.
    a['mission']['segments']=[dict(id=name,mode='prescribed',duration_s=6.,altitude_start_m=0.,use_peak_power=True,power_split={'battery':1.}) for name in ['first','second']]
    a['segment_models']={name:dict(source='1000 W fixed electrical load fixture',prescribed_shaft_power_w=1000.) for name in ['first','second']}
    report=close_network_mission(NetworkMissionInput.model_validate(a))
    assert report['segments'][0]['propulsion_feasible']
    assert not report['segments'][1]['propulsion_feasible']


def test_zero_discharge_battery_without_c_rate_does_not_divide_by_none():
    a=hybrid_mission().model_dump()
    del a['network']['sources'][0]['max_c_rate']
    a['mission']['segments'][0]['power_split']={'fuel':1.}
    a['initial_energy_masses_kg']['fuel']=4.
    report=close_network_mission(NetworkMissionInput.model_validate(a))
    assert report['converged'] and report['propulsion_feasible']
    assert report['source_energy_wh']['battery']==0.


def test_discharging_battery_without_c_rate_is_a_clear_input_error():
    a=hybrid_mission().model_dump()
    del a['network']['sources'][0]['max_c_rate']
    with pytest.raises(ValueError,match='C-rate'):
        close_network_mission(NetworkMissionInput.model_validate(a))
