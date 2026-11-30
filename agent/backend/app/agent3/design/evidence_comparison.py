"""Compare project-owned receipts only at attributable common conditions."""
from __future__ import annotations

import hashlib
import json
import math

from app.agent3.engineering_tools import ScopeError
from app.agent3.sweep_comparison import compare_sweeps


def _load(owner, ref, snapshot):
    item = owner.state.database.get_artifact(ref)
    if item is None or item.project_id != owner.project_id or item.type not in {
        'native_analysis_json', 'mission_analysis_json',
    }:
        raise ScopeError('INVALID_EVIDENCE', 'Choose an engineering receipt in this project.', 'Pass the evidence artifact_ref returned by the analysis.')
    raw = owner.state.artifacts.read_bytes(item.content_hash)
    if len(raw) != item.size_bytes or hashlib.sha256(raw).hexdigest() != item.content_hash:
        raise ValueError('Engineering receipt size/hash differs')
    record = json.loads(raw)
    if item.type == 'native_analysis_json':
        if (record.get('snapshot_sha256') != snapshot.content_hash
                or item.metadata.get('snapshot_sha256') != snapshot.content_hash
                or record.get('analysis') != item.metadata.get('analysis')):
            raise ValueError('Native receipt belongs to a different snapshot or analysis')
        source = owner.project_snapshot(item.metadata['source_ref'])
        if source.content_hash != snapshot.content_hash:
            raise ValueError('Native receipt source differs')
    else:
        bindings = record.get('native_coupling') or []
        if not bindings or bindings != item.metadata.get('native_coupling'):
            raise ValueError('Mission comparison needs recorded native coupling')
        from .multidisciplinary import read_evidence
        for binding in bindings:
            if binding.get('snapshot_sha256') != snapshot.content_hash or not binding.get('artifacts'):
                raise ValueError('Mission coupling belongs to a different snapshot')
            for ref in binding['artifacts']:
                native = owner.project_artifact(ref, 'native_analysis_json')
                receipt = read_evidence(owner, ref, native.metadata['analysis'])
                if receipt['snapshot_sha256'] != snapshot.content_hash:
                    raise ValueError('Mission native evidence snapshot differs')
    return item, record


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
    for axis, value in zip('xyz', mass.get('cg') or []):
        values['cg_' + axis] = value
    values.update(mass.get('inertia_kg_length2') or {})
    return values


def _sweep(record):
    data = record.get('data') or {}
    return {'inputs': {'solver_build': record.get('solver_build')},
            'reference': data.get('reference'), 'sweep_inputs': data.get('sweepInputs'),
            'solver': data.get('solver'), 'cases': [
                {**row, 'alpha': row.get('alpha_deg'), 'beta': row.get('beta_deg'),
                 'converged': not row.get('invalid') and _numeric(row.get('log10_max_residual'))
                 and row['log10_max_residual'] <= -2}
                for row in data.get('cases', [])]}


def _stability(record):
    data = record.get('data') or {}
    rows = data.get('stability') or []
    histories = data.get('convergence') or []
    if len(rows) != 1 or len(histories) < 7 or any(
        not _numeric(row.get('max_log10_residual')) or row['max_log10_residual'] > -2 for row in histories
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


def compare_evidence(owner, first, second, args):
    left_item, a = _load(owner, args.evidence_a, first)
    right_item, b = _load(owner, args.evidence_b, second)
    kind = a.get('analysis') if left_item.type == 'native_analysis_json' else 'mission'
    other_kind = b.get('analysis') if right_item.type == 'native_analysis_json' else 'mission'
    result = {'analysis': kind, 'sources': [
        {'artifact_ref': item.id, 'sha256': item.content_hash, 'snapshot_sha256': snapshot.content_hash}
        for item, snapshot in ((left_item, first), (right_item, second))],
        'comparable': False, 'metrics': None}

    def refused(note, values=None):
        return {**result, 'note': note, 'values': values}

    if kind != other_kind:
        return refused('Analysis types differ.')
    if kind != 'vspaero_sweep' and (args.alpha is not None or args.required_cl is not None):
        return refused('alpha/required_cl targets apply only to sweeps.')
    if kind == 'vspaero_sweep':
        if not all((r.get('data') or {}).get('cases') for r in (a, b)):
            return refused('Choose single-grid sweep receipts, not multi-grid wrappers.')
        metrics, note = compare_sweeps(_sweep(a), _sweep(b), alpha=args.alpha, lift_coefficient=args.required_cl)
        return {**result, 'comparable': metrics is not None, 'metrics': metrics, 'note': note}
    if kind == 'comp_mass':
        values = [_mass(r) for r in (a, b)]
        contexts = [{key: value for key, value in r.get('effective_inputs', {}).items() if key != 'reference_area'} for r in (a, b)]
        mass_contexts = [{key: (r.get('data') or {}).get(key) for key in ('length_unit', 'density_assumptions')} for r in (a, b)]
        approximations = [((r.get('data') or {}).get('mass_properties') or {}).get('approximation') for r in (a, b)]
        if not contexts[0] or contexts[0] != contexts[1] or mass_contexts[0] != mass_contexts[1] or approximations[0] != approximations[1]:
            return refused('Mass units, density assumptions, slicing or approximation differ.', values)
    elif kind == 'vspaero_stability':
        parsed = [_stability(r) for r in (a, b)]
        values = [row[0] for row in parsed]
        if any(value is None for value in values):
            return refused('Select one stability point with converged base and six perturbations.', values)
        if (not a.get('solver_build') or a['solver_build'] != b.get('solver_build')
                or parsed[0][1] != parsed[1][1] or a.get('effective_inputs') != b.get('effective_inputs')
                or not (a.get('data') or {}).get('solver', {}).get('setup')
                or a['data']['solver']['setup'] != (b.get('data') or {}).get('solver', {}).get('setup')):
            return refused('Stability solver build, flow, reference center or effective setup differs.', values)
    elif kind == 'mission':
        keys = ('mtow_kg', 'energy_wh', 'fuel_burn_kg', 'battery_mass_kg', 'empty_mass_kg')
        values = [{key: r.get(key) for key in keys} for r in (a, b)]
        contexts = []
        for record in (a, b):
            context = json.loads(json.dumps(record.get('inputs') or {}))
            bound = {entry['segment']: entry for entry in record['native_coupling']}
            for segment in context.get('segments', []):
                segment.pop('source', None)
                if segment.get('name') in bound:
                    segment.pop('polar', None)
                    segment['native_method'] = bound[segment['name']].get('method')
            contexts.append(context)
        if not contexts[0] or contexts[0] != contexts[1]:
            return refused('Mission requirements, installed mass or propulsion assumptions differ.', values)
        if any(r.get('status') != 'closed' or r.get('converged') is not True for r in (a, b)):
            return refused('Both missions must be closed and propulsion-feasible.', values)
    else:
        return refused('This analysis has no maintained comparison adapter.')
    metrics = _delta(*values)
    return {**result, 'comparable': bool(metrics), 'metrics': metrics or None,
            'note': 'Same-condition receipt deltas; this does not establish overall aircraft superiority.'}
