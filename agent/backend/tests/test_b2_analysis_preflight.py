import pytest
from pydantic import ValidationError

from app.agent3.design.analysis_options import AnalyzeInput


def batch(**reference):
    return AnalyzeInput.model_validate({
        'snapshot_ref': 'candidate',
        'analyses': ['comp_mass', 'parasite_drag', 'vspaero_sweep'],
        'flow': {'vinf_m_s': 30.48, 'alpha_deg': [0, 2, 4]},
        'reference': {'sref': 113.98115037203188, 'bref': 35.06846846706573,
                      'cref': 3.285746556433963, 'lifting_set': 7, **reference},
    })


@pytest.mark.parametrize('reference', [{}, {'length_unit': 'native'}])
def test_dimensional_batch_requires_explicit_model_scale(reference):
    with pytest.raises(ValidationError, match='explicit.*length_unit'):
        batch(**reference)


@pytest.mark.parametrize('unit,length_enum,velocity_enum,speed', [('m', 2, 1, 30.48), ('ft', 4, 0, 100)])
def test_explicit_reference_keeps_native_dimensions_and_converts_si_speed(unit, length_enum, velocity_enum, speed):
    mass, drag, sweep = batch(length_unit=unit).resolved()
    assert mass.mass.length_unit == unit
    assert drag.settings['LengthUnit'] == length_enum
    assert drag.settings['VelocityUnit'] == velocity_enum
    assert drag.settings['Sref'] == pytest.approx(113.98115037203188)
    assert drag.settings['Vinf'] == pytest.approx(speed)
    assert sweep.settings['Sref'] == pytest.approx(113.98115037203188)
    assert sweep.settings['bref'] == pytest.approx(35.06846846706573)
    assert sweep.settings['cref'] == pytest.approx(3.285746556433963)
    assert sweep.settings['Vinf'] == pytest.approx(speed)


def test_foot_geometry_area_converts_when_parasite_output_uses_metres():
    data = batch(length_unit='ft').model_dump()
    # Rebuild from raw caller fields so previously derived native values cannot mask conversion.
    parsed = AnalyzeInput.model_validate({
        'snapshot_ref': 'candidate',
        'analyses': ['comp_mass', 'parasite_drag', 'vspaero_sweep'],
        'flow': {'vinf_m_s': 30.48, 'alpha_deg': [0, 2, 4]},
        'reference': data['reference'],
        'batch_options': {'parasite_drag': {'settings': {'LengthUnit': 2, 'VelocityUnit': 1}}},
    })
    _, drag, sweep = parsed.resolved()
    assert drag.settings['Sref'] == pytest.approx(113.98115037203188 * 0.3048 ** 2)
    assert drag.settings['Vinf'] == pytest.approx(30.48)
    assert sweep.settings['Sref'] == pytest.approx(113.98115037203188)
    assert sweep.settings['Vinf'] == pytest.approx(100)


def test_reference_only_parasite_drag_sets_explicit_sea_level_altitude():
    parsed = AnalyzeInput.model_validate({
        'snapshot_ref': 'candidate',
        'analyses': ['comp_mass', 'parasite_drag'],
        'reference': {
            'length_unit': 'm', 'mass_set': 0, 'parasite_drag_set': 4,
            'sref': 15, 'bref': 12.25, 'cref': 1.24695,
        },
    })
    _, drag = parsed.resolved()
    assert drag.settings['FreestreamPropChoice'] == 0
    assert drag.settings['AltLengthUnit'] == 1
    assert drag.settings['Altitude'] == 0.0


def test_explicit_non_isa_parasite_mode_does_not_receive_inactive_altitude():
    parsed = AnalyzeInput.model_validate({
        'snapshot_ref': 'candidate',
        'analyses': ['parasite_drag'],
        'reference': {'length_unit': 'm', 'sref': 15},
        'options': {
            'analysis': 'parasite_drag',
            'settings': {'FreestreamPropChoice': 2, 'Pressure': 101325, 'Density': 1.225},
        },
    })
    drag, = parsed.resolved()
    assert drag.settings['FreestreamPropChoice'] == 2
    assert 'Altitude' not in drag.settings


def test_sweep_diagnostics_use_native_wake_inputs_and_mass_keeps_precision():
    from app.agent3.design.analysis_summary import summarize_sweep
    from app.agent3.design.analysis_tool import _extract_metric_summary

    cg = [2.8470691491183224, 0, -0.004993867854323162]
    mass = {'mass_kg': 727.00012, 'cg': cg}
    assert _extract_metric_summary('comp_mass', {'data': {'mass_properties': mass}}) == mass
    settings = {'WakeNumIter': 5, 'MachStart': .094, 'NumWakeNodes': 8, 'GeomSet': -1}
    case = {
        'alpha_deg': 7.0,
        'cl': 0.955,
        'cd': 0.03,
        'cmy': -0.062,
        'mach': 0.094,
        'beta_deg': 0.0,
        'log10_max_residual': -1,
    }
    digest = summarize_sweep({'data': {'sweepInputs': settings, 'cases': [case]},
                              'effective_inputs': {'sweep': settings}}, [])
    assert digest['effective_setup'] == settings
    assert 'WakeNumIter 20-32' in digest['convergence_hint']['actions'][0]
    assert not digest['convergence']['standard_converged']
