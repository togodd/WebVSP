"""Save-time evidence for exterior concept requests, not a general CAD validity test."""

import math
from typing import Any

from app.agent3.tools import ToolError


def needs_outline(text: str) -> bool:
    return any(term in (text or '').casefold() for term in (
        '翼身融合', '翼根过渡', '翼根仍是硬折角', '肩线顺接', 'blended wing', 'wing-body blend',
    ))


def _reviews(runtime: Any) -> list[dict]:
    events = [event for tool in ('run_python', 'vsp_render')
              for event in runtime.store.run_tool_results(runtime._thread_id, runtime._run_id, tool)]
    return [event.payload['data'] for event in sorted(events, key=lambda e: e.seq)
            if event.payload.get('ok') and (event.payload.get('data') or {}).get('visual_check')]


def _reference(data: dict) -> dict:
    check = data['visual_check']
    sides = (check.get('outline') or {}).get('sides') or {}
    return {'candidate_ref': data.get('candidate_ref') or data.get('snapshot_ref'),
            'snapshot_sha256': data['snapshot_sha256'], 'view_ref': data['view_image']['artifact_ref'],
            'turn_deg': max((s['turn_deg'] for s in sides.values()), default=None)}


def _surface_regression(previous: dict, current: dict) -> dict:
    """Compare like-for-like evidence, never rank a missing sample as smooth."""
    before = (previous.get('geometry_audit') or {}).get('top_surface')
    after = (current.get('geometry_audit') or {}).get('top_surface')
    if not before or not after:
        return {'surface_unmeasured': True} if before else {}

    def visible(top):
        return {p['name'] for p in top['exposure'] if p['visible'] >= 8}

    def slopes(top):
        return {(tuple(sorted(row['parts'])), row['axis']): row['p90_slope_change_deg']
                for row in top['boundaries'] if row.get('axis') and row['samples'] >= 8}

    lost = sorted(visible(before) - visible(after))
    old = slopes(before)
    # Advisory only: a large change on the same pair and axis merits another look.
    steeper = [{'parts': list(key[0]), 'axis': key[1], 'before_deg': old[key], 'after_deg': angle}
               for key, angle in slopes(after).items() if key in old and angle > old[key] + 15]
    return {**({'lost_top_exposure': lost} if lost else {}), **({'steeper': steeper[:4]} if steeper else {})}


def compare_reviews(receipts: list[dict]) -> dict:
    """Replay run receipts. Only new, resolved designs spend a revision; later full reviews supersede stale ones."""
    designs = {}
    for data in receipts:
        check = data['visual_check']
        if not (data.get('snapshot_sha256') and (data.get('candidate_ref') or data.get('snapshot_ref'))
                and (data.get('view_image') or {}).get('artifact_ref')):
            continue
        if check['status'] == 'flagged' or (check.get('outline') or {}).get('status') == 'screened':
            designs[data['snapshot_sha256']] = data

    fallback = best = unresolved = None
    stagnant = 0
    for data in designs.values():
        ref = _reference(data)
        if data['visual_check']['status'] == 'clear':
            # Prefer the latest passing revision unless it lost previously visible parts.
            if fallback and _surface_regression(fallback, data):
                stagnant += 1
                continue
            fallback = data
            best, stagnant = None, 0
            unresolved = None
        elif fallback:
            stagnant += 1
        elif ref['turn_deg'] is not None:
            if best is None or ref['turn_deg'] < best['turn_deg'] - 3:
                stagnant = 0
            else:
                stagnant += 1
            if best is None or ref['turn_deg'] < best['turn_deg']:
                best = ref
        else:
            if best or unresolved:
                stagnant += 1
            unresolved = ref

    result = {'reviewed_designs': len(designs), 'stalled': stagnant >= 2}
    if fallback:
        result['screened_candidate'] = _reference(fallback)
        current = receipts[-1]
        if current['visual_check']['status'] == 'flagged':
            result['next_action'] = 'Regression. Compare the screened candidate with the brief before saving its exact ref.'
        elif current['visual_check']['status'] == 'clear' and (change := _surface_regression(fallback, current)):
            result.update(change, next_action='Review changes in sampled slopes and visibility against the screened candidate.')
    elif best or unresolved:
        result['best_draft'] = best or unresolved
    if result['stalled']:
        result['next_action'] = ('Stop rebuilding. Reuse the screened candidate only if it meets the brief.' if fallback
                                 else 'Stop rebuilding; report the unresolved draft. Do not save it as final.')
    return result


