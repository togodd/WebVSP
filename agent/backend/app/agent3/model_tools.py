"""One typed vocabulary for the model, with private action dispatch.

Resolve and validate an action before approval, budgeting, locking or effects.
Persisted historical events are data; retired tool spellings are not executable.
"""
from __future__ import annotations

import difflib
import json
import re
from collections import Counter
from copy import deepcopy

from jsonschema import Draft202012Validator
from langchain.agents.middleware import AgentMiddleware
from pydantic import ValidationError

from app.agent3.models import ToolCall, ToolSpec
from app.agent3.tools import ToolError

ACTIONS = {
    'vsp_inspect': {'model': 'design_candidate_inspect', 'live': 'model_inspect', 'geometry': 'geometry_inspect',
        'candidate': 'design_candidate_inspect', 'candidates': 'design_candidate_list',
        'assets': 'asset.list', 'artifact': 'artifact_get',
        'contract': 'tool_contract', 'python_api': 'python_api'},
    'vsp_compare': {'candidates': 'design_candidate_compare', 'ledger_nodes': 'ledger_compare_nodes'},
    'workspace': {'freeze_live': 'design_snapshot', 'freeze_blank': 'design_new_base', 'list': 'workspace_list', 'read': 'workspace_read', 'mkdir': 'workspace_mkdir',
        'save_candidate': 'workspace_save_candidate', 'write_text': 'workspace_write_text',
        'plan_cleanup': 'workspace_plan_change', 'apply_cleanup': 'workspace_apply_change',
        'restore': 'workspace_restore', 'receipt': 'operation_get_receipt',
        'apply_live': 'design_candidate_apply', 'open_model': 'model_open'},
    'knowledge': {'vision': 'vision.run', 'skill_load': 'skill.load', 'kb_search': 'kb.search', 'memory_propose': 'memory.propose'},
    'design_ledger': {'get': 'ledger_get', 'update': 'ledger_update', 'buildup': 'ledger_buildup',
        'screen': 'ledger_screen', 'tradeoff': 'ledger_tradeoff', 'sweep': 'ledger_sweep',
        'airfoil': 'ledger_airfoil', 'loads_weight': 'ledger_loads_weight', 'dynamics': 'ledger_dynamics',
        'performance': 'ledger_performance', 'bind': 'ledger_bind', 'import_csv': 'ledger_import_csv',
        'rollback': 'ledger_rollback'},
}
DIRECT = ('vsp_edit', 'vsp_python', 'vsp_analyze', 'vsp_render', 'ask_user')
DEFAULT_RETRY_TOOLS = ('vsp_inspect', 'vsp_compare')


def provider_tool_schema(tool):
    """Keep JSON Schema references instead of LangChain expanding them per use.

    OpenAI-format dictionaries pass through the provider adapter unchanged. The
    original BaseTool still owns execution in ToolNode and semantic validation.
    """
    if isinstance(tool, dict):
        return tool
    schema = tool.args_schema
    if not isinstance(schema, dict):
        schema = schema.model_json_schema()
    return {'type': 'function', 'function': {'name': tool.name,
        'description': tool.description, 'parameters': deepcopy(schema)}}


class ProviderSchemaMiddleware(AgentMiddleware):
    """Keep provider tool schemas byte-identical across turns to preserve KV prefix cache."""

    def wrap_model_call(self, request, handler):
        tools = [provider_tool_schema(tool) for tool in request.tools]
        return handler(request.override(tools=tools))

DESCRIPTIONS = {
    'vsp_inspect': (
        'Inspect models, parms, APIs, artifacts. Actions: '
        'model(snapshot_ref|candidate_ref?, geometry_id?, include?), live(), geometry(geometry_id, include?), '
        'candidate(candidate_ref, geometry_id?, include?), candidates(scope?="thread"|"project"), artifact(artifact_ref, query?, range?), '
        'python_api(module, query?="" for all vspkit or comma-separated names), contract(tool_name, action_name?), assets().'
    ),
    'vsp_edit': (
        'Atomic rebaseable edits on imported/existing candidate_ref without a script_ref (label<=64; on script-built models prefer vsp_python(script_ref, edits)); e.g. '
        'operations=[{"kind":"set_parameter","target":{"geometry_id":"id"},"parameter":{"group":"WingGeom","name":"TotalSpan"},"value":16.4}].'
    ),
    'vsp_compare': (
        'Compare candidates or ledger nodes. Actions: '
        'candidates(candidate_refs, options?), ledger_nodes(candidate_a, candidate_b).'
    ),
    'workspace': (
        'Workspace & snapshots. Actions: '
        'freeze_blank(), freeze_live(), save_candidate(candidate_ref, path), list(path?), read(path), '
        'mkdir(path), write_text(path, content), apply_live(candidate_ref), open_model(path), '
        'plan_cleanup/apply_cleanup/restore/receipt.'
    ),
    'knowledge': (
        'Skills, vision, KB, memory. Actions: '
        'skill_load(name, reference?) [omit section to load full skill in 1 call; pass reference for listed .md files], '
        'vision(name="reference_extract"|"visual_diff", params={...}), '
        'kb_search(query, collection?, limit?), memory_propose(text, kind?).'
    ),
    'design_ledger': (
        'Project engineering ledger (version optional). Actions: '
        'get(), update(baseline_ref?, length_unit?, specs?=[{id,name,quantity:"span|area|mass|xcg|ycg|zcg|drag|l_d|static_margin|mission_energy|mission_fuel|range",unit,lower?,upper?}] '
        '[quantity is a metric name, NOT a number; geometry_id/condition optional in Stage 0], '
        'mission?={name,propulsion_type,segments:[{name,kind,altitude_m,speed_m_s,duration_s|range_km}]}, '
        'load_cases?=[{name,items:[{mass_kg,position_m}]}], vehicle_profile?={aircraft_class,propulsion_type,cruise_mach,airframe_topology?,vtol_mode?,propulsion_architecture?,speed_regime?}), '
        'buildup(snapshot_ref?|evidence, alpha_deg|required_cl, include_dynamics?, loads?), '
        'screen(...), tradeoff(...), sweep(sweep), airfoil(airfoil), loads_weight(loads), '
        'dynamics(dynamics?), performance(performance), bind(spec_id, evidence_ref?), import_csv(...), rollback(baseline_ref).'
    ),
    'vsp_python': (
        'Run openvsp/vspkit/numpy/scipy on snapshot_ref (default="blank", or "live", or existing ref); '
        'supports incremental script_ref + edits patching and optional inline post-build render.'
    ),
    'vsp_analyze': (
        'Run single or 1-call DAG parallel native analyses (comp_mass, parasite_drag, vspaero_sweep, '
        'vspaero_stability, wave_drag, export_cad, etc.) with declarative flow/reference or options/batch_options.'
    ),
    'vsp_render': (
        'Render ortho_4view/detail_4view/section_sheet/blueprint_overlay/custom camera PNG '
        '(flat kwargs or annotations; default length_unit="m") + fast/detailed mesh audits on snapshot_ref.'
    ),
}



