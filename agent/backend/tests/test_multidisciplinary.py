import pytest
from app.agent3.atmosphere import standard_atmosphere
from app.agent3.design.multidisciplinary import couple_mission
from app.engineering.mission import MissionInput, integrate_mission
from tests.test_mission import fixture


def inputs():
    a=fixture(); segment=a.segments[0].model_dump()
    segment.update(cd0=None,induced_k=None,aero_evidence=dict(sweep_ref='s',length_unit='m',solver_density_unit='kg_m3',
        method='vspaero_total',decomposition_source='Native total polar'))
    a=MissionInput.model_validate({**a.model_dump(),'segments':[segment]})
    atmosphere=standard_atmosphere(0)
    sweep={'snapshot_sha256':'f'*64,'data':{'sweepInputs':dict(Vinf=30.,Rho=atmosphere['density_kg_m3'],MachStart=30/atmosphere['sound_speed_mps']),
        'reference':{'sref':10.},'cases':[dict(cl=0.,cd=.02,cdi_wake=0.,beta_deg=0.,log10_max_residual=-3.),dict(cl=2.,cd=.06,cdi_wake=.04,beta_deg=0.,log10_max_residual=-3.)]}}
    return a,sweep


def test_native_total_polar_backfills_mission_without_second_drag_model():
    a,sweep=inputs(); resolved,proof=couple_mission(a,lambda *_:sweep)
    assert resolved.segments[0].aero_evidence is None
    assert a.segments[0].aero_evidence is not None
    assert integrate_mission(resolved,100)['energy_wh']>0
    assert proof[0]['snapshot_sha256']=='f'*64
    a.segments[0].aero_evidence.parasite_ref='p'
    with pytest.raises(ValueError,match='second parasite'):couple_mission(a,lambda *_:sweep)


@pytest.mark.parametrize('key,value',[('Vinf',50.),('Rho',.1),('MachStart',.4)])
def test_native_polar_rejects_mismatched_flow(key,value):
    a,sweep=inputs(); sweep['data']['sweepInputs'][key]=value
    with pytest.raises(ValueError,match='mismatch'):couple_mission(a,lambda *_:sweep)


def test_coarse_exploration_cannot_be_used_to_close_a_mission():
    a,sweep=inputs()
    sweep['data']['cases'][0]['log10_max_residual']=-1.2
    with pytest.raises(ValueError,match='converged'):
        couple_mission(a,lambda *_:sweep)


def test_decomposition_uses_only_wake_induced_plus_parasite_not_native_total():
    a,sweep=inputs(); binding=a.segments[0].aero_evidence
    binding.method='parasite_plus_wake_induced_plus_wave'; binding.parasite_ref='p'
    values={'Vinf_Label':['Vinf (m/s)'],'Sref_Label':['S_ref (m^2)'],'Rho_Label':['Density (kg/m^3)'],
        'FC_Vinf':[30.],'FC_Sref':[10.],'FC_Rho':[standard_atmosphere(0)['density_kg_m3']],'Total_CD_Total':[.01]}
    parasite={'snapshot_sha256':sweep['snapshot_sha256'],'results':{'objects':[{'name':'Parasite_Drag','fields':[{'name':k,'value':v,'index':0} for k,v in values.items()]}]}}
    def load(ref,_kind):return sweep if ref=='s' else parasite
    resolved,_=couple_mission(a,load)
    assert [row.cd for row in resolved.segments[0].polar]==pytest.approx([.01,.05])
    parasite['snapshot_sha256']='a'*64
    with pytest.raises(ValueError,match='snapshots differ'):couple_mission(a,load)
    parasite['snapshot_sha256']=sweep['snapshot_sha256']
    values['unused']=[]
    sweep['data']['cases'][0]['log10_max_residual']=0.0
    with pytest.raises(ValueError,match='converged'):couple_mission(a,load)
