"""Stable model vocabulary over typed historical handlers and durable receipts.

Action resolution precedes approval, locking, budgeting and dispatch. Historical
registry names remain readable in events and continue to decode old checkpoints.
"""
from __future__ import annotations

import json
from copy import deepcopy
from app.agent3.models import ToolCall, ToolSpec
from app.agent3.tools import ToolError


ACTIONS = {
    'vsp_inspect': {'live':'model_inspect', 'geometry':'geometry_inspect', 'candidate':'design_candidate_inspect', 'candidates':'design_candidate_list', 'assets':'asset.list', 'artifact':'artifact_get', 'context':'context_get'},
    'vsp_compare': {'candidates':'design_candidate_compare'},
    'vsp_base': {'blank':'design_new_base', 'live':'design_snapshot'},
    'vsp_design': {'create':'design_candidate_create','edit':'design_component_edit','preview':'design_candidate_preview'},
    'vsp_analyze': {'native':'vsp_analyze','dynamic_modes':'vsp_dynamic_modes','static':'stability_trim','mass':'geometry_comp_mass','legacy_candidate':'design_candidate_analyze'},
    'vsp_job_control': {'submit':'analysis_submit','get':'analysis_get_run','list':'analysis_list','cancel':'analysis_cancel'},
    'aircraft_sizing': {'constraints':'constraint_analysis','mission':'vsp_mission','estimate':'sizing_estimate_general','tail':'tail_sizing','priors':'engineering_prior_catalog','legacy_estimate':'sizing.estimate','performance':'performance.evaluate'},
    'vsp_apply_live': {'candidate':'design_candidate_apply','open':'model_open'},
    'workspace_io': {'list':'workspace_list','read':'workspace_read','save':'workspace_save_candidate','mkdir':'workspace_mkdir','write_text':'workspace_write_text','receipt':'operation_get_receipt'},
    'workspace_manage': {'plan':'workspace_plan_change','apply':'workspace_apply_change','restore':'workspace_restore','live_python':'python.run'},
    'knowledge_skill': {'search':'kb.search','list':'skill.list','load':'skill.load','run':'skill.run','propose_memory':'memory.propose','schema':'__schema__'},
    'task_workbench': {'context':'task_context','update':'task_update','budget':'task_budget','verify':'evidence_verify','report':'artifact_build_report','artifact':'artifact_get'},
}
DIRECT = ('vsp_analyze','vsp_render_views','vsp_python','vsp_design_study','vsp_trim_solve',
          'artifact_get','workspace_save_candidate','vsp_dynamic_modes',
          'atmosphere','calculate','ask_user')


def _typed_actions(registry, name, choices):
    properties = {'action':{'type':'string','enum':list(choices)}}
    definitions = {}
    for action,target in choices.items():
        if name == 'aircraft_sizing' and action in {'estimate','legacy_estimate','performance'}:
            properties['arguments'] = {'type':'object','description':'Legacy estimate/performance only; obtain its schema from knowledge_skill. Core constraints/mission/tail fields are top-level.'}
            continue
        schema = compact_schema(registry.get(target).parameters)
        if name == 'aircraft_sizing':
            def vocabulary(value):
                if isinstance(value,list): return [vocabulary(v) for v in value]
                if not isinstance(value,dict): return value
                if 'anyOf' in value and len(value['anyOf']) == 2 and {'type':'null'} in value['anyOf']:
                    return vocabulary(next(v for v in value['anyOf'] if v != {'type':'null'}))
                return {k:vocabulary(v) for k,v in value.items() if k not in {'minLength','maxLength','minimum','maximum','exclusiveMinimum','exclusiveMaximum','minItems','maxItems'}}
            schema = vocabulary(schema)
        definitions.update(schema.get('$defs',{}))
        for key,value in schema.get('properties',{}).items():
            previous = properties.get(key)
            if previous is None or previous == value:
                properties[key] = value
            else:
                variants = previous.get('anyOf',[previous])
                if value not in variants: variants = [*variants,value]
                properties[key] = {'anyOf':variants}
    parameters = {'type':'object','properties':properties,'required':['action'],'additionalProperties':False}
    if definitions: parameters['$defs'] = definitions
    description = (' | '.join(action+'('+_brief(registry.get(target).parameters)+')' for action,target in choices.items())+
                   '. Put action and fields at the top level; legacy nested arguments are accepted. Fields belong only to the selected action.')
    if name == 'aircraft_sizing':
        description = ('Explicit SI concept calculations: constraints (stall/cruise/climb/turn/takeoff, optional rotor/OEI); '
            'mission (installed empty mass/source, propulsion, segments and MTOW bounds); tail; priors. '
            'Pass action and typed fields at the top level. Supply sourced assumptions; aircraft labels select no hidden coefficients. '
            'Legacy estimate/performance actions accept arguments using knowledge_skill schema. Core actions need no lookup.')
    return ToolSpec(name=name,family='model',effect='read',approval='auto',parameters=parameters,description=description)