_ANNOTATIONS = {'title', 'examples', '$comment', 'discriminator'}
# Detailed bounds are enforced by the original action schema. The published
# schema describes wire shapes, enums and stable requirements.
_WIRE_BOUNDS = {'minimum', 'maximum', 'exclusiveMinimum', 'exclusiveMaximum',
                'minLength', 'maxLength', 'pattern', 'minItems', 'maxItems',
                'minProperties', 'maxProperties'}
_ARRAY_FIELDS = {'anyOf', 'oneOf', 'allOf', 'prefixItems'}
_SCHEMA_FIELDS = {'items', 'additionalProperties', 'propertyNames', 'not', 'if', 'then', 'else'}


def compact_schema(schema, *, outline=False):
    """Compact schema keywords while retaining concise <=80-char descriptions and scalar defaults."""
    if not isinstance(schema, dict):
        return schema
    omitted = _ANNOTATIONS | _WIRE_BOUNDS if outline else _ANNOTATIONS
    result = {}
    for key, value in schema.items():
        if key in omitted:
            continue
        if key == 'description':
            if isinstance(value, str) and value.strip():
                text = ' '.join(value.split())
                result[key] = text if len(text) <= 80 else (text[:79].rstrip() + '…')
            continue
        if key == 'default':
            if value is None or isinstance(value, (bool, int, float)) or (isinstance(value, str) and len(value) <= 32):
                result[key] = value
            continue
        if key in {'properties', '$defs'}:
            if value:
                result[key] = {name: compact_schema(child, outline=outline) for name, child in value.items()}
        elif key in _ARRAY_FIELDS:
            result[key] = [compact_schema(child, outline=outline) for child in value]
        elif key in _SCHEMA_FIELDS:
            if key != 'additionalProperties' or value is not True:
                result[key] = compact_schema(value, outline=outline)
        elif key != 'required' or value:
            result[key] = value
    if 'const' in result and result.get('type') == 'string' and isinstance(result['const'], str):
        result.pop('type')
    branches = result.get('anyOf')
    if branches and len(branches) == 2 and {'type': 'null'} in branches:
        other = next((child for child in branches if child != {'type': 'null'}), None)
        if isinstance(other, dict) and isinstance(other.get('type'), str) and 'type' not in result:
            result.pop('anyOf')
            result.update({**other, 'type': [other['type'], 'null']})
            branches = None
    if branches and all(
        isinstance(child, dict) and child.keys() == {'type'} and (
            isinstance(child['type'], str)
            or (isinstance(child['type'], list) and all(isinstance(t, str) for t in child['type']))
        )
        for child in branches
    ):
        types: list[str] = []
        for child in branches:
            for t in (child['type'] if isinstance(child['type'], list) else [child['type']]):
                if t not in types:
                    types.append(t)
        result.pop('anyOf')
        if 'type' not in result:
            result['type'] = types if len(types) > 1 else types[0]
        else:
            result['anyOf'] = branches
    return result


def _shape_key(schema):
    if not isinstance(schema, dict):
        return schema
    return {k: _shape_key(v) for k, v in schema.items() if k not in {'description', 'default'}}


def _merge_property(previous, value):
    if previous is None or previous == value:
        return value
    if _shape_key(previous) == _shape_key(value):
        return previous
    variants = previous.get('anyOf', [previous]) if previous.keys() == {'anyOf'} else [previous]
    seen_shapes = [_shape_key(v) for v in variants]
    for candidate in value.get('anyOf', [value]) if value.keys() == {'anyOf'} else [value]:
        cand_shape = _shape_key(candidate)
        if cand_shape not in seen_shapes:
            variants = [*variants, candidate]
            seen_shapes.append(cand_shape)
    if len(variants) == 1:
        return variants[0]
    return compact_schema({'anyOf': variants}, outline=True)


def _requires_for(discriminator, tag, required):
    return {'if': {'properties': {discriminator: {'const': tag}}},
            'then': {'required': required}}


def _flatten_choices(union, definitions, discriminator, *, require_members=()):
    properties = {}
    tags = []
    rules = []
    for ref in union['oneOf']:
        variant = definitions[ref['$ref'].rsplit('/', 1)[-1]]
        tag = variant['properties'][discriminator].get('const')
        if tag in require_members:
            branch = _requires_for(discriminator, tag, [key for key in variant['required'] if key != discriminator])
            if 'target' in branch['then']['required']:
                branch['then']['properties'] = {'target': {'type': 'object'}}
            rules.append(branch)
        for field, schema in variant['properties'].items():
            if field == discriminator:
                tags.extend(schema['enum'] if 'enum' in schema else [schema['const']])
            else:
                properties[field] = _merge_property(properties.get(field), schema)
    return {'type': 'object', 'properties': {discriminator: {'enum': tags}, **properties},
            'required': [discriminator], 'additionalProperties': False, **({'allOf': rules} if rules else {})}


def _reachable_definitions(schema, definitions):
    used = {}

    def visit(node):
        if isinstance(node, dict):
            ref = node.get('$ref')
            if isinstance(ref, str) and ref.startswith('#/$defs/'):
                key = ref.removeprefix('#/$defs/')
                if key not in used:
                    used[key] = definitions[key]
                    visit(used[key])
            for key, value in node.items():
                if key != '$defs':
                    visit(value)
        elif isinstance(node, list):
            for value in node:
                visit(value)

    visit(schema)
    return dict(sorted(used.items()))


