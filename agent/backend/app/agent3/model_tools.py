"""One typed vocabulary for the model, with private action dispatch.

Resolve and validate an action before approval, budgeting, locking or effects.
Persisted historical events are data; retired tool spellings are not executable.
"""
from __future__ import annotations

from collections import Counter
from copy import deepcopy
import json
import re

from jsonschema import Draft202012Validator
from pydantic import ValidationError
from langchain.agents.middleware import AgentMiddleware

from app.agent3.models import ToolCall, ToolSpec
from app.agent3.tools import ToolError

ACTIONS = {
    'vsp_inspect': {'live': 'model_inspect', 'geometry': 'geometry_inspect',
        'candidate': 'design_candidate_inspect', 'candidates': 'design_candidate_list',
        'assets': 'asset.list', 'artifact': 'artifact_get', 'runs': 'analysis_list', 'run': 'analysis_get_run',
        'contract': 'tool_contract'},
    'vsp_base': {'blank': 'design_new_base', 'live': 'design_snapshot'},
    'vsp_design': {'create': 'design_candidate_create', 'edit': 'design_component_edit'},
    'vsp_compare': {'candidates': 'design_candidate_compare'},
    'flight_mechanics': {'physics':'physics_compute', 'constraints': 'constraint_analysis', 'mission': 'vsp_mission',
        'dynamic_modes': 'vsp_dynamic_modes', 'tail_sizing': 'tail_sizing', 'priors': 'engineering_prior_catalog'},
    'engineering_math': {'atmosphere': 'atmosphere', 'calculate': 'calculate', 'hover_power': 'hover_power'},
    'workspace': {'list': 'workspace_list', 'read': 'workspace_read', 'mkdir': 'workspace_mkdir',
        'save_candidate': 'workspace_save_candidate', 'write_text': 'workspace_write_text',
        'plan_cleanup': 'workspace_plan_change', 'apply_cleanup': 'workspace_apply_change',
        'restore': 'workspace_restore', 'receipt': 'operation_get_receipt',
        'apply_live': 'design_candidate_apply', 'open_model': 'model_open'},
    'knowledge': {'pack_catalog': 'pack.catalog', 'pack_load': 'pack.load', 'vision': 'vision.run', 'skill_load': 'skill.load', 'kb_search': 'kb.search', 'memory_propose': 'memory.propose'},
    'task_update': {'get': 'task_context', 'update': 'task_update', 'budget': 'task_budget',
        'verify': 'evidence_verify', 'report': 'artifact_build_report'},
}
DIRECT = ('vsp_python', 'vsp_analyze', 'vsp_trim', 'vsp_study', 'vsp_render', 'ask_user')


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
    def wrap_model_call(self, request, handler):
        return handler(request.override(tools=[provider_tool_schema(tool) for tool in request.tools]))

DESCRIPTIONS = {
    'vsp_inspect': 'Inspect live IDs or frozen candidate_ref; parameter_names need geometry_id; contract lists exact inputs.',
    'vsp_base': 'Freeze blank or inspected live model as base_ref.',
    'vsp_design': 'Create from base_ref or edit candidate_ref; local refs follow add_geometry, without live apply.',
    'vsp_compare': 'Compare frozen candidates; deltas need matched evidence.',
    'flight_mechanics': 'SI constraints, mission, physics(method,parameters); closure needs matched aero.',
    'engineering_math': 'SI atmosphere, arithmetic with assignments, hover/OEI power.',
    'workspace': 'Read/write /work, cleanup; verify hashes; receipts after uncertain writes.',
    'knowledge': 'Load skills, packs, references; run vision; search KB/sources; propose memory.',
    'task_update': 'Read/patch task; one active stage max; budget needs task_id+approval; verify.',
    'vsp_python': 'Native Python on a frozen snapshot; declare max_solver_launches.',
    'vsp_analyze': 'Native analysis on a frozen snapshot; keep units, flag convergence vs exploration; contract has options.',
    'vsp_trim': 'Trim a frozen candidate to explicit targets; bounded runs.',
    'vsp_study': 'Bounded frozen-candidate study; compare cases with attributable evidence.',
    'vsp_render': 'Render frozen orthographic views or silhouette PNG.',
}



