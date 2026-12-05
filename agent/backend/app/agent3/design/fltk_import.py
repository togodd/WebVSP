"""Import native steady VSPAERO workspace outputs without starting a solver."""
from __future__ import annotations

import hashlib
import math
from pathlib import PurePosixPath
from xml.etree import ElementTree

from pydantic import Field

from app.agent3.engineering.contracts import ScopeError, Strict
from app.agent3.convergence import standard_convergence

_REFERENCE = dict(zip(('Sref', 'Bref', 'Cref', 'X_cg', 'Y_cg', 'Z_cg'),
                      ('sref', 'bref', 'cref', 'xcg', 'ycg', 'zcg')))
_FLOW = {'Mach': 'mach', 'Beta': 'beta_deg', 'AoA': 'alpha_deg', 'ReCref': 'reynolds'}
_COEFFICIENTS = {'CLtot': 'cl', 'CDtot': 'cd', 'CMytot': 'cmy'}
_LIMITS = {'mach': (0, 5), 'beta_deg': (-180, 180), 'alpha_deg': (-180, 180), 'reynolds': (1, 1e12)}


class WorkspaceSweepFiles(Strict):
    setup: str = Field(min_length=1, max_length=8 * 1024**2)
    polar: str = Field(min_length=1, max_length=8 * 1024**2)
    history: str | None = Field(default=None, max_length=8 * 1024**2)
    source_ref: str
    snapshot_sha256: str = Field(pattern=r'^[0-9a-f]{64}$')
    solver_build: str | None = Field(pattern=r'^[0-9a-f]{64}$')
    hashes: dict[str, str | None]


def _number(value):
    number = float(value)
    if not math.isfinite(number):
        raise ValueError('Non-finite field in the steady VSPAERO output.')
    return number


def _near(a, b):
    return math.isclose(a, b, rel_tol=1e-6, abs_tol=1e-6)


def _setup(text):
    wanted = {*_REFERENCE, *_FLOW, 'Vinf', 'Rho', 'WakeIters'}
    result = {}
    for line in text.splitlines():
        name, separator, value = line.partition('=')
        key = name.strip()
        if not separator or key not in wanted:
            continue
        if key in result:
            raise ValueError('Duplicate solver setup setting: ' + key)
        result[key] = [_number(item) for item in value.split(',')]
    if result.keys() != wanted:
        raise ValueError('Missing setup settings: ' + ', '.join(sorted(wanted - result.keys())))
    if any(len(result[name]) != 1 for name in wanted - _FLOW.keys()):
        raise ValueError('Reference values and wake settings must be scalar.')
    if any(result[name][0] <= 0 for name in ('Sref', 'Bref', 'Cref', 'Vinf', 'Rho')):
        raise ValueError('Reference lengths, area, speed and density must be positive.')
    if math.prod(len(result[key]) for key in _FLOW) > 41:
        raise ValueError('Import supports at most 41 steady flight cases.')
    return result


def _table(text, required):
    header = None
    rows = []
    for line in text.splitlines():
        cells = line.replace('Max Residual', 'Max_Residual').replace('L2 Residual', 'L2_Residual').split()
        if not cells:
            continue
        if required <= set(cells):
            if header is not None or len(set(cells)) != len(cells):
                raise ValueError('Ambiguous native VSPAERO table header.')
            header = cells
        elif header:
            if len(cells) != len(header):
                raise ValueError('Native VSPAERO table is incomplete.')
            rows.append({key: _number(cells[header.index(key)]) for key in required})
    if not rows:
        raise ValueError('Native VSPAERO table is missing or empty.')
    return rows


def _history(text, reference):
    tables = []
    for item in text.split('*' * 40):
        if 'Max Residual' not in item:
            continue
        headings = {}
        for line in item.splitlines():
            cells = line.split()
            if len(cells) >= 2 and cells[0] in {'Sref_', 'Bref_', 'Cref_', 'Xcg_', 'Ycg_', 'Zcg_'}:
                headings[cells[0].lower().rstrip('_')] = _number(cells[1])
        if any(key not in headings or not _near(value, headings[key]) for key, value in reference.items()):
            raise ValueError('History references or moment center do not match the solver setup.')
        rows = _table(item, {'Iter', 'Mach', 'AoA', 'Beta', 'Max_Residual', 'L2_Residual', *_COEFFICIENTS})
        if [row['Iter'] for row in rows] != list(range(1, len(rows) + 1)):
            raise ValueError('The VSPAERO wake iteration history is incomplete.')
        tables.append(rows[-1])
    if not tables:
        raise ValueError('No supported VSPAERO steady wake history was found.')
    return tables


