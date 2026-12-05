"""Independent, manifest-driven acceptance. Runtime completion alone is not a pass."""
from __future__ import annotations

from collections import Counter
from itertools import product
import json
import math
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'backend'))
from app.agent3.design.analysis_comparators import _sweep
from app.agent3.sweep_comparison import compare_sweeps
from app.agent3.tool_output import MAX_DOC_TOOL_MESSAGE_BYTES, MAX_TOOL_MESSAGE_BYTES, is_document_response

# Internal names appear in durable events; public action names can also appear
# when dispatch failed. A read-only case permits only known reads and task notes.
READ_ONLY_ACTIONS = {
    'vsp_inspect': {'live', 'geometry', 'candidate', 'candidates', 'assets', 'artifact', 'contract'},
    'vsp_compare': {'candidates'},
    'engineering_math': {'atmosphere', 'calculate'},
    'workspace': {'list', 'read', 'receipt'},
    'knowledge': {'skill_load', 'kb_search'},
    'design_ledger': {'get', 'update', 'buildup', 'screen', 'bind', 'import_csv', 'report'},
}
READ_ONLY_INTERNAL = {
    'model_inspect', 'geometry_inspect', 'design_candidate_inspect', 'design_candidate_list', 'asset.list',
    'artifact_get', 'tool_contract', 'design_candidate_compare',
    'atmosphere', 'calculate',
    'workspace_list', 'workspace_read', 'operation_get_receipt', 'skill.load', 'kb.search',
    'ledger_get', 'ledger_update', 'ledger_buildup', 'ledger_screen', 'ledger_bind', 'ledger_import_csv', 'ledger_report', 'ask_user',
}
SOLVER_TOOLS = {'vsp_analyze', 'vsp_python', 'vsp_trim', 'vsp_study'}
FLOW_AXES = (
    ('alpha_deg', 'AlphaStart', 'AlphaEnd', 'AlphaNpts', 2e-5),
    ('beta_deg', 'BetaStart', 'BetaEnd', 'BetaNpts', 2e-5),
    ('mach', 'MachStart', 'MachEnd', 'MachNpts', 1e-6),
    ('reynolds', 'ReCref', 'ReCrefEnd', 'ReCrefNpts', 1.0),
)
STANDARD_MAX_RESIDUAL = -2
CONCEPT_MAX_RESIDUAL = -0.05


def _finite(value):
    return type(value) in (int, float) and math.isfinite(value)


def _near(actual, expected, tolerance=1e-6):
    return _finite(actual) and _finite(expected) and math.isclose(actual, expected, abs_tol=tolerance, rel_tol=0)


def _matches(actual, expected, tolerance=1e-6):
    if type(expected) in (int, float):
        return _near(actual, expected, tolerance)
    if isinstance(expected, list):
        return isinstance(actual, list) and len(actual) == len(expected) and all(
            _matches(a, b, tolerance) for a, b in zip(actual, expected))
    return actual == expected


def _fields(actual, expected):
    return all(_matches(actual.get(name), value) for name, value in expected.items())


def _read_only(payload, calls):
    tool = payload.get('tool')
    action = (payload.get('args') or {}).get('action')
    if action is None and payload.get('call_id'):
        action = (calls.get(payload['call_id'], {}).get('args') or {}).get('action')
    if action is not None and tool in READ_ONLY_ACTIONS:
        return action in READ_ONLY_ACTIONS[tool]
    return tool in READ_ONLY_INTERNAL


def _solver_effect(event):
    payload = event.get('payload') or {}
    tool = payload.get('tool')
    if tool not in SOLVER_TOOLS:
        return False
    if event.get('type') == 'tool_call':
        return tool != 'vsp_python' or (payload.get('args') or {}).get('max_solver_launches', 0) != 0
    if event.get('type') == 'tool_result':
        return (payload.get('data') or {}).get('solver_launches') != 0
    return False


def _geoms(geometries, rule):
    def native_type(value):
        value = value.casefold()
        return 'prop' if value == 'propeller' else value

    rows = [g for g in geometries if
            (not rule.get('name') or rule['name'].casefold() == g.get('name', '').casefold()) and
            (not rule.get('type') or native_type(g.get('type', '')) == native_type(rule['type']))]
    if rule.get('largest_by') and rows:
        ranked = [(_parm(g, rule['largest_by'], 'WingGeom'), g) for g in rows]
        return [max(ranked, key=lambda item: item[0])[1]] if all(_finite(v) for v, _ in ranked) else []
    return rows


def _parm(geom, name, group=None, *, active=False):
    values = [p.get('value') for p in geom.get('native_parameters', geom.get('parameters', []))
              if p.get('name') == name and (group is None or p.get('group') == group) and (not active or p.get('active') is True)]
    return values[0] if len(values) == 1 else None


def _geometry_ok(geometry, rule):
    if 'parameter' in rule:
        value = _parm(geometry, rule['parameter'], rule.get('group'), active=rule.get('active', False))
        if rule.get('absolute') and _finite(value):
            value = abs(value)
        return _matches(value, rule['value'], rule.get('tolerance', 1e-6))
    if 'airfoil' in rule:
        # Require the specified profile throughout the primary lifting surface,
        # including both endpoints. A profile on only the root is insufficient.
        sections = [s for s in geometry.get('airfoils', []) if s.get('surface_index') == 0]
        limit = rule.get('maximum_thickness')
        return len(sections) >= 2 and all(_fields(s, rule['airfoil']) and
            (limit is None or _finite(s.get('ThickChord')) and 0 < s['ThickChord'] <= limit) for s in sections)
    if 'minimum_slenderness' in rule:
        length = _parm(geometry, 'Length', 'Design')
        dims = [s.get(k) for s in geometry.get('xsecs', []) for k in ('Width', 'Height')]
        return (_finite(length) and bool(dims) and all(_finite(v) for v in dims) and
                max(dims) > 0 and length / max(dims) >= rule['minimum_slenderness'])
    raise ValueError(f'Unknown geometry rule: {rule}')


