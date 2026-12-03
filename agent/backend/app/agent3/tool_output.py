"""Model-visible JSON projection; full receipts remain in ToolMessage artifacts."""
from __future__ import annotations

import json
from typing import Any

# Identifiers, evidence status and small scalars are never replaced by malformed JSON.
_PROTECTED = {'ok','summary','code','effect_state','durability_status','candidate_ref','base_ref','run_id',
              'snapshot_sha256','durable_sha256','sha256','artifact_ref','artifact_id','path','quality',
              'warnings','reference','totals','planform','design_binding','conditions','units','assumptions',
              'digest','batch','model_summary','summary_error','geometry','section_id','sections','section_semantics',
              'semantic_summary','vehicle_summary','dimensions','drivers','airfoils','controls','sets','missing',
              'ambiguous_parameter_names','unmatched_parameter_names','next_action'}
_EXACT = ('semantic_summary', 'vehicle_summary', 'geometry', 'section_id', 'sections',
          'section_semantics', 'dimensions', 'drivers', 'airfoils', 'controls', 'sets', 'missing',
          'ambiguous_parameter_names', 'unmatched_parameter_names', 'next_action')
_PARAMETER_HINT = "Use parameter_names=[...] or section_semantics instead of broad parameter_query."


def _parameter_preview(data: dict, original: dict, count: int) -> None:
    parameters = original.get('parameters')
    if not isinstance(parameters, list) or not parameters:
        return
    data.pop('parameters_count', None)
    data['parameters'] = [
        {key: row[key] for key in ('id', 'name', 'group', 'value', 'active') if key in row}
        for row in parameters[:count] if isinstance(row, dict)
    ]
    data.update(parameters_truncated=True, hint=_PARAMETER_HINT)


def _compact_model_summary(summary: dict) -> dict:
    """Keep the IDs and dimensions the model needs without duplicated full receipts."""
    geometries = []
    for item in summary.get('geometries') or []:
        if not isinstance(item, dict):
            continue
        row = {key: item[key] for key in ('id', 'name', 'type', 'parent', 'parent_id') if item.get(key) not in (None, '', 'NONE')}
        if item.get('children') or item.get('child_ids'):
            row['children'] = item.get('children') or item.get('child_ids')
        if item.get('instances') is not None:
            row['instances'] = item['instances']
        if item.get('origin'):
            row['origin'] = item['origin']
        geometries.append(row)
    main = summary.get('wing')
    if isinstance(main, dict):
        main = {key: main.get(key) for key in ('id', 'name', 'span', 'area', 'ar', 'mac')}
    wings = []
    for item in summary.get('wings') or []:
        if not isinstance(item, dict):
            continue
        row = {key: item.get(key) for key in ('id', 'name', 'span', 'area', 'ar', 'mac')}
        profiles = []
        for profile in (item.get('airfoils') or [])[:8]:
            if not isinstance(profile, dict):
                continue
            parameters = profile.get('parameters') if isinstance(profile.get('parameters'), dict) else {}
            profiles.append({
                'station': profile.get('station'),
                'shape': profile.get('shape'),
                'shape_name': profile.get('shape_name'),
                **{key: parameters[key] for key in ('ThickChord', 'Camber', 'CamberLoc') if key in parameters},
            })
        row['airfoils'] = profiles
        wings.append(row)
    controls = [
        {key: item.get(key) for key in ('geom_id', 'subsurface_id', 'type', 'name') if item.get(key) is not None}
        for item in (summary.get('control_surfaces') or [])[:24] if isinstance(item, dict)
    ]
    groups = [
        {key: item.get(key) for key in ('id', 'name', 'parameters') if item.get(key) is not None}
        for item in (summary.get('control_groups') or [])[:12] if isinstance(item, dict)
    ]
    compact = {
        'geometry_count': len(geometries),
        'geometries': geometries,
        'wing': main,
        'wings': wings,
        'control_surfaces': controls,
        'control_groups': groups,
        'vspaero': summary.get('vspaero') or {},
        'actuator_disks': (summary.get('actuator_disks') or [])[:12],
        'warnings': (summary.get('warnings') or [])[:8],
        'scope': 'Bounded live-model readback; omit bbox/parameters when not needed and use vsp_inspect for targeted values.',
    }
    def encoded_size() -> int:
        return len(json.dumps(compact, ensure_ascii=False, default=str, separators=(',', ':')).encode())

    for key in ('warnings', 'actuator_disks', 'wings', 'geometries', 'control_surfaces', 'control_groups'):
        while encoded_size() > 2400 and compact[key]:
            compact[key].pop()
    for key in ('vspaero', 'wing'):
        if encoded_size() > 2400:
            compact.pop(key, None)
    return compact


