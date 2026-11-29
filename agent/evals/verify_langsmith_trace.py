#!/usr/bin/env python3
"""Reconcile actual remote native spans with local events and operational audit."""
from __future__ import annotations

from collections import Counter
import json


def reconcile(runs: list[dict], evidence: dict) -> dict:
    issues = []
    ids = {str(r['id']) for r in runs}
    llms = [r for r in runs if r.get('run_type') == 'llm']
    tools = [r for r in runs if r.get('name') == 'webvsp.tool.dispatch']
    audit = evidence.get('audit', [])
    model_rows = [r['metadata'] for r in audit if r['kind'] == 'model_finished']
    dispatch_rows = [r['metadata'] for r in audit if r['kind'] == 'tool_entered']
    for r in runs:
        meta = (r.get('extra') or {}).get('metadata') or {}
        if meta.get('session_id') != evidence.get('thread_id') or meta.get('thread_id') != evidence.get('thread_id'):
            issues.append('missing_thread_metadata:' + str(r['id']))
        parent = r.get('parent_run_id')
        if parent and str(parent) not in ids:
            issues.append('missing_parent:' + str(r['id']))
    if len(llms) != len(model_rows):
        issues.append('model_count_mismatch')
    actual = Counter(((r.get('extra') or {}).get('metadata') or {}).get('call_id') for r in tools)
    expected = Counter(r.get('call_id') for r in dispatch_rows)
    if actual != expected:
        issues.append('tool_dispatch_mismatch')
    totals = {'local_input':sum(r.get('input_tokens') or 0 for r in model_rows),
              'local_output':sum(r.get('output_tokens') or 0 for r in model_rows),
              'remote_input':sum(r.get('prompt_tokens') or ((r.get('usage_metadata') or {}).get('input_tokens') or 0) for r in llms),
              'remote_output':sum(r.get('completion_tokens') or ((r.get('usage_metadata') or {}).get('output_tokens') or 0) for r in llms)}
    if totals['local_input'] != totals['remote_input'] or totals['local_output'] != totals['remote_output']:
        issues.append('token_mismatch')
    if not runs: issues.append('no_remote_trace')
    return {'issues':issues,'span_count':len(runs),'model_calls':len(llms),'dispatches':len(tools),'tokens':totals}


def main():
    import argparse
    import os
    from pathlib import Path
    import sys
    parser=argparse.ArgumentParser();parser.add_argument('directory',type=Path);args=parser.parse_args()
    sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'backend'))
    from app.config import load_env_file
    load_env_file()
    for k in ('HTTP_PROXY','HTTPS_PROXY','ALL_PROXY','http_proxy','https_proxy','all_proxy'):os.environ.pop(k,None)
    from langsmith import Client
    c=Client(timeout_ms=10000)
    remote=json.loads((args.directory/'langsmith.json').read_text())
    report=[]
    for path in sorted(args.directory.glob('C[1-8].json')):
        evidence=json.loads(path.read_text())
        if not evidence.get('turns'):continue
        run_ids={t['run_id'] for t in evidence['turns']}
        runs=[r.model_dump(mode='json') for r in c.list_runs(project_name=remote['project_name'])
              if ((r.extra or {}).get('metadata') or {}).get('webvsp_run_id') in run_ids]
        report.append({'case_id':path.stem,**reconcile(runs,evidence)})
    (args.directory/'trace-reconciliation.json').write_text(json.dumps(report,indent=2))
    print(json.dumps(report,indent=2))


if __name__=='__main__':main()
