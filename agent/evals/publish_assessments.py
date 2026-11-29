#!/usr/bin/env python3
"""Publish reviewed deterministic receipts; never infer an engineering judge score."""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import hashlib
import json
import logging
import os
from pathlib import Path
import sys
from uuid import uuid4

from optimization_metrics import deterministic_score


def main():
    parser=argparse.ArgumentParser();parser.add_argument('directory',type=Path);args=parser.parse_args()
    sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'backend'))
    from app.config import load_env_file
    load_env_file()
    for k in ('HTTP_PROXY','HTTPS_PROXY','ALL_PROXY','http_proxy','https_proxy','all_proxy'):os.environ.pop(k,None)
    logging.disable(logging.CRITICAL)
    from langsmith import Client
    from urllib3.util.retry import Retry
    client=Client(timeout_ms=10000,retry_config=Retry(total=0))
    remote=json.loads((args.directory/'langsmith.json').read_text())
    if remote['status']!='ready':raise ValueError('No authorized evaluation project is recorded')
    manifest=json.loads((args.directory/'manifest.json').read_text())
    reports=json.loads((args.directory/'summary.json').read_text());published=[]
    try:
        examples={e.inputs['case_id']:e for e in client.list_examples(dataset_id=remote['dataset_id'])}
        for report in reports:
            cid=report['case_id'];evidence=json.loads((args.directory/(cid+'.json')).read_text())
            rid=uuid4()
            client.create_run(name=f"{manifest['variant']}.{cid}.assessment.reviewed",id=rid,run_type='chain',
                project_name=remote['project_name'],reference_example_id=examples[cid].id,
                inputs={'case_id':cid,'source_commit':manifest['source_commit']},outputs=report,
                extra={'metadata':{'span_role':'independent_assessment','judge_score':None,
                    'evidence_sha256':hashlib.sha256((args.directory/(cid+'.json')).read_bytes()).hexdigest(),
                    'webvsp_run_ids':[t['run_id'] for t in evidence.get('turns',[])],
                    'assessment_supersedes':report.get('langsmith_assessment_run_id')}})
            client.update_run(rid,end_time=datetime.now(timezone.utc))
            client.create_feedback(rid,'deterministic_pass',score=deterministic_score(report),session_id=remote['project_id'],
                comment='Required deterministic checks only. Harness limitations are unscored. General engineering prose is not graded; independent judge intentionally not configured.')
            report['langsmith_reviewed_assessment_run_id']=str(rid);published.append(cid)
    except Exception as error:
        # Do not print SDK exception bodies, which can include credential hints.
        (args.directory/'reviewed-publication.json').write_text(json.dumps({'published':published,'error_type':type(error).__name__},indent=2))
    else:
        (args.directory/'reviewed-publication.json').write_text(json.dumps({'published':published,'status':'complete'},indent=2))
    (args.directory/'summary.json').write_text(json.dumps(reports,indent=2,ensure_ascii=False))
    print(json.dumps({'directory':str(args.directory),'published':published}))


if __name__=='__main__':main()
