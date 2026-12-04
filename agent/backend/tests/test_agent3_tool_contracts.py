"""Only the typed public vocabulary executes; retired names are historical data."""
from types import SimpleNamespace
import pytest
from app.agent3.models import ToolCall
from app.agent3.model_tools import ACTIONS, DIRECT, model_specs, resolve_call
from app.agent3.skills import KNOWN_PERMISSIONS
from app.agent3.store import AgentStore
from app.agent3.tools import ToolError
from app.agent3.tools_impl import build_registry
from app.store.sqlite_store import Database
from app.artifacts.store import ArtifactStore
from app.domain.schemas import Project


def registry(tmp_path, connected):
    db = Database(tmp_path / 'a.db')
    db.init()
    db.save_project(Project(id='p', name='Test project'))
    def browser(*_):
        pytest.fail('Schema validation must not dispatch browser work')
    runtime = SimpleNamespace(state=SimpleNamespace(database=db, artifacts=ArtifactStore(tmp_path / 'artifacts')), store=AgentStore(tmp_path / 'agent.db'),
        _browser_session=None, _browser_binding=connected, browser_call=browser)
    return build_registry(runtime, 'p')


def test_public_vocabulary_and_permissions_match_exactly(tmp_path):
    names = {s.name for s in model_specs(registry(tmp_path, True))}
    assert names == KNOWN_PERMISSIONS == set(ACTIONS) | set(DIRECT)
    assert len(names) == 15
    assert {s.name for s in model_specs(registry(tmp_path, False))} <= names


@pytest.mark.parametrize('name', ['analysis.submit','analysis_submit','design_candidate_analyze',
    'design_candidate_preview','geometry_comp_mass','skill_run','workspace.write','tool_group_activate','__schema__'])
def test_retired_names_cannot_execute(tmp_path, name):
    with pytest.raises(ToolError, match='retired'):
        resolve_call(registry(tmp_path, True), ToolCall(name=name, arguments={}))


def test_current_native_analysis_rejects_bad_physics_before_dispatch(tmp_path):
    for options in [
        {'analysis':'vspaero_sweep','conditions':{'alpha_start_deg':0,'alpha_end_deg':2,'alpha_points':42}},
        {'analysis':'vspaero_sweep','conditions':{'alpha_start_deg':0,'alpha_end_deg':2,'alpha_points':1}},
        {'analysis':'vspaero_sweep','conditions':{'alpha_start_deg':0,'alpha_end_deg':2,'alpha_points':2},'settings':{'WakeNumIter':1}},
        {'analysis':'comp_mass'},
    ]:
        with pytest.raises(ToolError) as error:
            resolve_call(registry(tmp_path, True), ToolCall(name='vsp_analyze', arguments={'snapshot_ref':'frozen','options':options}))
        assert error.value.data['solver_launches'] == 0
        assert error.value.data['effect_state'] == 'no_change'


def test_bem_export_requires_an_explicit_propeller_id(tmp_path):
    from jsonschema import Draft202012Validator
    reg = registry(tmp_path, True)
    spec = next(s for s in model_specs(reg) if s.name == 'vsp_analyze')
    assert 'prop_id' in spec.parameters['properties']['options']['properties']
    args = {'snapshot_ref': 'frozen', 'options': {'analysis': 'export_cad', 'export_format': 'bem'}}
    assert Draft202012Validator(spec.parameters).is_valid(args)
    with pytest.raises(ToolError, match='BEM export requires') as error:
        resolve_call(reg, ToolCall(name='vsp_analyze', arguments=args))
    assert error.value.data['code'] == 'INVALID_ARGUMENT'
    assert error.value.data['solver_launches'] == 0
    assert error.value.data['solver_usage_verified'] is True
    assert error.value.data['effect_state'] == 'no_change'
    assert 'vsp_inspect(action="contract", tool_name="vsp_analyze")' in error.value.data['next_action']


def test_provider_schema_is_valid_and_keeps_all_native_variants(tmp_path):
    from jsonschema import Draft202012Validator
    from langchain_core.utils.function_calling import convert_to_openai_tool
    from app.agent3.langchain_engine import _tool_from_spec
    from app.agent3.model_tools import provider_tool_schema
    reg=registry(tmp_path,True)
    for spec in model_specs(reg):
        wire=provider_tool_schema(_tool_from_spec(spec,reg,'thread'))
        assert convert_to_openai_tool(wire)==wire
        Draft202012Validator.check_schema(wire['function']['parameters'])
        assert wire['function']['parameters']==spec.parameters
    question = next(s for s in model_specs(reg) if s.name == 'ask_user')
    assert question.parameters['properties']['options']['minItems'] == 2
    assert question.parameters['properties']['options']['maxItems'] == 3
    design=next(s for s in model_specs(reg) if s.name=='vsp_design')
    items = design.parameters['properties']['operations']['items']
    raw = reg.get('design_candidate_create').parameters
    expected = raw['properties']['operations']['items']['discriminator']['mapping']
    assert set(items['properties']['kind']['enum']) == set(expected)
    assert items['required'] == ['kind']
    profile = next(part for part in items['properties']['profile']['anyOf'] if part.get('type') == 'object')
    expected_families = raw['$defs']['SetAirfoil']['properties']['profile']['anyOf'][0]['discriminator']['mapping']
    assert set(profile['properties']['family']['enum']) == set(expected_families)