def _inspect_spec(registry):
    actions = [action for action, target in ACTIONS['vsp_inspect'].items() if target == '__schema__' or registry.get(target)]
    return ToolSpec(
        name='vsp_inspect',
        description=(
            'Read live, frozen-candidate or artifact evidence. '
            'Actions: live ({}), geometry(model_ref,geometry_id,include), candidate(candidate_ref,geometry_id,include,offset,limit,parameter_query,parameter_names), '
            'candidates(offset,limit), assets, artifact(artifact_ref,range,query), context.'
        ),
        family='model', effect='read', approval='auto',
        parameters={
            'type': 'object',
            'properties': {
                'action': {'type': 'string', 'enum': actions},
                'model_ref': {'type': 'string'},
                'geometry_id': {'type': 'string'},
                'candidate_ref': {'type': 'string'},
                'include': {'type': 'array', 'maxItems': 4,
                            'items': {'type': 'string', 'enum': ['dimensions', 'sections', 'parameters', 'constraints']},
                            'description': 'For sections or parameters, also pass geometry_id.'},
                'offset': {'type': 'integer', 'minimum': 0},
                'limit': {'type': 'integer', 'minimum': 1, 'maximum': 50},
                'parameter_query': {'type': 'string'},
                'parameter_names': {'type': 'array', 'items': {'type': 'string'}},
                'artifact_ref': {'type': 'string'},
                'range': {'type': 'object'},
                'query': {'type': 'string'},
            },
            'required': ['action'], 'additionalProperties': False,
        },
    )


