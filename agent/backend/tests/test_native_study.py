"""Exercise generated study numerics, including ndarray aliasing and native sets."""
import ast
import math
from pathlib import Path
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
    scope = {'np': np, 'cfg': args.model_dump(), 'evaluate': evaluate, 'samples': samples,
             'source_path': '/work/study-source.vsp3'}
    exec(body, scope)
    report = scope['report']
    assert report['converged'] is True
    assert max(abs(v) for v in report['residuals'].values()) <= args.tolerance
    assert report['alpha_deg'] == pytest.approx(10 / 3)
    assert report['deflection_deg'] == pytest.approx(20 / 3)
    assert samples[0]['x'] == [initial, 0.]
    assert scope['source_path'] == '/work/study-source.vsp3'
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


def test_complete_generated_trim_keeps_source_path_through_geometry_rebuilds(tmp_path, monkeypatch, capsys):
    """Native API double exercises the full template, not a replacement solver."""
    import sys
    parms = {'GeomSet': -1, 'ThinGeomSet': 3, 'ActiveFlag': 1}
    inputs = {}
    opened = []
    def read_file(path):
        opened.append(path)
        assert Path(path).read_bytes() == b'frozen model'
    def set_parm(key, value):
        parms[key] = value
        return value
    fields = {'FC_Mach_': 'MachStart', 'FC_Beta_': 'BetaStart', 'FC_Vinf_': 'Vinf',
              'FC_Rho_': 'Rho', 'FC_Xcg_': 'Xcg', 'FC_Ycg_': 'Ycg', 'FC_Zcg_': 'Zcg',
              'FC_Sref_': 'Sref', 'FC_Bref_': 'bref', 'FC_Cref_': 'cref'}
    def result(_rid, field):
        alpha = inputs['VSPAEROSweep']['AlphaStart']
        delta = parms['DeflectionAngle']
        values = {'FC_AoA_': alpha, 'log10( MaxResidual )': -3,
                  'CLtot': .1 * alpha + .01 * delta, 'CDtot': .02,
                  'CMytot': -.02 * alpha + .01 * delta, 'L/D': 20}
        return [values[field] if field in values else inputs['VSPAEROSweep'].get(fields[field], 1.)]
    native = SimpleNamespace(
        WriteVSPFile=lambda path, _: Path(path).write_bytes(b'frozen model'),
        ReadVSPFile=read_file, ClearVSPModel=lambda: None, FindGeoms=lambda: [],
        GetControlSurfaceGroupIDVec=lambda: ['control'], FindContainerParmIDs=lambda _: ['DeflectionAngle', 'ActiveFlag'],
        GetParmName=lambda p: p, GetParmVal=lambda p: parms[p], SetParmValUpdate=set_parm,
        FindContainer=lambda *a: 'settings', FindParm=lambda c, name, group: name,
        GetParmLowerLimit=lambda _: -100., GetParmUpperLimit=lambda _: 100000.,
        SetAnalysisInputDefaults=lambda a: inputs.update({a: {}}), GetAnalysisInputType=lambda *a: 2,
        SetDoubleAnalysisInput=lambda a, key, v: inputs[a].update({key: v[0]}),
        ExecAnalysis=lambda _: 'root', GetStringResults=lambda *a: ['history'],
        GetResultsName=lambda _: 'VSPAERO_History', GetDoubleResults=result,
    )
    monkeypatch.setitem(sys.modules, 'openvsp', native)
    # Trim uses NumPy's Newton updates; scipy.optimize is imported for the
    # separate study branch and is provided by Pyodide in the real worker.
    monkeypatch.setitem(sys.modules, 'scipy', SimpleNamespace(optimize=None))
    code = study_code(trim()).replace('/work/', str(tmp_path) + '/')
    exec(code, {})
    assert len(opened) >= 3
    assert all(isinstance(path, str) for path in opened)
    assert '"converged": true' in capsys.readouterr().out
    assert inputs['VSPAEROSweep']['ThinGeomSet'] == 3
