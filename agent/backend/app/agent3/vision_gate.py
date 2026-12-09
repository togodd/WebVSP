"""Stage 2 appearance/scale gate, independent of design tool assembly."""
from __future__ import annotations

import json

from app.agent3.design.common import ScopeError
from app.agent3.persistence.schema import vision_round_scope
from app.config import vision_max_rounds
from app.engineering.domain.vision import ReferenceVisualSpec
from app.engineering.vision import score_vision_entry


def require_visual_ready(runtime, project_id, snapshot_sha256):
    refs = [
        item for item in runtime.state.database.list_artifacts(project_id)
        if item.type == 'reference_visual_spec_json'
        and item.metadata.get('thread_id') == getattr(runtime, '_thread_id', None)
    ]
    if not refs:
        return
    reference = refs[-1]
    spec = ReferenceVisualSpec.model_validate(
        json.loads(runtime.state.artifacts.read_bytes(reference.content_hash))['spec']
    )
    if spec.scale_status != 'confirmed_metric':
        raise ScopeError(
            'VISION_SCALE_UNCONFIRMED',
            'Metric scale requires human confirmation before physics.',
            'Confirm reference dimensions; unscaled shapes may be delivered as L1 only.',
        )
    scope = vision_round_scope(project_id, reference.content_hash)
    with runtime.store._connect() as connection:
        rows = connection.execute(
            'SELECT report FROM a3_vision_rounds WHERE scope=? ORDER BY iteration', (scope,)
        ).fetchall()
    history = [json.loads(row['report']) for row in rows if row['report']]
    if not history:
        raise ScopeError(
            'VISION_ALIGNMENT_PENDING',
            'Complete the bounded visual loop before expensive analysis.',
            'Render the same orthographic views and call knowledge(action="vision", name="visual_diff", reference=...).',
        )
    latest = history[-1]['report']
    # Never hard-block expensive physics when open-contour leak guard flagged low confidence
    # or when user explicitly overrode the visual gate.
    if latest.get('contour_confidence_low') or latest.get('user_override'):
        return
    budget_limit = int(latest.get('budget_limit') or vision_max_rounds())
    if not latest.get('converged') and len(history) < budget_limit:
        raise ScopeError(
            'VISION_ALIGNMENT_PENDING',
            'Complete the bounded visual loop before expensive analysis.',
            'Render the same orthographic views and call knowledge(action="vision", name="visual_diff", reference=...).',
        )
    best = max(history, key=score_vision_entry)
    if best['report']['snapshot_sha256'] != snapshot_sha256:
        raise ScopeError(
            'VISION_FROZEN_SOURCE_DIFFERS',
            'Analysis must use the best visually verified frozen snapshot.',
            'Use best_candidate_ref from the visual loop or revalidate the changed geometry.',
        )
