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


def registry(tmp_path, connected):
    db = Database(tmp_path / 'a.db')
    db.init()
    def browser(*_):
        pytest.fail('Schema validation must not dispatch browser work')
    runtime = SimpleNamespace(state=SimpleNamespace(database=db), store=AgentStore(tmp_path / 'agent.db'),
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
    spec = next(s for s in model_specs(registry(tmp_path, True)) if s.name == 'vsp_analyze')
    assert 'prop_id' in spec.parameters['$defs']['NativeOptions']['properties']
    with pytest.raises(ToolError, match='BEM export requires'):
        resolve_call(registry(tmp_path, True), ToolCall(name='vsp_analyze', arguments={
            'snapshot_ref': 'frozen',
            'options': {'analysis': 'export_cad', 'export_format': 'bem'},
        }))


def test_provider_schema_preserves_refs_and_all_action_constraints(tmp_path):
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
    design=next(s for s in model_specs(reg) if s.name=='vsp_design')
    assert 'Operation' in str(design.parameters) or '$defs' in design.parameters
