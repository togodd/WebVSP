"""Model-visible JSON projection; full receipts remain in ToolMessage artifacts."""
from __future__ import annotations

import json
from typing import Any

MAX_TOOL_MESSAGE_BYTES = 12_000
MAX_DOC_TOOL_MESSAGE_BYTES = 16_000
MAX_CALCULATION_MESSAGE_BYTES = 3500
def is_document_response(tool: str, arguments: dict) -> bool:
    """Classify resolved tools and equivalent public audit call names."""
    if tool in {'skill.load', 'tool_contract'}:
        return True
    if tool == 'knowledge':
        return arguments.get('action') == 'skill_load'
    return (tool == 'physics_compute' or tool == 'flight_mechanics' and arguments.get('action') == 'physics') \
        and arguments.get('method') == 'contract'

# Identifiers, evidence status and small scalars are never replaced by malformed JSON.
_PROTECTED = {'ok','summary','code','effect_state','durability_status','candidate_ref','base_ref','run_id',
              'snapshot_sha256','durable_sha256','sha256','artifact_ref','artifact_id','path','quality',
              'warnings','reference','totals','planform','conditions','units','assumptions',
              'digest','batch','evidence_map','wall_ms','model_summary','summary_error','geometry','section_id','sections','section_semantics',
              'semantic_summary','vehicle_summary','dimensions','drivers','airfoils','controls','sets','missing',
              'ambiguous_parameter_names','unmatched_parameter_names','next_action',
              'has_adv_links','configuration_counts','adv_link_readback'}
_EXACT = ('evidence_map', 'wall_ms', 'semantic_summary', 'vehicle_summary', 'geometry', 'section_id', 'sections',
          'section_semantics', 'dimensions', 'drivers', 'airfoils', 'controls', 'sets', 'missing',
          'ambiguous_parameter_names', 'unmatched_parameter_names', 'next_action',
          'has_adv_links', 'configuration_counts')


def _compact_adv_link_readback(items: list) -> list[dict]:
    """Keep compact AdvLink cascade deltas so large models preserve full cascade verification."""
    out: list[dict] = []
    for row in items[:16]:
        if not isinstance(row, dict):
            continue
        entry = {
            k: row[k]
            for k in (
                'link', 'link_name', 'var', 'name', 'group', 'output_parm', 'parm_name',
                'container_name', 'previous', 'current', 'value',
            )
            if row.get(k) is not None
        }
        if entry:
            out.append(entry)
    return out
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
        row = {key: item[key] for key in ('analysis', 'duration_ms', 'evidence', 'convergence', 'solver_launches', 'cache_hit', 'next_action')
               if item.get(key) is not None}
        digest = item.get('digest')
        if not isinstance(digest, dict):
            rows.append(row)
            continue
        compact = {key: digest[key] for key in ('snapshot_sha256', 'artifact_ref', 'reference', 'totals', 'drag', 'freestream', 'max_ld_case')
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
                for case in digest['cases'][:max(count, 5)] if isinstance(case, dict)
            ]
            compact['case_count'] = digest.get('case_count', len(digest['cases']))
        if isinstance(digest.get('rows'), list):
            compact['rows'] = [
                {k: v for k, v in r.items() if k in {
                    'alpha_deg', 'beta_deg', 'CL', 'CD', 'CMy', 'CL_alpha', 'CMy_alpha',
                    'CMm_q', 'CN_beta', 'Cl_beta', 'CY_beta', 'static_margin', 'neutral_point_x',
                }} if isinstance(r, dict) else r
                for r in digest['rows'][:min(count, 2)]
            ]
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


def _clip_text(value: Any, length: int) -> Any:
    if not isinstance(value, str) or length <= 0:
        return value
    raw = value.encode('utf-8')
    return value if len(raw) <= length else raw[:length].decode('utf-8', errors='ignore') + '…'