def _sizing_spec(registry):
    """Compact action schema with typed core fields and skill-backed nested details."""
    available = {
        action: target for action, target in ACTIONS["aircraft_sizing"].items()
        if target == "__schema__" or registry.get(target)
    }
    core = [action for action in ("constraints", "mission", "tail", "priors") if action in available]
    number = {"type": "number"}
    properties = {
        "action": {"type": "string", "enum": core},
        "operating_points": {
            "type": "array",
            "items": {
                "type": "object",
                "additionalProperties": False,
                "properties": {
                    "name": {"type": "string"},
                    "altitude_m": number,
                    "weight_fraction": number,
                    "cruise_speed_mps": number,
                    "available_thrust_weight": number,
                    "available_power_weight_w_n": number,
                },
                "required": ["name", "altitude_m"],
            },
        },
        "rotor": {
            "type": "object",
            "additionalProperties": False,
            "properties": {
                "altitude_m": number,
                "weight_fraction": number,
                "disk_area_m2": number,
                "rotor_count": {"type": "integer"},
                "figure_of_merit": number,
                "available_shaft_power_w": number,
                "oei_power_factor": number,
                "wing_area_m2": number,
                "transition_points": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "additionalProperties": False,
                        "properties": {"speed_mps": number, "wing_lift_fraction": number},
                        "required": ["speed_mps", "wing_lift_fraction"],
                    },
                },
                "source": {"type": "string"},
            },
            "required": ["altitude_m", "weight_fraction", "disk_area_m2", "rotor_count",
                         "figure_of_merit", "available_shaft_power_w", "oei_power_factor",
                         "wing_area_m2", "source"],
        },
        "propulsion": {
            "anyOf": [
                {"type": "string", "enum": ["propeller", "jet"]},
                {"type": "object", "additionalProperties": True},
            ]
        },
        "empty_mass_prior": {"type": "object", "additionalProperties": True},
        "segments": {"type": "array", "items": {"type": "object", "additionalProperties": True}},
        "mass_kg": number, "altitude_m": number, "cruise_speed_mps": number,
        "stall_speed_mps": number, "cl_max": number, "cd0": number,
        "aspect_ratio": number, "oswald_efficiency": number, "propeller_efficiency": number,
        "wing_loadings_n_m2": {"type": "array", "items": number},
        "climb_rate_mps": number, "climb_speed_mps": number, "turn_load_factor": number,
        "turn_speed_mps": number, "takeoff_distance_m": number, "takeoff_cl": number,
        "liftoff_speed_factor": number, "takeoff_average_speed_fraction": number,
        "rolling_friction": number, "available_thrust_weight": number,
        "available_power_weight_w_n": number, "aircraft_class": {"type": "string"},
        "initial_mtow_kg": number, "payload_kg": number, "empty_mass_kg": number,
        "empty_fraction": number, "battery_specific_energy_wh_kg": number,
        "battery_usable_fraction": number, "reserve_fraction": number, "step_s": number,
        "closure_tolerance_kg": number, "maximum_mtow_kg": number,
        "empty_mass_source": {"type": "string"}, "solve": {"type": "string"},
        "wing_area": number, "mac": number, "span": number, "target_v_h": number,
        "target_v_v": number, "tail_arm": number, "vertical_tail_arm": number,
        "horizontal_area": number, "vertical_area": number, "fuselage_length": number,
        "tail_arm_fraction": number, "horizontal_aspect_ratio": number,
        "vertical_aspect_ratio": number, "horizontal_taper": number, "vertical_taper": number,
    }
    return ToolSpec(
        name="aircraft_sizing",
        family="model",
        effect="read",
        approval="auto",
        description=(
            "Explicit SI sizing: constraints, mission mass/energy closure, tail sizing, or prior contracts. "
            "Use action plus top-level fields. Nested propulsion, segment, and prior objects follow the aircraft-sizing skill."
        ),
        parameters={
            "type": "object",
            "properties": properties,
            "required": ["action"],
            "additionalProperties": False,
        },
    )



def _brief(schema):
    """Bounded signature catalogue, with full schemas obtainable via schema action."""
    props = schema.get('properties',{})
    required = schema.get('required',[])
    optional = [key for key in props if key not in required]
    def field(key):
        item=props[key]
        enum=item.get('enum')
        return key+('='+('|'.join(map(str,enum))) if enum else '')
    return 'required: '+(','.join(map(field,required)) or 'none')+'; optional: '+','.join(map(field,optional))


