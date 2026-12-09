"""Stage 2 appearance/scale gate, independent of design tool assembly."""
from __future__ import annotations

import json

from app.agent3.design.common import ScopeError
from app.agent3.persistence.schema import vision_round_scope
from app.config import vision_max_rounds
from app.engineering.domain.vision import ReferenceVisualSpec
from app.engineering.vision import score_vision_entry


def require_visual_ready(runtime, project_id, snapshot_sha256) -> list[dict[str, str]]:
    """Enforce confirmed metric scale before physics; downgrade alignment/source drift to warnings."""
    refs = [
        item for item in runtime.state.database.list_artifacts(project_id)
        if item.type == 'reference_visual_spec_json'
        and item.metadata.get('thread_id') == getattr(runtime, '_thread_id', None)
    ]
    if not refs:
        return []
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
    warnings: list[dict[str, str]] = []
    if not history:
        warnings.append({
            'code': 'VISION_ALIGNMENT_PENDING',
            'severity': 'warning',
            'message': 'Reference visual alignment has not been scored yet; physics results reflect the current unaligned snapshot.',
            'recommendation': 'Render orthographic views or blueprint_overlay and score alignment when silhouette parity is required.',
        })
        return warnings
    latest = history[-1]['report']
    if latest.get('contour_confidence_low') or latest.get('user_override'):
        return []
    budget_limit = int(latest.get('budget_limit') or vision_max_rounds())
    if not latest.get('converged') and len(history) < budget_limit:
        warnings.append({
            'code': 'VISION_ALIGNMENT_PENDING',
            'severity': 'warning',
            'message': f'Visual alignment has not yet converged ({len(history)}/{budget_limit} rounds); treat physics as provisional.',
            'recommendation': 'Continue blueprint_overlay / visual_diff refinement before final delivery.',
        })
    best = max(history, key=score_vision_entry)
    if best['report']['snapshot_sha256'] != snapshot_sha256:
        warnings.append({
            'code': 'VISION_FROZEN_SOURCE_DIFFERS',
            'severity': 'warning',
            'message': 'Analyzed snapshot differs from the best visually scored snapshot; revalidate overlay if OML changed materially.',
            'best_candidate_ref': str(best.get('candidate_ref') or ''),
        })
    return warnings
