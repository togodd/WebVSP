import math
import json
import pytest
from pydantic import ValidationError
from app.engineering.mission import MissionInput, close_mission, integrate_mission
from app.agent3.atmosphere import standard_atmosphere


def fixture(**changes):
    base = dict(aircraft_class='fixed-wing', initial_mtow_kg=100., maximum_mtow_kg=10000., payload_kg=10., empty_mass_kg=50., empty_mass_source='explicit installed mass',
        battery_specific_energy_wh_kg=200., propulsion={'main': dict(kind='electric', efficiency=.9, propeller_efficiency=.8, rated_power_w=1e7,
            density_lapse_exponent=0., mach_lapse_coefficient=0., source='test motor')},
        segments=[dict(name='cruise', mode='wing', duration_s=3600., altitude_m=0., propulsion_ref='main', speed_mps=30., wing_area_m2=10., cd0=.02, induced_k=0., source='explicit test polar')])
    base.update(changes)
    return MissionInput.model_validate(base)


@pytest.mark.parametrize('configuration', ['conventional','flying-wing','canard','BWB'])
def test_fixed_wing_energy_and_mass_closure_matches_analytic_constant_drag(configuration):
    a = fixture(aircraft_class=configuration)
    result = close_mission(a)
    expected_wh = .5*standard_atmosphere(0)['density_kg_m3']*30**3*10*.02/.8/.9
    assert result['energy_wh'] == pytest.approx(expected_wh, rel=1e-10)
    assert result['mtow_kg'] == pytest.approx(60+expected_wh/200, abs=.002)
    assert result['converged']


def test_mission_accepts_json_text_for_nested_tool_arguments():
    a = fixture()
    raw = a.model_dump()
    raw['propulsion'] = json.dumps(raw['propulsion'])
    raw['segments'] = json.dumps(raw['segments'])
    parsed = MissionInput.model_validate(raw)
    assert parsed.propulsion['main'].kind == 'electric'
    assert parsed.segments[0].name == 'cruise'


def test_mission_classification_is_context_and_can_be_unspecified():
    raw = fixture().model_dump()
    raw.pop('aircraft_class')
    parsed = MissionInput.model_validate(raw)
    assert parsed.aircraft_class == 'unspecified aircraft'


def test_wave_drag_is_explicit_increment():
    a = fixture()
    b = a.model_copy(deep=True)
    b.segments[0].additive_wave_cd = .02
    assert integrate_mission(b,100)['energy_wh'] == pytest.approx(2*integrate_mission(a,100)['energy_wh'])


def test_evtol_hover_transition_cruise_integration_and_power_bound():
    a = fixture()
    hover = dict(name='hover', mode='hover', duration_s=60., altitude_m=0., propulsion_ref='main', disk_area_m2=10., figure_of_merit=.7, source='momentum/FM')
    transition = dict(name='transition', mode='prescribed', duration_s=20., altitude_m=0., propulsion_ref='main', shaft_power_w=20000., source='explicit transition energy budget')
    a = fixture(aircraft_class='compound-eVTOL',segments=[hover,transition,a.segments[0].model_dump()])
    result = integrate_mission(a,100)
    expected = (100*9.80665)**1.5/math.sqrt(2*standard_atmosphere(0)['density_kg_m3']*10)/.7
    assert result['segments'][0]['maximum_shaft_power_w'] == pytest.approx(expected)
    assert len(result['segments']) == 3
    assert close_mission(a)['converged']
    a.propulsion['main'].rated_power_w = 1.
    assert not close_mission(a)['propulsion_feasible']


def test_jet_fuel_integration_matches_constant_drag_exact_fuel():
    a = fixture(battery_specific_energy_wh_kg=None, propulsion={'main':dict(kind='jet_fuel', efficiency=1., rated_thrust_n=1e7,
        tsfc_kg_n_s=.00001, density_lapse_exponent=1., mach_lapse_coefficient=.1, source='explicit test TSFC/lapse')})
    result = integrate_mission(a,100)
    expected_drag = .5*standard_atmosphere(0)['density_kg_m3']*30**2*10*.02
    assert result['fuel_burn_kg'] == pytest.approx(expected_drag*.00001*3600)
    assert result['energy_wh'] == 0


def test_mass_divergence_and_polar_extrapolation_are_never_reported_closed():
    a = fixture(maximum_mtow_kg=101., battery_specific_energy_wh_kg=.01)
    assert close_mission(a)['status'] == 'infeasible_or_unclosed'
    a = fixture()
    a.segments[0].cd0 = a.segments[0].induced_k = None
    from app.engineering.mission import PolarPoint
    a.segments[0].polar = [PolarPoint(cl=0.,cd=.02),PolarPoint(cl=.01,cd=.03)]
    with pytest.raises(ValueError,match='outside native polar coverage'):
        integrate_mission(a,100)


def test_unmodelled_transition_requires_explicit_power():
    with pytest.raises(ValidationError,match='explicit shaft power'):
        fixture(segments=[dict(name='transition',mode='prescribed',duration_s=10.,altitude_m=0.,propulsion_ref='main',source='none')])


def test_sourced_empty_mass_regression_units_calibration_and_override():
    from app.engineering.priors import EmptyMassRegression, empty_mass
    prior=EmptyMassRegression(prior_id='classroom',source_title='Explicit analytic test',source_locator='test equation, not a literature fit',configuration='test',
        mass_definition='installed_empty_excluding_payload_fuel_battery',weight_unit='kg',coefficient_a=.6,exponent_c=-.1,
        calibration_min_kg=10.,calibration_max_kg=1000.,relative_uncertainty=.1,applicability_note='Test only')
    pounds=prior.model_copy(update={'weight_unit':'lbm','coefficient_a':.6*.45359237**(-.1)})
    assert empty_mass(prior,100)==pytest.approx(empty_mass(pounds,100))
    a=fixture(empty_mass_kg=None,empty_mass_prior=prior.model_dump())
    assert close_mission(a)['converged']
    with pytest.raises(ValueError,match='calibration domain'):empty_mass(prior,2000.)
    corrected=prior.model_copy(update={'correction_factor':1.1})
    assert empty_mass(corrected,100)==pytest.approx(1.1*empty_mass(prior,100))