def _assembly_progress(receipts: list[dict]) -> dict:
    """Surface the last intact revision when cosmetic rebuilds regress or repeat."""
    previous = None
    seen = set()
    for data in receipts:
        check = data['visual_check']
        if not (data.get('view_image') or {}).get('artifact_ref') or not data.get('snapshot_sha256'):
            continue
        seen.add(data['snapshot_sha256'])
        if (check.get('status') == 'clear' and check.get('assembly_count') == 1
                and data.get('candidate_ref')):
            previous = data
    if not previous:
        # Report the failed interface, not just two groups. AABB and sampled
        # surface distances are lower/approximate evidence, not exact offsets.
        if not receipts or len(seen) < 2:
            return {}
        data = receipts[-1]
        seams = data.get('seam_audit') or {}
        groups = seams.get('assembly_groups') or []
        if len(groups) < 2:
            return {}
        membership = {name: i for i, group in enumerate(groups) for name in group}
        if len(membership) != sum(map(len, groups)):
            return {}  # Ambiguous repeated names cannot be joined safely.
        pairs = [row for row in seams.get('pairs', []) if row.get('part_a') in membership
                 and row.get('part_b') in membership and membership[row['part_a']] != membership[row['part_b']]
                 and isinstance(row.get('min_surface_gap'), (int, float))]
        if not pairs:
            return {}
        pair = min(pairs, key=lambda row: row['min_surface_gap'])
        interface = f"{pair['part_a']} / {pair['part_b']}"
        engine = any(word in interface.casefold() for word in ('engine', 'nacelle', '发动机', '短舱'))
        return {'reviewed_designs': len(seen), 'next_action': (
            f"Closest sampled disconnected pair: {interface}, "
            f"surface gap ~{pair['min_surface_gap']} model units. Inspect both endpoints and the support. "
            'Change the interface geometry, not labels or remote parts.'
            + (' For a non-rotating engine housing use add_pod or add_flow_duct; '
               'add_prop_unit creates an actual rotor.' if engine else '')
        )}
    progress = {'reviewed_designs': len(seen), 'screened_candidate': _reference(previous)}
    if receipts[-1]['visual_check'].get('status') == 'flagged':
        progress['next_action'] = (
            'The new revision lost a connection. Compare with the earlier connected candidate below. '
            'If it meets the brief, deliver its exact ref instead of another blank rebuild.'
        )
    elif len(seen) >= 3:
        progress['next_action'] = (
            'Contact screening passed. Do not rebuild for speculative refinements. '
            'Check the actual brief and remaining evidence, then save this candidate if ready.'
        )
    return progress


def duplicate_build_feedback(runtime: Any) -> dict:
    """Recover an actionable receipt instead of inviting another full-script retry."""
    request = getattr(runtime, '_request_text', '')
    if not visual_brief(request) or needs_outline(request):
        return {}
    reviews = _reviews(runtime)
    progress = _assembly_progress(reviews)
    if not progress.get('screened_candidate'):
        return progress
    screened = progress['screened_candidate']
    return {'screened_candidate': screened, 'next_action': (
        'Stop repeating the build. Inspect this connected revision against the brief. '
        f'If appropriate, use fs_write(action="save_candidate", candidate_ref="{screened["candidate_ref"]}", '
        'path=<requested /work filename>) now. For another view use vsp_render on that ref, not run_python. '
        'If a specific requirement still fails, describe it before revising.'
    )}


def record_comparison(result: Any, runtime: Any) -> None:
    if not result.ok or not (result.data or {}).get('visual_check'):
        return
    request = getattr(runtime, '_request_text', '')
    outline = needs_outline(request)
    if not outline and not visual_brief(request):
        return
    receipts = [*_reviews(runtime), result.data]
    comparison = compare_reviews(receipts) if outline else _assembly_progress(receipts)
    if comparison:
        result.data['visual_progress'] = comparison
        if comparison.get('next_action'):
            result.summary += ' ' + comparison['next_action']


