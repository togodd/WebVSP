#!/usr/bin/env python3
"""Reconcile actual remote native spans with local events and operational audit."""
from __future__ import annotations

from collections import Counter
import json
import re
import time


def _meta(run):
    return (run.get('extra') or {}).get('metadata') or {}


def _usage(run: dict, issues: list[str]) -> tuple[int, int]:
    """Use recorded usage when LangSmith has not populated aggregate counters.

    Server projections can contain zero aggregate counters while the callback's
    exact usage is already in extra.metadata.usage_metadata. Nonzero conflicting
    sources remain a reconciliation failure; they must not be hidden by fallback.
    """
    values = []
    for aggregate, key in [('prompt_tokens', 'input_tokens'),
                           ('completion_tokens', 'output_tokens')]:
        candidates = [run.get(aggregate),
                      (run.get('usage_metadata') or {}).get(key),
                      (_meta(run).get('usage_metadata') or {}).get(key)]
        valid = [value for value in candidates if type(value) is int and value >= 0]
        positive = {value for value in valid if value > 0}
        if len(positive) > 1:
            issues.append('remote_usage_conflict:' + str(run['id']) + ':' + key)
        if not valid:
            issues.append('remote_usage_missing:' + str(run['id']) + ':' + key)
        values.append(next((value for value in valid if value > 0), 0))
    return values[0], values[1]


def _http_status(error: BaseException) -> int | None:
    for value in (getattr(error, 'status_code', None), getattr(error, 'status', None)):
        if type(value) is int and 100 <= value <= 599:
            return value
    found = re.search(r'\b(429|500|502|503|504)\b', str(error))
    return int(found.group(1)) if found else None


def _retry_call(call, *, attempts: int = 4, base_delay: float = .5, sleep=time.sleep):
    """Retry read-only LangSmith projections with bounded exponential backoff."""
    last = None
    for index in range(max(1, attempts)):
        try:
            return call()
        except Exception as error:
            last = error
            if _http_status(error) not in {429, 500, 502, 503, 504} or index + 1 >= attempts:
                raise
            sleep(base_delay * (2 ** index))
    raise last


def reconcile(runs: list[dict], evidence: dict) -> dict:
    issues = []
    ids = {str(r['id']):r for r in runs}
    llms = [r for r in runs if r.get('run_type') == 'llm']
    tools = [r for r in runs if r.get('name') == 'webvsp.tool.dispatch']
    audit = evidence.get('audit', [])
    model_rows = [r['metadata'] for r in audit if r['kind'] == 'model_finished']
    dispatch_rows = [r['metadata'] for r in audit if r['kind'] == 'tool_entered']
    for r in runs:
        meta = _meta(r)
        if meta.get('session_id') != evidence.get('thread_id') or meta.get('thread_id') != evidence.get('thread_id'):
            issues.append('missing_thread_metadata:' + str(r['id']))
        parent = r.get('parent_run_id')
        if parent and str(parent) not in ids:
            issues.append('missing_parent:' + str(r['id']))
        if r.get('name') in {'browser.rpc','vspaero.isolated_sweep'}:
            seen=set()
            while parent and str(parent) in ids and str(parent) not in seen:
                seen.add(str(parent))
                ancestor=ids[str(parent)]
                if ancestor.get('name')=='webvsp.tool.dispatch':break
                parent=ancestor.get('parent_run_id')
            else:
                issues.append('native_span_without_tool_ancestor:'+str(r['id']))
    if len(llms) != len(model_rows):
        issues.append('model_count_mismatch')
    actual = Counter(((r.get('extra') or {}).get('metadata') or {}).get('call_id') for r in tools)
    expected = Counter(r.get('call_id') for r in dispatch_rows)
    if actual != expected:
        issues.append('tool_dispatch_mismatch')
    returned={r['metadata'].get('call_id'):r['metadata'] for r in audit if r['kind']=='tool_returned'}
    receipts={e['payload'].get('call_id'):e['payload'] for e in evidence.get('events',[]) if e['type']=='tool_result'}
    for r in tools:
        key=_meta(r).get('call_id')
        local=returned.get(key)
        remote=(r.get('outputs') or {}).get('ok')
        if local and type(remote) is not bool:
            issues.append('tool_outcome_missing:'+str(key))
        if local and type(remote) is bool and remote!=local.get('ok'):
            issues.append('tool_outcome_mismatch:'+str(key))
        if local and key in receipts and type(receipts[key].get('ok')) is bool and local.get('ok')!=receipts[key]['ok']:
            issues.append('event_outcome_mismatch:'+str(key))
    browser_rows=[r['metadata'] for r in audit if r['kind']=='browser_finished']
    browser_runs=[r for r in runs if r.get('name')=='browser.rpc']
    if Counter(r.get('rpc_id') for r in browser_rows)!=Counter(_meta(r).get('rpc_id') for r in browser_runs):
        issues.append('browser_rpc_mismatch')
    remote_usage = [_usage(r, issues) for r in llms]
    totals = {'local_input':sum(r.get('input_tokens') or 0 for r in model_rows),
              'local_output':sum(r.get('output_tokens') or 0 for r in model_rows),
              'remote_input':sum(value[0] for value in remote_usage),
              'remote_output':sum(value[1] for value in remote_usage)}
    if totals['local_input'] != totals['remote_input'] or totals['local_output'] != totals['remote_output']:
        issues.append('token_mismatch')
    persisted=evidence.get('model_calls')
    if persisted is not None:
        if len(persisted)!=len(model_rows):issues.append('persisted_model_count_mismatch')
        if sum(r.get('prompt_tokens') or 0 for r in persisted)!=totals['local_input'] or sum(r.get('completion_tokens') or 0 for r in persisted)!=totals['local_output']:
            issues.append('persisted_token_mismatch')
    if not runs: issues.append('no_remote_trace')
    return {'issues':issues,'span_count':len(runs),'model_calls':len(llms),'dispatches':len(tools),
            'browser_rpcs':len(browser_runs),'persisted_model_calls_checked':persisted is not None,'tokens':totals}