def _selectors(model):
    root = ElementTree.fromstring(model)
    settings = root.find('./VSPAEROSettings/ParmContainer/VSPAERO')
    if root.tag != 'Vsp_Geometry' or settings is None:
        raise ValueError('The frozen model has no native VSPAERO settings.')
    selectors = {}
    for key in ('GeomSet', 'ThinGeomSet', 'RefFlag'):
        parameter = settings.find(key)
        if parameter is None or (value := _number(parameter.get('Value'))) != int(value):
            raise ValueError('Missing or invalid frozen native setting: ' + key)
        selectors[key] = int(value)
    return selectors


def parse_workspace_sweep(files, model):
    settings = _setup(files.setup)
    reference = {field: settings[key][0] for key, field in _REFERENCE.items()}
    history = _history(files.history, reference) if files.history is not None else None
    rows = _table(files.polar, {'Mach', 'AoA', 'Beta', 'Re/1e6', *_COEFFICIENTS})
    if len(rows) != math.prod(len(settings[name]) for name in _FLOW):
        raise ValueError('The polar does not cover exactly the configured flight grid.')
    cases = []
    seen = set()
    used_history = set()
    for row in rows:
        values = {field: row[key if key != 'ReCref' else 'Re/1e6'] * (1e6 if key == 'ReCref' else 1)
                  for key, field in _FLOW.items()}
        for key, field in _FLOW.items():
            value = values[field]
            lo, hi = _LIMITS[field]
            if not lo <= value <= hi or not any(_near(value, expected) for expected in settings[key]):
                raise ValueError('Polar flight case is outside the recorded setup: ' + key)
        identity = tuple(values.values())
        if identity in seen or row['CDtot'] <= 0:
            raise ValueError('Repeated flight condition or nonpositive total drag.')
        seen.add(identity)
        case = {**values, **{key: row[name] for name, key in _COEFFICIENTS.items()},
                'ld': row['CLtot'] / row['CDtot'], 'log10_max_residual': None, 'converged': False}
        if history is not None:
            if len(settings['ReCref']) != 1:
                raise ValueError('Residual attribution for imported multi-Reynolds polars is unsupported.')
            matches = [(index, item) for index, item in enumerate(history) if all(
                _near(item[field], row[field]) for field in ('Mach', 'AoA', 'Beta')
            )]
            if len(matches) != 1 or any(not _near(matches[0][1][field], row[field]) for field in _COEFFICIENTS):
                raise ValueError('The polar coefficients and final native history do not match.')
            index, final = matches[0]
            used_history.add(index)
            case.update(log10_max_residual=final['Max_Residual'], log10_l2_residual=final['L2_Residual'],
                        wake_iteration=int(final['Iter']), converged=standard_convergence(final['Max_Residual']))
        cases.append(case)
    if history is not None and len(used_history) != len(history):
        raise ValueError('The native history contains unrequested flight cases.')
    selectors = _selectors(model)
    return {
        'reference': reference, 'cases': cases, 'sweepInputs': selectors,
        'solver': {'setup': files.setup},
        'configuration': {'source': 'fltk_workspace_import', 'path': files.source_ref, 'hashes': files.hashes},
    }


def import_workspace_sweep(tools, source, polar_path):
    files = tools.browser('fltk_files', {'polar_path': polar_path, 'snapshot_sha256': source.content_hash},
                          WorkspaceSweepFiles)
    if tools.runtime.current_cancel() and tools.runtime.current_cancel().is_set():
        from app.compute.host import Cancelled
        raise Cancelled('Stopped before importing the workspace sweep')
    try:
        if files.snapshot_sha256 != source.content_hash:
            raise ValueError('The workspace case is bound to a different model.')
        for key in ('setup', 'polar', 'history'):
            contents = getattr(files, key)
            actual = hashlib.sha256(contents.encode()).hexdigest() if contents is not None else None
            if files.hashes.get(key) != actual:
                raise ValueError('Workspace file bytes differ from the browser hash: ' + key)
        model = tools.state.artifacts.read_bytes(source.content_hash)
        data = parse_workspace_sweep(files, model)
    except (ValueError, TypeError, ElementTree.ParseError) as error:
        raise ScopeError('INVALID_FLTK_SWEEP', str(error), 'Choose the matching .vsp3, .vspaero, .polar and .history.') from error
    evidence = {
        'analysis': 'vspaero_sweep', 'native_analysis': 'VSPAEROSweep', 'data': data,
        'snapshot_sha256': source.content_hash, 'source': 'fltk_workspace_import',
        'solver_launches': 0, 'solver_build': files.solver_build,
        'effective_inputs': {'sweep': data['sweepInputs']}, 'results': None, 'warnings': [],
    }
    if files.history is None:
        evidence['warnings'].append('No native .history was supplied. Residuals and convergence are unavailable.')
    if files.solver_build is None:
        evidence['warnings'].append('Solver build provenance is unavailable. This evidence cannot establish comparability.')
    stem = PurePosixPath(files.source_ref).stem
    products = {stem + suffix: content.encode() for suffix, content in
                (('.vspaero', files.setup), ('.polar', files.polar), ('.history', files.history)) if content is not None}
    return evidence, products