def _inline_single_use_definitions(schema):
    """Share reused definitions; inline one-use records to save wire bytes."""
    definitions = schema.get('$defs', {})
    if not definitions:
        return schema
    references = Counter()
    constrained = set()

    def count(node):
        if isinstance(node, dict):
            if isinstance(ref := node.get('$ref'), str):
                references[ref] += 1
                if len(node) > 1:
                    constrained.add(ref)
            for value in node.values():
                count(value)
        elif isinstance(node, list):
            for value in node:
                count(value)

    count(schema)
    inline = {f'#/$defs/{key}': value for key, value in definitions.items()
              if references[f'#/$defs/{key}'] == 1 and f'#/$defs/{key}' not in constrained}

    def expand(node):
        if isinstance(node, list):
            return [expand(value) for value in node]
        if not isinstance(node, dict):
            return node
        if node.keys() == {'$ref'} and node['$ref'] in inline:
            return expand(inline[node['$ref']])
        return {key: expand(value) for key, value in node.items()}

    result = expand({key: value for key, value in schema.items() if key != '$defs'})
    remaining = {key: expand(value) for key, value in definitions.items() if f'#/$defs/{key}' not in inline}
    if remaining:
        result['$defs'] = remaining
    return result


def _wire_schema(name, raw):
    schema = compact_schema(raw, outline=True)
    definitions = schema.pop('$defs', {})
    if name == 'ask_user':
        options = raw['properties']['options']
        schema['properties']['options'].update({key: options[key] for key in ('minItems', 'maxItems')})
    if name == 'vsp_inspect' and isinstance(schema.get('properties'), dict):
        props = schema['properties']
        props.setdefault('snapshot_ref', {'type': ['string', 'null'], 'description': 'Snapshot or candidate ref (alias for candidate_ref on action="model").'})
        for arr_key in ('include', 'parameter_names', 'geometry_ids'):
            if arr_key in props:
                props[arr_key] = {'type': ['array', 'null']}
        for obj_key in ('geometry_filter', 'section', 'range'):
            if obj_key in props:
                props[obj_key] = {'type': ['object', 'null']}
    if name == 'vsp_render' and isinstance(schema.get('properties'), dict):
        props = schema['properties']
        ann_props = {
            'length_unit': {'type': 'string', 'enum': ['m', 'ft', 'native'], 'default': 'm'},
            'view_preset': {'type': ['string', 'null'], 'enum': ['ortho_4view', 'detail_4view', 'section_sheet', 'blueprint_overlay']},
            'silhouette_view': {'type': ['string', 'null'], 'enum': ['top_ortho', 'side_ortho', 'front_ortho']},
            'camera': {
                'type': ['object', 'null'],
                'properties': {
                    'azimuth_deg': {'type': 'number'},
                    'elevation_deg': {'type': 'number'},
                    'roll_deg': {'type': 'number'},
                },
                'required': ['azimuth_deg', 'elevation_deg'],
            },
            'style': {'type': ['string', 'null'], 'enum': ['shaded', 'shaded_wireframe', 'xray', 'silhouette']},
            'highlight_geoms': {'type': ['array', 'null']},
            'exclude_geoms': {'type': ['array', 'null']},
            'area_ruling_ref': {'type': ['string', 'null'], 'enum': ['none', 'sears_haack']},
            'show_feature_lines': {'type': ['boolean', 'null']},
            'show_xsecs': {'type': ['boolean', 'null']},
            'tile': {'type': ['integer', 'null'], 'enum': [512, 768, 1024]},
            'audit_level': {'type': ['string', 'null'], 'enum': ['fast', 'detailed']},
            'blueprint_ref': {'type': ['string', 'null']},
            'highlight_diff': {'type': ['boolean', 'null']},
            'cg': {'type': ['array', 'null']},
            'neutral_point': {'type': ['array', 'null']},
            'focus_geoms': {'type': ['array', 'null']},
        }
        props['annotations'] = {
            'type': ['object', 'null'],
            'description': 'Optional render options (or pass flat top-level fields directly).',
            'properties': ann_props,
        }
        for flat_key, flat_schema in ann_props.items():
            props.setdefault(flat_key, flat_schema)
        schema['required'] = ['snapshot_ref']
    if name == 'vsp_compare' and isinstance(schema.get('properties'), dict):
        if 'parameter_names' in schema['properties']:
            schema['properties']['parameter_names'] = {'type': ['array', 'null']}
    if name == 'workspace' and isinstance(schema.get('properties'), dict):
        props = schema['properties']
        if 'scope' in props:
            props['scope'] = {'type': 'object'}
        if 'exclude_paths' in props:
            props['exclude_paths'] = {'type': 'array'}
    if name == 'vsp_edit':
        flattened = _flatten_choices(schema['properties']['operations']['items'], definitions, 'kind')
        op_props = flattened['properties']
        if 'target' in op_props:
            op_props['target'] = {
                'type': ['object', 'null'],
                'properties': {'geometry_id': {'type': 'string'}, 'name': {'type': 'string'}},
            }
        if 'section' in op_props:
            op_props['section'] = {
                'type': ['object', 'null'],
                'properties': {'surface_index': {'type': 'integer'}, 'section_index': {'type': 'integer'}},
                'required': ['section_index'],
            }
        if 'parameter' in op_props:
            op_props['parameter'] = {
                'type': 'object',
                'properties': {
                    'parameter_ref': {'type': 'string'},
                    'name': {'type': 'string'},
                    'group': {'type': ['string', 'null']},
                },
            }
        if 'values' in op_props:
            op_props['values'] = {
                'type': 'array',
                'items': {
                    'type': 'object',
                    'properties': {'parameter_ref': {'type': 'string'}, 'value': {'type': 'number'}},
                    'required': ['parameter_ref', 'value'],
                },
            }
        if 'drivers' in op_props:
            op_props['drivers'] = {'type': 'array', 'items': {'type': 'integer'}}
        if 'properties' in op_props:
            op_props['properties'] = {
                'type': 'object',
                'description': 'Mass_Props keys (PointMass [per-side on XZ-symmetric geoms], CGx, CGy, CGz, Density, Mass_Area, Shell_Flag, Ixx..Iyz; aliases mass_kg and cg=[x,y,z] accepted).',
                'properties': {
                    'PointMass': {'type': 'number'}, 'mass_kg': {'type': 'number'},
                    'CGx': {'type': 'number'}, 'CGy': {'type': 'number'}, 'CGz': {'type': 'number'},
                    'cg': {'type': 'array', 'items': {'type': 'number'}},
                    'Density': {'type': 'number'}, 'Mass_Area': {'type': 'number'}, 'Shell_Flag': {'type': 'number'},
                },
            }
        schema['properties']['operations']['items'] = flattened
    if name == 'vsp_analyze':
        # Expose high-frequency nested fields matching NativeOptions accurately; full contract in vsp_inspect(action='contract').
        schema['properties']['options'] = {'type': ['object', 'null'], 'properties': {
            'analysis': definitions['NativeOptions']['properties']['analysis'],
            'mode_id': {'type': 'string'},
            'stability_mode': {'type': 'string', 'enum': ['6dof', 'pitch', 'adjoint', 'roll_rate', 'pitch_rate', 'yaw_rate']},
            'conditions': {
                'type': 'object',
                'properties': {
                    'alpha_start_deg': {'type': 'number'},
                    'alpha_end_deg': {'type': 'number'},
                    'alpha_points': {'type': 'integer'},
                },
                'required': ['alpha_start_deg', 'alpha_end_deg', 'alpha_points'],
            },
            'flight_grid': {
                'type': 'object',
                'properties': {
                    'beta_deg': {'type': 'array', 'items': {'type': 'number'}},
                    'mach': {'type': 'array', 'items': {'type': 'number'}},
                    'reynolds': {'type': 'array', 'items': {'type': 'number'}},
                },
            },
            'settings': {
                'type': 'object',
                'description': 'Numeric native settings (VSPAERO: GeomSet, ThinGeomSet, RefFlag, Sref, bref, cref, Xcg, Ycg, Zcg, MachStart, BetaStart, ReCref, Vinf, Rho, WakeNumIter, NumWakeNodes, Symmetry; ParasiteDrag: LengthUnit[2=m], VelocityUnit[1=m/s], AltLengthUnit[1=m], FreestreamPropChoice[0=ISA], Altitude, Vinf, Mach, Sref, GeomSet).',
                'additionalProperties': {'type': 'number'},
            },
            'mass': {
                'type': 'object',
                'properties': {
                    'mass_mode': {'type': 'string', 'enum': ['stored', 'effective_solid']},
                    'length_unit': {'type': 'string', 'enum': ['m', 'ft', 'native']},
                    'stored_mass_unit': {'type': 'string', 'enum': ['kg', 'lbm', 'slug']},
                    'densities_kg_m3': {'type': 'object'}, 'geom_set': {'type': 'integer'}, 'mass_set': {'type': 'integer'}, 'slices': {'type': 'integer'},
                },
            },
            'cp_slices': {
                'type': 'object',
                'description': 'Optional inline CpSlicer planes on vspaero_sweep (x/y/z coordinate arrays, <=16 total).',
                'properties': {
                    'x': {'type': 'array', 'items': {'type': 'number'}},
                    'y': {'type': 'array', 'items': {'type': 'number'}},
                    'z': {'type': 'array', 'items': {'type': 'number'}},
                },
            },
            'trim': {
                'type': 'object',
                'description': 'Optional native vspaero -trim 2-DOF adjoint trim on vspaero_sweep (requires 1 active control group & 1 case).',
                'properties': {
                    'cl_required': {'type': 'number'},
                    'tolerance': {'type': 'number'},
                    'max_iterations': {'type': 'integer'},
                },
                'required': ['cl_required'],
            },
            'fea_structure_id': {
                'type': 'string',
                'description': 'Required native FEA structure ID on fea_mesh (from vsp_inspect or vsp.GetFeaStructID).',
            },
            'fea_export_formats': {
                'type': 'array',
                'description': 'Optional same-process FeaMeshExport formats on fea_mesh (calculix, nastran, gmsh, stl, mass, step, iges).',
                'items': {'type': 'string', 'enum': ['calculix', 'nastran', 'gmsh', 'stl', 'mass', 'step', 'iges']},
            },
            'inputs': {'type': 'object'},
        }}
        if 'analyses' in schema['properties']:
            schema['properties']['analyses'] = {'type': ['array', 'null'], 'items': {'type': 'string'}}
        if 'batch_options' in schema['properties']:
            schema['properties']['batch_options'] = {'type': ['object', 'null']}
        if 'flow' in schema['properties']:
            schema['properties']['flow'] = {
                'type': ['object', 'null'],
                'description': 'Declarative ISA flow (altitude_m, vinf_m_s|mach, alpha_deg [scalar or uniform list], alpha_start_deg/alpha_end_deg/alpha_points, beta_deg, wake_iter).',
                'properties': {
                    'altitude_m': {'type': 'number', 'default': 0.0},
                    'vinf_m_s': {'type': ['number', 'null']},
                    'mach': {'type': ['number', 'null']},
                    'alpha_deg': {'type': ['number', 'array', 'null']},
                    'alpha_start_deg': {'type': ['number', 'null']},
                    'alpha_end_deg': {'type': ['number', 'null']},
                    'alpha_points': {'type': ['integer', 'null']},
                    'beta_deg': {'type': 'number', 'default': 0.0},
                    're_cref': {'type': ['number', 'null']},
                    'wake_iter': {'type': ['integer', 'null']},
                },
            }
        if 'reference' in schema['properties']:
            schema['properties']['reference'] = {
                'type': ['object', 'null'],
                'description': 'Shared reference tuple & sets (sref, bref, cref, cg="auto_from_mass"|[x,y,z], oml_set, lifting_set).',
                'properties': {
                    'sref': {'type': ['number', 'null']},
                    'bref': {'type': ['number', 'null']},
                    'cref': {'type': ['number', 'null']},
                    'cg': {'type': ['string', 'array', 'null']},
                    'oml_set': {'type': ['integer', 'null']},
                    'mass_set': {'type': ['integer', 'null']},
                    'lifting_set': {'type': ['integer', 'null']},
                    'length_unit': {'type': 'string', 'enum': ['m', 'ft', 'native'], 'default': 'm'},
                    'mass_mode': {'type': 'string', 'enum': ['stored', 'effective_solid'], 'default': 'stored'},
                    'stored_mass_unit': {'type': 'string', 'enum': ['kg', 'lbm', 'slug'], 'default': 'kg'},
                    'densities_kg_m3': {'type': ['object', 'null']},
                },
            }
    if name == 'design_ledger' and isinstance(schema.get('properties'), dict):
        # Nested shapes are discoverable via vsp_inspect(action='contract'); expose compact specs
        # item schema inline so models see the canonical Metric enum and lower/upper bounds on Call #1.
        for field, kind in (('load_cases', 'array'), ('conditions', 'array'),
                            ('wing_loadings_pa', 'array'), ('mission', 'object'), ('evidence', 'object'),
                            ('vehicle_profile', 'object'), ('study', 'object'), ('candidates', 'array'),
                            ('options', 'object'), ('airfoil', 'object'), ('loads', 'object'),
                            ('dynamics', 'object'), ('performance', 'object'), ('sweep', 'object')):
            if field in schema['properties']:
                schema['properties'][field] = {'type': [kind, 'null']} if field in ('load_cases', 'mission', 'evidence', 'vehicle_profile', 'study', 'candidates', 'options', 'dynamics', 'loads', 'sweep') else {'type': kind}
        if 'specs' in schema['properties']:
            schema['properties']['specs'] = {
                'type': ['array', 'null'],
                'description': 'Verifiable engineering specs (metric enum in quantity; numeric target bounds in lower/upper).',
                'items': {
                    'type': 'object',
                    'properties': {
                        'id': {'type': 'string'},
                        'name': {'type': 'string'},
                        'quantity': {
                            'type': 'string',
                            'enum': [
                                'span', 'area', 'mass', 'xcg', 'ycg', 'zcg',
                                'drag', 'l_d', 'static_margin',
                                'mission_energy', 'mission_fuel', 'range',
                            ],
                            'description': 'Metric enum name (NOT a number); put numeric target bounds in lower/upper.',
                        },
                        'unit': {'type': 'string'},
                        'lower': {'type': ['number', 'null']},
                        'upper': {'type': ['number', 'null']},
                        'tolerance': {'type': 'number'},
                        'hard': {'type': 'boolean'},
                        'geometry_id': {'type': ['string', 'null']},
                        'condition': {'type': 'object'},
                    },
                    'required': ['id', 'name', 'quantity', 'unit'],
                },
            }
    reachable = _reachable_definitions(schema, definitions)
    if reachable:
        schema['$defs'] = reachable
    return schema


