"""Verify a disposable browser's actual native receipts through engineering math.

uv run python ../evals/verify_native_studies.py /tmp/webvsp-m4-studies.json OUTPUT
"""
import json
import math
import sys
from pathlib import Path
from app.agent3.design.multidisciplinary import NativeModesInput, couple_modes, couple_mission, scalar
from app.engineering.mission import MissionInput, close_mission

source=json.loads(Path(sys.argv[1]).read_text())
physical=source['physical']; fields=source['stability']['data']['stability'][0]['fields']
alpha=math.radians(scalar(fields,'FC_AoA_'))
drag=.5*physical['density_kg_m3']*physical['speed_mps']**2*scalar(fields,'FC_Sref_')*scalar(fields,'CD_Total')
a=NativeModesInput(stability_ref='browser-stability',mass_ref='browser-mass',length_unit='m',solver_density_unit='kg_m3',sound_speed_mps=physical['sound_speed_mps'],thrust_body_n=[drag*math.cos(alpha),0.,drag*math.sin(alpha)])
modes=couple_modes(source['stability'],source['mass'],a)
mtow=physical['mass_kg']
base=dict(aircraft_class='flying-wing',initial_mtow_kg=mtow,maximum_mtow_kg=3*mtow,payload_kg=.1*mtow,empty_mass_kg=.8*mtow,
    empty_mass_source='explicit test point mass; no claim of installed aircraft mass',battery_specific_energy_wh_kg=300.,
    propulsion={'main':dict(kind='electric',efficiency=.9,propeller_efficiency=.8,rated_power_w=1e6,density_lapse_exponent=1.,mach_lapse_coefficient=.1,source='explicit test motor')})
reports={}
for method in ['vspaero_total','parasite_plus_wake_induced_plus_wave']:
    binding=dict(sweep_ref='polar',length_unit='m',solver_density_unit='kg_m3',method=method,decomposition_source='Independent native component build-up approximation')
    if method!='vspaero_total':binding['parasite_ref']='parasite'
    a=MissionInput.model_validate({**base,'segments':[dict(name='cruise',mode='wing',duration_s=600.,altitude_m=0.,propulsion_ref='main',speed_mps=30.,wing_area_m2=100.,source='native polar',aero_evidence=binding)]})
    resolved,provenance=couple_mission(a,lambda ref,_kind:source[ref])
    reports[method]={**close_mission(resolved),'native_coupling':provenance}
    assert reports[method]['status']=='closed'
result={'native_modes':modes,'missions':reports,'trim':source['trim'],'study':source['study'],'independent_judge':None}
Path(sys.argv[2]).write_text(json.dumps(result,indent=2,allow_nan=False))
print(json.dumps({'modes':len(modes['modes']),'trim_residual':modes['trim_residual'],
    'missions':{k:{f:v[f] for f in ['mtow_kg','converged','energy_wh']} for k,v in reports.items()}}))