def model_specs(registry):
    result = [_inspect_spec(registry)]
    for name, choices in ACTIONS.items():
        if name in DIRECT or name == 'vsp_inspect':
            continue
        available = {action:target for action,target in choices.items() if target == '__schema__' or registry.get(target)}
        if not available:
            continue
        if name == 'aircraft_sizing':
            result.append(_sizing_spec(registry))
            continue
        if name in {'vsp_compare','vsp_base'}:
            result.append(_typed_actions(registry,name,available))
            continue
        signatures = []
        for action,target in available.items():
            signatures.append(f'{action}({_brief(registry.get(target).parameters)})' if target != '__schema__' else 'schema(tool, action): full validated input schema for any action')
        description = ' | '.join(signatures)+'. Action fields go at the top level; legacy nested arguments are accepted. Effects and approvals follow the selected action.'
        if name == 'vsp_design':
            description += ' Ordered native operations: add_geometry, set_parameter, set_airfoil(profile), add_control_surface(deflection_mode), set_container_parameter, set_mass_props, transform_geometry, add_parm_link; inspect native parameter IDs first.'
        if name == 'vsp_job_control':
            description += ' submit is the legacy alpha_sweep queue: conditions requires alpha_start_deg, alpha_end_deg and alpha_points; use vsp_analyze(native) for native sweeps, stability, parasite/wave drag, mass, blade element, geometry checks and CAD export.'
        if name == 'workspace_manage':
            description += ' Live Python executes against the user model and workspace and always requires approval; vsp_python is the isolated alternative.'
        description = description[:360]
        parameters = {'type':'object','properties':{'action':{'type':'string','enum':list(available)},'arguments':{'type':'object'}},'required':['action','arguments'],'additionalProperties':False}
        result.append(ToolSpec(name=name,description=description,family='model',effect='read',approval='auto',parameters=parameters))
    for name in DIRECT:
        spec = registry.get(name)
        if spec:
            parameters = compact_schema(spec.parameters)
            if name == 'vsp_analyze':
                # GeometryAnalysis only works with preconfigured interference cases.
                # Keep legacy/REST support, but do not invite the conceptual agent to
                # mistake its empty result for a general geometry-validity check.
                analysis_enum = parameters.get('$defs', {}).get('NativeOptions', {}).get('properties', {}).get('analysis', {}).get('enum')
                if isinstance(analysis_enum, list):
                    analysis_enum[:] = [value for value in analysis_enum if value != 'geometry_check']
            # These tools carry native signatures and mode/unit contracts that are
            # absent from their code/string schemas. Truncating at 360 hid them
            # and forced repeated source probes and invalid default settings.
            description = spec.description if name in {'vsp_python', 'vsp_analyze', 'vsp_trim_solve'} else spec.description[:360]
            result.append(spec.model_copy(update={'parameters':parameters,'description':description}))
    return result


def compact_schema(value):
    if isinstance(value,list):return [compact_schema(item) for item in value]
    if not isinstance(value,dict):return value
    compacted = {
        key: compact_schema(item)
        for key, item in value.items()
        if key not in {
            'title', 'description', 'default', 'examples', '$comment',
            'minLength', 'maxLength', 'minItems', 'maxItems',
            'minProperties', 'maxProperties',
        }
    }
    variants = compacted.get('anyOf')
    if isinstance(variants, list):
        non_null = [item for item in variants if item != {'type': 'null'}]
        if len(non_null) == 1 and len(non_null) != len(variants):
            return non_null[0]
        deduplicated = []
        for item in variants:
            if item not in deduplicated:
                deduplicated.append(item)
        compacted['anyOf'] = deduplicated
    return compacted


