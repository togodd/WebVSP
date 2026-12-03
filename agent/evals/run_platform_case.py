#!/usr/bin/env python3
"""Freeze backend sources, run the real provider/browser matrix, publish actual metrics."""
from __future__ import annotations

import argparse
import json
import logging
import os
import shutil
import signal
import subprocess
import sys
import tempfile
from pathlib import Path
from uuid import uuid4

from evaluation_source import source_digest
from platform_metrics import assess
from resource_guard import (
    MemoryWatchdog,
    cleanup_tree,
    kill_processes,
    normalize_tmp_environment,
    require_available_memory,
    start_process,
    terminate_processes,
    wait_for_http,
)

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'agent/backend'))
from app.config import load_env_file
from app.models.reasoning import configured_reasoning_effort


def case_health(response, expected_home):
    body = json.load(response)
    return isinstance(body, dict) and body.get('status') == 'ok' and body.get('home') == expected_home


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--output', required=True, type=Path)
    parser.add_argument('--cases', default='E1,E2,E3,E4,E5,E6,E7,E8,E9')
    parser.add_argument('--manifest',type=Path,default=ROOT/'agent/evals/platform-cases.json')
    parser.add_argument('--source',type=Path,default=ROOT)
    parser.add_argument('--port',type=int,default=8766)
    parser.add_argument('--timeout-ms', default='480000')
    parser.add_argument('--keep-frozen', action='store_true',
                        help='Keep the frozen source and case home for debugging.')
    args = parser.parse_args()
    manifest = json.loads(args.manifest.read_text())
    specs = manifest['cases']
    requested = args.cases.split(',')
    selected = [case for case in specs if case['id'] in requested]
    if len(selected) != len(requested):
        parser.error('--cases must name distinct cases from the manifest')
    normalize_tmp_environment()
    require_available_memory()
    args.output.mkdir(parents=True, exist_ok=False)
    load_env_file()
    # Keep provider proxy settings while routing disposable local services directly.
    local_hosts = 'localhost,127.0.0.1,::1'
    for key in ('NO_PROXY', 'no_proxy'):
        configured = os.environ.get(key, '')
        os.environ[key] = ','.join(filter(None, (configured, local_hosts)))
    logging.disable(logging.CRITICAL)  # SDK network errors can include masked credential hints.
    remote = {'status':'runtime_tracing_only' if os.getenv('LANGSMITH_TRACING','').lower()=='true' else 'disabled'}
    project_name = 'webvsp-platform-eval-' + uuid4().hex[:8]
    (args.output/'langsmith.json').write_text(json.dumps(remote,indent=2))
    frozen = Path(tempfile.mkdtemp(prefix='webvsp-platform-eval-'))
    active: list[subprocess.Popen] = []
    watchdog = MemoryWatchdog(lambda: active, on_trigger=lambda _reason: kill_processes(active))
    code = 1
    failure = None
    tearing_down = False

    def _terminate(signum, _frame):
        nonlocal failure
        if not tearing_down:
            failure = f'Evaluation interrupted by {signal.Signals(signum).name}'
            raise SystemExit(128 + signum)

    signals = (signal.SIGTERM, signal.SIGINT, getattr(signal, 'SIGHUP', signal.SIGTERM))
    previous_handlers = {signum: signal.signal(signum, _terminate) for signum in dict.fromkeys(signals)}
    try:
        shutil.copytree(args.source/'agent/backend/app',frozen/'agent/backend/app', ignore=shutil.ignore_patterns('__pycache__'))
        shutil.copytree(args.source/'agent/skills',frozen/'agent/skills')
        shutil.copytree(args.source/'agent/packs',frozen/'agent/packs',
                        ignore=shutil.ignore_patterns('__pycache__', '*.pyc'))
        env = {**os.environ,'PYTHONPATH':str(frozen/'agent/backend'),'WEBVSP_AGENT_HOME':str(frozen/'home'),
               'WEBVSP_EVAL_MANIFEST':str(args.manifest.resolve()),'WEBVSP_AGENT_VARIANT':'platform-v4','WEBVSP_AGENT_FIXED_PROVIDER':'1','WEBVSP_EMBED_PROVIDER':'lexical',
               'WEBVSP_AGENT_TRACE_AUDIT':'1','WEBVSP_AGENT_CORS_ORIGINS':os.environ.get('WEBVSP_EVAL_FRONTEND','http://127.0.0.1:5194'),
               'LANGSMITH_PROJECT':project_name,'LANGSMITH_TRACING':os.getenv('LANGSMITH_TRACING','false'),
               'WEBVSP_LANGSMITH_EVAL_RUN_ID':args.output.name,'WEBVSP_EVAL_CASES':args.cases,'WEBVSP_EVAL_TIMEOUT_MS':args.timeout_ms,'WEBVSP_EVAL_BACKEND':f'http://127.0.0.1:{args.port}',
               'WEBVSP_TEST_CHROMIUM':os.environ.get('WEBVSP_TEST_CHROMIUM','/home/togo/.cache/ms-playwright/chromium-1255/chrome-linux64/chrome')}
        if len(selected) == 1:
            env['WEBVSP_EVAL_CASE_ID'] = selected[0]['id']
        (args.output/'manifest.json').write_text(json.dumps({
            'platform':'platform-v4',
            'source_commit':(args.source/'.eval-revision').read_text().strip() if (args.source/'.eval-revision').exists()
                           else subprocess.check_output(['git','rev-parse','HEAD'],cwd=ROOT,text=True).strip(),
            'frozen_source':str(frozen),'backend_and_skills_sha256':source_digest(frozen),
            'benchmark_manifest':str(args.manifest.resolve()),'benchmark_version':manifest['version'],
            'model':manifest['model'],'cases':args.cases,'timeout_ms':int(args.timeout_ms),
            'reasoning_effort':configured_reasoning_effort() or 'provider_default',
            'phase_reasoning_effort':{phase:os.environ.get('WEBVSP_AGENT_REASONING_'+phase.upper())
                                      for phase in ('design','analysis','delivery')},
            'judge':'not_configured','tool_surface':'platform-v4',
            'frontend':os.environ.get('WEBVSP_EVAL_FRONTEND','http://127.0.0.1:5194'),
        },indent=2))
        with (args.output/'backend.log').open('w') as log:
            server = start_process([sys.executable,'-m','uvicorn','app.api.entry:app','--host','127.0.0.1','--port',str(args.port),'--log-level','error'],cwd=frozen/'agent/backend',env=env,stdout=log,stderr=log)
            active.append(server)
            watchdog.start()
            wait_for_http(server, f'http://127.0.0.1:{args.port}/api/health', label='Evaluation backend', timeout=45,
                          validate=lambda response: case_health(response, env['WEBVSP_AGENT_HOME']))
            run = start_process(['node','scripts/e2e/agent-platform-run.mjs',str(args.output)],cwd=ROOT/'web/frontend',env=env)
            active.append(run)
            timeout_s = max(30.0, float(args.timeout_ms) / 1000 + 60)
            try:
                code = run.wait(timeout=timeout_s)
                if code:
                    failure = f'Browser driver exited {code}'
            except subprocess.TimeoutExpired:
                code = 124
                failure = f'Browser driver timed out after {timeout_s:.0f}s'
            print('BROWSER_DRIVER_EXIT',code,flush=True)
    except (OSError, RuntimeError) as error:
        failure = f'Evaluation startup failed: {error}'
        print(failure, file=sys.stderr, flush=True)
    finally:
        tearing_down = True
        try:
            watchdog.stop()
            try:
                terminate_processes(active, timeout=40)
            except (OSError, subprocess.TimeoutExpired):
                kill_processes(active)
            running = [process for process in active if process.poll() is None]
            if running:
                kill_processes(running)
            alive = any(process.poll() is None for process in active)
            if alive:
                failure = f'Subprocess teardown failed; retained {frozen}'
            (args.output/'oom_guard.json').write_text(json.dumps({
                'triggered': watchdog.reason is not None,
                'reason': watchdog.reason,
                'minimum_available_bytes': watchdog.min_available_observed,
                'peak_process_tree_bytes': watchdog.peak_tree_bytes,
                'peak_swap_growth_bytes': watchdog.peak_swap_growth_bytes,
            }, indent=2)+'\n')
            reports = []
            for spec in selected:
                path = args.output/(spec['id']+'.json')
                try:
                    evidence = json.loads(path.read_text())
                    report = assess(spec, evidence)
                except FileNotFoundError:
                    reason = watchdog.reason or failure or 'No browser evidence file was written'
                    report = {'passed': False, 'checks': [
                        {'check': 'browser_evidence', 'passed': False, 'detail': reason},
                    ]}
                except (ValueError, TypeError, AttributeError) as error:
                    report = {'passed': False, 'checks': [
                        {'check': 'browser_evidence', 'passed': False, 'detail': f'Invalid browser evidence: {error}'},
                    ]}
                reports.append({'case_id': spec['id'], **report})
            (args.output/'summary.json').write_text(json.dumps(reports,indent=2,ensure_ascii=False)+'\n')
        finally:
            # Deleting a live backend's working tree can recreate an empty SQLite
            # file while a worker still has requests or shutdown hooks to run.
            cleanup_tree(frozen, keep=args.keep_frozen or any(process.poll() is None for process in active))
            for signum, previous in previous_handlers.items():
                signal.signal(signum, previous)
    print(json.dumps({'output':str(args.output),'cases':len(reports),'langsmith':remote},ensure_ascii=False),flush=True)
    return 0 if code == 0 and not failure and not watchdog.reason and all(r['passed'] for r in reports) else 1


if __name__ == '__main__': raise SystemExit(main())
