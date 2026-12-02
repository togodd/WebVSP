#!/usr/bin/env python3
"""Twenty native design+solve rounds with a process-tree RSS/swap watchdog.

Run after `npm --prefix web/frontend run dev` (or a preview) is available:
  WEBVSP_TEST_PAGE=http://127.0.0.1:5197 \
  python3 agent/evals/stress_runtime.py --output /tmp/webvsp-stress.json
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from resource_guard import process_tree_rss, start_process, swap_usage_bytes, terminate_process

ROOT = Path(__file__).resolve().parents[2]
MAX_RSS_GROWTH = 512 * 1024 ** 2
MAX_SWAP_GROWTH = 512 * 1024 ** 2


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument('--output', type=Path, default=Path('/tmp/webvsp-stress.json'))
    parser.add_argument('--rounds', type=int, default=20)
    parser.add_argument('--interval', type=float, default=0.5)
    args = parser.parse_args()
    if not 1 <= args.rounds <= 50:
        parser.error('--rounds must be within 1..50')
    origin = os.environ.get('WEBVSP_TEST_PAGE', 'http://127.0.0.1:5197')
    node = os.environ.get('WEBVSP_NODE', 'node')
    fd, raw_log_path = tempfile.mkstemp(prefix='webvsp-stress-', suffix='.log')
    os.close(fd)
    log_path = Path(raw_log_path)
    env = {**os.environ, 'WEBVSP_TEST_PAGE': origin, 'WEBVSP_STRESS_ROUNDS': str(args.rounds)}
    baseline_swap = swap_usage_bytes()
    started = time.monotonic()
    with log_path.open('w') as log:
        process = start_process(
            [node, 'scripts/e2e/agent-memory-stress.mjs'],
            cwd=ROOT / 'web/frontend', env=env, stdout=log, stderr=subprocess.STDOUT,
        )
        samples = []
        try:
            while process.poll() is None:
                samples.append({
                    'at_s': round(time.monotonic() - started, 2),
                    'rss_bytes': process_tree_rss(process.pid),
                    'swap': swap_usage_bytes(),
                })
                time.sleep(max(0.1, args.interval))
        finally:
            code = process.wait(timeout=30)
            if process.poll() is None:
                terminate_process(process)
    text = log_path.read_text(errors='replace')
    rounds = [line for line in text.splitlines() if line.startswith('ROUND ')]
    swapped = [row['swap'] for row in samples if row['swap']]
    swap_growth = 0
    if baseline_swap and swapped:
        swap_growth = max(0, max(row[1] for row in swapped) - baseline_swap[1])
    # Ignore startup and teardown: the final browser close can briefly look like
    # a huge drop, and JIT/cache warmup belongs to the baseline, not the plateau.
    start = max(1, len(samples) // 5)
    end = max(start + 1, int(len(samples) * 0.95))
    warm = samples[start:end]
    rss_growth = (max(row['rss_bytes'] for row in warm) - min(row['rss_bytes'] for row in warm)) if warm else 0
    evidence = {
        'origin': origin,
        'rounds_requested': args.rounds,
        'rounds_completed': len(rounds),
        'driver_exit': code,
        'elapsed_s': round(time.monotonic() - started, 2),
        'rss_peak_bytes': max((row['rss_bytes'] for row in samples), default=0),
        'rss_warm_growth_bytes': rss_growth,
        'swap_growth_bytes': swap_growth,
        'samples': samples,
        'log_tail': text.splitlines()[-40:],
    }
    args.output.write_text(json.dumps(evidence, indent=2) + '\n')
    print(json.dumps({key: evidence[key] for key in (
        'rounds_completed', 'driver_exit', 'elapsed_s', 'rss_peak_bytes',
        'rss_warm_growth_bytes', 'swap_growth_bytes')}, indent=2))
    if code != 0 or len(rounds) != args.rounds:
        print(text[-8000:], file=sys.stderr)
        return 1
    if rss_growth > MAX_RSS_GROWTH or swap_growth > MAX_SWAP_GROWTH:
        print('Memory growth exceeded the bounded stress-test threshold', file=sys.stderr)
        return 1
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