def main():
    import argparse
    from itertools import islice
    import os
    from pathlib import Path
    import sys
    parser=argparse.ArgumentParser();parser.add_argument('directory',type=Path)
    parser.add_argument('--cases',default=','.join('C'+str(i) for i in range(1,13)))
    args=parser.parse_args()
    sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'backend'))
    from app.config import load_env_file
    load_env_file()
    for k in ('HTTP_PROXY','HTTPS_PROXY','ALL_PROXY','http_proxy','https_proxy','all_proxy'):os.environ.pop(k,None)
    from langsmith import Client
    import logging
    from urllib3.util.retry import Retry
    logging.disable(logging.CRITICAL)
    c=Client(timeout_ms=10000,retry_config=Retry(
        total=4, connect=2, read=2, status=4, backoff_factor=1,
        status_forcelist=(429, 500, 502, 503, 504), allowed_methods=None,
        respect_retry_after_header=True,
    ))
    remote=json.loads((args.directory/'langsmith.json').read_text())
    # Fetch small per-thread projections, checkpoint completed cases, and stop on
    # a remote error. A quota error is not evidence of a correct or broken trace.
    report_path=args.directory/'trace-reconciliation.json'
    previous=json.loads(report_path.read_text()) if report_path.exists() else []
    report={r['case_id']:r for r in previous}
    for path in sorted(args.directory.glob('C*.json')):
        if path.stem not in args.cases.split(','):continue
        evidence=json.loads(path.read_text())
        if not evidence.get('turns'):continue
        run_ids={t['run_id'] for t in evidence['turns']}
        query='and(eq(metadata_key,"thread_id"),eq(metadata_value,'+json.dumps(evidence['thread_id'])+'))'
        cache=args.directory/(path.stem+'-remote-spans.json')
        projection=args.directory/(path.stem+'-remote-projection.json')
        try:
            if cache.exists():all_runs=json.loads(cache.read_text())
            else:
                # The API caps each requested page; islice bounds the complete
                # cursor stream without sending an invalid 5000-row page limit.
                all_runs=json.loads(projection.read_text()) if projection.exists() else _retry_call(lambda: [
                    r.model_dump(mode='json') for r in islice(c.list_runs(project_id=remote['project_id'],filter=query,
                    select=['id','name','run_type','parent_run_id','extra','prompt_tokens','completion_tokens']),5001)])
                if len(all_runs)>5000:raise ValueError('Trace projection limit reached')
                projection.write_text(json.dumps(all_runs))
                outcome_rows=_retry_call(lambda: list(islice(c.list_runs(project_id=remote['project_id'],
                    filter='and('+query+',eq(name,"webvsp.tool.dispatch"))',select=['id','outputs']),5001)))
                if len(outcome_rows)>5000:raise ValueError('Outcome projection limit reached')
                outcomes={str(r.id):r.outputs for r in outcome_rows}
                for r in all_runs:
                    if str(r['id']) in outcomes:r['outputs']=outcomes[str(r['id'])]
                cache.write_text(json.dumps(all_runs))
            runs=[r for r in all_runs if _meta(r).get('webvsp_run_id') in run_ids]
            report[path.stem]={'case_id':path.stem,'query_status':'complete',**reconcile(runs,evidence)}
        except Exception as error:
            # Classify without exposing the SDK's URL, headers or body.
            import re
            status=re.search(r'\b(400|401|403|404|408|429|500|502|503|504)\b',str(error))
            report[path.stem]={'case_id':path.stem,'query_status':'unavailable','error_type':type(error).__name__,
                              'http_status':int(status.group()) if status else None,'issues':None}
            report_path.write_text(json.dumps(list(report.values()),indent=2))
            break
        report_path.write_text(json.dumps(list(report.values()),indent=2))
    print(json.dumps(list(report.values()),indent=2))


if __name__=='__main__':main()