def test_wire_outline_does_not_weaken_native_validation_and_contract_is_discoverable(tmp_path):
    from jsonschema import Draft202012Validator
    reg = registry(tmp_path, True)
    design = next(spec for spec in model_specs(reg) if spec.name == 'vsp_design')
    outline = Draft202012Validator(design.parameters)
    incomplete = {'action': 'edit', 'candidate_ref': 'frozen', 'operations': [{'kind': 'set_airfoil'}]}
    assert not outline.is_valid(incomplete)
    with pytest.raises(ToolError) as error:
        resolve_call(reg, ToolCall(name='vsp_design', arguments=incomplete))
    assert error.value.data['code'] == 'INVALID_ARGUMENT'
    assert 'vsp_inspect(action="contract", tool_name="vsp_design", action_name="edit")' in error.value.data['next_action']
    valid = {**incomplete, 'operations': [{'kind': 'set_parameter', 'target': None,
                                          'parameter': {'parameter_ref': 'parameter-id'}, 'value': 1.5}]}
    assert outline.is_valid(valid)
    assert resolve_call(reg, ToolCall(name='vsp_design', arguments=valid)).name == 'design_component_edit'
    call = resolve_call(reg, ToolCall(name='vsp_inspect', arguments={
        'action': 'contract', 'tool_name': 'vsp_design', 'action_name': 'edit', 'member': 'naca5',
    }))
    reply = reg.execute(call, 'thread')
    assert reply.ok
    schema = reply.data['schema']
    assert schema['required'] == ['family', 'code']
    assert not Draft202012Validator(schema).is_valid({'family': 'naca5', 'code': 'abcd'})

def test_frozen_ref_without_prefix_is_rejected_before_geometry_read(tmp_path):
    with pytest.raises(ToolError) as error:
        resolve_call(registry(tmp_path, True), ToolCall(name='vsp_inspect', arguments={
            'action': 'geometry',
            'model_ref': 'a' * 32,
            'geometry_id': 'wing',
            'include': ['parameters'],
        }))
    assert error.value.data['code'] == 'FROZEN_SNAPSHOT'


def test_ask_user_bounds_labels_and_descriptions_before_interrupt():
    from pydantic import ValidationError
    from app.agent3.task_state import QuestionArgs

    with pytest.raises(ValidationError):
        QuestionArgs.model_validate({'question': 'Pick', 'options': [
            {'id': 'a', 'label': 'x' * 81},
            {'id': 'b', 'label': 'B'},
        ]})
    with pytest.raises(ValidationError):
        QuestionArgs.model_validate({'question': 'Pick', 'options': [
            {'id': 'a', 'label': 'A', 'description': 'x' * 241},
            {'id': 'b', 'label': 'B'},
        ]})



@pytest.mark.parametrize('action,ref', [('geometry', {'model_ref': 'model_current'}), ('candidate', {'candidate_ref': 'frozen'})])
@pytest.mark.parametrize('query', ['Sweep|Span', 'Span' + '_Active_Group_Value' * 3])
def test_parameter_query_rejects_regex_and_run_on_names(tmp_path, action, ref, query):
    with pytest.raises(ToolError, match='single short substring') as error:
        resolve_call(registry(tmp_path, True), ToolCall(name='vsp_inspect', arguments={
            'action': action, 'geometry_id': 'g', 'parameter_query': query, **ref,
        }))
    assert error.value.data['code'] == 'INVALID_ARGUMENT'
    assert 'parameter_names=[...]' in error.value.data['next_action']
    assert error.value.data['effect_state'] == 'no_change'


def test_mass_sweep_batch_routes_aero_settings_to_the_sweep(tmp_path):
    from app.agent3.design.analysis_tool import AnalyzeInput

    args = {
        'snapshot_ref': 'frozen', 'analyses': ['comp_mass', 'vspaero_sweep'],
        'options': {'analysis': 'comp_mass',
                    'conditions': {'alpha_start_deg': 0, 'alpha_end_deg': 4, 'alpha_points': 3},
                    'settings': {'WakeNumIter': 16, 'GeomSet': -1, 'ThinGeomSet': 3},
                    'mass': {'length_unit': 'm', 'mass_mode': 'stored', 'stored_mass_unit': 'kg'}},
    }
    assert resolve_call(registry(tmp_path, True), ToolCall(name='vsp_analyze', arguments=args)).name == 'vsp_analyze'
    mass, sweep = AnalyzeInput.model_validate(args).resolved()
    assert mass.analysis == 'comp_mass' and mass.settings is None
    assert sweep.analysis == 'vspaero_sweep' and sweep.settings['WakeNumIter'] == 16