def describe_contract(registry, args):
    """Return the original action contract or a single discriminated member."""
    tool = args['tool_name']
    action = args.get('action_name')
    choices = ACTIONS.get(tool)
    if choices is not None and action not in choices:
        available = [name for name, target in choices.items() if registry.get(target)]
        if action is None and available:
            if args.get('member') or args.get('field'):
                for candidate in available:
                    try:
                        return describe_contract(registry, {**args, 'action_name': candidate})
                    except ToolError:
                        continue
            return {'tool_name': tool, 'actions': available}
    target = choices.get(action) if choices is not None else tool if tool in DIRECT else None
    spec = registry.get(target) if target is not None else None
    if spec is None:
        raise ToolError('Select an available public tool and action.', code='INVALID_ARGUMENT')
    raw = compact_schema(spec.parameters)
    definitions = raw.pop('$defs', {})
    member = args.get('member')
    aliases = {}
    for name, value in definitions.items():
        fields = value.get('properties', {})
        for discriminant in ('kind', 'family'):
            if tag := fields.get(discriminant):
                for token in tag.get('enum', [tag.get('const')]):
                    if token is not None:
                        aliases[token] = name
    field = args.get('field')
    selected = raw if member is None else definitions.get(aliases.get(member, member))
    if selected is None:
        raise ToolError('Unknown schema member. Read the action contract to list members.', code='INVALID_ARGUMENT')
    member_list = sorted(set(definitions) | set(aliases))
    if field is not None:
        selected = selected.get('properties', {}).get(field)
        if selected is None:
            raise ToolError('Unknown schema field. Read the containing action or member to list fields.', code='INVALID_ARGUMENT')
    context = {key: args[key] for key in ('tool_name', 'action_name', 'member', 'field') if key in args}
    schema = dict(selected)
    reachable = _reachable_definitions(selected, definitions)
    if reachable:
        schema['$defs'] = reachable
    if len(json.dumps(schema, ensure_ascii=False, separators=(',', ':')).encode()) <= 5600:
        return {**context, 'schema': schema}
    return {**context, 'required': selected.get('required', []), 'fields': list(selected.get('properties', {})),
            'members': member_list,
            'next_action': 'Use field for one property or member for an exact nested schema.'}