_ANNOTATIONS = {'title', 'description', 'default', 'examples', '$comment', 'discriminator'}
# Detailed bounds are enforced by the original action schema. The published
# schema describes wire shapes, enums and stable requirements.
_WIRE_BOUNDS = {'minimum', 'maximum', 'exclusiveMinimum', 'exclusiveMaximum',
                'minLength', 'maxLength', 'pattern', 'minItems', 'maxItems',
                'minProperties', 'maxProperties'}
_ARRAY_FIELDS = {'anyOf', 'oneOf', 'allOf', 'prefixItems'}
_SCHEMA_FIELDS = {'items', 'additionalProperties', 'propertyNames', 'not', 'if', 'then', 'else'}


def compact_schema(schema, *, outline=False):
    """Compact schema keywords without interpreting field names as keywords."""
    if not isinstance(schema, dict):
        return schema
    omitted = _ANNOTATIONS | _WIRE_BOUNDS if outline else _ANNOTATIONS
    result = {}
    for key, value in schema.items():
        if key in omitted:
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
    if branches and all(isinstance(child, dict) and child.keys() == {'type'} and isinstance(child['type'], str)
                        for child in branches):
        types = list(dict.fromkeys(child['type'] for child in branches))
        result.pop('anyOf')
        if 'type' not in result:
            result['type'] = types if len(types) > 1 else types[0]
        else:
            result['anyOf'] = branches
    return result


def _merge_property(previous, value):
    if previous is None or previous == value:
        return value
    variants = previous.get('anyOf', [previous]) if previous.keys() == {'anyOf'} else [previous]
    for candidate in value.get('anyOf', [value]) if value.keys() == {'anyOf'} else [value]:
        if candidate not in variants:
            variants = [*variants, candidate]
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


# These nested request records are rarely needed together. The model receives
# their container types and can read any exact member via vsp_inspect contract.
_ON_DEMAND_DEFINITIONS = {
    'flight_mechanics': {'RotorConstraint', 'TransitionPoint', 'EmptyMassRegression'},
    'task_update': {'CountCheck', 'GeometrySubject', 'ParameterCheck', 'RecordCheck', 'RunSubject'},
}


def _wire_schema(name, raw):
    schema = compact_schema(raw, outline=True)
    definitions = schema.pop('$defs', {})
    if name == 'ask_user':
        options = raw['properties']['options']
        schema['properties']['options'].update({key: options[key] for key in ('minItems', 'maxItems')})
    if name == 'vsp_design' and (operations := schema.get('properties', {}).get('operations')):
        items = _flatten_choices(operations['items'], definitions, 'kind', require_members={
            'set_mass_props', 'set_geom_set', 'set_airfoil', 'batch_set_parameters',
        })
        profile = items['properties']['profile']
        items['properties']['profile'] = {'anyOf': [
            _flatten_choices(branch, definitions, 'family') if 'oneOf' in branch else branch
            for branch in profile['anyOf']
        ]}
        # A selector's exact-one rule is enforced by the native action model.
        # Share the same fields across all operation kinds and keep the union
        # for existing-only versus new-parent operations in runtime validation.
        definitions['ExistingTarget'] = {'type': 'object', 'properties': {
            **definitions['ExistingTarget']['properties'], **definitions['NewTarget']['properties'],
            **definitions['NamedTarget']['properties'],
        }, 'additionalProperties': False}
        selector = {'$ref': '#/$defs/ExistingTarget'}
        for key in ('target', 'parent', 'primary', 'secondary'):
            items['properties'][key] = {'anyOf': [selector, {'type': 'null'}]} if key in {'target', 'parent'} else selector
        items['allOf'].append({
            'if': {'properties': {'kind': {'const': 'set_airfoil'}}},
            'then': {'oneOf': [{'required': ['naca4'], 'properties': {'naca4': {'type': 'string'}}},
                               {'required': ['profile'], 'properties': {'profile': {'type': 'object'}}}]},
        })
        operations['items'] = items
    for member in _ON_DEMAND_DEFINITIONS.get(name, ()):
        if member in definitions:
            definitions[member] = {'type': 'object'}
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
    if len(json.dumps(schema, ensure_ascii=False, separators=(',', ':')).encode()) <= 2900:
        return {**context, 'schema': schema}
    return {**context, 'required': selected.get('required', []), 'fields': list(selected.get('properties', {})),
            'members': member_list,
            'next_action': 'Use field for one property or member for an exact nested schema.'}