def record_blank_probe(result: Any, runtime: Any) -> None:
    """Bound unproductive discovery while still allowing the next real build."""
    data = result.data
    if not result.ok or not isinstance(data, dict) or not needs_outline(getattr(runtime, '_request_text', '')):
        return
    if data.get('snapshot_unchanged') is not True or data.get('geometry_count') != 0:
        return
    streak = 1
    for event in reversed(runtime.store.run_tool_results(runtime._thread_id, runtime._run_id, 'run_python')):
        previous = event.payload.get('data') or {}
        if not previous.get('blank_probe_count'):
            break
        streak += 1
        if streak >= 3:
            break
    data['blank_probe_count'] = streak
    if streak >= 3:
        result.ok = False
        data['code'] = 'BLANK_PROBE_LIMIT'
        result.summary = 'Repeated empty-model probes produced no design. Stop probing.'
        result.error = result.summary + ' Use the documented API for one actual build or report the missing evidence.'
    elif streak == 2:
        result.summary += ' Two empty-model probes. Next call must build geometry or use an existing candidate.'


def check_revision_budget(runtime: Any) -> None:
    if not needs_outline(getattr(runtime, '_request_text', '')):
        return
    progress = compare_reviews(_reviews(runtime))
    if progress['stalled']:
        raise ToolError(progress['next_action'], code='OUTLINE_STALLED', visual_progress=progress)


def check_outline_view(check: dict, annotations: dict, png: bytes) -> None:
    if check.get('status') != 'clear':
        return
    if (annotations.get('view_preset', 'ortho_4view') != 'ortho_4view'
            or annotations.get('style', 'shaded') != 'shaded'
            or any(annotations.get(k) for k in ('camera', 'silhouette_view', 'highlight_geoms', 'show_xsecs'))):
        check.update(status='partial', next_action='Render full shaded ortho_4view on this candidate.')
        return
    from .outline_review import review_outline

    outline = review_outline(png)
    check['outline'] = outline
    if outline['status'] != 'screened':
        check.update(status='flagged', issues=[{'kind': 'outline_' + outline['status'], **outline}],
                     next_action='Inspect both shoulder contours in the top tile. Revise the visible boundary, '
                                 'not hidden components. If uncertain, report an unresolved draft.')


def visual_brief(text: str) -> bool:
    request = (text or '').casefold()
    return any(term in request for term in (
        '概念外形', '外形概念', '外观模型', '外形模型', '概念造型', '外形设计',
        '给我看看外形', '看效果图', '看一下外形', 'show me the exterior', 'show me a render',
        'visual mockup', 'visual mock-up', 'concept exterior', 'exterior concept', 'concept appearance',
    ))


def _extent_failure(bounds: Any) -> dict | None:
    """Do not trust proximity tests if the contact tolerance swallows the model."""
    if not isinstance(bounds, dict):
        return None
    low, high = bounds.get('min'), bounds.get('max')
    if not all(isinstance(v, (list, tuple)) and len(v) == 3 for v in (low, high)):
        return None
    if not all(isinstance(v, (float, int)) and math.isfinite(v) for v in (*low, *high)):
        return {'status': 'flagged', 'issues': [{'kind': 'invalid_bounds'}],
                'next_action': 'Inspect non-finite model coordinates before checking contact.'}
    spans = [hi - lo for lo, hi in zip(low, high, strict=True)]
    # The mesh audit scales its distance tolerance by 0.002 of the longest
    # dimension. If that covers BOTH other axes, even a single contact group
    # cannot establish aircraft assembly. Compare lengths, not model units.
    shortest, middle, longest = sorted(spans)
    if shortest >= 0 and math.isfinite(longest) and middle > 0.002 * longest:
        return None
    return {'status': 'flagged',
            'issues': [{'kind': 'degenerate_extents', 'axis': 'XYZ'[spans.index(longest)]}],
            'next_action': 'Contact test is unreliable at this scale. Inspect part bounds and units. '
                           'For vertical wings or struts use local dihedral 0 and rotate the whole '
                           'part about X; thickness correction can blow up near 90 degrees.'}