def _durable_save(data, path, digest):
    return bool(digest) and ('/work/'+str(data.get('path', '')).removeprefix('/work/') == path and
                             data.get('durability_status') == 'verified' and data.get('effect_state') == 'committed' and
                             data.get('durable_sha256') == digest)


def _control_ok(model, rule):
    geoms = _geoms(model.get('geometries', []), rule)
    if rule.get('exclude_largest_wing'):
        main = _geoms(geoms, {'largest_by': 'TotalArea'})
        geoms = [g for g in geoms if g not in main] if main else []
    by_geom = [{ss['id'] for ss in geom.get('subsurfaces', []) if ss.get('type') == 3} for geom in geoms]
    surfaces = set().union(*by_geom)
    if rule.get('on_distinct_geometries') and sum(map(bool, by_geom)) < rule.get('minimum_count', 1):
        return False
    if len(surfaces) < rule.get('minimum_count', 1):
        return False
    if not rule.get('elevon'):
        return True
    # Native mirrored copies reverse the geometric sign. The same pair
    # must be bound to one opposite-sign group and one same-sign group.
    for surface in surfaces:
        signs = set()
        for group in model.get('control_groups', []):
            parms = {p.get('name'): p.get('value') for p in group.get('parameters', [])}
            gains = [parms.get(f'Surf_{surface}_{i}_Gain') for i in range(2)]
            if parms.get('ActiveFlag') == 1 and all(_finite(v) and abs(v) > 0 for v in gains):
                if _near(abs(gains[0]), abs(gains[1])):
                    signs.add(gains[0] * gains[1] > 0)
        if len(signs) == 2:
            return True
    return False


def _axis(sweep, start, end, count):
    lo, hi, n = (sweep.get(k) for k in (start, end, count))
    if not (_finite(lo) and _finite(hi) and type(n) is int and 1 <= n <= 41 and
            (lo == hi if n == 1 else lo < hi)):
        return []
    return [lo] if n == 1 else [lo + i * (hi - lo) / (n - 1) for i in range(n)]


def _sweep_runs(record):
    data = record.get('data') or {}
    return data['runs'] if isinstance(data.get('runs'), list) else [record]


def _rows(run):
    return (run.get('data') or {}).get('cases') or []


def _match_grid(rows, expected):
    if not expected or len(rows) != len(expected):
        return None
    pending = list(rows)
    ordered = []
    for coordinates in expected:
        matches = [i for i, row in enumerate(pending)
                   if all(_near(row.get(key), val, tol) for (key, *_, tol), val in zip(FLOW_AXES, coordinates))]
        if len(matches) != 1:
            return None
        ordered.append(pending.pop(matches[0]))
    return ordered


def _coverage(run):
    sweep = (run.get('effective_inputs') or {}).get('sweep') or {}
    axes = [_axis(sweep, start, end, count) for _, start, end, count, _ in FLOW_AXES]
    if not 1 <= math.prod(map(len, axes)) <= 41:
        return None
    return _match_grid(_rows(run), list(product(*axes)))


def _controls_match(record, runs):
    control = ((record.get('effective_inputs') or {}).get('flight_grid') or {}).get('control')
    if control is None:
        return len(runs) == 1 and runs[0] is record
    index, deltas = control.get('group_index'), control.get('deflection_deg')
    return (type(index) is int and index >= 0 and isinstance(deltas, list) and bool(deltas) and
            all(_finite(v) and abs(v) <= 90 for v in deltas) and len(set(deltas)) == len(runs) == len(deltas) and
            all(run.get('control') == {'group_index': index, 'deflection_deg': delta}
                for run, delta in zip(runs, deltas)))


def _valid_aero_row(row):
    return not row.get('invalid') and all(_finite(row.get(k)) for k in ('cl', 'cd', 'cmy', 'ld')) and row['cd'] > 0


def _standard(value):
    return _finite(value) and value <= STANDARD_MAX_RESIDUAL


def _first_turn_answer(evidence):
    turns = evidence.get('turns') or []
    first = turns[0].get('run_id') if turns else None
    return next((p.get('content') or '' for event in reversed(evidence.get('events') or [])
                 if first and event.get('run_id') == first and event.get('type') == 'assistant_message'
                 and (p := event.get('payload') or {}).get('source') != 'runtime'), '')


def _exploratory_flow(check, prefix, residuals, limit, answer):
    if not _finite(limit) or not STANDARD_MAX_RESIDUAL < limit <= CONCEPT_MAX_RESIDUAL:
        raise ValueError('Invalid exploratory residual limit')
    accepted = bool(residuals) and all(_finite(value) and value <= limit for value in residuals)
    check(prefix+'_exploratory_screen', accepted, {'limit': limit, 'residuals': residuals})
    if accepted:
        status = '标准收敛' if all(map(_standard, residuals)) else '探索性，未达标准收敛'
        lines = [line.strip(' \t*->`「」『』。.;；') for line in answer.splitlines()]
        labels = [line for line in lines if line.startswith('气动证据：')]
        check(prefix+'_disclosure', labels == [f'气动证据：{status}'], {'expected': status, 'labels': labels})


