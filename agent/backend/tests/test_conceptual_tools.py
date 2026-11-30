import math

import pytest
from pydantic import ValidationError

from app.agent3.concept_tools import ConstraintInput, GeneralSizingInput, StabilityInput
from app.agent3.atmosphere import standard_atmosphere
from app.engineering.conceptual import constraints, mass_energy, stability


def constraint_input(**kw):
    return ConstraintInput.model_validate(dict(mass_kg=12,altitude_m=3000,cruise_speed_mps=25,stall_speed_mps=12,cl_max=1.4,
        cd0=.03,aspect_ratio=10,oswald_efficiency=.8,**kw))


def test_constraint_oracle_and_propulsive_power():
    rho=standard_atmosphere(3000)['density_kg_m3']
    result=constraints(constraint_input(),rho)
    ws=rho*144*1.4/2
    area=117.6798/ws
    assert result['minimum_area_m2']==pytest.approx(area,rel=1e-10)
    last=result['points'][-1]
    drag=.5*rho*625*area*.03+117.6798**2/(.5*rho*625*math.pi*10*area*.8)
    assert last['shaft_power_w']==pytest.approx(drag*25/.8)
    assert last['screening_feasible']


def test_wing_loading_grid_and_insufficient_power_not_false_feasible():
    result=constraints(constraint_input(wing_loadings_n_m2=[40,200],available_thrust_weight=.01),1.225)
    assert not any(p['screening_feasible'] for p in result['points'])
    assert result['recommended_sample'] is None


def test_jet_constraint_does_not_invent_propeller_shaft_power():
    result=constraints(constraint_input(propulsion='jet',available_thrust_weight=.2),1.225)
    assert result['recommended_sample']['required_thrust_weight']>0
    assert all(p['shaft_power_w'] is None and p['required_shaft_power_weight_w_n'] is None for p in result['points'])
    with pytest.raises(ValidationError,match='Jet constraints'):
        constraint_input(propulsion='jet',available_power_weight_w_n=20)


@pytest.mark.parametrize('field,value',[('mass_kg',float('nan')),('cl_max',0),('propeller_efficiency',2),('aspect_ratio',-1)])
def test_invalid_constraint_inputs(field,value):
    data=constraint_input().model_dump();data[field]=value
    with pytest.raises(ValidationError):ConstraintInput.model_validate(data)


def test_takeoff_and_climb_constraints_have_explicit_approximation():
    result=constraints(constraint_input(takeoff_distance_m=80,climb_rate_mps=2,turn_load_factor=2),1.225)
    assert set(result['points'][0]['thrust_weight_by_constraint'])=={'cruise','climb','level_turn','takeoff_roll'}
    assert 'approximate ground roll' in result['assumptions'][2]


def test_envelope_preserves_initial_weight_normalization_across_altitudes():
    a=constraint_input(wing_loadings_n_m2=[40.], operating_points=[
        dict(name='heavy',altitude_m=0.,weight_fraction=1.),
        dict(name='light-high',altitude_m=6000.,weight_fraction=.7)])
    result=constraints(a,1.225)
    assert result['operating_points'][1]['points'][0]['wing_loading_n_m2']==pytest.approx(28.)
    for report in result['operating_points']:
        row=report['points'][0]
        assert result['points'][0]['thrust_weight_by_condition'][report['name']]==pytest.approx(row['required_thrust_weight']*report['weight_fraction'])
    assert result['operating_points'][1]['density_kg_m3']<result['operating_points'][0]['density_kg_m3']


def test_legacy_operating_point_speed_alias_and_default_weight_fraction():
    parsed = constraint_input(operating_points=[
        dict(name='cruise', altitude_m=3000., speed_mps=25.)])
    point = parsed.operating_points[0]
    assert point.cruise_speed_mps == 25.
    assert point.weight_fraction == 1.


def test_rotor_oei_oracle_and_transition_power_chain():
    rotor=dict(altitude_m=0.,weight_fraction=1.,disk_area_m2=4.,rotor_count=4,figure_of_merit=.75,
               available_shaft_power_w=5000.,oei_power_factor=1.,wing_area_m2=2.,source='explicit test rotor',
               transition_points=[dict(speed_mps=20.,wing_lift_fraction=.6)])
    result=constraints(constraint_input(rotor=rotor),1.225)['rotor']
    rho=standard_atmosphere(0)['density_kg_m3']; weight=12*9.80665
    expected=weight**1.5/math.sqrt(2*rho*4)/.75
    assert result['hover_shaft_power_w']==pytest.approx(expected)
    assert result['oei_shaft_power_w']==pytest.approx(expected/math.sqrt(.75))
    assert result['oei_available_shaft_power_w']==3750.
    assert result['transition_points'][0]['shaft_power_w']>expected*.4**1.5
    rotor['available_shaft_power_w']=expected*1.1
    assert not constraints(constraint_input(rotor=rotor),rho)['rotor']['screening_feasible']


