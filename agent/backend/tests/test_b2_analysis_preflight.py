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