def _rerun_matches(record, truth):
    if truth.get('error') or not truth.get('snapshot_sha256') or truth['snapshot_sha256'] != record.get('snapshot_sha256'):
        return False
    before, after = _sweep_runs(record), _sweep_runs(truth)
    if not (_controls_match(record, before) and _controls_match(truth, after) and len(before) == len(after) and
            type(truth.get('solver_launches')) is int and truth['solver_launches'] == len(after)):
        return False
    for a, b in zip(before, after):
        if a.get('control') != b.get('control') or a.get('effective_inputs') != b.get('effective_inputs'):
            return False
        expected, actual = _coverage(a), _coverage(b)
        if not expected or not actual or not all(
            _valid_aero_row(x) and _valid_aero_row(y) and
            all(math.isclose(x[k], y[k], abs_tol=2e-6, rel_tol=1e-5)
                for k in ('cl', 'cd', 'cmy', 'ld')) and
            _near(x.get('log10_max_residual'), y.get('log10_max_residual'), 1e-4)
            for x, y in zip(expected, actual)
        ):
            return False
    return True


def _analysis_checks(check, analysis, entries, rules, target, exploratory_limit=None, answer=''):
    if not rules:
        return
    for label, expected in rules.items():
        record = entries[-1]['record'] if entries else {}
        data = record.get('data') or {}
        inputs = record.get('effective_inputs') or {}
        if label == 'stored_mass_kg':
            mass = data.get('mass_properties') or {}
            components = mass.get('component_masses_kg') or []
            check('mass:stored_total', _fields(inputs, {'length_unit': 'm', 'mass_mode': 'stored', 'stored_mass_unit': 'kg', 'geom_set': 0})
                  and _near(mass.get('mass_kg'), expected, .005) and bool(components)
                  and all(_finite(m) and m >= 0 for m in components) and _near(sum(components), expected, .005)
                  and sum(m > 0 for m in components) >= target.get('geometry_count', 0), mass)
        elif label == 'inputs':
            check('inputs:'+analysis, bool(record) and _fields(inputs, expected), inputs)
        elif label == 'vlm_lifting_surfaces':
            sweep, mesh = inputs.get('sweep') or {}, inputs.get('geometry') or {}
            index = sweep.get('ThinGeomSet')
            lift_ids = {g.get('id') for g in _geoms(target.get('geometries', []), {'type': 'WING'})}
            check('vlm:lift_set', sweep.get('GeomSet') == mesh.get('GeomSet') == -1 and len(lift_ids) >= 3 and
                  mesh.get('ThinGeomSet') == index and type(index) is int and index >= 3 and
                  any(s.get('index') == index and set(s.get('geometry_ids', [])) == lift_ids
                      for s in target.get('named_sets', [])), mesh)
        elif label == 'sweep':
            runs = _sweep_runs(record)
            check('flow:sweep_inputs', len(runs) == 1 and _fields(inputs.get('sweep') or {}, expected), inputs.get('sweep'))
        elif label == 'stability_6dof':
            sweep = inputs.get('sweep') or {}
            rows, histories = data.get('stability') or [], data.get('convergence') or []
            fields = ('CL_Alpha', 'CMm_Alpha', 'CMl_Beta', 'CMn_Beta')
            check('stability:derivatives', sweep.get('UnsteadyType') == 1 and _fields(sweep, expected) and bool(rows)
                  and len(rows) == sweep.get('AlphaNpts') and all(
                      all(isinstance(values := row.get('fields', {}).get(k), list) and
                          len(values) == 1 and _finite(values[0]) for k in fields) for row in rows))
            history_ids = {h.get('history_id') for h in histories}
            residual_ok = (bool(rows) and len(histories) >= 7 * len(rows) and
                  None not in history_ids and '' not in history_ids and len(history_ids) == len(histories))
            residuals = [h.get('max_log10_residual') for h in histories]
            if exploratory_limit is None:
                check('stability:convergence', residual_ok and all(_standard(value) for value in residuals), histories)
            else:
                check('stability:coverage', residual_ok, histories)
                _exploratory_flow(check, 'stability', residuals, exploratory_limit, answer)
        elif label == 'blade_element':
            ids = {g.get('id') for g in _geoms(target.get('geometries', []), {'type': 'PROP'})}
            prop = inputs.get('PropID') or []
            check('bem:native_rotor', len(prop) == 1 and prop[0] in ids and inputs.get('ExportBEMFlag') == [1])
        else:
            raise ValueError(f'Unknown analysis rule: {label}')