def visual_check(audit: dict[str, Any] | None, annotations: dict[str, Any], seams: dict | None = None) -> dict[str, Any]:
    if annotations.get('exclude_geoms') or annotations.get('focus_geoms'):
        return {'status': 'partial'}
    if not audit or not isinstance(audit.get('part_count'), int) or audit['part_count'] <= 0:
        return {'status': 'missing'}
    if failure := _extent_failure(audit.get('overall_bounds')):
        return {**failure, 'part_count': audit['part_count']}
    detached = audit.get('detached_parts')
    asymmetric = audit.get('asymmetry_warnings')
    if not isinstance(detached, list) or not isinstance(asymmetric, list):
        return {'status': 'missing'}
    gear = (seams or {}).get('unsupported_gear', [])
    if not isinstance(gear, list):
        return {'status': 'missing'}
    issues = []
    for kind, rows in (('detached', detached), ('asymmetric', asymmetric), ('unsupported_gear', gear)):
        for row in rows[:6]:
            if not isinstance(row, dict):
                return {'status': 'missing'}
            issues.append({'kind': kind, **{k: row[k] for k in ('name', 'min_gap_m', 'nearest', 'side', 'surface') if k in row}})
    groups = (seams or {}).get('assembly_groups')
    if not isinstance(groups, list) or not all(isinstance(g, list) and g for g in groups):
        groups = []
    # A camera-only render can lack the contact graph even when its bounding boxes
    # look normal. Missing evidence must not turn a disconnected draft into a pass.
    if not issues and audit['part_count'] > 1 and not groups:
        return {'status': 'missing', 'part_count': audit['part_count'],
                'next_action': 'Render the full model with audit_level="detailed" for assembly contact sampling.'}
    if len(groups) > 1:
        issues.append({'kind': 'disconnected_assemblies', 'groups': [g[:8] for g in groups[:6]]})
    check = {'status': 'flagged' if issues else 'clear', 'issues': issues, 'part_count': audit['part_count']}
    if groups:
        check['assembly_count'] = len(groups)
    if len(groups) > 1:
        check['next_action'] = ('No sampled contact path between groups. Check the gap to the supporting surface, '
                                'not just within each group. Reposition at the actual section or model a connecting '
                                'pylon/strut, then render the whole candidate. Sampling is not proof of attachment.')
    if gear:
        check['next_action'] = ('A wheel has no sampled support path to the airframe. Model connecting legs or omit '
                                'deployed gear in flight and account for its mass separately.')
    top = audit.get('top_surface')
    if top:
        check['surface_review'] = {
            'low_exposure': [p['name'] for p in top['exposure'] if p['projected'] >= 16 and
                             p['visible'] < 0.05 * p['projected']],
            'boundaries': top['boundaries'],
            'scope': 'Sampled +Z first hits, X/Y section slopes and jumps (height difference > grid pitch). '
                     'Missing pairs are unresolved. Neither attachment nor tangency proven.',
        }
    return check


def require_visual_check(database: Any, item: Any, request: str) -> dict[str, Any] | None:
    outline_required = needs_outline(request)
    review_required = visual_brief(request) or outline_required
    views = database.list_recent_artifacts(item.project_id, limit=40, artifact_types=('engineering_views_png',),
                                           source_ref=item.id)
    for view in views:
        meta = view.metadata or {}
        if meta.get('source_ref') != item.id or meta.get('snapshot_sha256') != item.content_hash:
            continue
        # Re-evaluate stored extents too: older receipts could mark a singular
        # model as clear. An observed invalid scale is independent of wording.
        annotations = meta.get('annotations') or {}
        if annotations.get('exclude_geoms') or annotations.get('focus_geoms'):
            continue
        failure = _extent_failure(meta.get('bounds'))
        if not review_required and not failure:
            continue
        check = failure or meta.get('visual_check') or {}
        if outline_required and check.get('status') == 'clear' and (check.get('outline') or {}).get('status') != 'screened':
            continue
        if check.get('status') == 'clear':
            if check.get('part_count', 0) > 1 and check.get('assembly_count') != 1:
                continue
            return {'view_ref': view.id, 'snapshot_sha256': item.content_hash, **check}
        if check.get('status') == 'flagged':
            issues = check['issues']
            raise ToolError(
                f'Not saved: {issues}. ' + check.get('next_action', 'Inspect the affected connections and mirrored extents.') + ' '
                'Correct the geometry in isolation, render the complete new candidate, then save its new ref. '
                'If intentional, explain the exception and ask the user before proceeding.',
                code='VISUAL_GEOMETRY_FLAGGED', issues=issues,
            )
    if not review_required:
        return None
    preset = 'ortho_4view' if outline_required else 'detail_4view'
    raise ToolError(
        f'Not saved: run vsp_render(snapshot_ref="{item.id}", view_preset="{preset}") '
        'with audit_level="detailed" and no exclude_geoms or focus_geoms. Inspect the full result before saving.',
        code='VISUAL_CHECK_REQUIRED',
    )
