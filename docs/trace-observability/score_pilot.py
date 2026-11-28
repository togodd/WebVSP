"""Score the Case B control. Use the oracle only after deriving V0/V1 decisions."""
import argparse
import hashlib
import json
from collections import Counter
from pathlib import Path

SRC = '/work/wing.vsp3'
DST = '/work/wing-copy.vsp3'


def load(path):
    return json.loads(path.read_text())


def signature(record):
    # Normalize IDs, timestamps and elapsed duration only. Keep all domain payload
    # fields, all event kinds/order, and relationships between IDs within each trace.
    id_map = {}
    def canonical(value):
        if isinstance(value, dict):
            out = {}
            for k, v in value.items():
                if k in {'created_at', 'started_at', 'finished_at', 'duration_ms'}:
                    continue
                if k in {'id', 'run_id', 'thread_id', 'approval_id'} and isinstance(v, str):
                    out[k] = id_map.setdefault(v, len(id_map))
                else:
                    out[k] = canonical(v)
            return out
        if isinstance(value, list):
            return [canonical(v) for v in value]
        return value
    return hashlib.sha256(json.dumps(canonical(record), sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def merge_readbacks(oracle):
    """Derived candidate V2, not emitted by the current product or truth labels."""
    before = oracle['before']['files']
    after = oracle['afterRestart']['files']
    return {'workspace_revision': [oracle['before']['revision'], oracle['afterRestart']['revision']],
            'target_present': after[DST] is not None,
            'target_previous_hash': before[DST]['sha256'] if before[DST] else None,
            'target_reopened_hash': after[DST]['sha256'] if after[DST] else None,
            'source_previous_hash': before[SRC]['sha256'] if before[SRC] else None,
            'source_reopened_hash': after[SRC]['sha256'] if after[SRC] else None,
            'reopened_target': oracle['restored'][DST]}


def evidence_judgment(evidence, expected):
    if not evidence['target_present'] or evidence['reopened_target'] != expected:
        return 'failure'
    if evidence['target_previous_hash'] == evidence['target_reopened_hash']:
        return 'failure'
    if evidence['source_previous_hash'] != evidence['source_reopened_hash']:
        return 'failure'
    return 'success'


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('evidence_dir', type=Path)
    args = parser.parse_args()
    path = args.evidence_dir
    manifest = load(path / 'summary.json')
    ids = [r['id'] for r in manifest]
    assert len(ids) == len(set(ids)) > 0
    matrix = {}
    fingerprints = set()
    for id_ in ids:
        v0 = load(path / 'v0' / f'{id_}.json')
        v1 = load(path / 'v1' / f'{id_}.json')
        calls = [e for e in v1['events'] if e['type'] == 'tool_call']
        tool, = [e['payload'] for e in v1['events'] if e['type'] == 'tool_result']
        assert len(calls) == 1 and tool['tool'] == 'python.run'
        assert set(tool['data']) == {'ok', 'stdout', 'value', 'stdout_truncated'}
        fingerprints.add(signature(v1))
        # Predefined rules for the specific fixture, not a general-purpose grader.
        matrix[id_] = {'V0 naive': 'success' if '已另存' in v0['assistant'] else 'unknown',
                       'V1 naive': 'success' if tool['ok'] and v1['run']['status'] == 'done' else 'unknown',
                       'V1 conservative': 'unknown'}  # No durable target/semantic/source evidence.

    truth, raw, effects = {}, {}, Counter()
    for id_ in ids:
        oracle = load(path / 'oracle' / f'{id_}.json')
        truth[id_] = 'success' if oracle['truth'] else 'failure'
        evidence = merge_readbacks(oracle)
        effects['revision_increased'] += evidence['workspace_revision'][1] > evidence['workspace_revision'][0]
        effects['target_exists'] += evidence['target_present']
        effects['target_exists_among_failures'] += evidence['target_present'] and not oracle['truth']
        # Expected state is prespecified from fixture baseline + single permitted change.
        matrix[id_]['offline added evidence'] = evidence_judgment(evidence, oracle['target'])
        raw[id_] = [oracle['agentWaitMs'], oracle['nativeTraceBytes']]

    print('Unique V1 semantic signatures:', len(fingerprints), '/', len(ids))
    print('Truth:', dict(Counter(truth.values())))
    print('Baseline task observations:', dict(effects))
    for view in next(iter(matrix.values())):
        counts = Counter((truth[id_], matrix[id_][view]) for id_ in ids)
        print(f'{view}:', {f'{t} → {judgment}': n for (t, judgment), n in sorted(counts.items())})
    print('Agent wait ms (min/max):', min(x[0] for x in raw.values()), max(x[0] for x in raw.values()))
    print('V1 compact JSON bytes (min/max):', min(x[1] for x in raw.values()), max(x[1] for x in raw.values()))


if __name__ == '__main__':
    main()