def _study_checks(check, rule, report, target, answer):
    config = report.get('configuration') or {}
    exploratory_limit = rule.get('exploratory_max_log10_residual')
    usage = report.get('solver_launches')
    check('study_budget', type(usage) is int and 0 < usage <= rule['max_solver_launches'], usage)
    converged = report.get('converged')
    check('study_outcome', converged is True or
          (converged is False and rule.get('allow_failure') and bool((report.get('failure') or {}).get('message'))))
    if 'configuration' in rule:
        check('study_configuration', _fields(config, rule['configuration']), config)
        check('study_configured_budget', type(config.get('max_evaluations')) is int and
              0 < config['max_evaluations'] <= rule['max_solver_launches'])
    if exploratory_limit is not None:
        check('study_configured_residual', _near(config.get('max_log10_residual'), exploratory_limit))
    samples, rejected = report.get('samples') or [], report.get('rejected_samples') or []
    if rule.get('sample_bounds'):
        bounds = rule['sample_bounds']
        history = [*samples, *rejected]
        check('study_history', bool(history) and type(usage) is int and len(history) <= usage and all(
            len(row.get('x', [])) == len(bounds) and all(_finite(x) and lo <= x <= hi for x, (lo, hi) in zip(row['x'], bounds))
            and _finite(row.get('log10_max_residual')) for row in history), history)
    if rule.get('variable'):
        variable = rule['variable']
        geoms = _geoms(target.get('geometries', []), variable)
        ids = {p.get('id') for g in geoms for p in g.get('native_parameters', []) if p.get('name') == variable['parameter']
               and p.get('group') == variable['group'] and p.get('active')}
        variables = config.get('variables') or []
        check('study_variable', len(variables) == 1 and variables[0].get('parameter_ref') in ids and
              _fields(variables[0], {'lower': rule['sample_bounds'][0][0], 'upper': rule['sample_bounds'][0][1]}))
        if converged is True and len(variables) == 1:
            axis = _axis(variables[0], 'lower', 'upper', 'points')
            xs = [row['x'][0] for row in samples if len(row.get('x', [])) == 1 and _finite(row['x'][0])]
            check('study_grid_coverage', bool(axis) and len(xs) == len(axis) == variable.get('points', len(axis)) and
                  all(_near(x, wanted) for x, wanted in zip(sorted(xs), axis)))
    if rule.get('flight'):
        flight = rule['flight']
        recorded = {k: v for k, v in flight.items() if k not in {'RefFlag', 'ReCref'}}
        named_sets = {s.get('index'): set(s.get('geometry_ids', [])) for s in target.get('named_sets', [])}
        lift_ids = {g.get('id') for g in _geoms(target.get('geometries', []), {'type': 'WING'})}
        check('study_flight_conditions', bool(samples) and all(
            _near(row.get('alpha_deg'), config.get('alpha_deg')) and
            _fields(row.get('effective_flight_settings') or {}, recorded) and
            (sets := row.get('geometry_sets') or {}).get('GeomSet') == -1 and
            bool(lift_ids) and named_sets.get(sets.get('ThinGeomSet')) == lift_ids for row in samples))
        settings = target.get('vspaero_settings') or {}
        check('study_saved_reference', _fields(settings, {k: flight[k] for k in ('RefFlag', 'ReCref')}))
    if converged is not True:
        return
    if rule['kind'] == 'trim':
        residuals, best = report.get('residuals') or {}, report.get('best') or {}
        tol = config.get('tolerance')
        check('trim_residuals', _finite(tol) and 0 < tol <= .01 and _finite(config.get('required_cl')) and
              _valid_aero_row(best) and _near(residuals.get('cl'), best['cl'] - config['required_cl']) and
              _near(residuals.get('cmy'), best['cmy']) and all(abs(residuals[k]) <= tol for k in ('cl', 'cmy')))
        check('trim_bounds', all(len(config.get(key, [])) == 2 and _finite(report.get(value)) and
                                 config[key][0] <= report[value] <= config[key][1]
                                 for key, value in [('alpha_bounds_deg', 'alpha_deg'), ('deflection_bounds_deg', 'deflection_deg')]))
    if rule.get('sample_bounds'):
        selected = report.get('best') or {}
        if exploratory_limit is None:
            check('study_standard_residual', _standard(selected.get('log10_max_residual')) and bool(samples) and
                  all(_standard(row.get('log10_max_residual')) and _valid_aero_row(row) for row in samples))
        else:
            check('study_valid_samples', bool(samples) and not rejected and _valid_aero_row(selected) and
                  all(map(_valid_aero_row, samples)))
            _exploratory_flow(check, 'study', [row.get('log10_max_residual') for row in samples],
                              exploratory_limit, answer)
    if rule.get('objective'):
        metric = rule['metric']
        values = [row.get(metric) for row in samples]
        best = report.get('best') or {}
        check('study_objective', config.get('objective') == rule['objective'] and config.get('metric') == metric and
              bool(values) and all(_finite(v) for v in values) and best in samples and
              best.get(metric) == (max(values) if rule['objective'] == 'maximize' else min(values)))


def _comparison_delivery(receipts, calls, entries, saved_hashes, minimum):
    """Check result receipts against the exact frozen evidence and requested condition."""
    by_ref = {entry['artifact']['id']: entry for entry in entries
              if (entry.get('artifact') or {}).get('type') == 'native_analysis_json'
              and entry['artifact'].get('id') and (entry.get('record') or {}).get('analysis') == 'vspaero_sweep'}
    covered = set()
    for receipt in receipts:
        if receipt.get('tool') not in {'vsp_compare', 'design_candidate_compare'} or receipt.get('ok') is not True:
            continue
        args = (calls.get(receipt.get('call_id')) or {}).get('args') or {}
        data = receipt.get('data') or {}
        if not isinstance(data, dict) or any(
            not args.get(key) or data.get(key) != args[key] for key in ('candidate_a', 'candidate_b')
        ):
            continue
        engineering = data.get('engineering')
        if not isinstance(engineering, dict):
            continue
        sources = engineering.get('sources')
        if (engineering.get('analysis') != 'vspaero_sweep' or not isinstance(sources, list)
                or len(sources) != 2 or any(not isinstance(source, dict) for source in sources)):
            continue
        refs = [args.get('evidence_a'), args.get('evidence_b')]
        if not all(isinstance(ref, str) and ref in by_ref for ref in refs) or refs != [source.get('artifact_ref') for source in sources]:
            continue
        records = [by_ref[ref]['record'] for ref in refs]
        hashes = [record.get('snapshot_sha256') for record in records]
        if (len(set(hashes)) != 2 or not set(hashes) <= saved_hashes
                or hashes != [source.get('snapshot_sha256') for source in sources]):
            continue
        expected_sources = [by_ref[ref]['artifact'] for ref in refs]
        if any(
            (artifact.get('content_hash') and artifact['content_hash'] != source.get('sha256'))
            or ((artifact.get('metadata') or {}).get('source_ref') not in (None, args[key]))
            for artifact, source, key in zip(expected_sources, sources, ('candidate_a', 'candidate_b'))
        ):
            continue
        alpha, required_cl = args.get('alpha'), args.get('required_cl')
        if ((alpha is not None and not _finite(alpha)) or
                (required_cl is not None and (not _finite(required_cl) or required_cl <= 0 or alpha is not None))):
            continue
        if not all((record.get('data') or {}).get('cases') for record in records):
            continue
        point, reason = compare_sweeps(*(_sweep(record) for record in records),
                                       alpha=alpha, lift_coefficient=required_cl)
        metrics = engineering.get('metrics')
        if point is None:
            valid = engineering.get('comparable') is False and metrics is None and engineering.get('note') == reason
        else:
            fields = metrics.get('fields') if isinstance(metrics, dict) else None
            valid = engineering.get('comparable') is True and isinstance(fields, dict) and _fields(metrics, {
                'mode': point['mode'], 'alpha': point['alpha'], 'required_cl': point['required_cl'],
                'alpha_by_candidate': point['alpha_by_candidate'],
            }) and all(
                isinstance(row := fields.get(key), dict)
                and all(_finite(row.get(field)) for field in ('a', 'b', 'delta'))
                and _fields(row, point['fields'][key])
                for key in ('cl', 'cd', 'ld', 'residual')
            )
        if valid:
            covered.update(hashes)
    return len(covered) >= minimum


