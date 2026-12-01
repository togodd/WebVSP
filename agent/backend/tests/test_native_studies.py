import pytest
from pydantic import ValidationError
from app.agent3.design.study_tool import (
    StudyInput,
    TrimInput,
    study_code,
    study_scope_error,
)


def test_study_enforces_bounded_native_budget_and_unique_parameters():
    data=dict(snapshot_ref='s',method='grid',variables=[dict(parameter_ref='p',lower=0.,upper=10.,points=12)],metric='cl',alpha_deg=2.)
    a=StudyInput.model_validate(data); compile(study_code(a),'<study>','exec')
    with pytest.raises(ValidationError,match='budget'):StudyInput.model_validate({**data,'max_evaluations':3})
    with pytest.raises(ValidationError,match='Duplicate'):StudyInput.model_validate({**data,'variables':data['variables']*2})
    with pytest.raises(ValidationError,match='one variable'):StudyInput.model_validate({**data,'method':'target','variables':[data['variables'][0],{**data['variables'][0],'parameter_ref':'q'}]})


def test_trim_bounds_are_json_arrays_and_cannot_leave_declared_domain():
    a=TrimInput.model_validate(dict(snapshot_ref='s',control_group_index=0,required_cl=.25,alpha_bounds_deg=[-5.,15.],deflection_bounds_deg=[-25.,25.]))
    compile(study_code(a),'<trim>','exec')
    with pytest.raises(ValidationError,match='within ordered'):TrimInput.model_validate({**a.model_dump(),'initial_alpha_deg':20.})


def test_trim_rejects_nonphysical_or_ambiguous_flight_overrides():
    data=dict(snapshot_ref='s',control_group_index=0,required_cl=.25,alpha_bounds_deg=[-5.,15.],deflection_bounds_deg=[-25.,25.])
    with pytest.raises(ValidationError,match='positive'):TrimInput(**data,settings={'Rho':-1.})
    manual=TrimInput(**data,settings={'Sref':100.})
    assert manual.settings['RefFlag']==0
    with pytest.raises(ValidationError,match='RefFlag'):TrimInput(**data,settings={'Sref':100.,'RefFlag':1.})
    code=study_code(TrimInput(**data,settings={'Vinf':30.,'Rho':1.225,'MachStart':.08816,'Xcg':2.6}))
    compile(code,'<flight-trim>','exec')


def test_trim_accepts_native_wake_setting_and_uses_bounded_newton_secant():
    data=dict(snapshot_ref='s',control_group_index=0,required_cl=.25,alpha_bounds_deg=[-5.,15.],deflection_bounds_deg=[-25.,25.])
    trim=TrimInput(**data,settings={'WakeNumIter':18})
    assert trim.wake_iterations == 18
    assert 'WakeNumIter' not in trim.settings
    with pytest.raises(ValidationError,match='conflicts'):
        TrimInput(**data,wake_iterations=20,settings={'WakeNumIter':18})
    code=study_code(trim)
    compile(code,'<trim>','exec')
    assert 'bounded_newton_secant' in code
    assert 'least_squares' not in code
    assert 'TRIM_NOT_CONVERGED' in code


def test_geometric_and_static_margin_objectives_have_explicit_domains():
    data=dict(snapshot_ref='s',method='grid',variables=[dict(parameter_ref='p',lower=0.,upper=10.,points=3)],alpha_deg=2.)
    with pytest.raises(ValidationError,match='metric_geometry_id'):
        StudyInput(**data,metric='TotalArea')
    geometry=StudyInput(**data,metric='TotalArea',metric_geometry_id='wing')
    compile(study_code(geometry),'<geometry-target>','exec')
    with pytest.raises(ValidationError,match='budget'):
        StudyInput(**data,metric='static_margin',max_evaluations=5)
    static=StudyInput(**data,metric='static_margin',max_evaluations=6)
    compile(study_code(static),'<static-margin>','exec')


def test_multivariable_constraints_validate_and_compile():
    data=dict(snapshot_ref='s',method='minimize',variables=[dict(parameter_ref=p,lower=1.,upper=3.) for p in ('p','q')],
              metric='TotalArea',metric_geometry_id='wing',alpha_deg=2.,constraints=[dict(metric='TotalSpan',upper=10.)])
    compile(study_code(StudyInput(**data)),'<constrained>','exec')
    with pytest.raises(ValidationError,match='at least one'):
        StudyInput(**{**data,'constraints':[dict(metric='cl')]})


def test_target_solve_can_verify_constraints_after_bracketing():
    data = dict(
        snapshot_ref='s', method='target',
        variables=[dict(parameter_ref='chord', lower=.4, upper=.7)],
        metric='TotalArea', metric_geometry_id='wing', target=2.2, alpha_deg=0.,
        constraints=[dict(metric='TotalSpan', lower=4., upper=4.)],
    )
    study = StudyInput.model_validate(data)
    compile(study_code(study), '<target-constrained>', 'exec')


def test_study_accepts_common_geometry_parameter_prefix():
    study = StudyInput.model_validate({
        'snapshot_ref': 'base',
        'method': 'grid',
        'variables': [{'parameter_ref': 'wing:parm123', 'lower': .4, 'upper': .7, 'points': 2}],
        'metric': 'TotalArea',
        'metric_geometry_id': 'wing',
        'alpha_deg': 0.,
    })
    assert study.variables[0].parameter_ref == 'parm123'


def test_geometry_study_code_rejects_non_driving_source_station_and_uses_bounded_search():
    study = StudyInput.model_validate({
        'snapshot_ref': 'base',
        'method': 'target',
        'variables': [{'parameter_ref': 'root', 'lower': .4, 'upper': .8}],
        'metric': 'TotalArea',
        'metric_geometry_id': 'wing',
        'target': 2.2,
        'alpha_deg': 0.,
        'max_evaluations': 6,
    })
    code = study_code(study)
    assert 'validate_study_parameters()' in code
    assert 'STUDY_NON_DRIVING_SOURCE_STATION' in code
    assert 'STUDY_ZERO_SENSITIVITY' in code
    assert 'STUDY_TARGET_NOT_BRACKETED' in code
    assert 'optimize.brentq' not in code
    assert 'def solve_target():' in code
    assert "report['final_geometry']=final_geometry" in code


def test_controlled_study_failures_become_actionable_scope_errors():
    translated = study_scope_error(ValueError(
        'ANALYSIS_START_FAILED: Isolated Python failed: ValueError: '
        'STUDY_NON_DRIVING_SOURCE_STATION: XSec_0.Root_Chord does not drive the wing panel. '
        'Use XSec_1.Root_Chord id=parm current=0.5 | Error: context'
    ))
    assert translated is not None
    assert translated.code == 'INVALID_ARGUMENT'
    assert translated.details['study_error'] == 'STUDY_NON_DRIVING_SOURCE_STATION'
    assert 'XSec_1.Root_Chord' in str(translated)
    assert study_scope_error(ValueError('unrelated failure')) is None
