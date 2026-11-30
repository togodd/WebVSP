#!/usr/bin/env python3
"""Build a bounded report index from actual completed evaluation receipts."""
from __future__ import annotations

import argparse
import json
from pathlib import Path


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('directories',nargs='+',type=Path)
    parser.add_argument('--output',required=True,type=Path)
    parser.add_argument('--archive',type=Path)
    args=parser.parse_args()
    result={'model':'deepseek-v4.1-flash','judge_score':None,
        'engineering_acceptance':'not_met','human_engineer_signoff':False,
        'scope':'deterministic receipts and agent-executed qualitative review; no aggregate success rate inferred across different harnesses/budgets',
        'raw_archive':str(args.archive) if args.archive else None,'experiments':[]}
    for directory in args.directories:
        manifest=json.loads((directory/'manifest.json').read_text())
        remote=json.loads((directory/'langsmith.json').read_text())
        reports=json.loads((directory/'summary.json').read_text())
        traces=json.loads((directory/'trace-reconciliation.json').read_text()) if (directory/'trace-reconciliation.json').exists() else []
        rows=[]
        for report in reports:
            evidence=json.loads((directory/(report['case_id']+'.json')).read_text())
            rows.append({'case_id':report['case_id'],'status':evidence['status'],**{k:v for k,v in report.items() if k!='case_id'},
                         'remote_trace':next((r for r in traces if r['case_id']==report['case_id']),{'query_status':'not_checked'})})
        recoveries=json.loads((directory/'harness-approval-recovery.json').read_text()) if (directory/'harness-approval-recovery.json').exists() else []
        interruption=json.loads((directory/'harness-resource-interruption.json').read_text()) if (directory/'harness-resource-interruption.json').exists() else None
        result['experiments'].append({'name':directory.name,'source_commit':manifest['source_commit'],
            'timeout_ms':manifest['timeout_ms'],'frontend':manifest['frontend'],
            'tool_surface':manifest.get('tool_surface',manifest.get('tool_disclosure','unknown')),
            'langsmith':remote,'approval_recovery':recoveries,'resource_interruption':interruption,
            'cases':rows,'unrecorded_cases':sorted(set(manifest['cases'].split(','))-{r['case_id'] for r in reports})})
    args.output.write_text(json.dumps(result,indent=2,ensure_ascii=False))
    print(json.dumps({'experiments':len(result['experiments']),'recorded_cases':sum(len(r['cases']) for r in result['experiments']),
        'judge_score':None,'engineering_acceptance':result['engineering_acceptance']}))


if __name__=='__main__':main()