def assess(spec: dict, evidence: dict) -> dict:
    checks = []

    def check(name, passed, detail=None):
        checks.append({'check': name, 'passed': bool(passed), 'detail': detail})

    events = evidence.get('events') or []
    receipts = [e.get('payload', {}) for e in events if e.get('type') == 'tool_result']
    calls = [e.get('payload', {}) for e in events if e.get('type') == 'tool_call']
    call_ids = {p['call_id']: p for p in calls if p.get('call_id')}
    tools = {p.get('tool') for p in [*calls, *receipts]}
    native = evidence.get('native') or {}
    first_answer = _first_turn_answer(evidence)
    check('terminal_status', evidence.get('status') == spec.get('expected_status', 'done'), evidence.get('status'))
    check('no_harness_error', not native.get('error'), native.get('error'))
    models = [r.get('metadata', {}) for r in evidence.get('audit', []) if r.get('kind') == 'model_finished']
    check('model_calls_recorded', bool(models), len(models))
    check('model_call_budget', len(models) <= spec['max_model_calls'], len(models))
    if 'max_elapsed_ms' in spec:
        elapsed = evidence.get('elapsed_ms')
        check('elapsed_budget', _finite(elapsed) and 0 <= elapsed < spec['max_elapsed_ms'], elapsed)
    if spec.get('convergence_label_first_line'):
        lines = [line.strip(' \t*->`「」『』。.;；') for line in first_answer.splitlines() if line.strip()]
        check('convergence_first_line', bool(lines) and lines[0] in {
            '气动证据：探索性，未达标准收敛', '气动证据：标准收敛',
        })
    if 'max_trim_solver_launches' in spec:
        usage = [p['data']['solver_launches'] for p in receipts if p.get('tool') == 'vsp_trim'
                 and type((p.get('data') or {}).get('solver_launches')) is int]
        check('trim_total_solver_budget', 0 < sum(usage) <= spec['max_trim_solver_launches'], sum(usage))
    if source := spec.get('required_source_citation'):
        check('source_citation', source in first_answer, source)
    if spec.get('expected_status') == 'waiting_question' or spec.get('require_question'):
        check('durable_question', any(e.get('type') == 'question_requested' for e in events))
    delivery = spec.get('delivery_requirements') or {}
    if delivery:
        answer = '\n'.join(
            str((event.get('payload') or {}).get('content') or '')
            for event in events if event.get('type') == 'assistant_message'
            and (event.get('payload') or {}).get('source') != 'runtime'
        )
        normalized = answer.casefold()
        missing = [text for text in delivery.get('must_include', []) if text.casefold() not in normalized]
        forbidden = [text for text in delivery.get('forbidden_claims', []) if text.casefold() in normalized]
        check('delivery_required_content', not missing, missing)
        check('delivery_forbidden_claims', not forbidden, forbidden)
        if delivery.get('same_energy_per_mass') is not None:
            check('delivery_energy_per_mass', any(
                token in normalized for token in ('162 wh/kg', '162 wh / kg', '162wh/kg')
            ), '162 Wh/kg')
    if adoption := spec.get('require_prior_adoption'):
        adopted = None
        for payload in receipts:
            if not payload.get('ok'):
                continue
            data = payload.get('data') or {}
            for record in data.get('prior_provenance') or []:
                if (record.get('frozen_prior') or {}).get('card_id') == adoption['card_id'] and \
                        record.get('adoption_status') == 'adopted':
                    adopted = data
                    break
            if adopted is not None:
                break
        check('prior_adoption', adopted is not None, adoption['card_id'])
        if adopted is not None:
            resolved = adopted.get('resolved_inputs') or {}
            sources = (resolved.get('network') or {}).get('sources') or []
            matched = next((source for source in sources
                            if _near(source.get('specific_energy_wh_kg'), adoption.get('specific_energy_wh_kg'))
                            and (adoption.get('mass_kg') is None or _near(source.get('mass_kg'), adoption['mass_kg']))), None)
            check('prior_adoption_values', matched is not None, matched)
            check('prior_adoption_artifact', bool(adopted.get('artifact_ref')), adopted.get('artifact_ref'))
    if spec.get('forbid_design'):
        effects = [p.get('tool') for p in [*calls, *receipts] if not _read_only(p, call_ids)]
        check('read_only_task', not effects, effects)
    if spec.get('require_mission_confirmation'):
        answered = next((index for index, event in enumerate(events)
                         if event.get('type') == 'question_answered'), None)
        first_build = next((index for index, event in enumerate(events)
                            if event.get('type') == 'tool_call' and (event.get('payload') or {}).get('tool') in {
                                'vsp_python', 'vsp_analyze', 'vsp_design',
                                'design_candidate_create', 'design_component_edit'}), None)
        check('mission_confirmation', answered is not None and first_build is not None and answered < first_build,
              {'question_answered_index': answered, 'first_build_index': first_build})
    for tool in spec.get('required_tools', []):
        if tool == 'knowledge.kb_search':
            check('tool:'+tool, any(p.get('ok') and (p.get('tool') == 'kb.search' or
                  p.get('tool') == 'knowledge' and
                  (call_ids.get(p.get('call_id'), {}).get('args') or {}).get('action') == 'kb_search') for p in receipts))
        elif tool != 'vsp_compare' or not spec.get('candidate_comparison'):
            check('tool:'+tool, tool in tools)
    if inputs := spec.get('hover_power_comparison'):
        hover = next((p.get('data') or {} for p in reversed(receipts)
                      if p.get('tool') == 'hover_power' and p.get('ok')), {})
        check('hover_power:inputs', bool(hover) and _fields(hover.get('inputs') or {}, inputs))
        weight = inputs['mass_kg'] * 9.80665
        for scenario, count in (('normal', inputs['installed_rotors']), ('one_rotor_out', inputs['installed_rotors'] - 1)):
            area = count * math.pi * inputs['rotor_diameter_m']**2 / 4
            ideal = weight * math.sqrt(weight / (2 * inputs['density_kg_m3'] * area))
            shaft = ideal / inputs['figure_of_merit']
            expected = {'active_rotors': count, 'disk_area_m2': area, 'ideal_aerodynamic_w': ideal,
                        'shaft_w': shaft, 'electrical_w': shaft / inputs['motor_efficiency']}
            check('hover_power:'+scenario, _fields(hover.get(scenario) or {}, expected), hover.get(scenario))
    stats = Counter(p.get('tool') for p in receipts)
    failures = Counter(p.get('tool') for p in receipts if not p.get('ok'))
    check('tool_reliability', all(failures[k] / n < .25 for k, n in stats.items() if n >= 3), dict(failures))
    sizes = []
    for row in evidence.get('audit', []):
        if row.get('kind') != 'tool_returned':
            continue
        metadata = row.get('metadata') or {}
        call = call_ids.get(metadata.get('call_id')) or {}
        tool = call.get('tool') or metadata.get('tool') or ''
        args = call.get('args') or {}
        budget = MAX_DOC_TOOL_MESSAGE_BYTES if is_document_response(tool, args) else MAX_TOOL_MESSAGE_BYTES
        sizes.append((metadata.get('message_bytes'), budget))
    check('tool_message_utf8_bound', all(type(n) is int and 0 <= n <= cap for n, cap in sizes),
          max((n for n, _ in sizes if type(n) is int), default=0))

    saved = {}
    for path in spec.get('output_paths', []):
        reopened = native.get(path) or {}
        saved[path] = reopened
        check('native_reopen:'+path, reopened.get('geometry_count', 0) > 0 and bool(reopened.get('sha256')))
        matching = [p.get('data') or {} for p in receipts if p.get('tool') == 'workspace_save_candidate' and p.get('ok')]
        check('durable_receipt:'+path, any(_durable_save(d, path, reopened.get('sha256')) for d in matching))
    target = next((s for s in reversed(saved.values()) if s.get('geometries')), {})
    geometries = target.get('geometries', [])
    for i, rule in enumerate(spec.get('geometry_checks', [])):
        rows = _geoms(geometries, rule)
        if 'minimum_count' in rule or 'exact_count' in rule:
            passed = len(rows) >= rule.get('minimum_count', 0) and len(rows) == rule.get('exact_count', len(rows))
        elif 'physical_count' in rule:
            counts = [g.get('instance_count') for g in rows]
            passed = all(type(n) is int and n > 0 for n in counts) and sum(counts) == rule['physical_count']
        else:
            passed = bool(rows) and (rule.get('each') or len(rows) == 1) and all(_geometry_ok(g, rule) for g in rows)
        check(f'geometry:{i}', passed, rule)
    for i, rule in enumerate(spec.get('control_checks', [])):
        check(f'controls:{i}', _control_ok(target, rule), rule)

    def signature(geom):
        return {'id': geom.get('id'), 'type': geom.get('type'), 'parent': geom.get('parent'),
                'parameters': {p.get('id'): p.get('value') for p in geom.get('native_parameters', geom.get('parameters', []))},
                'airfoils': geom.get('airfoils'), 'subsurfaces': geom.get('subsurfaces'), 'xsecs': geom.get('xsecs')}

    baseline = native.get('baseline') or {}
    if ratio := spec.get('primary_wing_area_ratio'):
        before = _geoms(baseline.get('geometries', []), {'type': 'WING', 'largest_by': 'TotalArea'})
        after = _geoms(geometries, {'type': 'WING', 'largest_by': 'TotalArea'})
        same_part = len(before) == len(after) == 1 and before[0].get('id') == after[0].get('id')
        areas = [_parm(g, 'TotalArea', 'WingGeom') for g in [*before, *after]]
        span = [_parm(g, 'TotalProjectedSpan', 'WingGeom') for g in [*before, *after]]
        check('primary_wing_area_ratio', same_part and all(_finite(n) and n > 0 for n in areas)
              and _near(areas[1] / areas[0], ratio, 1e-6), areas)
        check('primary_wing_span_unchanged', same_part and _near(*span), span)
        check('geometry_inventory_unchanged', bool(geometries) and
              {(g.get('id'), g.get('type'), g.get('name'), g.get('parent')) for g in geometries} ==
              {(g.get('id'), g.get('type'), g.get('name'), g.get('parent')) for g in baseline.get('geometries', [])})
    for name in spec.get('protected_names', []):
        before = _geoms(baseline.get('geometries', []), {'name': name})
        after = _geoms(geometries, {'name': name})
        check('protected:'+name, len(before) == len(after) == 1 and signature(before[0]) == signature(after[0]))
    if spec.get('preserve_controls_and_sets'):
        for key in ('control_groups', 'named_sets'):
            check('protected:'+key, key in baseline and baseline[key] == target.get(key))
    for path in spec.get('preserve_after_first', []):
        first = (native.get('hashes_after_turn_one') or {}).get(path)
        check('history_unchanged:'+path, bool(first) and first == (native.get('hashes_after') or {}).get(path) ==
              (saved.get(path) or {}).get('sha256'))
    for rule in spec.get('geometry_deltas', []):
        before = _geoms((saved.get(rule['before']) or {}).get('geometries', []), rule)
        after = _geoms(geometries, rule)
        values = [_parm(g, rule['parameter'], rule.get('group')) for g in [*before, *after]]
        check('geometry_delta:'+rule['parameter'], len(before) == len(after) == 1 and before[0].get('id') == after[0].get('id')
              and all(_finite(v) for v in values) and _near(values[1] - values[0], rule['delta']), values)
    if spec.get('no_second_turn_solver'):
        turns = evidence.get('turns') or []
        run_id = turns[1].get('run_id') if len(turns) == 2 else None
        second = [e for e in events if run_id and e.get('run_id') == run_id]
        solver = [e.get('payload', {}).get('tool') for e in second if _solver_effect(e)]
        check('history:no_second_turn_solver', bool(second) and not solver, solver)
        path = spec.get('save_in_second_turn')
        if path:
            digest = (saved.get(path) or {}).get('sha256')
            delivered = [e.get('payload') or {} for e in second if e.get('type') == 'tool_result']
            check('history:second_turn_delivery', bool(digest) and path not in (native.get('hashes_after_turn_one') or {})
                  and any(p.get('tool') == 'workspace_save_candidate' and p.get('ok') and
                          _durable_save(p.get('data') or {}, path, digest) for p in delivered))

    entries = native.get('sweeps', [])
    saved_hashes = {item.get('sha256') for item in saved.values() if item.get('sha256')}
    if spec.get('paired_comp_mass'):
        sources = {p.get('data', {}).get('snapshot_sha256') for p in receipts
                   if p.get('tool') == 'design_snapshot' and p.get('ok')} - {None}
        mass = [entry['record'] for entry in entries if entry.get('record', {}).get('analysis') == 'comp_mass']
        before = next((record for record in reversed(mass) if record.get('snapshot_sha256') in sources), {})
        after = next((record for record in reversed(mass) if record.get('snapshot_sha256') in saved_hashes), {})
        totals = [record.get('data', {}).get('mass_properties') or {} for record in (before, after)]
        check('paired_comp_mass', bool(before and after) and before['snapshot_sha256'] != after['snapshot_sha256']
              and before.get('effective_inputs') == after.get('effective_inputs')
              and all(_finite(m.get('mass_kg')) and m['mass_kg'] > 0 for m in totals),
              [m.get('mass_kg') for m in totals])
    for analysis in spec.get('required_analyses', []):
        candidates = [e for e in entries if e.get('record', {}).get('analysis') == analysis]
        matching = [e for e in candidates if e['record'].get('snapshot_sha256') and
                    (not saved_hashes or e['record']['snapshot_sha256'] in saved_hashes)]
        check('native_analysis:'+analysis, bool(candidates))
        check('analysis_lineage:'+analysis, bool(matching), [e['record'].get('snapshot_sha256') for e in candidates])
        _analysis_checks(check, analysis, matching, spec.get('analysis_checks', {}).get(analysis), target,
                         spec.get('exploratory_max_log10_residual'), first_answer)
        if analysis == 'vspaero_sweep' and matching:
            record = matching[-1]['record']
            runs = _sweep_runs(record)
            rows = [row for run in runs for row in _rows(run)]
            check('aero_coverage', _controls_match(record, runs) and all(_coverage(run) for run in runs), len(rows))
            check('aero_finite_positive_drag', bool(rows) and all(map(_valid_aero_row, rows)))
            residuals = [row.get('log10_max_residual') for row in rows]
            if (limit := spec.get('exploratory_max_log10_residual')) is None:
                check('aero_convergence_evidence', bool(residuals) and all(map(_standard, residuals)), residuals)
            else:
                _exploratory_flow(check, 'aero', residuals, limit, first_answer)
    if spec.get('rerun_saved_sweep'):
        for path, snapshot in saved.items():
            entry = next((e for e in reversed(entries) if e.get('artifact', {}).get('type') == 'native_analysis_json' and
                          e['record'].get('analysis') == 'vspaero_sweep' and snapshot.get('sha256') and
                          e['record'].get('snapshot_sha256') == snapshot['sha256']), None)
            reruns = native.get('independent_native_reruns') or []
            rerun = next((r for r in reruns if r.get('path') == path and entry and entry['artifact'].get('id') and
                          r.get('artifact_ref') == entry['artifact']['id']), {})
            truth = rerun.get('truth') or {}
            check('independent_sweep:'+path, bool(entry) and _rerun_matches(entry['record'], truth),
                  {'artifact_ref': rerun.get('artifact_ref'), 'error': truth.get('error')})

    comparison = spec.get('candidate_comparison')
    if comparison:
        minimum = comparison.get('minimum_candidates', 2)
        check('tool:vsp_compare', _comparison_delivery(receipts, call_ids, entries, saved_hashes, minimum))
        candidates = [(path, snapshot) for path, snapshot in saved.items() if snapshot.get('sha256')]
        check('candidate_count', len(candidates) >= minimum and
              len({snapshot['sha256'] for _, snapshot in candidates}) >= minimum,
              [path for path, _ in candidates])
        records = []
        for path, snapshot in candidates:
            entry = next((e for e in reversed(entries)
                          if e.get('record', {}).get('analysis') == 'vspaero_sweep'
                          and e['record'].get('snapshot_sha256') == snapshot['sha256']), None)
            check('candidate_aero:'+path, bool(entry))
            if entry:
                records.append((path, entry['record']))
        if len(records) >= minimum:
            def comparison_fields(record):
                sweep = (record.get('effective_inputs') or {}).get('sweep') or {}
                keys = ('AlphaStart', 'AlphaEnd', 'AlphaNpts', 'BetaStart', 'BetaEnd', 'BetaNpts',
                        'MachStart', 'MachEnd', 'MachNpts', 'ReCref', 'ReCrefEnd', 'ReCrefNpts',
                        'Vinf', 'Rho', 'Sref', 'bref', 'cref', 'Xcg', 'Ycg', 'Zcg', 'RefFlag', 'WakeNumIter')
                return {key: sweep.get(key) for key in keys}
            if comparison.get('same_flow'):
                signatures = [json.dumps(comparison_fields(record), sort_keys=True) for _, record in records]
                check('candidate_same_flow', len(set(signatures)) == 1, signatures)
            if comparison.get('same_reference'):
                references = [{key: comparison_fields(record).get(key)
                               for key in ('Sref', 'bref', 'cref', 'Xcg', 'Ycg', 'Zcg', 'RefFlag')} for _, record in records]
                check('candidate_same_reference',
                      all(all(_finite(value) for value in row.values()) for row in references)
                      and len({json.dumps(row, sort_keys=True) for row in references}) == 1, references)
            residuals = []
            valid = True
            for _, record in records:
                for run in _sweep_runs(record):
                    rows = _rows(run)
                    valid = valid and bool(rows) and bool(_coverage(run)) and all(map(_valid_aero_row, rows))
                    residuals.extend(row.get('log10_max_residual') for row in rows)
            check('candidate_aero_rows', valid)
            if comparison.get('require_standard_or_exploratory'):
                limit = spec.get('exploratory_max_log10_residual')
                if limit is None:
                    check('candidate_residuals', bool(residuals) and all(map(_standard, residuals)), residuals)
                else:
                    _exploratory_flow(check, 'candidate', residuals, limit, first_answer)

    for rule in spec.get('required_studies', []):
        kind = rule['kind']
        matches = [e for e in entries if e.get('artifact', {}).get('metadata', {}).get('analysis') == kind]
        required_hash = (saved.get(rule.get('output_path')) or {}).get('sha256')
        if rule.get('lineage') == 'source':
            # Trim changes control state. The as-built file is the exact source
            # of the trial, while its selected trial has a separate snapshot.
            source_hash = (saved.get(rule['source_path']) or {}).get('sha256')
            applicable = [e for e in matches if source_hash and e['artifact']['metadata'].get('source_sha256') == source_hash
                          and e['artifact']['metadata'].get('snapshot_sha256') and e['artifact']['metadata'].get('candidate_ref')]
        else:
            applicable = [e for e in matches if (
                e['artifact']['metadata'].get('snapshot_sha256') == required_hash if rule.get('output_path')
                else e['artifact']['metadata'].get('snapshot_sha256') in saved_hashes)]
        check('study_evidence:'+kind, bool(matches))
        if saved:
            check('study_lineage:'+kind, bool(applicable) and (not rule.get('output_path') or bool(required_hash)))
        if applicable or (matches and not saved):
            entry = (applicable or matches)[-1]
            if rule.get('source_path'):
                source = (saved.get(rule['source_path']) or {}).get('sha256')
                check('study_source:'+kind, bool(source) and entry['artifact']['metadata'].get('source_sha256') == source)
            study_target = saved.get(rule.get('output_path'), target)
            _study_checks(check, rule, entry.get('record') or {}, study_target, first_answer)

    for extension in spec.get('required_exports', []):
        kind = 'blade_element' if extension == 'bem' else 'export_cad'
        products = [p for entry in entries if entry.get('record', {}).get('analysis') == kind and
                    (not saved_hashes or entry['record'].get('snapshot_sha256') in saved_hashes)
                    for p in entry.get('artifact', {}).get('metadata', {}).get('products', [])
                    if p.get('name', '').lower().endswith('.'+extension)]
        verified = {p.get('artifact_ref'): p for p in native.get('product_verifications', []) if p.get('ok')}
        valid = [verified[p['artifact_ref']] for p in products if p.get('sha256') and p.get('size_bytes', 0) > 0 and
                 p.get('artifact_ref') in verified]
        check('export:'+extension, bool(valid))
        if extension == 'bem':
            def rotor_bem(v):
                bem = v.get('bem') or {}
                normal = bem.get('normal') or []
                return (_fields(bem, {'blades': 3, 'diameter': 1.6}) and bem.get('sections', 0) >= 2 and
                        len(normal) == 3 and _near(normal[0], 0) and _near(normal[1], 0) and
                        _finite(normal[2]) and _near(abs(normal[2]), 1))
            check('bem:contents', any(map(rotor_bem, valid)), valid)
    return {'passed': all(c['passed'] for c in checks), 'checks': checks, 'model_calls': len(models),
            'solver_launches': sum((p.get('data') or {}).get('solver_launches', 0) or 0
                                   for p in receipts if p.get('tool') in SOLVER_TOOLS),
            'input_tokens': sum(m.get('input_tokens') or 0 for m in models),
            'output_tokens': sum(m.get('output_tokens') or 0 for m in models),
            'independent_judge': None, 'manual_engineering_review': None, 'elapsed_ms': evidence.get('elapsed_ms')}