def _typed_actions(registry, name, choices):
    schemas = {action: _wire_schema(name, registry.get(target).parameters)
               for action, target in choices.items() if registry.get(target)}
    definitions = {}
    properties = {'action': {'type': 'string', 'enum': list(schemas)}}
    for schema in schemas.values():
        for key, value in schema.get('$defs', {}).items():
            if key in definitions and definitions[key] != value:
                raise ValueError(f'Conflicting schema definition {name}.{key}')
            definitions[key] = value
        for key, value in schema.get('properties', {}).items():
            if key != 'action':
                properties[key] = _merge_property(properties.get(key), value)
    parameters = {'type': 'object', 'properties': properties,
                  'required': ['action'], 'additionalProperties': False}
    if definitions:
        parameters['$defs'] = definitions
    return ToolSpec(name=name, family='model', effect='read', approval='auto',
                    parameters=_inline_single_use_definitions(parameters), description=DESCRIPTIONS[name])


def model_specs(registry):
    result = [_typed_actions(registry, name, choices) for name, choices in ACTIONS.items()
              if any(registry.get(target) for target in choices.values())]
    result.extend(spec.model_copy(update={'parameters': _inline_single_use_definitions(_wire_schema(name, spec.parameters)),
                                          'description': DESCRIPTIONS.get(name, spec.description)})
                  for name in DIRECT if (spec := registry.get(name)))
    return result