def _compact_analysis_batch(batch: list, count: int) -> list:
    """Retain per-analysis evidence and a bounded sample of the measured cases."""
    rows = []
    for item in batch:
        if not isinstance(item, dict):
            continue
        row = {key: item[key] for key in ('analysis', 'evidence', 'convergence', 'solver_launches', 'cache_hit', 'next_action')
               if item.get(key) is not None}
        digest = item.get('digest')
        if not isinstance(digest, dict):
            rows.append(row)
            continue
        compact = {key: digest[key] for key in ('snapshot_sha256', 'artifact_ref', 'reference', 'totals')
                   if digest.get(key) is not None}
        if isinstance(digest.get('mass_properties'), dict):
            compact['mass_properties'] = {
                key: digest['mass_properties'][key] for key in ('mass_kg', 'cg', 'inertia_kg_length2')
                if key in digest['mass_properties']
            }
        if isinstance(digest.get('cases'), list):
            compact['cases'] = [
                {key: case[key] for key in ('alpha_deg', 'beta_deg', 'mach', 'reynolds', 'cl', 'cd', 'cmy', 'ld', 'log10_max_residual')
                 if key in case}
                for case in digest['cases'][:count] if isinstance(case, dict)
            ]
            compact['case_count'] = digest.get('case_count', len(digest['cases']))
        if isinstance(digest.get('rows'), list):
            compact['rows'] = digest['rows'][:min(count, 2)]
            compact['row_count'] = digest.get('row_count', len(digest['rows']))
        if isinstance(digest.get('products'), list) and digest['products'] and item.get('analysis') in {'blade_element', 'export_cad'}:
            compact['products'] = digest['products'][:min(count, 2)]
        if isinstance(digest.get('convergence_hint'), dict):
            hint = digest['convergence_hint']
            compact['convergence_hint'] = {
                key: hint[key] for key in ('status', 'max_log10_residual', 'evidence_scope') if key in hint
            }
        row['digest'] = compact
        rows.append(row)
    return rows


