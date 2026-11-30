"""Generate trusted study scripts for the disposable browser regression runner.

Run from agent/backend: uv run python ../evals/native_study_scripts.py /tmp/study-scripts.json
"""
import json
import sys
from pathlib import Path
from app.agent3.design.study_tool import StudyInput, TrimInput, study_code

scripts={
    'trim':study_code(TrimInput(snapshot_ref='test',control_group_index=0,required_cl=.25,
        alpha_bounds_deg=[-5.,15.],deflection_bounds_deg=[-25.,25.],wake_iterations=30)),
    'study':study_code(StudyInput(snapshot_ref='test',method='grid',variables=[dict(parameter_ref='__PARM__',lower=0,upper=10,points=3)],metric='cl',alpha_deg=2,wake_iterations=30)),
}
Path(sys.argv[1]).write_text(json.dumps(scripts))
