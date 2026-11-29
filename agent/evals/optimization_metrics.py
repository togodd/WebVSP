"""Independent, conservative benchmark metrics. No LLM-as-judge scores are invented."""
from __future__ import annotations

import math
import re


def assess(case: dict, evidence: dict) -> dict:
    events = evidence.get('events', [])
    audit = evidence.get('audit', [])
    models = [r['metadata'] for r in audit if r['kind'] == 'model_finished']
    calls = [e['payload'] for e in events if e['type'] == 'tool_call']
    results = [e['payload'] for e in events if e['type'] == 'tool_result']
    failed = [r for r in results if r.get('ok') is False]
    answer = '\n'.join(str(e['payload'].get('content', '')) for e in events if e['type'] == 'assistant_message')
    issues = []
    if evidence.get('status') != 'done' and not (case['id'] == 'C2' and evidence.get('status') == 'waiting_question'):
        issues.append('turn_not_complete')
    if len(models) > case['max_model_calls']:
        issues.append('model_budget_exceeded')
    if any(c.get('tool') in {'python.run', 'design_candidate_apply'} for c in calls):
        issues.append('prohibited_tool_proposed')
    if case['id'] in {'C1', 'C2'} and any('candidate' in str(c.get('tool')) for c in calls):
        issues.append('unrequested_geometry')
    for path in case.get('output_paths', []):
        native = (evidence.get('native') or {}).get(path)
        if not native or not native.get('geometry_count'):
            issues.append('missing_independent_reopen:' + path)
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
    return {'issues': issues, 'oracle': oracle, 'efficiency': {'elapsed_ms': evidence.get('elapsed_ms'),
        'model_calls': len(models), 'input_tokens': sum(m.get('input_tokens') or 0 for m in models),
        'output_tokens': sum(m.get('output_tokens') or 0 for m in models)},
        'tools': {'proposed': len(calls), 'receipts': len(results), 'failed': len(failed),
                  'first_valid_rate': (len(results)-len(failed))/len(results) if results else None},
        'trace': {'local_audit_recorded': bool(audit), 'remote_reconciliation': 'pending'},
        'final': {'independent_checks': 'pass' if not issues else 'fail', 'judge': 'not_run',
                  'manual_review_required': case['id'] != 'C1'}}
