"""Exercise generated study numerics, including ndarray aliasing and native sets."""
import ast
import math
from types import SimpleNamespace

import numpy as np
import pytest

from app.agent3.design.study_tool import TrimInput, _NATIVE, study_code, study_scope_error


def trim(**kwargs):
    return TrimInput(snapshot_ref='source', control_group_index=0, required_cl=.4,
                     alpha_bounds_deg=[-4, 12], deflection_bounds_deg=[-25, 25], **kwargs)


@pytest.mark.parametrize('initial', [2., 12.])
def test_generated_trim_converges_without_mutating_difference_origin(initial):
    args = trim(initial_alpha_deg=initial)
    samples = []
    def evaluate(x, _trim):
        alpha, delta = x
        row = {'x': list(x), 'cl': .1 * alpha + .01 * delta,
               'cmy': -.02 * alpha + .01 * delta}
        samples.append(row)
        return row
    code = study_code(args)
    body = code[code.index('trim_bounds='):code.index("import pathlib\npathlib.Path('/work/study-selected")]
    scope = {'np': np, 'cfg': args.model_dump(), 'evaluate': evaluate, 'samples': samples}
    exec(body, scope)
    report = scope['report']
    assert report['converged'] is True
    assert max(abs(v) for v in report['residuals'].values()) <= args.tolerance
    assert report['alpha_deg'] == pytest.approx(10 / 3)
    assert report['deflection_deg'] == pytest.approx(20 / 3)
    assert samples[0]['x'] == [initial, 0.]
    assert len(samples) <= args.max_evaluations


@pytest.mark.parametrize('overrides,expected', [({}, {'GeomSet': -1, 'ThinGeomSet': 5}),
    ({'thin_geom_set': 7}, {'GeomSet': -1, 'ThinGeomSet': 7}),
    ({'geom_set': 4, 'thin_geom_set': 8}, {'GeomSet': 4, 'ThinGeomSet': 8})])
def test_frozen_geometry_sets_are_inherited_unless_explicit(overrides, expected):
    node = next(n for n in ast.parse(_NATIVE).body if isinstance(n, ast.FunctionDef) and n.name == 'resolved_geometry_sets')
    native = SimpleNamespace(FindParm=lambda c, n, g: n,
                             GetParmVal=lambda n: {'GeomSet': -1, 'ThinGeomSet': 5}[n])
    scope = {'cfg': trim(**overrides).model_dump(exclude_none=True), 'math': math, 'vsp': native}
    exec(compile(ast.Module(body=[node], type_ignores=[]), '<geometry_sets>', 'exec'), scope)
    assert scope['resolved_geometry_sets']('settings') == expected
    assert trim().wake_iterations == 8


def test_explicit_duplicate_geometry_sets_are_rejected():
    with pytest.raises(ValueError, match='must differ'):
        trim(geom_set=-1, thin_geom_set=-1)


def test_study_error_has_one_separator():
    error = study_scope_error(ValueError('TRIM_NOT_CONVERGED: no authority'))
    assert error is not None
    assert 'TRIM_NOT_CONVERGED: no authority' in str(error)
    assert ': :' not in str(error)