def _repair_inspection_scope(target, arguments):
    # The compact provider schema shares properties across actions. Convert only
    # an exact geometry ID filter into the candidate action's equivalent field.
    geometry_filter = arguments.get('geometry_filter')
    if (target == 'design_candidate_inspect' and isinstance(geometry_filter, dict)
            and set(geometry_filter) == {'geometry_id'} and 'geometry_id' not in arguments):
        arguments['geometry_id'] = arguments.pop('geometry_filter')['geometry_id']


def _repair_batch_target(arguments):
    if isinstance(arguments.get('label'), str):
        trimmed = arguments['label'].strip()
        if len(trimmed) > 64:
            arguments['label'] = trimmed[:64].rstrip()
    if isinstance(arguments.get('decision_note'), str):
        note = arguments['decision_note'].strip()
        if len(note) > 400:
            arguments['decision_note'] = note[:399].rstrip() + '…'
    operations = arguments.get('operations')
    if not isinstance(operations, list):
        return
    fixed_ops = []
    for op in operations:
        if isinstance(op, dict):
            if isinstance(op.get('target'), dict):
                tgt = op['target']
                if isinstance(tgt.get('geometry_id'), str) and tgt['geometry_id'].strip() and len(tgt) > 1:
                    extra_keys = set(tgt) - {'geometry_id'}
                    if extra_keys <= {'container_id', 'name'}:
                        op = {**op, 'target': {'geometry_id': tgt['geometry_id'].strip()}}
            if isinstance(op.get('parameter'), dict):
                parm = op['parameter']
                if isinstance(parm.get('parameter_ref'), str) and parm['parameter_ref'].strip() and len(parm) > 1:
                    extra_keys = set(parm) - {'parameter_ref'}
                    if extra_keys <= {'container_id', 'name', 'group', 'id'}:
                        op = {**op, 'parameter': {'parameter_ref': parm['parameter_ref'].strip()}}
                elif 'parameter_ref' not in parm and isinstance(parm.get('id'), str) and parm['id'].strip():
                    op = {**op, 'parameter': {'parameter_ref': parm['id'].strip()}}
            if op.get('kind') == 'set_mass_props' and isinstance(op.get('properties'), dict):
                props = op['properties']
                if 'mass_kg' in props or 'cg' in props:
                    merged = dict(props)
                    if 'mass_kg' in merged and 'PointMass' not in merged:
                        merged['PointMass'] = merged.pop('mass_kg')
                    if 'cg' in merged and isinstance(merged['cg'], (list, tuple)) and len(merged['cg']) == 3:
                        cg_vals = merged['cg']
                        if not any(k in merged for k in ('CGx', 'CGy', 'CGz')):
                            merged.pop('cg')
                            merged['CGx'], merged['CGy'], merged['CGz'] = cg_vals
                    op = {**op, 'properties': merged}
        fixed_ops.append(op)
    operations = fixed_ops
    arguments['operations'] = operations
    targets = [op['target'] for op in operations if isinstance(op, dict) and isinstance(op.get('target'), dict)]
    if not targets or 'geometry_id' not in targets[0] or any(target != targets[0] for target in targets):
        return
    # All accompanying edits identify a single existing part. The native batch
    # still verifies ownership of every Parm ID before applying any writes.
    arguments['operations'] = [
        {**op, 'target': targets[0]} if isinstance(op, dict)
        and op.get('kind') == 'batch_set_parameters' and 'target' not in op else op
        for op in operations
    ]


_WIRE_NUMBER = re.compile(r'[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?')


def _wire_number(text, kind):
    if not _WIRE_NUMBER.fullmatch(text):
        return None
    value = float(text)
    if kind == 'integer' and value.is_integer():
        return int(value)
    return value if kind == 'number' else None


def _coerce_wire_value(value, schema, definitions):
    """Decode only scalar strings that the declared schema says are numbers.

    Some OpenAI-compatible providers send every numeric argument as a string.
    The published schema stays numeric; this boundary conversion preserves unit
    strings such as ``"1.00 kg"`` for the strict action model to reject.
    """
    if not isinstance(schema, dict):
        return value
    if isinstance(ref := schema.get('$ref'), str) and ref.startswith('#/$defs/'):
        return _coerce_wire_value(value, definitions.get(ref.removeprefix('#/$defs/'), {}), definitions)
    for keyword in ('anyOf', 'oneOf'):
        branches = schema.get(keyword)
        if isinstance(branches, list):
            for branch in branches:
                converted = _coerce_wire_value(value, branch, definitions)
                if converted is not value:
                    return converted
            return value
    kind = schema.get('type')
    if isinstance(kind, list):
        non_null = [t for t in kind if t != 'null']
        kind = non_null[0] if len(non_null) == 1 else kind
    if kind == 'object' and isinstance(value, dict):
        properties = schema.get('properties') or {}
        additional = schema.get('additionalProperties')
        result = {}
        for key, child in value.items():
            target = properties.get(key)
            if target is None and isinstance(additional, dict):
                target = additional
            result[key] = _coerce_wire_value(child, target, definitions) if target else child
        return result
    if kind == 'array' and isinstance(value, list):
        items = schema.get('items')
        return [_coerce_wire_value(child, items, definitions) if isinstance(items, dict) else child
                for child in value]
    if isinstance(value, str) and kind in ('object', 'array'):
        try:
            decoded = json.loads(value)
        except ValueError:
            return value
        if (kind == 'object' and isinstance(decoded, dict)) or (kind == 'array' and isinstance(decoded, list)):
            return _coerce_wire_value(decoded, schema, definitions)
        return value
    if isinstance(value, str) and kind in ('number', 'integer'):
        converted = _wire_number(value.strip(), kind)
        if converted is not None:
            return converted
    if isinstance(value, str) and kind == 'boolean' and value.strip().lower() in ('true', 'false'):
        return value.strip().lower() == 'true'
    return value


def _coerce_wire_arguments(schema, arguments):
    definitions = schema.get('$defs') or {}
    return _coerce_wire_value(arguments, schema, definitions)


def _json_size(obj) -> int:
    return len(json.dumps(obj, ensure_ascii=False, separators=(',', ':')).encode('utf-8'))


def _strip_schema_meta(node):
    if isinstance(node, list):
        return [_strip_schema_meta(v) for v in node]
    if not isinstance(node, dict):
        return node
    return {k: _strip_schema_meta(v) for k, v in node.items() if k not in {'description', 'default'}}


