"""Independent, manifest-driven acceptance. Runtime completion alone is not a pass."""
from __future__ import annotations
from collections import Counter
import math

# Historical receipt keys stay readable while only public tool names are executable.
PUBLIC_FAMILIES = {
    'knowledge': {'skill.load','kb.search','memory.propose'},
    'vsp_design': {'design_candidate_create','design_component_edit'},
    'vsp_base': {'design_snapshot','design_new_base'},
    'workspace': {'workspace_save_candidate','workspace_write_text','workspace_mkdir','workspace_apply_change','design_candidate_apply','model_open'},
}
DESIGN_EFFECTS = {'design_candidate_create','design_component_edit','design_candidate_apply','model_open','vsp_python','vsp_study','vsp_trim','workspace_write_text','workspace_apply_change','workspace_restore','workspace_save_candidate'}


def assess(spec: dict, evidence: dict) -> dict:
    checks = []
    def check(name, passed, detail=None):
        checks.append({'check':name,'passed':bool(passed),'detail':detail})
    events = evidence.get('events') or []
    receipts = [e.get('payload',{}) for e in events if e.get('type')=='tool_result']
    calls = [e.get('payload',{}) for e in events if e.get('type')=='tool_call']
    tools = {p.get('tool') for p in calls} | {p.get('tool') for p in receipts}
    for public, names in PUBLIC_FAMILIES.items():
        if tools & names: tools.add(public)
    native = evidence.get('native') or {}
    check('terminal_status', evidence.get('status')==spec.get('expected_status','done'), evidence.get('status'))
    check('no_harness_error', not native.get('error'), native.get('error'))
    models = [r.get('metadata',{}) for r in evidence.get('audit',[]) if r.get('kind')=='model_finished']
    check('model_calls_recorded', bool(models), len(models))
    check('model_call_budget', len(models)<=spec['max_model_calls'], len(models))
    if spec.get('expected_status')=='waiting_question':
        check('durable_question', any(e.get('type')=='question_requested' for e in events))
    if spec.get('forbid_design'):
        check('read_only_task', not tools & DESIGN_EFFECTS, sorted(tools & DESIGN_EFFECTS))
    for tool in spec.get('required_tools',[]):
        check('tool:'+tool, tool in tools)
    stats = Counter(p.get('tool') for p in receipts)
    failures = Counter(p.get('tool') for p in receipts if not p.get('ok'))
    check('tool_reliability', all(failures[k]/n<.25 for k,n in stats.items() if n>=3), dict(failures))
    # Audit measures the actual serialized ToolMessage, including non-ASCII bytes.
    sizes = [r.get('metadata',{}).get('message_bytes',0) for r in evidence.get('audit',[]) if r.get('kind')=='tool_returned']
    check('tool_message_utf8_bound', all(n<=3500 for n in sizes), max(sizes,default=0))
    saved = []
    for path in spec.get('output_paths',[]):
        reopened = native.get(path) or {}
        check('native_reopen:'+path, reopened.get('geometry_count',0)>0 and bool(reopened.get('sha256')))
        saved.append(reopened)
        matching = [p.get('data',{}) for p in receipts if p.get('tool')=='workspace_save_candidate' and p.get('ok') and '/work/'+str(p.get('data',{}).get('path','')).removeprefix('/work/')==path]
        check('durable_receipt:'+path, any(d.get('durability_status')=='verified' and d.get('effect_state')=='committed' and d.get('durable_sha256')==reopened.get('sha256') for d in matching))
    target = next((s for s in reversed(saved) if s.get('geometries')), {})
    geometries = target.get('geometries',[])
    for i, rule in enumerate(spec.get('geometry_checks',[])):
        rows = [g for g in geometries if (not rule.get('name') or rule['name'].casefold() in g.get('name','').casefold()) and (not rule.get('type') or g.get('type','').casefold()==rule['type'].casefold())]
        if rule.get('largest_by') and rows:
            def magnitude(geom):
                values=[p.get('value') for p in geom.get('parameters',[]) if p.get('name')==rule['largest_by']]
                return values[0] if len(values)==1 and type(values[0]) in (int,float) and math.isfinite(values[0]) else -math.inf
            rows=[max(rows,key=magnitude)]
        if 'minimum_count' in rule:
            passed = len(rows)>=rule['minimum_count']
        else:
            values = [p.get('value') for g in rows for p in g.get('parameters',[]) if p.get('name')==rule['parameter']]
            passed = len(values)==1 and type(values[0]) in (int,float) and math.isclose(values[0],rule['value'],abs_tol=rule['tolerance'],rel_tol=0)
        check(f'geometry:{i}',passed,rule)
    baseline = native.get('baseline') or {}
    def signature(geom):
        return {'id':geom.get('id'),'type':geom.get('type'),'parent':geom.get('parent'),
                'parameters':{p.get('id'):p.get('value') for p in geom.get('native_parameters',geom.get('parameters',[]))},
                'airfoils':geom.get('airfoils'),'subsurfaces':geom.get('subsurfaces'),'xsecs':geom.get('xsecs')}
    for name in spec.get('protected_names',[]):
        before = [g for g in baseline.get('geometries',[]) if g.get('name')==name]
        after = [g for g in geometries if g.get('name')==name]
        check('protected:'+name,len(before)==len(after)==1 and signature(before[0])==signature(after[0]))
    if spec.get('preserve_controls_and_sets'):
        check('protected:control_groups', 'control_groups' in baseline and baseline['control_groups']==target.get('control_groups'))
        check('protected:named_sets', 'named_sets' in baseline and baseline['named_sets']==target.get('named_sets'))
    for path in spec.get('preserve_after_first',[]):
        first = (native.get('hashes_after_turn_one') or {}).get(path)
        check('history_unchanged:'+path,bool(first) and first==(native.get('hashes_after') or {}).get(path))
    entries = native.get('sweeps',[])
    records = [r.get('record',{}) for r in entries]
    saved_hashes = {item.get('sha256') for item in saved if item.get('sha256')}
    for analysis in spec.get('required_analyses',[]):
        matches = [r for r in records if r.get('analysis')==analysis]
        check('native_analysis:'+analysis, bool(matches) and all(r.get('snapshot_sha256') for r in matches))
        if saved_hashes:
            check('analysis_lineage:'+analysis,
                  bool(matches) and all(r.get('snapshot_sha256') in saved_hashes for r in matches))
    for rule in spec.get('required_studies',[]):
        matches=[entry for entry in entries if entry.get('artifact',{}).get('metadata',{}).get('analysis')==rule['kind']]
        check('study_evidence:'+rule['kind'],bool(matches))
        if saved_hashes:
            check('study_lineage:'+rule['kind'], bool(matches) and all(
                entry.get('artifact',{}).get('metadata',{}).get('snapshot_sha256') in saved_hashes
                for entry in matches))
        for entry in matches:
            report=entry.get('record',{}); config=report.get('configuration',{})
            usage=report.get('solver_launches')
            check('study_budget',type(usage) is int and 0<=usage<=rule['max_solver_launches'],usage)
            check('study_outcome',report.get('converged') is True or rule.get('allow_failure') and bool(report.get('failure')))
            if report.get('converged') is not True:
                continue
            if rule['kind']=='trim':
                residuals=report.get('residuals',{})
                check('trim_residuals',all(type(residuals.get(key)) in (int,float) and math.isfinite(residuals[key]) and abs(residuals[key])<=config.get('tolerance',0) for key in ('cl','cmy')))
                check('trim_bounds',all(len(config.get(key,[]))==2 and config[key][0]<=report.get(value,math.inf)<=config[key][1] for key,value in [('alpha_bounds_deg','alpha_deg'),('deflection_bounds_deg','deflection_deg')]))
            if rule.get('objective'):
                metric=rule['metric']; samples=report.get('samples',[])
                values=[row.get(metric) for row in samples]
                finite_values=bool(values) and all(type(v) in (int,float) and math.isfinite(v) for v in values)
                best=report.get('best',{}).get(metric)
                check('study_objective',config.get('objective')==rule['objective'] and finite_values and best==(max(values) if rule['objective']=='maximize' else min(values)))
    for extension in spec.get('required_exports',[]):
        products = [p for entry in entries for p in entry.get('artifact',{}).get('metadata',{}).get('products',[])
                    if p.get('name','').lower().endswith('.'+extension)]
        verified = {p.get('artifact_ref') for p in native.get('product_verifications',[]) if p.get('ok')}
        check('export:'+extension,bool(products) and all(p.get('sha256') and p.get('size_bytes',p.get('size',0))>0 and p.get('artifact_ref') in verified for p in products))
    for r in records:
        if r.get('analysis')=='vspaero_sweep':
            data = r.get('data') or {}
            rows = data.get('cases') or [row for run in data.get('runs',[]) for row in (run.get('data') or {}).get('cases',[])]
            check('aero_finite_positive_drag',bool(rows) and all(
                type(row.get('cl')) in (int,float) and math.isfinite(row['cl'])
                and type(row.get('cd')) in (int,float) and math.isfinite(row['cd']) and row['cd']>0
                for row in rows))
            check('aero_convergence_evidence',bool(rows) and all(type(row.get('log10_max_residual')) in (int,float) and row['log10_max_residual']<=-2 for row in rows))
    return {'passed':all(c['passed'] for c in checks),'checks':checks,'model_calls':len(models),
        'solver_launches':sum(p.get('data',{}).get('solver_launches',0) or 0 for p in receipts if p.get('tool') in {'vsp_analyze','vsp_trim','vsp_study','vsp_python'}),
        'input_tokens':sum(m.get('input_tokens') or 0 for m in models),'output_tokens':sum(m.get('output_tokens') or 0 for m in models),
        'independent_judge':None,'manual_engineering_review':None,'elapsed_ms':evidence.get('elapsed_ms')}