def test_constraint_accepts_flat_wing_area_alias_from_rotor_calls():
    rotor=dict(altitude_m=0.,weight_fraction=1.,disk_area_m2=4.,rotor_count=4,figure_of_merit=.75,
               available_shaft_power_w=5000.,oei_power_factor=1.,source='explicit test rotor')
    parsed=ConstraintInput.model_validate({
        **constraint_input().model_dump(),
        'wing_area': 2.,
        'rotor': rotor,
    })
    assert parsed.rotor.wing_area_m2 == 2.


def sizing_input(**kw):
    return GeneralSizingInput.model_validate(dict(method='electric_energy',aircraft_class='transport',mtow_kg=10000,payload_kg=1000,
        wing_area_m2=40,aspect_ratio=10,cd0=.03,oswald_efficiency=.8,altitude_m=3000,cruise_speed_mps=80,
        endurance_h=1,empty_mass_fraction=.5,battery_specific_energy_wh_kg=250,**kw))


def test_general_mass_ledger_has_no_small_uav_gate_or_implicit_empty_mass():
    result=mass_energy(sizing_input(),.9)
    masses=result['mass_kg']
    assert masses['total_kg']==pytest.approx(masses['empty_excluding_energy_kg']+masses['payload_kg']+masses['energy_storage_kg'])
    assert masses['spare_kg']<0 and result['mass_closure']=='exceeds_assumed_budget'
    data=sizing_input().model_dump();data.pop('empty_mass_fraction')
    with pytest.raises(ValidationError):GeneralSizingInput.model_validate(data)


@pytest.mark.parametrize('method,param,value',[('propeller_bsfc','bsfc_kg_kwh',.3),('jet_tsfc','tsfc_kg_n_s',.00002)])
def test_combustion_methods_require_correct_sfc_units(method,param,value):
    data=sizing_input().model_dump();data.update(method=method,battery_specific_energy_wh_kg=None,**{param:value})
    result=mass_energy(GeneralSizingInput.model_validate(data),.9)
    assert result['mass_kg']['energy_storage_kg']>0
    assert result['energy_wh'] is None


def test_static_margin_units_axis_and_trim_coverage():
    a=StabilityInput(cl_alpha=5,cm_alpha=-.5,cl0=.2,cm0=.05,x_cg=2,reference_chord=1,
                     length_unit='m',x_axis='aft_positive',derivative_source='explicit classroom derivatives')
    result=stability(a)
    assert result['static_margin_fraction']==pytest.approx(.1)
    assert result['neutral_point']==pytest.approx(2.1)
    assert result['zero_moment_alpha_deg']==pytest.approx(math.degrees(.1))
    rows=[{'alpha':i,'cl':.2+5*math.radians(i),'cmy':.05-.5*math.radians(i)} for i in [-2,0,2]]
    fitted=stability(a,rows)
    assert fitted['cm_alpha_per_rad']==pytest.approx(-.5)
    assert fitted['trim_within_sampled_alpha'] is False
    with pytest.raises(ValueError):stability(a.model_copy(update={'cl_alpha':0}))


def test_run_bound_stability_rejects_bad_convergence_and_reference(monkeypatch):
    from types import SimpleNamespace
    from app.agent3.concept_tools import register_concept_tools
    from app.agent3.engineering.tools import EngineeringTools
    from app.agent3.models import ToolCall
    from app.agent3.tools import Registry
    record={'cases':[{'alpha':x,'cl':.2+.08*x,'cd':.02,'cmy':.01-.01*x,'converged':True} for x in [-2,0,2,4]],
            'reference':{'cref':.5,'xcg':1.2},'inputs':{'snapshot_sha256':'a'*64}}
    monkeypatch.setattr(EngineeringTools,'sweep_task',lambda self,ref:SimpleNamespace(id=ref))
    monkeypatch.setattr(EngineeringTools,'exact_result',lambda self,task:(SimpleNamespace(id='artifact'),record))
    monkeypatch.setattr(EngineeringTools,'isolated_record',lambda *args:True)
    monkeypatch.setattr(EngineeringTools,'effective_config_verified',lambda *args:True)
    registry=Registry();register_concept_tools(registry,SimpleNamespace(state=SimpleNamespace()),'project')
    def execute(**kwargs):
        return registry.execute(ToolCall(name='stability_trim',arguments={'run_id':'run','length_unit':'native','x_axis':'aft_positive',**kwargs}),'thread')
    good=execute()
    assert good.ok and good.data['static_margin_fraction']==pytest.approx(.125)
    assert not execute(x_cg=1.5).ok
    assert not execute(reference_chord=2).ok
    assert not execute(length_unit='m').ok
    record['cases'][0]['converged']=False
    bad=execute()
    assert not bad.ok and 'converged' in bad.error
    monkeypatch.setattr(EngineeringTools,'effective_config_verified',lambda *args:False)
    unverified=execute()
    assert not unverified.ok and unverified.data['error']['code']=='UNVERIFIED_REFERENCE'