def _summarize_object_schema(obj: dict) -> dict:
    props = obj.get('properties') or {}
    summary: dict = {}
    if obj.get('required'):
        summary['required'] = obj['required']
    summary['fields'] = list(props)
    enums = {k: v['enum'] for k, v in props.items() if isinstance(v, dict) and isinstance(v.get('enum'), list)}
    if enums:
        summary['enums'] = enums
    return summary


def _inline_error_schema(raw_schema: dict, failing_fields: set[str] | None = None) -> dict:
    """Return compact action schema for INVALID_ARGUMENT, sliced to failing nested fields when large."""
    compact_action = compact_schema(raw_schema, outline=True)
    if _json_size(compact_action) <= 2800:
        return compact_action
    props = compact_action.get('properties') or {}
    defs = compact_action.get('$defs') or {}
    req = set(compact_action.get('required') or [])
    failing = set(failing_fields or ())
    selected = [k for k in props if k in failing or k in req]
    if not selected:
        selected = list(props)
    sliced: dict = {'type': 'object', 'properties': {k: props[k] for k in selected}}
    if compact_action.get('required'):
        sliced['required'] = compact_action['required']
    reachable = _reachable_definitions(sliced, defs)
    if reachable:
        sliced['$defs'] = reachable
    sliced = _inline_single_use_definitions(sliced)
    if _json_size(sliced) <= 4400:
        return sliced
    stripped = _strip_schema_meta(sliced)
    if _json_size(stripped) <= 4400:
        return stripped
    # Final compact summary preserving all field names, required lists, and nested enums
    out: dict = {'required': list(compact_action.get('required') or []), 'fields': list(props)}
    if reachable:
        out['nested'] = {name: _summarize_object_schema(defn) for name, defn in reachable.items() if isinstance(defn, dict)}
    return out


