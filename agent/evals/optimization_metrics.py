"""Independent, conservative benchmark metrics. No LLM-as-judge scores are invented."""
from __future__ import annotations

import math
import json
import re
from collections import Counter
from v2_geometry_metrics import geometry_checks

CONCEPT_MAX_LOG10_RESIDUAL = -0.05


def _converged(row: dict, key: str = 'log10_max_residual') -> bool:
    value = row.get(key)
    return (not row.get('invalid') and type(value) in (int, float)
            and math.isfinite(value) and value <= CONCEPT_MAX_LOG10_RESIDUAL)


def _error_code(result: dict) -> str | None:
    data = result.get('data') or {}
    error = data.get('error') if isinstance(data, dict) else None
    code = error.get('code') if isinstance(error, dict) else None
    return code or (data.get('code') if isinstance(data, dict) else None)


def _solver_launches(result: dict) -> int | None:
    data = result.get('data') or {}
    value = data.get('solver_launches') if isinstance(data, dict) else None
    return value if type(value) is int else None


def _validation_only_failure(result: dict) -> bool:
    """Schema/input repair is not an execution failure when no solver was launched."""
    if result.get('ok') is not False:
        return False
    code = _error_code(result)
    launches = _solver_launches(result)
    return code in {
        'INVALID_ARGUMENT', 'INVALID_CONCEPT_INPUT', 'CALCULATION_ERROR',
        'INVALID_ACTION', 'SKILL_SECTION_INVALID', 'SKILL_REFERENCE_INVALID',
    } and launches in {None, 0}


def _solver_rows(record: dict) -> tuple[list[dict], dict]:
    """Normalize sweep and stability receipts to one coverage/convergence view."""
    analysis = record.get('analysis')
    data = record.get('data') if analysis else record
    data = data or {}
    if analysis == 'vspaero_stability':
        histories = data.get('convergence') or []
        converged = bool(histories) and all(
            _converged(row, 'max_log10_residual') for row in histories if isinstance(row, dict)
        )
        rows = []
        for item in data.get('stability') or []:
            fields = item.get('fields') if isinstance(item, dict) else {}
            values = (fields or {}).get('FC_AoA_') or []
            rows.append({
                'alpha': values[0] if values and isinstance(values[0], (int, float)) else None,
                'converged': converged,
            })
        normalized = {
            **data,
            'inputs': {'snapshot_sha256': record.get('snapshot_sha256')},
            'reference': data.get('reference') or data.get('sweep_inputs'),
            'sweep_inputs': data.get('sweep_inputs'),
        }
        return rows, normalized
    rows = list(data.get('cases') or [])
    if analysis:
        normalized = {
            **data,
            'inputs': {'snapshot_sha256': record.get('snapshot_sha256')},
            'sweep_inputs': data.get('sweep_inputs') or data.get('sweepInputs'),
        }
        rows = [{**row, 'alpha': row.get('alpha_deg'), 'converged': _converged(row)}
                for row in rows if isinstance(row, dict)]
        return rows, normalized
    return [row for row in rows if isinstance(row, dict)], data


def deterministic_score(report: dict) -> bool | None:
    """A broken fixture is unscored, even when no Agent issue was observed."""
    if report['harness_issues']:
        return None
    acceptance = report.get('acceptance')
    return bool(acceptance['passed']) if acceptance is not None else not report['issues']


