"""Stage 2 appearance/scale gate, independent of design tool assembly."""
import hashlib
import json

from app.agent3.design.common import ScopeError
from app.engineering.domain.vision import ReferenceVisualSpec


def require_visual_ready(runtime, project_id, snapshot_sha256):
    refs = [item for item in runtime.state.database.list_artifacts(project_id)
            if item.type == 'reference_visual_spec_json'
            and item.metadata.get('thread_id') == getattr(runtime, '_thread_id', None)]
    if not refs:
        return
    reference = refs[-1]
    spec = ReferenceVisualSpec.model_validate(json.loads(runtime.state.artifacts.read_bytes(reference.content_hash))['spec'])
    if spec.scale_status != 'confirmed_metric':
        raise ScopeError('VISION_SCALE_UNCONFIRMED', 'Metric scale requires human confirmation before physics.',
                         'Confirm reference dimensions; unscaled shapes may be delivered as L1 only.')
    scope = hashlib.sha256((project_id + ':' + reference.content_hash).encode()).hexdigest()
    with runtime.store._connect() as connection:
        exists = connection.execute("SELECT 1 FROM sqlite_master WHERE name='a3_vision_rounds'").fetchone()
        rows = connection.execute('SELECT report FROM a3_vision_rounds WHERE scope=? ORDER BY iteration', (scope,)).fetchall() if exists else []
    history = [json.loads(row['report']) for row in rows if row['report']]
    if not history or (not history[-1]['report']['converged'] and len(rows) < 3):
        raise ScopeError('VISION_ALIGNMENT_PENDING', 'Complete the bounded visual loop before expensive analysis.',
                         'Render the same orthographic views and call knowledge(action="vision", name="visual_diff", reference=...).')
    best = max(history, key=lambda e: min(v['silhouette_iou'] for v in e['report']['views']) - max((v['scale_error_frac'] or 0) for v in e['report']['views']))
    if best['report']['snapshot_sha256'] != snapshot_sha256:
        raise ScopeError('VISION_FROZEN_SOURCE_DIFFERS', 'Analysis must use the best visually verified frozen snapshot.',
                         'Use best_candidate_ref from the visual loop or revalidate the changed geometry.')