def _calculation_view(payload: dict, limit: int, dump, size) -> tuple[str, bool]:
    raw = payload['data']
    assigned = raw['assigned']
    result = {**payload, 'data': {'assigned': assigned, 'value': raw['value']}}
    if size(result) <= limit:
        return dump(result), False
    visible = {}
    result['truncated'] = True
    data = result['data'] = {'assigned': visible, 'value': raw['value'],
                             'assigned_returned': 0, 'assigned_total': len(assigned)}
    # Keep final value and the count even at smaller caller-provided budgets.
    summary = result.get('summary')
    if isinstance(summary, str) and len(summary.encode()) > limit // 4:
        result['summary'] = summary.encode()[:limit // 4].decode('utf-8', errors='ignore') + '…'
    for key, value in assigned.items():
        visible[key] = value
        data['assigned_returned'] = len(visible)
        if size(result) > limit:
            del visible[key]
            data['assigned_returned'] = len(visible)
    return dump(result), True


def project_output(payload: dict, limit: int = 3500, *, calculation: bool = False) -> tuple[str, bool]:
    """Bound UTF-8 ToolMessages; the unchanged full receipt stays in the artifact.

    Prefer attributable digests and identifiers over raw solver arrays. Every reduction
    is marked, and stdout remains visible even when a Python result is large.
    """
    def dump(value):
        return json.dumps(value, ensure_ascii=False, default=str, separators=(',', ':'))
    def size(value):
        return len(dump(value).encode('utf-8'))
    if calculation:
        if limit < 256:
            raise ValueError('ToolMessage byte budget must be at least 256')
        return _calculation_view(payload, limit, dump, size)
    if size(payload) <= limit:
        return dump(payload), False
    if limit < 256:
        raise ValueError('ToolMessage byte budget must be at least 256')
    def text(value, length):
        raw = value.encode('utf-8')
        return value if len(raw) <= length else raw[:length].decode('utf-8', errors='ignore') + '…'
    def compact(value: Any, items: int, strings: int, depth: int = 0):
        if depth > 10:
            return '[nested details in artifact]'
        if isinstance(value, dict):
            return {key: compact(item, items, strings, depth+1) for key, item in value.items()}
        if isinstance(value, list):
            return [compact(item, items, strings, depth+1) for item in value[:items]]
        if isinstance(value, str):
            return text(value, strings)
        return value
    projection = {'full_receipt': 'Full unmodified receipt is retained in the tool artifact; use vsp_inspect artifact with its artifact_ref or bounded inspection pages.',
                  'omitted_fields': ['Oversized arrays/text reduced to fit the UTF-8 byte budget.']}
    original = payload.get('data')
    short_stdout = None
    compact_geometries = None
    if isinstance(original, dict):
        stdout = original.get('stdout')
        if isinstance(stdout, str) and len(stdout.encode()) <= 1000:
            short_stdout = stdout
        if original.get('vehicle_summary') and isinstance(original.get('geometries'), list):
            compact_geometries = [
                {k: v for k, v in row.items() if k in {'id', 'name', 'type', 'parent', 'origin', 'summary', 'detached'}}
                for row in original['geometries'] if isinstance(row, dict)
            ]
    for items, strings in ((6,1200),(4,800),(2,400),(1,160)):
        result = compact(payload, items, strings)
        result.update(truncated=True, projection=projection)
        # Already-bounded evidence must survive unrelated raw output truncation.
        if isinstance(original, dict):
            if isinstance(original.get('batch'), list):
                result['data']['batch'] = _compact_analysis_batch(original['batch'], items)
            if isinstance(original.get('digest'), dict):
                result.setdefault('data', {})['digest'] = original['digest']
            if isinstance(original.get('model_summary'), dict):
                result['data']['model_summary'] = _compact_model_summary(original['model_summary'])
            for key in _EXACT:
                if key in original and size(original[key]) <= 2400:
                    result['data'][key] = original[key]
            if compact_geometries is not None and size(compact_geometries) <= 2300:
                result['data']['geometries'] = compact_geometries
            if short_stdout is not None:
                result['data']['stdout'] = short_stdout
            if original.get('parameters') != result['data'].get('parameters'):
                _parameter_preview(result['data'], original, items)
        if size(result) <= limit:
            return dump(result), True
        if isinstance(result.get('data'), dict):
            protected = _PROTECTED | ({'geometries'} if original.get('vehicle_summary') else set())
            result['data'] = {key: value for key, value in result['data'].items()
                              if key in protected or key in {'stdout','stderr','solver_launches','evidence','products','analyses','report',
                                  'parameters','hint','python_evidence'} or isinstance(value,(int,float,bool,type(None)))}
        # Remove duplicated raw text before reducing a structured engineering digest.
        for key in ('body','results','cases','parameters','readback'):
            result.pop(key, None)
        if size(result) <= limit:
            return dump(result), True
    # Unusual wide mappings need a bounded selection, with all statuses/references first.
    result = {'truncated': True, 'projection': projection}
    data = payload.get('data')
    selected = {}
    if isinstance(data, dict):
        priority = ('code','effect_state','durability_status','candidate_ref','base_ref','model_ref','run_id',
                    'snapshot_sha256','artifact_ref','artifact_id','python_evidence','solver_launches','stdout',
                    'semantic_summary','vehicle_summary','geometries','geometry','section_id','next_action',
                    'parameters','evidence','digest','batch','model_summary','report', *_EXACT)
        for key in dict.fromkeys((*priority, *data)):
            if key not in data or key == 'parameters_count' and data.get('parameters'):
                continue
            budget = limit - 100
            if key == 'parameters' and data[key]:
                preview: dict = {}
                _parameter_preview(preview, data, 1)
                if size({**result, 'data': {**selected, **preview}}) <= budget:
                    selected.update(preview)
                continue
            value = compact_geometries if key == 'geometries' and compact_geometries is not None else data[key]
            if key == 'batch' and isinstance(value, list):
                value = _compact_analysis_batch(value, 1)
            if key == 'model_summary' and isinstance(value, dict):
                value = _compact_model_summary(value)
            options = (value, compact(value, 1, 160)) if key != 'stdout' or short_stdout is None else (value,)
            for option in options:
                if size({**result, 'data': {**selected, key: option}}) <= budget:
                    selected[key] = option
                    break
    result['data'] = selected
    for key in ('ok','summary','error','code','effect_state','durability_status','digest'):
        if key in payload:
            candidate = {**result, key: compact(payload[key], 1, 160)}
            if size(candidate) <= limit:
                result = candidate
    assert size(result) <= limit
    return dump(result), True
