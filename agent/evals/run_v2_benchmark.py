#!/usr/bin/env python3
"""Serial real-provider cases. Every repetition owns a fresh backend home/browser."""
from __future__ import annotations

import argparse
import atexit
import json
import os
import subprocess
import sys
from pathlib import Path

from evaluation_source import freeze_source, source_digest
from resource_guard import (
    cleanup_tree,
    require_available_memory,
    start_process,
    terminate_process,
)

ROOT=Path(__file__).resolve().parents[2]


def optimization_command(case: str, output: Path, timeout_ms: str, source: Path) -> list[str]:
    return [
        sys.executable, str(ROOT/'agent/evals/run_optimization.py'),
        '--variant', 'v2',
        '--manifest', str(ROOT/'agent/evals/v2-benchmark-cases.json'),
        '--cases', case,
        '--output', str(output),
        '--timeout-ms', timeout_ms,
        '--source', str(source),
        '--keep-frozen',
    ]


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--output',type=Path,required=True)
    parser.add_argument('--cases',default=','.join(f'C{i}' for i in range(1,13)))
    parser.add_argument('--repeat-cases',default='C1,C5,C12')
    parser.add_argument('--repetitions',type=int,default=3)
    parser.add_argument('--timeout-ms',default='900000')
    parser.add_argument('--source',type=Path,default=ROOT)
    parser.add_argument('--reasoning-effort',choices=['none','minimal','low','medium','high','xhigh'])
    parser.add_argument('--keep-frozen', action='store_true',
                        help='Keep the source and each case home for debugging.')
    args=parser.parse_args()
    if args.reasoning_effort is not None:
        os.environ['WEBVSP_AGENT_REASONING_EFFORT'] = args.reasoning_effort
    else:
        os.environ.setdefault('WEBVSP_AGENT_REASONING_EFFORT', 'low')
    require_available_memory()
    args.output.mkdir(parents=True,exist_ok=False)
    source=freeze_source(args.source)
    if not args.keep_frozen:
        atexit.register(cleanup_tree, source)
    (args.output/'source.json').write_text(json.dumps({'frozen_source':str(source),
        'source_commit':(source/'.eval-revision').read_text().strip(),
        'backend_and_skills_sha256':source_digest(source),
        'frontend':'Shared evaluation frontend; do not edit frontend sources during the matrix.'},indent=2)+'\n')
    cases=args.cases.split(','); repeated=set(args.repeat_cases.split(',')); results=[]
    for case in cases:
        for repetition in range(1,(args.repetitions if case in repeated else 1)+1):
            output=args.output/f'{case}-r{repetition}'
            frozen_dir=None
            print(f'BEGIN {case} repetition {repetition}',flush=True)
            command=optimization_command(case, output, args.timeout_ms, source)
            try:
                with (args.output/f'{case}-r{repetition}.log').open('w') as log:
                    process=start_process(command,cwd=ROOT,stdout=log,stderr=log)
                    try: code=process.wait()
                    finally: terminate_process(process)
                if (output/'manifest.json').exists():
                    frozen_dir=(json.loads((output/'manifest.json').read_text()) or {}).get('frozen_source')
                if (output/'manifest.json').exists() and (output/'summary.json').exists():
                    checks=[]
                    for script,extra in [('enrich_evidence.py',[]),('verify_langsmith_trace.py',['--cases',case]),('enrich_evidence.py',[])]:
                        try:
                            check=subprocess.run([sys.executable,str(ROOT/'agent/evals'/script),str(output),*extra],
                                                 check=False, stdout=subprocess.DEVNULL, timeout=300)
                            postprocess_code=check.returncode
                        except subprocess.TimeoutExpired:
                            postprocess_code=124
                        checks.append({'script':script,'exit':postprocess_code})
                    (output/'postprocessing.json').write_text(json.dumps(checks,indent=2)+'\n')
                summary=json.loads((output/'summary.json').read_text()) if (output/'summary.json').exists() else None
                results.append({'case_id':case,'repetition':repetition,'driver_exit':code,'summary':summary,'directory':str(output)})
                (args.output/'matrix.json').write_text(json.dumps(results,ensure_ascii=False,indent=2)+'\n')
                print(f'END {case} repetition {repetition}: driver={code}',flush=True)
            finally:
                if frozen_dir: cleanup_tree(frozen_dir, keep=args.keep_frozen)
    cleanup_tree(source, keep=args.keep_frozen)
    print(json.dumps({'experiments':len(results),'independent_judge':None,'output':str(args.output)}))


if __name__=='__main__':main()