def test_hover_power_stages_use_each_area_and_efficiency_once(tmp_path):
    reg = registry(tmp_path, False)
    call = resolve_call(reg, ToolCall(name='engineering_math', arguments={
        'action': 'hover_power', 'mass_kg': 200, 'density_kg_m3': 1.225,
        'rotor_diameter_m': 1.6, 'installed_rotors': 4, 'figure_of_merit': .7, 'motor_efficiency': .9,
    }))
    result = reg.execute(call, 'thread')
    assert result.ok, result
    normal, oei = result.data['normal'], result.data['one_rotor_out']
    assert (normal['active_rotors'], oei['active_rotors']) == (4, 3)
    assert oei['disk_area_m2'] == pytest.approx(.75 * normal['disk_area_m2'])
    assert normal['ideal_aerodynamic_w'] == pytest.approx(19568.07236)
    assert normal['shaft_w'] == pytest.approx(27954.38909)
    assert normal['electrical_w'] == pytest.approx(31060.43232)
    assert oei['electrical_w'] == pytest.approx(35865.49792)


def test_compact_shared_schema_resolves_unambiguous_inspection_and_batch_targets(tmp_path):
    reg = registry(tmp_path, True)
    read = resolve_call(reg, ToolCall(name='vsp_inspect', arguments={
        'action': 'candidate', 'candidate_ref': 'frozen', 'geometry_filter': {'geometry_id': 'wing'},
    }))
    assert read.arguments == {'candidate_ref': 'frozen', 'geometry_id': 'wing'}
    aliased_read = resolve_call(reg, ToolCall(name='vsp_inspect', arguments={'action': 'geometry', **read.arguments}))
    assert aliased_read.name == read.name and aliased_read.arguments == read.arguments
    edit = {'kind': 'rescale_wing', 'target': {'geometry_id': 'wing'}, 'projected_span': 5}
    batch = {'kind': 'batch_set_parameters', 'values': [{'parameter_ref': 'sweep', 'value': 15}]}
    args = {'action': 'edit', 'candidate_ref': 'frozen', 'operations': [edit, batch]}
    call = resolve_call(reg, ToolCall(name='vsp_design', arguments=args))
    assert call.arguments['operations'][1]['target'] == {'geometry_id': 'wing'}
    assert 'target' not in batch
    aliased = {**args, 'base_ref': 'base_' + 'a' * 32}
    del aliased['candidate_ref']
    assert resolve_call(reg, ToolCall(name='vsp_design', arguments=aliased)).arguments['candidate_ref'] == aliased['base_ref']
    missing_station = {**args, 'operations': [{'kind': 'set_airfoil', 'target': edit['target'], 'naca4': '2412'}]}
    with pytest.raises(ToolError) as error:
        resolve_call(reg, ToolCall(name='vsp_design', arguments=missing_station))
    assert 'section={surface_index,section_index}' in error.value.data['next_action']
    with pytest.raises(ToolError):
        resolve_call(reg, ToolCall(name='vsp_design', arguments={**args, 'operations': [
            edit, {**edit, 'target': {'geometry_id': 'tail'}}, batch,
        ]}))


def test_task_update_accepts_provider_json_string_lists_but_still_validates(tmp_path):
    import json
    from pydantic import ValidationError
    from app.agent3.task_tools import TaskUpdate

    parsed = TaskUpdate.model_validate({
        'stages': json.dumps([{'content': 'Confirm mission', 'status': 'in_progress'}]),
        'constraints': json.dumps(['MTOW 1200 kg']),
        'expected_version': '3',
    })
    assert parsed.expected_version == 3
    assert parsed.stages[0].content == 'Confirm mission'
    assert parsed.constraints == ['MTOW 1200 kg']
    # The wire validator runs before dispatch and must perform the same repair;
    # otherwise the JSON Schema rejects the string before the action model sees it.
    call = resolve_call(registry(tmp_path, True), ToolCall(name='task_update', arguments={
        'action': 'update',
        'stages': json.dumps([{'content': 'Confirm mission', 'status': 'in_progress'}]),
        'constraints': json.dumps(['MTOW 1200 kg']),
        'expected_version': '3',
    }))
    assert call.name == 'task_update'
    assert call.arguments['expected_version'] == 3
    assert call.arguments['stages'][0]['content'] == 'Confirm mission'
    assert call.arguments['constraints'] == ['MTOW 1200 kg']
    with pytest.raises(ValidationError):
        TaskUpdate.model_validate({'stages': 'not-json'})
    with pytest.raises(ToolError):
        resolve_call(registry(tmp_path, True), ToolCall(name='task_update', arguments={
            'action': 'update', 'stages': 'not-json'}))
