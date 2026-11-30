#!/usr/bin/env python3
"""Add read-only persisted evidence from this harness's disposable SQLite home."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import sqlite3

from optimization_metrics import assess

ROOT=Path(__file__).resolve().parents[2]


def enrich(directory: Path) -> list[dict]:
    previous={r['case_id']:r for r in json.loads((directory/'summary.json').read_text())} if (directory/'summary.json').exists() else {}
    remote_traces={r['case_id']:r for r in json.loads((directory/'trace-reconciliation.json').read_text())} if (directory/'trace-reconciliation.json').exists() else {}
    manifest=json.loads((directory/'manifest.json').read_text())
    frozen=Path(manifest['frozen_source']).resolve()
    if not frozen.name.startswith('webvsp-eval-') or frozen.parent!=Path('/tmp'):
        raise ValueError('Only harness-owned disposable homes under /tmp are supported')
    home=frozen/'home'
    db=sqlite3.connect(f'file:{home}/agent.db?mode=ro',uri=True)
    db.row_factory=sqlite3.Row
    spec=json.loads(Path(manifest.get('benchmark_manifest',ROOT/'agent/evals/conceptual-cases.json')).read_text())
    legacy=json.loads((ROOT/'agent/evals/complex-cases.json').read_text())
    reports=[]
    try:
        for case in spec['cases']:
            case={**case,**(legacy['cases'][case['legacy_case']] if case.get('legacy_case') else {})}
            path=directory/(case['id']+'.json')
            if not path.exists():continue
            evidence=json.loads(path.read_text())
            project=evidence.get('project_id')
            thread=evidence.get('thread_id')
            if thread:
                # A driver/network failure can happen after real model/tool work
                # but before the driver fetches audit or appends its turn record.
                # Recover persisted facts without replacing the original status.
                recovered_audit=[{**dict(r),'metadata':json.loads(r['metadata'])} for r in db.execute('SELECT * FROM a3_run_audit WHERE thread_id=? ORDER BY seq',(thread,))]
                recovered_events=[{**dict(r),'payload':json.loads(r['payload'])} for r in db.execute('SELECT * FROM a3_events WHERE thread_id=? ORDER BY seq',(thread,))]
                for key,recovered in (('audit',recovered_audit),('events',recovered_events)):
                    if len(recovered)>len(evidence.get(key,[])):
                        evidence.setdefault('harness_original_'+key,evidence.get(key,[]))
                        evidence[key]=recovered
                        evidence['persisted_'+key+'_recovered']=True
                if not evidence.get('turns'):
                    evidence.setdefault('harness_original_turns',[])
                    evidence['turns']=[{'run_id':r['id'],'status':r['status'],'source':'persisted evaluation database; elapsed time unavailable'} for r in db.execute('SELECT id,status FROM a3_runs WHERE thread_id=? ORDER BY started_at',(thread,))]
            evidence['model_calls']=[dict(r) for r in db.execute('SELECT id,kind,model,prompt_tokens,completion_tokens,ok FROM model_calls WHERE project_id=? ORDER BY at',(project,))]
            native=evidence.setdefault('native',{})
            native['sweeps']=[]
            for row in db.execute("SELECT * FROM artifacts WHERE project_id=? AND type IN ('aero_result','native_analysis_json') ORDER BY created_at",(project,)):
                raw=Path(row['path']).resolve()
                if not raw.is_relative_to(home/'artifacts'):raise ValueError('Artifact outside isolated evaluation home')
                native['sweeps'].append({'artifact':json.loads(row['payload']),'record':json.loads(raw.read_text())})
            evidence['persisted_evidence_source']='read-only evaluation database; original status retained, missing audit/events/turn identities recovered with original fields preserved'
            path.write_text(json.dumps(evidence,indent=2,ensure_ascii=False))
            report={'case_id':case['id'],**assess(case,evidence)}
            remote=remote_traces.get(case['id'])
            if remote:
                checked=remote.get('query_status')=='complete'
                report['trace'].update(remote_reconciliation=('fail' if remote['issues'] else 'pass') if checked else 'unavailable',remote=remote)
            interruption=directory/'harness-resource-interruption.json'
            if interruption.exists() and case['id'] in json.loads(interruption.read_text()).get('case_ids',[]):
                report['harness_issues'].append('documented_environment_or_harness_interruption; see harness-resource-interruption.json')
            # Preserve attribution while refreshing deterministic assessments.
            for key in ('langsmith_assessment_run_id','langsmith_reviewed_assessment_run_id','publish_error_type'):
                if key in previous.get(case['id'],{}):report[key]=previous[case['id']][key]
            reports.append(report)
    finally:db.close()
    (directory/'summary.json').write_text(json.dumps(reports,indent=2,ensure_ascii=False))
    return reports


if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('directory',type=Path)
    print(json.dumps(enrich(parser.parse_args().directory),indent=2,ensure_ascii=False))
