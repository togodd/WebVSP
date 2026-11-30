"""Generate bounded geometry/constrained/static-margin native study scripts."""
import json,sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'backend'))
from app.agent3.design.study_tool import StudyInput,study_code
base=dict(snapshot_ref='s',metric_geometry_id='__WING__',alpha_deg=2.,max_evaluations=40)
cases={
 'geometry':dict(method='target',variables=[dict(parameter_ref='__SPAN__',lower=3.,upper=6.)],metric='TotalArea',target=10.),
 'constrained':dict(method='minimize',variables=[dict(parameter_ref='__SPAN__',lower=4.,upper=6.),dict(parameter_ref='__CHORD__',lower=.8,upper=1.5)],metric='TotalArea',constraints=[dict(metric='TotalArea',lower=10.),dict(metric='TotalSpan',lower=9.)],tolerance=.001),
 'static_margin':dict(method='grid',variables=[dict(parameter_ref='__SWEEP__',lower=0.,upper=10.,points=3)],metric='static_margin',wake_iterations=80,settings={'RefFlag':0,'Sref':8.,'bref':8.,'cref':1.,'Vinf':30.,'Rho':1.225,'MachStart':.088159}),
}
json.dump({k:study_code(StudyInput(**base,**v)) for k,v in cases.items()},open(sys.argv[1] if len(sys.argv)>1 else '/tmp/webvsp-objective-scripts.json','w'))
