import math
import numpy as np
import pytest
from app.engineering.dynamics import DynamicsInput, rigid_body_modes, native_derivatives


def fixture():
    return DynamicsInput(mass_kg=100.,inertia_body_kg_m2=[[100.,0.,0.],[0.,150.,0.],[0.,0.,200.]],speed_mps=50.,
        density_kg_m3=1.,sound_speed_mps=340.,wing_area_m2=10.,span_m=10.,chord_m=2.,alpha_deg=0.,
        thrust_body_n=[250.,0.,0.],source='Analytic rigid-body benchmark, explicit derivatives',
        derivatives=dict(total=[-.02,0.,-100*9.80665/12500,0.,0.,0.],alpha=[.1,0.,-5.,0.,-.7,0.],
            beta=[0.,-.5,0.,-.1,0.,.2],p=[0.,-.05,0.,-.5,0.,-.03],q=[0.,0.,-4.,0.,-10.,0.],
            r=[0.,.1,0.,.05,0.,-.2],mach=[0.,0.,0.,0.,0.,0.]))


def test_full_matrix_and_eigenvalues_against_independent_dimensional_equations():
    a=fixture(); result=rigid_body_modes(a)
    # Independently assembled small-disturbance equations at alpha=theta=0.
    qS=12500.; m=100.; v=50.; b=10.; c=2.; ix,iy,iz=100.,150.,200.
    expected=np.zeros((9,9))
    expected[0,[0,2,7]]=[qS*2*(-.02)/(m*v),qS*.1/(m*v),-9.80665]
    expected[1,[1,3,5,6]]=[qS*(-.5)/(m*v),qS*b*(-.05)/(2*m*v),qS*b*.1/(2*m*v)-v,9.80665]
    expected[2,[0,2,4]]=[qS*2*(-m*9.80665/qS)/(m*v),qS*(-5)/(m*v),qS*c*(-4)/(2*m*v)+v]
    expected[3,[1,3,5]]=[qS*b*(-.1)/(ix*v),qS*b*b*(-.5)/(2*ix*v),qS*b*b*.05/(2*ix*v)]
    expected[4,[2,4]]=[qS*c*(-.7)/(iy*v),qS*c*c*(-10)/(2*iy*v)]
    expected[5,[1,3,5]]=[qS*b*.2/(iz*v),qS*b*b*(-.03)/(2*iz*v),qS*b*b*(-.2)/(2*iz*v)]
    expected[6,3]=expected[7,4]=expected[8,5]=1
    assert np.asarray(result['a_matrix']) == pytest.approx(expected,abs=1e-7)
    calculated=[complex(r['real_s_inv'],r['imag_s_inv']) for r in result['modes']]
    for root in np.linalg.eigvals(expected):
        assert min(abs(root-actual) for actual in calculated) < 1e-6
    assert sum(abs(r)<1e-8 for r in calculated)==1


def test_rejects_untrimmed_reference_and_nonphysical_inertia():
    a=fixture(); a.thrust_body_n=(0.,0.,0.)
    with pytest.raises(ValueError,match='not trimmed'):rigid_body_modes(a)
    with pytest.raises(ValueError,match='positive definite'):
        DynamicsInput.model_validate({**fixture().model_dump(),'inertia_body_kg_m2':[[0.,0.,0.],[0.,1.,0.],[0.,0.,1.]]})


def test_native_axis_conversion_keeps_already_body_rate_derivatives():
    fields={f'{coefficient}_{suffix}':[float(i+1)] for i,coefficient in enumerate(['CFx','CFy','CFz','CMl','CMm','CMn']) for suffix in ['Total','Alpha','Beta','p','q','r','Mach']}
    d=native_derivatives(fields)
    assert d['p']==[-1.,2.,-3.,4.,5.,6.]
    assert d['alpha']==d['p']
    fields['CFx_Alpha']=[math.nan]
    with pytest.raises(ValueError,match='finite native'):native_derivatives(fields)


def test_unsteady_alpha_dot_generalized_mass_has_independent_analytic_effect():
    a=fixture(); a.derivatives.alpha_dot=[0.,0.,-3.,0.,-2.,0.]
    result=np.asarray(rigid_body_modes(a)['a_matrix'])
    steady=np.asarray(rigid_body_modes(fixture())['a_matrix'])
    zw_dot=12500/100*2/(2*50**2)*(-3)
    mw_dot=12500/150*2**2/(2*50**2)*(-2)
    assert result[2] == pytest.approx(steady[2]/(1-zw_dot),abs=1e-7)
    assert result[4] == pytest.approx(steady[4]+mw_dot*result[2],abs=1e-7)