def resolve_call(registry, call: ToolCall) -> ToolCall:
    choices = ACTIONS.get(call.name)
    if choices is None:
        return call
    args = call.arguments
    # A single named skill is an unambiguous knowledge_skill.load call.
    if call.name == 'knowledge_skill' and 'arguments' not in args and 'action' not in args and isinstance(args.get('name'), str):
        target = 'skill.load'
        allowed = set((registry.get(target).parameters.get('properties', {}) if registry.get(target) else {}))
        return call.model_copy(update={'name': target, 'arguments': {key: deepcopy(value) for key, value in args.items() if key in allowed}})
    if (
        call.name == 'knowledge_skill'
        and args.get('action') == 'schema'
        and isinstance(args.get('tool'), str)
    ):
        schema_args = {'tool': args['tool']}
        nested = args.get('arguments')
        if isinstance(nested, dict):
            schema_args.update(nested)
        elif isinstance(nested, str):
            try:
                parsed = json.loads(nested)
            except (TypeError, ValueError) as error:
                raise ToolError(
                    'arguments must be a JSON object for schema lookup.',
                    code='INVALID_ACTION',
                ) from error
            if not isinstance(parsed, dict):
                raise ToolError(
                    'arguments must be a JSON object for schema lookup.',
                    code='INVALID_ACTION',
                )
            schema_args.update(parsed)
        return call.model_copy(update={'name': '__schema__', 'arguments': schema_args})
    # Flattened high-frequency tools: action and fields are top-level, while the
    # legacy {action, arguments} shape above remains accepted for old checkpoints.
    if call.name in {'vsp_inspect','aircraft_sizing','vsp_compare','vsp_base',
                     'knowledge_skill','vsp_job_control','workspace_io'} and 'arguments' not in args and isinstance(args.get('action'), str):
        action = args['action']
        if action not in choices:
            raise ToolError('Use a declared action.', code='INVALID_ACTION')
        target = choices[action]
        spec = registry.get(target)
        if target != '__schema__' and spec is None:
            raise ToolError('This action requires a browser-bound run.', code='ACTION_UNAVAILABLE')
        if target == 'geometry_inspect' and isinstance(args.get('model_ref'), str) \
                and args['model_ref'].startswith(('base_', 'candidate_')):
            raise ToolError(
                'Frozen snapshots are not the current live model. Use '
                'vsp_inspect(action="candidate", candidate_ref=..., geometry_id=...) instead.',
                code='FROZEN_SNAPSHOT',
                candidate_ref=args['model_ref'],
            )
        return call.model_copy(update={'name': target, 'arguments': {key: deepcopy(value) for key, value in args.items()
                                                                   if key != 'action'}})
    # Old persisted calls to the native vsp_analyze retain their original shape.
    if call.name == 'vsp_analyze' and 'action' not in args:
        return call
    action = args.get('action')
    if isinstance(args.get('arguments'), str):
        try:
            parsed = json.loads(args['arguments'])
        except (TypeError, ValueError) as error:
            raise ToolError('arguments must be a JSON object, not a malformed string.', code='INVALID_ACTION') from error
        if isinstance(parsed, dict):
            args = {**args, 'arguments': parsed}
    if set(args) != {'action','arguments'} or action not in choices or not isinstance(args.get('arguments'),dict):
        raise ToolError('Use a declared action and an arguments object.',code='INVALID_ACTION')
    target = choices[action]
    if target != '__schema__' and registry.get(target) is None:
        raise ToolError('This action requires a browser-bound run.',code='ACTION_UNAVAILABLE')
    return call.model_copy(update={'name':target,'arguments':deepcopy(args['arguments'])})


def action_schema(registry, args):
    if not isinstance(args, dict) or not set(args) <= {'tool','action'} or not isinstance(args.get('tool'), str):
        raise ToolError('Provide a known model tool and action.',code='INVALID_SCHEMA_REQUEST')
    target = args['tool'] if registry.get(args['tool']) else None
    if args['tool'] == 'vsp_analyze' and 'action' in args:
        from app.agent3.design.analysis_tool import ANALYSES
        if args['action'] in ANALYSES:
            target = 'vsp_analyze'
    if target is None:
        action = args.get('action')
        if args['tool'] not in ACTIONS or action not in ACTIONS[args['tool']]:
            raise ToolError('Provide a known model tool and action.',code='INVALID_SCHEMA_REQUEST')
        target = ACTIONS[args['tool']][action]
    spec = registry.get(target)
    if spec is None:
        raise ToolError('Schema action unavailable in this run.',code='ACTION_UNAVAILABLE')
    return {'tool':args['tool'],'action':args.get('action','direct'),'schema':spec.parameters,'description':spec.description,
            'effect':spec.effect,'approval':spec.approval}


def needs_approval(registry, call, granted=()):
    try:
        actual = resolve_call(registry,call)
    except ToolError:
        return False  # The non-dispatching validation result teaches input repair.
    spec = registry.get(actual.name)
    return bool(spec and actual.name not in granted and registry.needs_approval(spec,actual.arguments))