def _prior_projection(payload, limit, dump, size):
    """Keep complete attributable facts, including both interval endpoints."""
    source = payload.get('data')
    if not isinstance(source, dict) or source.get('collection') != 'engineering_priors':
        return None
    rows = list(source.get('results') or [])
    data = {'collection': 'engineering_priors', 'next_action': _clip_text(source.get('next_action', ''), 300),
            'matched_count': len(rows), 'additional_card_ids': [row['id'] for row in rows[1:7]]}
    result = {'ok': payload.get('ok', True), 'summary': _clip_text(payload.get('summary', ''), 160),
              'truncated': True, 'data': data}
    # Drop whole lower-ranked facts and their citations together.
    while len(rows) > 1:
        data['results'] = rows
        ids = {row['id'] for row in rows}
        data['citations'] = [row for row in source.get('citations', []) if row['chunk_id'] in ids]
        if size(result) <= limit:
            return dump(result), True
        rows = rows[:-1]
    data['results'] = rows
    data['citations'] = [row for row in source.get('citations', []) if rows and row['chunk_id'] == rows[0]['id']]
    if size(result) <= limit:
        return dump(result), True
    if rows:
        metadata = rows[0]['metadata']
        keep = {'project_id', 'source_path', 'card_id', 'source_id', 'version', 'card_sha256',
                'locator', 'definition', 'kind', 'value', 'unit', 'si_value', 'si_unit', 'object_level',
                'applicability', 'limitations', 'uncertainty', 'trust_level', 'applicability_status'}
        data['results'] = [{**rows[0], 'metadata': {key: value for key, value in metadata.items() if key in keep}}]
        data['detail_query'] = rows[0]['id']
    if size(result) > limit:
        # An indivisible fact must never become a partial numerical interval.
        data['results'] = []
        data['citations'] = []
        data['next_action'] = 'Query detail_query with knowledge kb_search in engineering_priors for the complete fact.'
    if size(result) > limit:
        data.pop('additional_card_ids', None)
        data.pop('next_action', None)
        result.pop('summary', None)
    if size(result) > limit:
        result = {'ok': payload.get('ok', True), 'truncated': True,
                  'data': {'detail_query': data.get('detail_query'), 'results': [], 'citations': []}}
    return dump(result), True