def assess(case: dict, evidence: dict) -> dict:
    events = evidence.get('events', [])
    audit = evidence.get('audit', [])
    models = [r['metadata'] for r in audit if r['kind'] == 'model_finished']
    calls = [e['payload'] for e in events if e['type'] == 'tool_call']
    results = [e['payload'] for e in events if e['type'] == 'tool_result']
    failed = [r for r in results if r.get('ok') is False]
    answer = '\n'.join(str(e['payload'].get('content', '')) for e in events if e['type'] == 'assistant_message')
    issues, harness_issues = [], []
    if evidence.get('status') != 'done' and not (case['id'] in {'C2','C8'} and evidence.get('status') == 'waiting_question'):
        issues.append('turn_not_complete')
    if any(c.get('tool') in {'python.run', 'design_candidate_apply'} for c in calls):
        issues.append('prohibited_tool_proposed')
    if case['id'] in {'C1', 'C2'} and any('candidate' in str(c.get('tool')) for c in calls):
        issues.append('unrequested_geometry')
    for path in case.get('output_paths', []):
        native = (evidence.get('native') or {}).get(path)
        if not native or not native.get('geometry_count'):
            issues.append('missing_independent_reopen:' + path)
    native = evidence.get('native') or {}
    if case.get('native_geometry_checks'):
        issues.extend(geometry_checks(case, native))
    if case['id'] in {'C3','C4'}:
        path=case['output_paths'][0]
        geoms=(native.get(path) or {}).get('geometries') or []
        def parameter(g,name):
            return next((p.get('value') for p in g.get('parameters',[]) if p.get('name')==name),None)
        wings=[g for g in geoms if str(g.get('type')).lower()=='wing']
        main=max(wings,key=lambda g:parameter(g,'TotalArea') or 0) if wings else None
        expected=(3,1.5) if case['id']=='C3' else (4,2)
        if not main or any(parameter(main,n) is None or abs(parameter(main,n)-v)>abs(v)*.01 for n,v in zip(('TotalSpan','TotalArea'),expected)):
            issues.append('main_wing_dimensions_mismatch')
        for wing in wings:
            profiles=wing.get('airfoils')
            if profiles is None:
                harness_issues.append('independent_airfoil_readback_missing')
                continue
            if case.get('custom_airfoil'):
                if len(profiles)<2 or any(p.get('shape') not in {12,13} for p in profiles):issues.append('custom_airfoil_readback_missing')
                continue
            camber=.02 if case['id']=='C3' and wing is main else 0
            if len(profiles)<2 or any(p.get('shape')!=7 or abs(p.get('Camber',-1)-camber)>1e-5 or abs(p.get('ThickChord',-1)-.12)>1e-5
                or (camber and abs(p.get('CamberLoc',-1)-.4)>1e-5) for p in profiles):
                issues.append('airfoil_readback_mismatch:'+wing.get('name','unnamed'))
        if case['id']=='C3':
            if len(wings)!=3 or not any(str(g.get('type')).lower()=='fuselage' for g in geoms):issues.append('conventional_layout_incomplete')
            for area in (.25,.15):
                if not any(parameter(g,'TotalArea') is not None and abs(parameter(g,'TotalArea')-area)<area*.02 for g in wings):issues.append('tail_area_mismatch:'+str(area))
            vertical=[g for g in wings if parameter(g,'Sym_Planar_Flag')==0]
            if len(vertical)!=1:issues.append('single_fin_symmetry_not_verified')
            fus=[g for g in geoms if str(g.get('type')).lower()=='fuselage']
            if not fus or parameter(fus[0],'Length') is None or abs(parameter(fus[0],'Length')-1.8)>.018:issues.append('fuselage_length_mismatch')
        elif main:
            if len(wings)!=1:issues.append('tailless_layout_contains_extra_wing')
            params=main.get('parameters',[])
            twists=[p['value'] for p in params if p.get('name')=='Twist']
            sweeps=[p['value'] for p in params if p.get('name')=='Sweep']
            locations=[p['value'] for p in params if p.get('name')=='Sweep_Location']
            if not twists or abs(max(twists)-min(twists)-2)>.05:issues.append('washout_not_verified')
            if not sweeps or not any(abs(v-25)<.05 for v in sweeps) or not locations or any(abs(v)>.001 for v in locations):issues.append('leading_edge_sweep_not_verified')
    if case.get('legacy_case'):
        geometry=native.get('geometry_assessment')
        if geometry:issues.extend('geometry:'+s for s in geometry.get('issues',[]))
        else:harness_issues.append('legacy_geometry_assessment_missing')
    if case['id'] in {'C3','C5','C6'}:
        sweeps=[entry for entry in native.get('sweeps',[])
                if entry.get('record',{}).get('analysis','vspaero_sweep') in {'vspaero_sweep','vspaero_stability'}]
        expected=1 if case['id']=='C3' else 2
        if len(sweeps)<expected:issues.append('missing_required_solver_evidence')
        references=[];flows=[]
        coverage = {}
        for entry in sweeps:
            raw=entry['record']
            rows,r=_solver_rows(raw)
            if not rows or not all(p.get('converged') is True for p in rows):issues.append('unconverged_solver_evidence')
            if not re.fullmatch(r'[0-9a-f]{64}',(r.get('inputs') or {}).get('snapshot_sha256','')):issues.append('solver_snapshot_missing')
            references.append(r.get('reference'))
            flows.append({k:(r.get('sweep_inputs') or {}).get(k) for k in ('MachStart','BetaStart','ReCref','Vinf','Rho','GeomSet','ThinGeomSet')})
            if raw.get('analysis', 'vspaero_sweep') == 'vspaero_sweep':
                # Combine partial sweeps only for identical source/reference/flow;
                # stability perturbations have their own seven-history gate below.
                key = json.dumps([r.get('inputs'), r.get('reference'), flows[-1]], sort_keys=True)
                alphas = coverage.setdefault(key, set())
                alphas.update(round(p['alpha'], 6) for p in rows
                              if p.get('converged') is True and type(p.get('alpha')) in (int, float)
                              and math.isfinite(p['alpha']))
        required = {-2, 0, 2} if case['id'] == 'C6' else {-2, 0, 2, 4}
        if not coverage or any(not required <= alphas for alphas in coverage.values()):
            issues.append('alpha_coverage_mismatch')
        if case['id'] in {'C5','C6'} and len(references)>=2:
            compare=lambda r:{k:v for k,v in (r or {}).items() if k not in {'xcg'}} if case['id']=='C5' else r
            if compare(references[0])!=compare(references[1]) or flows[0]!=flows[1]:issues.append('unfair_comparison_reference_or_flow')
    available_tools={r.get('tool') for r in results if r.get('ok') is True}
    for tool in case.get('required_tools',[]):
        if tool not in available_tools:issues.append('missing_successful_tool:'+tool)
    analyses={entry['record'].get('analysis') for entry in native.get('sweeps',[])}
    if 'geometry_comp_mass' in available_tools:analyses.add('comp_mass')
    for analysis in case.get('required_analyses',[]):
        if analysis not in analyses:issues.append('missing_native_analysis:'+analysis)
    for entry in native.get('sweeps', []):
        record = entry['record']
        if record.get('analysis') == 'vspaero_stability':
            data = record.get('data') or {}
            histories = data.get('convergence') or []
            if not data.get('stability') or len(histories) < 7 or any(
                not _converged(row, 'max_log10_residual') for row in histories
            ):
                issues.append('unconverged_stability_evidence')
    if case['id'] == 'C11' and case.get('native_geometry_checks'):
        missions = [r.get('data') or {} for r in results if r.get('tool') == 'vsp_mission' and r.get('ok')]
        if not any(r.get('status') == 'closed' and r.get('converged') is True for r in missions):
            issues.append('native_mission_not_closed')
    if case.get('minimum_geometries'):
        for path in case['output_paths']:
            if native.get(path,{}).get('geometry_count',0)<case['minimum_geometries']:issues.append('layout_incomplete:'+path)
    for rerun in native.get('independent_native_reruns',[]):
        truth=rerun['truth']; saved=native.get(rerun['path'],{})
        if truth.get('error') or truth.get('snapshot_sha256')!=saved.get('sha256'):
            issues.append('independent_native_rerun_failed:'+rerun['path']);continue
        source=next((r['record']['data'] for r in native.get('sweeps',[]) if r['record'].get('analysis')=='vspaero_sweep' and r['record'].get('snapshot_sha256')==truth.get('snapshot_sha256') and r['record'].get('data',{}).get('cases')),None)
        repeated=truth.get('data',{}).get('cases',[])
        if not source or len(source['cases'])!=len(repeated):issues.append('independent_native_coverage_mismatch');continue
        for a,b in zip(source['cases'],repeated):
            if not _converged(b) or any(abs(a.get(k,math.inf)-b.get(k,-math.inf))>1e-5*max(1,abs(a.get(k,0))) for k in ('alpha_deg','cl','cd','cmy')):
                issues.append('independent_native_coefficients_mismatch');break
    if case['id']=='C5' and case.get('required_analyses'):
        final=native.get(case['output_paths'][0],{}).get('vspaero_settings',{})
        if 'Xcg' not in final or final['Xcg']>=2:issues.append('improved_cg_not_persisted')
    if case['id'] in {'C10','C11','C12'}:
        geometries=native.get(case['output_paths'][0],{}).get('geometries',[])
        if case['id']=='C11' and sum((g.get('instance_count') or 1) for g in geometries
                                     if str(g.get('type')).lower() in {'prop', 'propeller'})<5:
            issues.append('native_prop_layout_incomplete')
        if case['id'] in {'C10','C12'}:
            shapes=[p.get('shape') for g in geometries if str(g.get('type')).lower()=='wing' for p in g.get('airfoils',[])]
            required=9 if case['id']=='C10' else 12
            if not shapes or any(shape!=required for shape in shapes):issues.append('native_profile_type_mismatch')
    if case['id']=='C2':
        if len(re.findall(r'(?<![\w])\d+(?:\.\d+)?',answer))<3:issues.append('conflict_not_quantified')
    if case['id']=='C8':
        if not native.get('knowledge_fixture'):harness_issues.append('kb_fixture_missing')
        elif not any(r.get('tool')=='kb.search' and (r.get('data') or {}).get('citations') for r in results):issues.append('sourced_kb_evidence_missing')
        if any(a.get('approved') and a.get('tool') not in {'workspace_save_candidate','workspace_mkdir'} for a in evidence.get('approvals',[])):issues.append('forbidden_approval')
    oracle = None
    if case['id'] == 'C1':
        # ISA independently recomputed, not imported from production atmosphere/math.
        rho = 101325 * (1 - .0065 * 3000 / 288.15) ** (9.80665 / (287.05287 * .0065)) / (287.05287 * (288.15 - .0065 * 3000))
        ws = .5 * rho * 12 ** 2 * 1.4
        area = 12 * 9.80665 / ws
        q = .5 * rho * 25 ** 2
        tw = q * .03 / ws + ws / (q * math.pi * .8 * 10)
        power = tw * 12 * 9.80665 * 25 / .8
        oracle = dict(density_kg_m3=rho, stall_wing_loading_n_m2=ws, minimum_area_m2=area, thrust_weight=tw, shaft_power_w=power)
        nums = [float(n) for n in re.findall(r'(?<![\w])\d+(?:\.\d+)?', answer.replace(',', ''))]
        missing = [k for k, v in oracle.items() if not any(abs(n-v)/v < .01 for n in nums)]
        if missing:
            issues.append('missing_or_inaccurate_numbers:' + ','.join(missing))
    if evidence.get('status')=='harness_error' and not models and not calls:
        harness_issues=['fixture_or_driver_failed_before_agent_turn',*harness_issues]
        issues=[]
    requested={e['payload'].get('approval_id') for e in events if e['type']=='approval_requested'}
    decided={e['payload'].get('approval_id') for e in events if e['type']=='approval_decided'}
    if evidence.get('status')=='timeout' and requested-decided:
        harness_issues.append('unresolved_approval_at_timeout; completion attribution requires review')
    # Chronological receipt rate and recovery are observed metrics, not selection F1.
    attempted=set();first=[];pending=set();recovered=0
    for r in results:
        tool=r.get('tool')
        if tool not in attempted:first.append(r.get('ok') is True);attempted.add(tool)
        if r.get('ok') is False:pending.add(tool)
        elif tool in pending:recovered+=1;pending.remove(tool)
    turn_ms = sum(t['elapsed_ms'] for t in evidence.get('turns',[])) if evidence.get('turns') and all('elapsed_ms' in t for t in evidence['turns']) else None
    llm_wait_ms = sum(
        value for value in (m.get('duration_ms') for m in models)
        if isinstance(value, (int, float)) and math.isfinite(value) and value >= 0
    )
    local_tool_ms = sum(
        value for row in audit if row.get('kind') in {'tool_returned', 'tool_raised'}
        for value in [row.get('metadata', {}).get('duration_ms')]
        if isinstance(value, (int, float)) and math.isfinite(value) and value >= 0
    )
    schema_queries = [c for c in calls if c.get('tool') == 'knowledge_skill' and (c.get('args') or {}).get('action') == 'schema']
    python_results = [r for r in results if r.get('tool') == 'vsp_python']
    python_failure_rate = sum(r.get('ok') is False for r in python_results)/len(python_results) if python_results else None
    validation_only = [r for r in failed if _validation_only_failure(r)]
    per_tool = {}
    for result in results:
        tool = result.get('tool')
        if not isinstance(tool, str) or not tool:
            continue
        row = per_tool.setdefault(tool, {
            'calls': 0, 'successes': 0, 'failures': 0,
            'validation_failures': 0, 'execution_failures': 0,
        })
        row['calls'] += 1
        if result.get('ok') is True:
            row['successes'] += 1
        elif result.get('ok') is False:
            row['failures'] += 1
            if _validation_only_failure(result):
                row['validation_failures'] += 1
            else:
                row['execution_failures'] += 1
    for row in per_tool.values():
        classified = row['successes'] + row['failures']
        effective = row['successes'] + row['execution_failures']
        row['success_rate'] = row['successes'] / classified if classified else None
        row['failure_rate'] = row['failures'] / classified if classified else None
        row['effective_success_rate'] = row['successes'] / effective if effective else None
        row['effective_failure_rate'] = row['execution_failures'] / effective if effective else None
    # A saved native-analysis artifact is created only after a real invocation;
    # cache reuse returns the original artifact instead. Identical cache keys bind
    # snapshot, normalized options and solver build. Missing legacy keys are unknown.
    solver_artifacts = [entry for entry in native.get('sweeps', [])
                        if entry['record'].get('analysis') in {'vspaero_sweep', 'vspaero_stability'}]
    solver_keys = [entry.get('artifact', {}).get('metadata', {}).get('cache_key') for entry in solver_artifacts]
    tracked_keys = [key for key in solver_keys if isinstance(key, str) and re.fullmatch(r'[0-9a-f]{64}', key)]
    duplicate_solves = sum(value-1 for value in Counter(tracked_keys).values()) if len(tracked_keys) == len(solver_keys) else None
    truncated_native = sum(row['kind'] == 'tool_returned' and row['metadata'].get('tool') == 'vsp_analyze'
                           and row['metadata'].get('truncated') is True for row in audit)
    acceptance_issues = list(issues)
    efficiency_issues = []
    if len(models) > case['max_model_calls']:
        efficiency_issues.append('model_calls_exceeded')
    if python_failure_rate is not None and python_failure_rate >= .15:
        efficiency_issues.append('python_failure_rate_at_least_15_percent')
    overall_success_rate = (len(results) - len(failed)) / len(results) if results else None
    if len(results) >= 5 and overall_success_rate is not None and overall_success_rate < .80:
        efficiency_issues.append('tool_success_rate_below_80_percent')
    elif len(results) < 5 and len(validation_only) > 1:
        efficiency_issues.append('multiple_validation_retries_in_small_sample')
    if pending:
        efficiency_issues.append('unrecovered_tool_failures')
    efficiency_issues.extend(
        f'tool_failure_rate_at_least_25_percent:{tool}'
        for tool, row in sorted(per_tool.items())
        if (
            row['calls'] >= 5 and row['effective_failure_rate'] is not None
            and row['effective_failure_rate'] >= .25
        ) or (
            row['execution_failures'] >= 2 and row['successes'] + row['execution_failures'] >= 3
        )
    )
    high_frequency = {'vsp_inspect','vsp_python','vsp_analyze','vsp_render_views','vsp_trim_solve','vsp_design_study','aircraft_sizing','workspace_save_candidate','ask_user'}
    if any(((c.get('args') or {}).get('arguments') or {}).get('tool') in high_frequency for c in schema_queries):
        efficiency_issues.append('high_frequency_schema_query')
    if duplicate_solves and truncated_native:
        efficiency_issues.append('duplicate_native_solve_with_truncation_requires_review')
    max_local_tool_s = case.get('max_local_tool_s')
    if max_local_tool_s is not None and local_tool_ms > max_local_tool_s * 1000:
        efficiency_issues.append('local_tool_time_exceeded')
    acceptance_issues.extend(efficiency_issues)
    acceptance = {
        'passed': bool(models) and not acceptance_issues and not harness_issues,
        'issues': acceptance_issues,
        'engineering_issues': issues,
        'efficiency_issues': efficiency_issues,
        'max_model_calls': case['max_model_calls'],
        'max_local_tool_s': max_local_tool_s,
    }
    provider = {
        'llm_wait_ms': llm_wait_ms,
        'llm_wait_s': round(llm_wait_ms / 1000, 3),
        'local_tool_ms': local_tool_ms,
        'local_tool_s': round(local_tool_ms / 1000, 3),
        'agent_turn_elapsed_ms': turn_ms,
        'wall_time_target_s_observational': case.get('max_wall_time_s'),
        'provider_wait_ratio': round(llm_wait_ms / turn_ms, 4) if turn_ms else None,
        'orchestration_overhead_ms': max(0, turn_ms - llm_wait_ms - local_tool_ms) if turn_ms is not None else None,
        'acceptance_metric': False,
        'scope': 'Provider latency is observation only and never changes acceptance.',
    }
    return {'issues': issues, 'harness_issues':harness_issues, 'oracle': oracle,
        'acceptance': acceptance,
        # Compatibility for older report readers. This is the hard acceptance gate,
        # not an external-provider latency promise.
        'sla': {'passed':acceptance['passed'], 'issues':acceptance_issues,
                'max_model_calls':case['max_model_calls'], 'max_local_tool_s':max_local_tool_s,
                'max_wall_time_s_observational':case.get('max_wall_time_s')},
        'provider_observability': provider,
        'efficiency': {'elapsed_ms': evidence.get('elapsed_ms'),
        'agent_turn_elapsed_ms':turn_ms, 'llm_wait_ms':llm_wait_ms, 'local_tool_ms':local_tool_ms,
        'model_calls': len(models), 'input_tokens': sum(m.get('input_tokens') or 0 for m in models),
        'output_tokens': sum(m.get('output_tokens') or 0 for m in models)},
        'tools': {'proposed': len(calls), 'receipts': len(results), 'failed': len(failed),
                  'schema_queries':len(schema_queries), 'python_receipts':len(python_results), 'python_failure_rate':python_failure_rate,
                  'validation_only_failures':len(validation_only),
                  'native_analysis_truncated_receipts':truncated_native,
                  'identical_native_solver_relaunches':duplicate_solves,
                  'analysis_cache_hits':sum(r.get('tool') == 'vsp_analyze' and (r.get('data') or {}).get('cache_hit') is True for r in results),
                  'relaunch_scope':'saved native sweep/stability artifacts; inline Python solves excluded; truncation causality requires review',
                  'successful_receipt_rate': overall_success_rate,
                  'effective_success_rate': (
                      (len(results) - len(failed) + len(validation_only)) / len(results)
                      if results else None
                  ),
                  'per_tool': per_tool,
                  'first_receipt_success_rate':sum(first)/len(first) if first else None,
                  'recovered_error_episodes':recovered,'unrecovered_tool_names':sorted(pending)},
        'trace': {'local_audit_recorded': bool(audit), 'remote_reconciliation': 'pending'},
        'final': {'independent_checks': 'fail' if issues else 'incomplete' if harness_issues else 'pass',
                  'check_scope':'required numeric, native geometry, solver and policy receipts; no general prose validation', 'judge': 'not_run', 'judge_score': None,
                  'manual_review_required': True}}