def _typed_actions(registry, name, choices):
    schemas = {action: _wire_schema(name, registry.get(target).parameters)
               for action, target in choices.items() if registry.get(target)}
    definitions = {}
    properties = {'action': {'type': 'string', 'enum': list(schemas)}}
    for action, schema in schemas.items():
        for key, value in schema.get('$defs', {}).items():
            if key in definitions and definitions[key] != value:
                raise ValueError(f'Conflicting schema definition {name}.{key}')
            definitions[key] = value
        for key, value in schema.get('properties', {}).items():
            if key != 'action' and name != 'flight_mechanics':
                properties[key] = _merge_property(properties.get(key), value)
    parameters = {'type': 'object', 'properties': properties,
                  'required': ['action'], 'additionalProperties': False}
    if name == 'flight_mechanics':
        # Use the action objects directly inside the union. Duplicating their
        # property names in a merged outline made the wire contract larger.
        parameters['properties'] = {'action': properties['action']}
        parameters.pop('additionalProperties')
        parameters['allOf'] = [{'oneOf': [
            {'properties': {'action': {'const': action}, **schema.get('properties', {})},
             **({'required': schema['required']} if schema.get('required') else {}), 'additionalProperties': False}
            for action, schema in schemas.items()
        ]}]
    if name == 'task_update' and 'budget' in schemas:
        parameters['allOf'] = [_requires_for('action', 'budget', schemas['budget']['required'])]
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
    operations = arguments.get('operations')
    if not isinstance(operations, list):
        return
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