def _physics_projection(payload, limit, dump, size):
    source = payload.get('data')
    if not isinstance(source, dict):
        return None
    capability = source.get('capability')
    if isinstance(capability, str) and capability.startswith('physics.') and isinstance(source.get('schema'), dict):
        schema = source['schema']
        data = {key: value for key, value in source.items() if key != 'schema'}
        data.update(fields=list(schema.get('properties', {})), definitions=list(schema.get('$defs', {})),
                    next_action='Use method=contract with capability and field; dotted field names expand nested binding and assembly contracts.')
        # Keep the selected property's own rules. Nested definitions are available by dotted field queries.
        data['schema'] = {key: value for key, value in schema.items() if key != '$defs'}
        item = schema.get('items', schema)
        if '$ref' in item:
            key = item['$ref'].split('/')[-1]
            definition = schema.get('$defs', {}).get(key)
            if definition:
                data['fields'] = list(definition.get('properties', {}))
                data['schema']['$defs'] = {key: definition}
        result = {'ok': payload.get('ok', True), 'summary': 'Physics input contract', 'truncated': True, 'data': data}
        if size(result) > limit:
            data['schema'] = {key: value for key, value in schema.items() if key in {'type', 'title', 'required', 'additionalProperties'}}
        if size(result) > limit:
            data.pop('definitions', None)
        if size(result) > limit:
            result = {'ok': payload.get('ok', True), 'truncated': True, 'data': {
                'capability': capability, 'field': source.get('field'), 'next_action': 'Query one dotted contract field.'}}
        return dump(result), True
    if source.get('method') != 'physics.mission' or 'input_ledger' not in source or 'prior_provenance' not in source:
        return None
    keys = ('method', 'stage', 'status', 'validation_status', 'certification_status', 'integration_performed',
            'mtow_kg', 'converged', 'propulsion_feasible', 'source_energy_wh', 'energy_masses_kg',
            'required_energy_masses_kg', 'final_mass_kg', 'closure_error_kg',
            'battery_capacity_wh', 'artifact_ref', 'artifact_sha256', 'ledger_summary', 'next_action',
            'analysis_launches', 'analysis_usage_verified', 'python_executions', 'python_usage_verified',
            'solver_launches', 'solver_usage_verified')
    data = {key: source[key] for key in keys if key in source}
    context = source.get('context') or {}
    data['context'] = {key: context[key] for key in ('project_id', 'task_id', 'task_version', 'method_version', 'snapshot_sha256') if key in context}
    evidence = source.get('evidence_item') or {}
    if evidence:
        validity = evidence.get('validity') or {}
        data['evidence_item'] = {'snapshot_sha256': evidence.get('snapshot_sha256'),
                                 'fidelity': validity.get('fidelity'), 'convergence_status': validity.get('convergence_status')}
    records = []
    for item in source['prior_provenance']:
        row = {key: item[key] for key in ('target_source_id', 'target_field', 'classification', 'adoption_status',
                                          'nominal_pack_energy_wh', 'assembled_pack_mass_kg', 'value', 'unit', 'derived_value') if key in item}
        card = item['frozen_prior']
        row.update({key: card[key] for key in ('card_id', 'source_id', 'version', 'card_sha256', 'release_sha256')})
        row['original_sha256'] = card['source']['original_sha256']
        records.append(row)
    data.update(prior_provenance=records, prior_provenance_total=len(records),
                artifact_query='prior_provenance[0]' if records else 'input_ledger')
    if source.get('missing'):
        data['missing'] = source['missing']
    if source.get('conflicts'):
        data['conflicts'] = source['conflicts']
    result = {'ok': payload.get('ok', True), 'summary': 'Mission calculation and input provenance', 'truncated': True, 'data': data}
    while size(result) > limit and len(records) > 1:
        records.pop()
    for key in ('conflicts', 'missing'):
        while size(result) > limit and len(data.get(key, [])) > 1:
            data[key] = data[key][:-1]
    if size(result) > limit:
        data['prior_provenance'] = [{key: row[key] for key in ('card_id', 'target_source_id', 'classification',
                                                            'adoption_status', 'nominal_pack_energy_wh', 'value', 'unit') if key in row}
                                    for row in records]
    if size(result) > limit:
        for key in ('source_energy_wh', 'energy_masses_kg', 'required_energy_masses_kg', 'battery_capacity_wh'):
            if isinstance(data.get(key), dict) and len(data[key]) > 2:
                data[key] = dict(list(data[key].items())[:2])
                data['source_metrics_truncated'] = True
    if size(result) > limit:
        data = result['data'] = {key: value for key, value in data.items()
                                if key in {'artifact_ref', 'artifact_query', 'status', 'validation_status',
                                           'certification_status', 'prior_provenance', 'next_action', 'mtow_kg', 'converged', 'propulsion_feasible',
                                           'source_energy_wh', 'battery_capacity_wh'}}
    if size(result) > limit:
        data.pop('prior_provenance', None)
        data.pop('next_action', None)
    if size(result) > limit:
        result = {'ok': payload.get('ok', True), 'truncated': True, 'data': {
            key: data[key] for key in ('artifact_ref', 'artifact_query', 'status', 'validation_status') if key in data}}
    return dump(result), True


def project_output(payload: dict, limit: int = MAX_TOOL_MESSAGE_BYTES, *, calculation: bool = False) -> tuple[str, bool]:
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
    if not calculation:
        physics_message = _physics_projection(payload, limit, dump, size)
        if physics_message is not None:
            return physics_message
        prior_message = _prior_projection(payload, limit, dump, size)
        if prior_message is not None:
            return prior_message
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
            if isinstance(original.get('adv_link_readback'), list):
                compact_links = _compact_adv_link_readback(original['adv_link_readback'])
                if compact_links and size(compact_links) <= 2000:
                    result['data']['adv_link_readback'] = compact_links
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
                    'has_adv_links','configuration_counts','adv_link_readback',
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
            if key == 'adv_link_readback' and isinstance(value, list):
                value = _compact_adv_link_readback(value)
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
