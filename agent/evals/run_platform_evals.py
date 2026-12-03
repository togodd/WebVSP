#!/usr/bin/env python3
"""Serial real-provider cases. Every repetition owns a fresh backend home/browser."""
from __future__ import annotations

import argparse
import atexit
import json
import os
import signal
import subprocess
import sys
from pathlib import Path

from evaluation_source import freeze_source, source_digest
from resource_guard import (
    cleanup_tree,
    require_available_memory,
    start_process,
    terminate_process,
    wait_for_http,
)

ROOT=Path(__file__).resolve().parents[2]


def platform_command(case: str, output: Path, timeout_ms: str, source: Path, *, keep_frozen: bool = False,
                     manifest: Path = ROOT / 'agent/evals/platform-cases.json') -> list[str]:
    command = [
        sys.executable, str(ROOT/'agent/evals/run_platform_case.py'),
        '--manifest', str(manifest),
        '--cases', case,
        '--output', str(output),
        '--timeout-ms', timeout_ms,
        '--source', str(source),
    ]
    return command + (['--keep-frozen'] if keep_frozen else [])


def frontend_preview_command(port: int) -> list[str]:
    return [
        "npm", "run", "preview", "--",
        "--host", "127.0.0.1",
        "--port", str(port),
        "--strictPort",
    ]


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--output',type=Path,required=True)
    parser.add_argument('--cases',default=','.join(f'E{i}' for i in range(1,10)))
    parser.add_argument('--repeat-cases',default='')
    parser.add_argument('--repetitions',type=int,default=1)
    parser.add_argument('--timeout-ms',default='900000')
    parser.add_argument('--source',type=Path,default=ROOT)
    parser.add_argument('--manifest', type=Path, default=ROOT / 'agent/evals/platform-cases.json')
    parser.add_argument('--reasoning-effort',choices=['none','minimal','low','medium','high','xhigh'])
    parser.add_argument('--keep-frozen', action='store_true',
                        help='Keep the source and each case home for debugging.')
    parser.add_argument('--frontend-url', help='Use an already-running preview of web/frontend/dist.')
    parser.add_argument('--frontend-port', type=int, default=5194)
    parser.add_argument('--backend-port', type=int, default=8766)
    args=parser.parse_args()
    cases=args.cases.split(',')
    repeated=set(args.repeat_cases.split(',')) if args.repeat_cases else set()
    if args.repetitions < 1 or not repeated.issubset(cases):
        parser.error('--repetitions must be positive and --repeat-cases must be included in --cases')
    def stop(signum, _frame):
        raise SystemExit(128 + signum)
    for signum in (signal.SIGTERM, signal.SIGINT, signal.SIGHUP if hasattr(signal, 'SIGHUP') else signal.SIGTERM):
        signal.signal(signum, stop)
    if args.reasoning_effort is not None:
        os.environ['WEBVSP_AGENT_REASONING_EFFORT'] = args.reasoning_effort
    require_available_memory()
    args.output.mkdir(parents=True,exist_ok=False)
    manifest = args.output / 'platform-cases.json'
    manifest.write_bytes(args.manifest.read_bytes())
    dist = ROOT / 'web/frontend/dist/index.html'
    if not dist.is_file():
        raise SystemExit('Build web/frontend/dist before evaluation: npm --prefix web/frontend run build')
    preview = None
    if args.frontend_url:
        frontend_origin = args.frontend_url.rstrip('/')
    else:
        frontend_origin = f'http://127.0.0.1:{args.frontend_port}'
        preview = start_process(frontend_preview_command(args.frontend_port), cwd=ROOT / 'web/frontend')
        atexit.register(terminate_process, preview)
        try:
            wait_for_http(preview, frontend_origin, label='Frontend preview', timeout=30)
        except RuntimeError as error:
            raise SystemExit(str(error)) from None
    os.environ['WEBVSP_EVAL_FRONTEND'] = frontend_origin
    source=freeze_source(args.source)
    if not args.keep_frozen:
        atexit.register(cleanup_tree, source)
    (args.output/'source.json').write_text(json.dumps({'frozen_source':str(source),
        'source_commit':(source/'.eval-revision').read_text().strip(),
        'backend_and_skills_sha256':source_digest(source),
        'frontend':frontend_origin},indent=2)+'\n')
    results=[]
    for case in cases:
        for repetition in range(1,(args.repetitions if case in repeated else 1)+1):
            require_available_memory()
            output=args.output/f'{case}-r{repetition}'
            print(f'BEGIN {case} repetition {repetition}',flush=True)
            command=platform_command(case, output, args.timeout_ms, source, keep_frozen=args.keep_frozen,
                                     manifest=manifest.resolve())+['--port',str(args.backend_port)]
            with (args.output/f'{case}-r{repetition}.log').open('w') as log:
                process=start_process(command,cwd=ROOT,stdout=log,stderr=log)
                try: code=process.wait()
                finally: terminate_process(process)
            summary=json.loads((output/'summary.json').read_text()) if (output/'summary.json').exists() else None
            results.append({'case_id':case,'repetition':repetition,'driver_exit':code,'summary':summary,'directory':str(output)})
            (args.output/'matrix.json').write_text(json.dumps(results,ensure_ascii=False,indent=2)+'\n')
            print(f'END {case} repetition {repetition}: driver={code}',flush=True)
            require_available_memory()
    cleanup_tree(source, keep=args.keep_frozen)
    if preview is not None:
        terminate_process(preview)
    print(json.dumps({'experiments':len(results),'independent_judge':None,'output':str(args.output)}))
    return 0 if all(row['driver_exit']==0 for row in results) else 1


if __name__=='__main__':raise SystemExit(main())
