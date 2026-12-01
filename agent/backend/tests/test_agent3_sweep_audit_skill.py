from pathlib import Path
from runpy import run_path


_audit = run_path(str(Path(__file__).resolve().parents[2] / 'skills/aerodynamics-analysis/scripts/audit.py'))['audit']


def test_only_complete_converged_evidence_can_pass_the_audit():
    reference = {'sref': 1}
    assert _audit({'metrics': {'recorded_reference': reference}, 'cases': [{'recorded_converged': True}]})['verdict'] == 'unusable'
    rows = [{'cl': .3, 'cd': .02, 'recorded_converged': True}, {'cl': .5, 'cd': .03, 'recorded_converged': True}]
    assert _audit({'reference': reference, 'required_cl': .4, 'cases': rows})['verdict'] == 'usable'
    assert _audit({'reference': reference, 'cases': [rows[0], {**rows[1], 'cd': -.01}]})['verdict'] == 'unusable'
    assert _audit({'reference': reference, 'cases': [rows[0], {**rows[1], 'recorded_converged': 'yes'}]})['verdict'] == 'needs_resweep'
