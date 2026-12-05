"""Compare project-owned receipts only at attributable common conditions."""
from __future__ import annotations

import hashlib
import json

from app.agent3.engineering.contracts import ScopeError
from .analysis_codecs import get_codec


def _load(owner, ref, snapshot):
    item = owner.state.database.get_artifact(ref)
    if item is None or item.project_id != owner.project_id or item.type != 'native_analysis_json':
        raise ScopeError('INVALID_EVIDENCE', 'Choose a native analysis receipt in this project.',
                         'Pass the evidence artifact_ref returned by vsp_analyze.')
    raw = owner.state.artifacts.read_bytes(item.content_hash)
    if len(raw) != item.size_bytes or hashlib.sha256(raw).hexdigest() != item.content_hash:
        raise ValueError('Engineering receipt size/hash differs')
    record = json.loads(raw)
    if (not isinstance(record, dict) or record.get('snapshot_sha256') != snapshot.content_hash
            or item.metadata.get('snapshot_sha256') != snapshot.content_hash
            or record.get('analysis') != item.metadata.get('analysis')):
        raise ScopeError('INVALID_EVIDENCE', 'Native receipt belongs to a different snapshot or analysis.',
                         'Use the native receipt generated from the exact candidate version.')
    source = owner.project_snapshot(item.metadata['source_ref'])
    if source.content_hash != snapshot.content_hash:
        raise ScopeError('INVALID_EVIDENCE', 'Native receipt source differs from the candidate version.',
                         'Use the native receipt generated from the exact candidate version.')
    return item, record


def compare_evidence(owner, first, second, args):
    left_item, a = _load(owner, args.evidence_a, first)
    right_item, b = _load(owner, args.evidence_b, second)
    kind = a.get('analysis')
    other_kind = b.get('analysis')
    result = {'analysis': kind, 'sources': [
        {'artifact_ref': item.id, 'sha256': item.content_hash, 'snapshot_sha256': snapshot.content_hash}
        for item, snapshot in ((left_item, first), (right_item, second))],
        'comparable': False, 'metrics': None}

    def refused(note, values=None):
        return {**result, 'note': note, 'values': values}

    if kind != other_kind:
        return refused('Analysis types differ.')
    if kind != 'vspaero_sweep' and (args.alpha is not None or args.required_cl is not None):
        return refused('alpha/required_cl targets apply only to sweeps.')
    codec = get_codec(kind)
    if codec is None or codec.compare is None:
        return refused('This analysis has no maintained comparison adapter.')
    return {**result, **codec.compare(a, b, args)}