def resolve_call(registry, call: ToolCall) -> ToolCall:
    choices = ACTIONS.get(call.name)
    contract = f'vsp_inspect(action="contract", tool_name="{call.name}"'
    if choices is None:
        if call.name not in DIRECT or registry.get(call.name) is None:
            raise ToolError('Unknown or retired platform tool.', code='UNKNOWN_TOOL')
        target, arguments = call.name, call.arguments
    else:
        action = call.arguments.get('action')
        if not isinstance(action, str) or action not in choices:
            raise ToolError('Select a declared action and pass its fields at the top level.', code='INVALID_ACTION')
        target = choices[action]
        arguments = {key: value for key, value in call.arguments.items() if key != 'action'}
        if target == 'geometry_inspect' and isinstance(arguments.get('candidate_ref'), str):
            if arguments.get('model_ref') is not None:
                raise ToolError("Pass only one inspection reference.", code='INVALID_ARGUMENT',
                                required=['geometry_id'], allowed_fields=['model_ref', 'geometry_id', 'include',
                                                                         'section', 'section_id', 'parameter_names',
                                                                         'parameter_query'],
                                next_action="Use geometry with model_ref, or candidate with candidate_ref.")
            arguments.pop('model_ref', None)
            action, target = 'candidate', choices['candidate']
        contract += f', action_name="{action}"'
    spec = registry.get(target)
    if spec is None:
        raise ToolError('This action requires a browser-bound run.', code='ACTION_UNAVAILABLE')
    _repair_inspection_scope(target, arguments)
    if target == 'physics_compute' and isinstance(arguments.get('parameters'), str):
        try:
            decoded = json.loads(arguments['parameters'])
        except ValueError:
            decoded = None
        if isinstance(decoded, dict):
            arguments['parameters'] = decoded
    if target == 'task_update':
        # The provider may stringify nested task fields even though the
        # published schema declares arrays and an integer. Decode only when
        # the result has the declared shape; the typed action model still
        # validates every value and rejects malformed content.
        for field in ('stages', 'constraints', 'evidence_refs'):
            if isinstance(arguments.get(field), str):
                try:
                    decoded = json.loads(arguments[field])
                except ValueError:
                    continue
                if isinstance(decoded, list):
                    arguments[field] = decoded
        version = arguments.get('expected_version')
        if isinstance(version, str) and version.isdigit():
            arguments['expected_version'] = int(version)
    if target == 'design_component_edit' and 'candidate_ref' not in arguments and isinstance(arguments.get('base_ref'), str):
        arguments['candidate_ref'] = arguments.pop('base_ref')
    if target in {'design_candidate_create', 'design_component_edit'}:
        _repair_batch_target(arguments)
    arguments = _coerce_wire_arguments(spec.parameters, arguments)
    allowed = list(spec.parameters.get('properties', {}))
    required = spec.parameters.get('required', [])
    extra = arguments.keys() - set(allowed)
    sibling_fields = [f"{sibling}: {', '.join(sorted(extra & registered.parameters.get('properties', {}).keys()))}"
                      for sibling, private in (choices or {}).items() if private != target
                      and (registered := registry.get(private))
                      and extra & registered.parameters.get('properties', {}).keys()]
    guidance = f'Use {contract}) for the exact inputs.'
    if sibling_fields:
        guidance = f"Fields for other actions: {'; '.join(sibling_fields)}. {guidance}"
    invalid_argument = dict(code='INVALID_ARGUMENT', solver_launches=0, solver_usage_verified=True,
                            effect_state='no_change', next_action=guidance,
                            required=required, allowed_fields=allowed)
    query = arguments.get('parameter_query')
    if target in {'geometry_inspect', 'design_candidate_inspect'} and isinstance(query, str) and (
        len(query) > 48 or '|' in query
    ):
        invalid_argument['next_action'] = 'Use semantic_summary already returned or pass parameter_names=[...] to vsp_inspect.'
        raise ToolError('parameter_query is a single short substring (up to 48 characters), not a regex.',
                        **invalid_argument)
    errors = sorted(Draft202012Validator(spec.parameters).iter_errors(arguments),
                    key=lambda error: str(list(error.path)))
    if errors and target in {'design_candidate_create', 'design_component_edit'} and isinstance(arguments.get('operations'), list):
        if any(isinstance(op, dict) and op.get('kind') == 'set_airfoil' and 'section' not in op
               and 'target' in op and ('naca4' in op or 'profile' in op) for op in arguments['operations']):
            invalid_argument['next_action'] = (
                'Each set_airfoil needs section={surface_index,section_index}. Use the stations in semantic_summary.airfoils. '
                'Omit set_airfoil if the requested profile already matches. Retry the complete batch.'
            )
    if errors:
        detail = '; '.join(f"{'.'.join(map(str, error.path)) or 'arguments'}: {error.message}" for error in errors[:3])
        raise ToolError(detail[:1200], **invalid_argument)
    try:
        registry.validate(target, arguments)
    except (ValidationError, ValueError) as error:
        raise ToolError(str(error)[:1200], **invalid_argument) from error
    return call.model_copy(update={'name': target, 'arguments': deepcopy(arguments)})


def needs_approval(registry, call, granted=()):
    try:
        actual = resolve_call(registry, call)
    except ToolError:
        return False
    spec = registry.get(actual.name)
    return bool(spec and actual.name not in granted and registry.needs_approval(spec, actual.arguments))