def resolve_call(registry, call: ToolCall) -> ToolCall:
    choices = ACTIONS.get(call.name)
    contract = f'vsp_inspect(action="contract", tool_name="{call.name}"'
    if choices is None:
        if call.name not in DIRECT or registry.get(call.name) is None:
            raise ToolError('Unknown or retired platform tool.', code='UNKNOWN_TOOL')
        target, arguments = call.name, call.arguments
    else:
        action = call.arguments.get('action')
        if call.name == 'vsp_inspect' and action == 'render':
            raise ToolError(
                'vsp_render is a standalone top-level tool; call vsp_render(snapshot_ref=..., annotations={"length_unit": "m"}) directly.',
                code='INVALID_ACTION',
            )
        if not isinstance(action, str) or action not in choices:
            raise ToolError('Select a declared action and pass its fields at the top level.', code='INVALID_ACTION')
        target = choices[action]
        arguments = {key: value for key, value in call.arguments.items() if key != 'action'}
        if call.name == 'vsp_inspect' and action in {'model', 'candidate', 'geometry'}:
            snap_val = arguments.pop('snapshot_ref', None)
            has_cand = isinstance(arguments.get('candidate_ref'), str) and bool(arguments['candidate_ref'].strip())
            if not has_cand and isinstance(snap_val, str) and snap_val.strip():
                arguments['candidate_ref'] = snap_val.strip()
                has_cand = True
            if action == 'geometry' and not has_cand:
                mref = arguments.get('model_ref')
                if isinstance(mref, str) and mref.strip() and mref.strip().lower() not in {'live', 'current', 'active'}:
                    arguments['candidate_ref'] = arguments.pop('model_ref').strip()
                    has_cand = True
            if action in {'model', 'geometry'} and has_cand:
                arguments.pop('model_ref', None)
                action, target = 'candidate', choices['candidate']
            elif action == 'model':
                arguments.pop('candidate_ref', None)
                if isinstance(arguments.get('geometry_id'), str) and arguments['geometry_id'].strip():
                    action, target = 'geometry', choices['geometry']
                else:
                    action, target = 'live', choices['live']
        if target == 'design_candidate_inspect' and isinstance(arguments.get('include'), list):
            cand_map = {'drivers': 'geometries', 'dimensions': 'geometries'}
            valid_cand = {'geometries', 'sets', 'sections', 'parameters', 'constraints', 'semantic_summary'}
            mapped: list[str] = []
            for item in arguments['include']:
                if not isinstance(item, str):
                    continue
                norm = cand_map.get(item.strip().lower(), item.strip())
                if norm in valid_cand and norm not in mapped:
                    mapped.append(norm)
            if mapped:
                arguments['include'] = mapped[:4]
        if target == 'model_inspect':
            if isinstance(arguments.get('geometry_id'), str) and arguments['geometry_id'].strip():
                action, target = 'geometry', choices['geometry']
            elif isinstance(arguments.get('include'), list):
                valid_live = {'dimensions', 'sets', 'sections', 'parameters', 'constraints'}
                cleaned = [item for item in arguments['include'] if isinstance(item, str) and item in valid_live]
                if cleaned:
                    arguments['include'] = cleaned[:4]
                else:
                    arguments.pop('include', None)
        if target == 'geometry_inspect' and isinstance(arguments.get('include'), list):
            valid_geom = {'dimensions', 'sections', 'parameters', 'constraints'}
            cleaned = [item for item in arguments['include'] if isinstance(item, str) and item in valid_geom]
            arguments['include'] = cleaned[:4] if cleaned else ['sections']
        if target == 'geometry_inspect' and isinstance(arguments.get('candidate_ref'), str):
            if arguments.get('model_ref') is not None:
                raise ToolError("Pass only one inspection reference.", code='INVALID_ARGUMENT',
                                required=['geometry_id'], allowed_fields=['model_ref', 'geometry_id', 'include',
                                                                         'section', 'section_id', 'parameter_names',
                                                                         'parameter_query'],
                                next_action="Use geometry with model_ref, or candidate with candidate_ref.")
            arguments.pop('model_ref', None)
            action, target = 'candidate', choices['candidate']
        if target == 'python_api':
            if isinstance(arguments.get('query'), str) and len(arguments['query']) > 160:
                arguments['query'] = arguments['query'][:160]
            arguments = {k: v for k, v in arguments.items() if k in {'module', 'query'}}
        contract += f', action_name="{action}"'
    spec = registry.get(target)
    if spec is None:
        if call.name == 'vsp_inspect' and target in {'model_inspect', 'geometry_inspect'}:
            raise ToolError(
                'No live browser tab is bound in headless mode; pass snapshot_ref or candidate_ref to vsp_inspect(action="model").',
                code='BROWSER_UNAVAILABLE',
                next_action='Call vsp_inspect(action="model", snapshot_ref=<candidate_ref>) or vsp_inspect(action="candidates").',
            )
        raise ToolError('This action requires a browser-bound run.', code='ACTION_UNAVAILABLE')
    _repair_inspection_scope(target, arguments)
    if target == 'ledger_rollback' and 'baseline_ref' not in arguments and isinstance(arguments.get('candidate_ref'), str):
        arguments['baseline_ref'] = arguments.pop('candidate_ref')
    if target == 'vsp_edit' and 'candidate_ref' not in arguments and isinstance(arguments.get('base_ref'), str):
        arguments['candidate_ref'] = arguments.pop('base_ref')
    if target == 'vsp_edit':
        _repair_batch_target(arguments)
    if target == 'workspace_save_candidate' and 'path' not in arguments and isinstance(arguments.get('name'), str):
        raw_name = arguments.pop('name').strip()
        if raw_name:
            if not raw_name.lower().endswith('.vsp3'):
                raw_name = f'{raw_name}.vsp3'
            arguments['path'] = raw_name if '/' in raw_name else f'/work/{raw_name}'
    coercion_schema = spec.parameters
    allowed = list(spec.parameters.get('properties', {}))
    if target == 'vsp_render':
        ann_defs = (spec.parameters.get('$defs') or {}).get('Annotations', {}).get('properties') or {}
        wire_render = _wire_schema('vsp_render', spec.parameters)
        flat_props = {**wire_render.get('properties', {}), **ann_defs}
        coercion_schema = {**spec.parameters, 'properties': {**flat_props, **spec.parameters.get('properties', {})}}
        allowed = list(dict.fromkeys([*allowed, *flat_props]))
    required = spec.parameters.get('required', [])
    if target == 'vsp_analyze':
        from app.agent3.design.analysis_normalize import normalize_option_entry
        try:
            if isinstance(arguments.get('options'), dict):
                arguments['options'] = normalize_option_entry(arguments['options'])
            if isinstance(arguments.get('batch_options'), dict):
                arguments['batch_options'] = {
                    k: normalize_option_entry(v, k) if isinstance(v, dict) else v
                    for k, v in arguments['batch_options'].items()
                }
        except ValueError as error:
            raise ToolError(
                str(error)[:1200],
                code='INVALID_ARGUMENT',
                solver_launches=0,
                solver_usage_verified=True,
                effect_state='no_change',
                next_action=f'Use {contract}) for the exact inputs.',
                required=required,
                allowed_fields=allowed,
            ) from error
    arguments = _coerce_wire_arguments(coercion_schema, arguments)
    extra = arguments.keys() - set(allowed)
    sibling_fields = [f"{sibling}: {', '.join(sorted(extra & registered.parameters.get('properties', {}).keys()))}"
                      for sibling, private in (choices or {}).items() if private != target
                      and (registered := registry.get(private))
                      and extra & registered.parameters.get('properties', {}).keys()]
    did_you_mean = {
        bad: matches
        for bad in sorted(extra)
        if (matches := difflib.get_close_matches(bad, allowed, n=2, cutoff=0.45))
    }
    guidance = f'Fix the arguments directly using action_schema/allowed_fields (or call {contract}) for nested details).'
    if did_you_mean:
        dym_str = ', '.join(f'{k}->{v[0]}' for k, v in did_you_mean.items())
        guidance = f'Did you mean: {dym_str}. {guidance}'
    if sibling_fields:
        guidance = f"Fields for other actions: {'; '.join(sibling_fields)}. {guidance}"
    def _invalid_arg_kwargs(failing_fields: set[str] | None = None) -> dict:
        inline_schema = _inline_error_schema(spec.parameters, (failing_fields or set()) | set(extra))
        return dict(
            code='INVALID_ARGUMENT',
            solver_launches=0,
            solver_usage_verified=True,
            effect_state='no_change',
            next_action=guidance,
            required=required,
            allowed_fields=allowed,
            **({'did_you_mean': did_you_mean} if did_you_mean else {}),
            action_schema=inline_schema,
        )

    query = arguments.get('parameter_query')
    if target in {'geometry_inspect', 'design_candidate_inspect'} and isinstance(query, str) and (
        len(query) > 48 or '|' in query
    ):
        err_kw = _invalid_arg_kwargs({'parameter_query'})
        err_kw['next_action'] = 'Use semantic_summary already returned or pass parameter_names=[...] to vsp_inspect.'
        raise ToolError('parameter_query is a single short substring (up to 48 characters), not a regex.', **err_kw)
    if registry.has_validator(target):
        try:
            registry.validate(target, arguments)
        except ValidationError as error:
            items = error.errors(include_input=False, include_url=False)
            failing = {str(item['loc'][0]) for item in items if item.get('loc')}
            detail = '; '.join(
                f"{'.'.join(map(str, item['loc'])) or 'arguments'}: {item['msg']}"
                for item in items[:8]
            )
            raise ToolError(detail[:1400], **_invalid_arg_kwargs(failing)) from error
        except ValueError as error:
            raise ToolError(str(error)[:1400], **_invalid_arg_kwargs(set(arguments))) from error
    else:
        errors = sorted(Draft202012Validator(spec.parameters).iter_errors(arguments),
                        key=lambda error: str(list(error.path)))
        if errors:
            failing = {str(err.path[0]) for err in errors if err.path}
            detail = '; '.join(f"{'.'.join(map(str, error.path)) or 'arguments'}: {error.message}" for error in errors[:5])
            raise ToolError(detail[:1400], **_invalid_arg_kwargs(failing))
    return call.model_copy(update={'name': target, 'arguments': deepcopy(arguments)})


def needs_approval(registry, call, granted=()):
    try:
        actual = resolve_call(registry, call)
    except ToolError:
        return False
    spec = registry.get(actual.name)
    return bool(spec and actual.name not in granted and registry.needs_approval(spec, actual.arguments))
