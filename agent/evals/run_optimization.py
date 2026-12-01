#!/usr/bin/env python3
"""Freeze backend sources, run the real provider/browser matrix, publish actual metrics."""
from __future__ import annotations

import argparse
import atexit
import json
import logging
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path
from uuid import uuid4

from evaluation_source import source_digest
from optimization_metrics import assess, deterministic_score
from resource_guard import (
    MemoryWatchdog,
    cleanup_tree,
    kill_processes,
    normalize_tmp_environment,
    require_available_memory,
    start_process,
    terminate_process,
    terminate_processes,
)

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'agent/backend'))
from app.config import load_env_file
from app.models.reasoning import configured_reasoning_effort


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--variant', required=True, choices=['v0', 'v1', 'v2'])
    parser.add_argument('--output', required=True, type=Path)
    parser.add_argument('--cases', default='C1,C2,C3,C4,C5,C6,C7,C8')
    parser.add_argument('--manifest',type=Path,default=ROOT/'agent/evals/conceptual-cases.json')
    parser.add_argument('--source',type=Path,default=ROOT)
    parser.add_argument('--port',type=int,default=8766)
    parser.add_argument('--timeout-ms', default='480000')
    parser.add_argument('--keep-frozen', action='store_true',
                        help='Keep the frozen source/home for the outer postprocessing pass.')
    args = parser.parse_args()
    normalize_tmp_environment()
    require_available_memory()
    args.output.mkdir(parents=True, exist_ok=False)
    load_env_file()
    # This harness owns its network policy; never rewrite the user's shell/deployment.
    for key in ('HTTP_PROXY','HTTPS_PROXY','ALL_PROXY','http_proxy','https_proxy','all_proxy'):
        os.environ.pop(key, None)
    logging.disable(logging.CRITICAL)  # SDK network errors can include masked credential hints.
    from langsmith import Client
    from urllib3.util.retry import Retry
    client = Client(timeout_ms=10000, retry_config=Retry(total=0))
    manifest = json.loads(args.manifest.read_text())
    legacy = json.loads((ROOT/'agent/evals/complex-cases.json').read_text())
    specs = [{**c, **(legacy['cases'][c['legacy_case']] if c.get('legacy_case') else {})} for c in manifest['cases']]
    dataset_name = 'webvsp-agent-eval-' + manifest['version']
    try:
        dataset = client.read_dataset(dataset_name=dataset_name) if client.has_dataset(dataset_name=dataset_name) else client.create_dataset(dataset_name, description='Fixed-wing engineering benchmark; independent deterministic and native checks')
        examples = {e.inputs['case_id']:e for e in client.list_examples(dataset_id=dataset.id)}
        for c in specs:
            if c['id'] not in examples:
                examples[c['id']] = client.create_example(inputs={'case_id':c['id'],'turns':c['turns']}, outputs={'output_paths':c.get('output_paths',[]),'max_model_calls':c['max_model_calls']}, dataset_id=dataset.id)
        project_name = f'webvsp-agent-eval-{args.variant}-{uuid4().hex[:8]}'
        project = client.create_project(project_name, reference_dataset_id=dataset.id, metadata={'variant':args.variant,'benchmark_version':manifest['version'],
            'reasoning_effort':configured_reasoning_effort() or 'provider_default'})
        remote = {'status':'ready','dataset_id':str(dataset.id),'project_id':str(project.id),'project_name':project_name,'url':project.url}
    except Exception as error:  # noqa: BLE001
        remote = {'status':'unavailable','error_type':type(error).__name__}
        project_name = 'webvsp-agent-eval'
        examples = {}
    (args.output/'langsmith.json').write_text(json.dumps(remote,indent=2))
    frozen = Path(tempfile.mkdtemp(prefix=f'webvsp-eval-{args.variant}-'))
    if not args.keep_frozen:
        atexit.register(cleanup_tree, frozen)
    active: list[subprocess.Popen] = []
    watchdog = MemoryWatchdog(
        lambda: active,
        on_trigger=lambda reason: kill_processes(active),
    )
    watchdog.start()
    def _terminate(signum, _frame):
        terminate_processes(active, timeout=10)
        cleanup_tree(frozen, keep=args.keep_frozen)
        raise SystemExit(128 + signum)
    signal.signal(signal.SIGTERM, _terminate)
    shutil.copytree(args.source/'agent/backend/app',frozen/'agent/backend/app', ignore=shutil.ignore_patterns('__pycache__'))
    shutil.copytree(args.source/'agent/skills',frozen/'agent/skills')
    env = {**os.environ,'PYTHONPATH':str(frozen/'agent/backend'),'WEBVSP_AGENT_HOME':str(frozen/'home'),
           'WEBVSP_EVAL_MANIFEST':str(args.manifest.resolve()),'WEBVSP_AGENT_VARIANT':args.variant,'WEBVSP_AGENT_FIXED_PROVIDER':'1','WEBVSP_EMBED_PROVIDER':'lexical',
           'WEBVSP_AGENT_TRACE_AUDIT':'1','WEBVSP_AGENT_CORS_ORIGINS':os.environ.get('WEBVSP_EVAL_FRONTEND','http://127.0.0.1:5194'),
           'LANGSMITH_PROJECT':project_name,'LANGSMITH_TRACING':'true' if remote['status']=='ready' else 'false',
           'WEBVSP_LANGSMITH_EVAL_RUN_ID':args.output.name,'WEBVSP_EVAL_CASES':args.cases,'WEBVSP_EVAL_TIMEOUT_MS':args.timeout_ms,'WEBVSP_EVAL_BACKEND':f'http://127.0.0.1:{args.port}',
           'WEBVSP_TEST_CHROMIUM':os.environ.get('WEBVSP_TEST_CHROMIUM','/home/togo/.cache/ms-playwright/chromium-1255/chrome-linux64/chrome')}
    selected = [case for case in specs if case['id'] in args.cases.split(',')]
    if len(selected) == 1:
        env['WEBVSP_EVAL_CASE_ID'] = selected[0]['id']
    (args.output/'manifest.json').write_text(json.dumps({
        'variant':args.variant,
        'source_commit':(args.source/'.eval-revision').read_text().strip() if (args.source/'.eval-revision').exists()
                       else subprocess.check_output(['git','rev-parse','HEAD'],cwd=ROOT,text=True).strip(),
        'frozen_source':str(frozen),'backend_and_skills_sha256':source_digest(frozen),
        'benchmark_manifest':str(args.manifest.resolve()),'benchmark_version':manifest['version'],
        'model':manifest['model'],'cases':args.cases,'timeout_ms':int(args.timeout_ms),
        'reasoning_effort':configured_reasoning_effort() or 'provider_default',
        'phase_reasoning_effort':{phase:os.environ.get('WEBVSP_AGENT_REASONING_'+phase.upper())
                                  for phase in ('design','analysis','delivery')},
        'judge':'not_configured','tool_surface':'consolidated_v2',
        'frontend':os.environ.get('WEBVSP_EVAL_FRONTEND','http://127.0.0.1:5194'),
    },indent=2))
    with (args.output/'backend.log').open('w') as log:
        server = start_process([sys.executable,'-m','uvicorn','app.api.entry:app','--host','127.0.0.1','--port',str(args.port),'--log-level','error'],cwd=frozen/'agent/backend',env=env,stdout=log,stderr=log)
        active.append(server)
        try:
            for _ in range(90):
                try:
                    with urllib.request.urlopen(f'http://127.0.0.1:{args.port}/api/health',timeout=1): break
                except Exception:  # noqa: BLE001
                    time.sleep(.5)
            run = start_process(['node','scripts/e2e/agent-optimization-run.mjs',str(args.output)],cwd=ROOT/'web/frontend',env=env)
            active.append(run)
            try:
                code = run.wait()
            finally:
                terminate_process(run)
            print('BROWSER_DRIVER_EXIT',code,flush=True)
        finally:
            terminate_process(server, timeout=40)
            active.clear()
            watchdog.stop()
    if watchdog.reason:
        (args.output/'oom_guard.json').write_text(json.dumps({
            'triggered': True,
            'reason': watchdog.reason,
        }, indent=2)+'\n')
    reports = []
    for c in specs:
        path = args.output/(c['id']+'.json')
        if not path.exists(): continue
        evidence=json.loads(path.read_text()); report={'case_id':c['id'],**assess(c,evidence)}
        if remote['status']=='ready':
            try:
                rid=uuid4()
                client.create_run(name=f"{args.variant}.{c['id']}.assessment",inputs={'case_id':c['id']},outputs=report,run_type='chain',id=rid,project_name=project_name,reference_example_id=examples[c['id']].id,extra={'metadata':{'variant':args.variant,'webvsp_run_ids':[t['run_id'] for t in evidence.get('turns',[])],'span_role':'independent_assessment'}})
                client.update_run(rid,end_time=__import__('datetime').datetime.now(__import__('datetime').timezone.utc))
                client.create_feedback(rid,'deterministic_pass',score=deterministic_score(report),session_id=remote['project_id'],comment='Independent checks only; fixture failures unscored; manual and judge scores not inferred')
                report['langsmith_assessment_run_id']=str(rid)
            except Exception as error:  # noqa: BLE001
                report['publish_error_type']=type(error).__name__
        reports.append(report)
    (args.output/'summary.json').write_text(json.dumps(reports,indent=2,ensure_ascii=False))
    cleanup_tree(frozen, keep=args.keep_frozen)
    print(json.dumps({'output':str(args.output),'cases':len(reports),'langsmith':remote},ensure_ascii=False),flush=True)


if __name__ == '__main__': main()
