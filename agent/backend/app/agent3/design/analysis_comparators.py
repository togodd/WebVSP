"""Compare project-owned receipts only at attributable common conditions."""
from __future__ import annotations

import math

from app.agent3.convergence import standard_convergence
from app.agent3.sweep_comparison import compare_sweeps, matching_manual_reference


def _numeric(value):
    return type(value) in (float, int) and math.isfinite(value)


def _delta(a, b):
    return {key: {'a': value, 'b': b[key], 'delta': b[key] - value}
            for key, value in a.items() if _numeric(value) and _numeric(b.get(key))}


def _mass(record):
    data = record.get('data') or {}
    values = dict(data.get('totals') or {})
    mass = data.get('mass_properties') or {}
    values['mass_kg'] = mass.get('mass_kg')
    for axis, value in zip('xyz', mass.get('cg') or [], strict=False):
        values['cg_' + axis] = value
    values.update(mass.get('inertia_kg_length2') or {})
    return values


def _sweep(record):
    data = record.get('data') or {}
    return {'inputs': {'solver_build': record.get('solver_build')},
            'reference': data.get('reference'), 'sweep_inputs': data.get('sweepInputs'),
            'solver': data.get('solver'), 'source': record.get('source'), 'cases': [
                {**row, 'alpha': row.get('alpha_deg'), 'beta': row.get('beta_deg'),
                 'residual': row.get('log10_max_residual'),
                 'converged': not row.get('invalid') and standard_convergence(row.get('log10_max_residual'))}
                for row in data.get('cases', [])]}


def _stability(record):
    data = record.get('data') or {}
    rows = data.get('stability') or []
    histories = data.get('convergence') or []
    if len(rows) != 1 or len(histories) < 7 or any(
        not standard_convergence(row.get('max_log10_residual')) for row in histories
    ):
        return None, None
    fields = rows[0].get('fields') or {}
    scalar = {key: value[0] for key, value in fields.items()
              if isinstance(value, list) and len(value) == 1 and _numeric(value[0])}
    required = {'FC_AoA_', 'FC_Beta_', 'FC_Mach_', 'FC_Sref_', 'FC_Bref_', 'FC_Cref_', 'FC_Xcg_', 'FC_Ycg_', 'FC_Zcg_'}
    if not required <= scalar.keys() or any(scalar[key] <= 0 for key in ('FC_Sref_', 'FC_Bref_', 'FC_Cref_')):
        return None, None
    context = {key: value for key, value in scalar.items() if key.startswith('FC_')}
    return {key: value for key, value in scalar.items() if not key.startswith('FC_')}, context


_refused = lambda note, values=None: {"comparable": False, "metrics": None, "note": note, "values": values}

def sweep_comparison(a, b, args):
    if not all((r.get('data') or {}).get('cases') for r in (a, b)):
        return _refused('Choose single-grid sweep receipts, not multi-grid wrappers.')
    metrics, note = compare_sweeps(_sweep(a), _sweep(b), alpha=args.alpha, lift_coefficient=args.required_cl)
    return {'comparable': metrics is not None, 'metrics': metrics, 'note': note}

def mass_comparison(a, b, args):
    values = [_mass(r) for r in (a, b)]
    contexts = [{key: value for key, value in r.get('effective_inputs', {}).items() if key != 'reference_area'} for r in (a, b)]
    mass_contexts = [{key: (r.get('data') or {}).get(key) for key in ('length_unit', 'density_assumptions')} for r in (a, b)]
    approximations = [((r.get('data') or {}).get('mass_properties') or {}).get('approximation') for r in (a, b)]
    if not contexts[0] or contexts[0] != contexts[1] or mass_contexts[0] != mass_contexts[1] or approximations[0] != approximations[1]:
        return _refused('Mass units, density assumptions, slicing or approximation differ.', values)
    metrics = _delta(*values)
    return { 'comparable': bool(metrics), 'metrics': metrics or None,
            'note': 'Same-condition receipt deltas; this does not establish overall aircraft superiority.'}


def stability_comparison(a, b, args):
    parsed = [_stability(r) for r in (a, b)]
    values = [row[0] for row in parsed]
    if any(value is None for value in values):
        return _refused('Select one stability point with converged base and six perturbations.', values)
    effective = [r.get('effective_inputs') for r in (a, b)]
    if parsed[0][1] == parsed[1][1] and all(isinstance(inputs, dict) for inputs in effective):
        sweeps = [inputs.get('sweep', inputs) for inputs in effective]
        if all(isinstance(sweep, dict) for sweep in sweeps) and matching_manual_reference(*sweeps):
            normalized = [
                {key: value for key, value in sweep.items() if key not in {'WingID', 'RefGeomID'}}
                for sweep in sweeps
            ]
            effective = [
                {**inputs, 'sweep': sweep} if 'sweep' in inputs else sweep
                for inputs, sweep in zip(effective, normalized, strict=False)
            ]
    if (not a.get('solver_build') or a['solver_build'] != b.get('solver_build')
            or parsed[0][1] != parsed[1][1] or not effective[0] or effective[0] != effective[1]
            or not (a.get('data') or {}).get('solver', {}).get('setup')
            or a['data']['solver']['setup'] != (b.get('data') or {}).get('solver', {}).get('setup')):
        return _refused('Stability solver build, flow, reference center or effective setup differs.', values)
    metrics = _delta(*values)
    return { 'comparable': bool(metrics), 'metrics': metrics or None,
            'note': 'Same-condition receipt deltas; this does not establish overall aircraft superiority.'}
