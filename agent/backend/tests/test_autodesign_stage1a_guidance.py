"""Stage 1A: pack guidance reaches the real model-visible ToolMessage.

The chain is ``AgentContextMiddleware -> resolve_call -> tools_impl ->
project_output -> next provider message``. The LangChain tool function is the
same one ToolNode invokes, so the asserted content is the serialized tool
observation a provider receives.
"""
from __future__ import annotations

import json
import shutil
from types import SimpleNamespace

import pytest
from langchain_core.messages import HumanMessage, ToolMessage

from app.agent3.agent_context import AgentContextMiddleware, task_brief
from app.agent3.langchain_engine import _tool_from_spec
from app.agent3.model_tools import model_specs
from app.agent3.store import AgentStore
from app.agent3.task_state import EngineeringTaskStore, TaskStateError
from app.agent3.tools_impl import build_registry
from app.artifacts.store import ArtifactStore
from app.domain.schemas import Project
from app.engineering.capabilities import builtin_capabilities
from app.engineering.pack_loader import load_registry, pack_root, registry_class
from app.store.sqlite_store import Database


class _Request:
    def __init__(self, messages):
        self.messages = messages

    def override(self, **kwargs):
        return _Request(kwargs.get('messages', self.messages))


@pytest.fixture
def stage1a(tmp_path):
    database = Database(tmp_path / 'agent.db')
    database.init()
    database.save_project(Project(id='p', name='Stage 1A'))
    database.save_project(Project(id='q', name='Other project'))
    store = AgentStore(database.path)
    thread = store.create_thread('p')
    tasks = EngineeringTaskStore(store)
    state = SimpleNamespace(database=database,
                            artifacts=ArtifactStore(tmp_path / 'artifacts'), hosts=None)
    runtime = SimpleNamespace(state=state, store=store, _thread_id=thread.id, tasks=tasks,
                              _browser_binding=True, _browser_session='stage1a',
                              browser_call=lambda *args: pytest.fail('pack tests must not dispatch browser work'))
    registry = build_registry(runtime, 'p')
    registry.apply_run_guard(runtime)
    return SimpleNamespace(database=database, store=store, thread=thread, tasks=tasks,
                           state=state, runtime=runtime, registry=registry, tmp_path=tmp_path)


def _tool(registry, thread_id, name):
    spec = next(item for item in model_specs(registry) if item.name == name)
    return _tool_from_spec(spec, registry, thread_id)


def _call(harness, name, arguments):
    content, artifact = _tool(harness.registry, harness.thread.id, name).func(**arguments)
    return json.loads(content), content, artifact


def _registry(harness, project_id):
    runtime = SimpleNamespace(state=harness.state, store=harness.store,
                              _thread_id=harness.thread.id, _browser_binding=True,
                              _browser_session='stage1a',
                              browser_call=lambda *args: pytest.fail('read-only pack test dispatched browser work'))
    return build_registry(runtime, project_id)


def _next_provider_messages(harness, content):
    owner = SimpleNamespace(state=harness.state, tasks=harness.tasks,
                            _skills_block=lambda thread: '', _memory_block=lambda project: '',
                            _browser_session=None)
    middleware = AgentContextMiddleware(owner, harness.thread)
    captured = {}
    middleware.wrap_model_call(
        _Request([HumanMessage(content='load the methods'),
                  ToolMessage(content=content, tool_call_id='pack1', name='knowledge')]),
        lambda request: captured.setdefault('request', request),
    )
    return captured['request'].messages


def _clone_packs(tmp_path):
    root = tmp_path / 'packs'
    shutil.copytree(pack_root(), root, ignore=shutil.ignore_patterns('__pycache__'))
    return root


def test_pack_catalog_is_read_only_and_distinguishes_all_blueprints(stage1a):
    task = stage1a.tasks.ensure_task(stage1a.thread.id, 'p', 'Catalog discovery')
    result, content, _ = _call(stage1a, 'knowledge', {'action': 'pack_catalog'})
    assert result['ok'], result
    data = result['data']

    assert isinstance(data['blueprints'], list) and len(data['blueprints']) == 8
    assert all(isinstance(item, str) for item in data['blueprints'])
    assert len(data['traits']) == 9
    summaries = {item['id']: item for item in data['blueprint_summaries']}
    assert set(summaries) == set(data['blueprints'])
    assert [item['id'] for item in data['blueprint_summaries']] == sorted(data['blueprints'])
    expected_parts = {
        'conventional-fixed-wing': 5, 'f16-like': 5, 'flying-wing-bwb': 1,
        'j20-like': 5, 'lift-cruise-evtol': 7, 'mirage2000-like': 3,
        'quadrotor-multirotor': 5, 'vbot-ducted-vtol-like': 6,
    }
    for identifier, summary in summaries.items():
        assert set(summary) == {'id', 'traits', 'capabilities', 'part_count'}
        assert summary['part_count'] == expected_parts[identifier]
        assert summary['traits'] and summary['capabilities']
    assert 'vtol_rotor_duct' in summaries['vbot-ducted-vtol-like']['traits']
    assert 'tilt_kinematics' in summaries['lift-cruise-evtol']['traits']
    assert 'hybrid_energy_closure' in summaries['quadrotor-multirotor']['traits']
    assert len(content.encode('utf-8')) <= 16000

    unchanged = stage1a.tasks.get(task['id'])
    assert unchanged['version'] == task['version']
    assert unchanged['locked_packs'] == []
    assert stage1a.database.list_artifacts('p') == []


def test_pack_load_guidance_reaches_the_next_provider_message(stage1a):
    task = stage1a.tasks.ensure_task(stage1a.thread.id, 'p', 'Method guidance')
    names = 'wing_body_blending, image_reference_alignment, vortex_lift_delta'
    result, content, _ = _call(stage1a, 'knowledge', {'action': 'pack_load', 'name': names})
    assert result['ok'], result
    data = result['data']
    assert data['task_version'] == task['version'] + 1
    assert {lock['id'] for lock in data['locked_packs']} == {
        'image_reference_alignment', 'vortex_lift_delta', 'wing_body_blending'}
    visible_cards = {card['id']: card for card in data['trait_guidance']}
    stored = stage1a.database.get_artifact(data['artifact_ref'])
    detail = json.loads(stage1a.state.artifacts.read_bytes(stored.content_hash))
    cards = {card['id']: card for card in detail['packs']}
    assert set(visible_cards) == set(cards)
    packs = load_registry()
    for name in ('wing_body_blending', 'image_reference_alignment', 'vortex_lift_delta'):
        assert cards[name]['guidance'] == packs.traits[name]['guidance']
        assert visible_cards[name]['guidance'] and packs.traits[name]['guidance'].startswith(visible_cards[name]['guidance'].rstrip('…'))
        assert cards[name]['next_action']
        assert cards[name].get('missing', []) == sorted({
            item for rule in packs.traits[name]['validity'] for item in rule['missing']})
    decisions = cards['vortex_lift_delta']['required_user_decisions']
    assert decisions and decisions[0]['id'] == 'vortex_lift_delta_inputs'
    vortex = {(row['axis'], row['min'], row['max'], row['unit'])
              for row in cards['vortex_lift_delta']['applicability']}
    assert ('alpha_deg', -25.0, 25.0, 'deg') in vortex
    assert ('mach', 0.0, 0.7, 'dimensionless') in vortex
    assert ('alpha_deg', -25.0, 25.0, 'deg') in {
        (row['axis'], row['min'], row['max'], row['unit']) for row in data['applicability']}
    assert len(content.encode('utf-8')) <= 16000
    assert 'A single WING including BlendWingSect cannot be split' in content

    messages = _next_provider_messages(stage1a, content)
    observation = next(message for message in messages
                       if isinstance(message, ToolMessage) and message.tool_call_id == 'pack1')
    assert observation.content == content
    assert len(observation.content.encode('utf-8')) <= 16000
    context = messages[-1].content
    assert '<runtime_data>' in context
    for identifier in ('wing_body_blending@1.1.0', 'image_reference_alignment@1.1.0',
                       'vortex_lift_delta@1.1.0'):
        assert identifier in context
    assert 'Only if Polhamus is selected' in context or 'Only for' in context or 'If absolute dimensions' in context
    assert 'vortex_breakdown' in context


def test_oversized_guidance_is_a_readable_project_artifact(stage1a, monkeypatch):
    root = _clone_packs(stage1a.tmp_path)
    marker = '中文长指导：必须保留完整端点与单位。'
    for name in ('wing_body_blending', 'image_reference_alignment', 'vortex_lift_delta'):
        text = (marker + name + '。') * 60
        text = text[:600]
        assert len(text.encode('utf-8')) <= 2000
        (root / 'traits' / name / 'guidance.md').write_text(text)
    monkeypatch.setattr('app.engineering.pack_loader.load_registry',
                        lambda: registry_class()(root, builtin_capabilities()))
    stage1a.tasks.ensure_task(stage1a.thread.id, 'p', 'Long guidance')
    result, content, _ = _call(stage1a, 'knowledge', {
        'action': 'pack_load',
        'name': 'wing_body_blending,image_reference_alignment,vortex_lift_delta'})
    assert result['ok'], result
    data = result['data']
    assert len(content.encode('utf-8')) <= 16000
    assert data['artifact_ref'].startswith('pack_guidance_')
    assert data['artifact_query'] == 'packs[0].guidance'
    assert data['artifact_sha256']

    stored = stage1a.database.get_artifact(data['artifact_ref'])
    assert stored is not None and stored.project_id == 'p'
    assert stored.type == 'pack_guidance_json'
    complete = stage1a.state.artifacts.read_bytes(stored.content_hash).decode('utf-8')
    assert marker in complete and 'wing_body_blending' in complete
    assert '"alpha_deg"' in complete and '-25.0' in complete and '25.0' in complete

    inspect, _, _ = _call(stage1a, 'vsp_inspect', {
        'action': 'artifact', 'artifact_ref': data['artifact_ref'],
        'query': data['artifact_query']})
    assert inspect['ok'], inspect
    assert inspect['data']['preview_available'] is True
    assert marker in inspect['data']['content']

    intervals, _, _ = _call(stage1a, 'vsp_inspect', {
        'action': 'artifact', 'artifact_ref': data['artifact_ref'], 'query': 'applicability'})
    assert intervals['ok'], intervals
    rows = json.loads(intervals['data']['content'])
    assert {'method': 'polhamus_vortex_lift', 'axis': 'alpha_deg',
            'min': -25.0, 'max': 25.0, 'unit': 'deg'} in rows

    other = _registry(stage1a, 'q')
    denied, denied_content, _ = _call(
        SimpleNamespace(registry=other, thread=stage1a.thread), 'vsp_inspect',
        {'action': 'artifact', 'artifact_ref': data['artifact_ref'], 'query': 'guidance'})
    assert denied['ok'] is False
    assert denied['data']['code'] == 'ARTIFACT_NOT_FOUND'
    assert marker not in denied_content


def test_all_traits_and_blueprints_stay_bounded_and_repeat_is_idempotent(stage1a):
    stage1a.tasks.ensure_task(stage1a.thread.id, 'p', 'Wide pack selection')
    packs = load_registry()
    traits = ','.join(sorted(packs.traits))
    result, content, _ = _call(stage1a, 'knowledge', {'action': 'pack_load', 'name': traits})
    assert result['ok'], result
    assert len(content.encode('utf-8')) <= 16000
    assert result['data']['artifact_ref']
    version = result['data']['task_version']

    blueprints = ','.join(sorted(packs.blueprints))
    wide, wide_content, _ = _call(stage1a, 'knowledge',
                                 {'action': 'pack_load', 'name': blueprints})
    assert wide['ok'], wide
    assert len(wide_content.encode('utf-8')) <= 16000
    assert wide['data']['artifact_ref']
    assert {lock['id'] for lock in wide['data']['locked_packs']} >= set(packs.blueprints)
    assert wide['data']['task_version'] > version

    repeat, repeat_content, _ = _call(stage1a, 'knowledge',
                                     {'action': 'pack_load', 'name': blueprints})
    assert repeat['ok'], repeat
    assert repeat['data']['task_version'] == wide['data']['task_version']
    assert repeat['data']['locked_packs'] == wide['data']['locked_packs']
    assert repeat['data']['artifact_ref'] == wide['data']['artifact_ref']
    assert repeat_content == wide_content


def test_task_required_idempotence_cas_and_lock_mismatch(stage1a, monkeypatch):
    missing, missing_content, _ = _call(stage1a, 'knowledge',
                                       {'action': 'pack_load', 'name': 'wing_body_blending'})
    assert missing['ok'] is False
    assert missing['data']['code'] == 'PACK_TASK_REQUIRED'

    task = stage1a.tasks.ensure_task(stage1a.thread.id, 'p', 'Lock lifecycle')
    first, _, _ = _call(stage1a, 'knowledge', {
        'action': 'pack_load', 'name': 'wing_body_blending,image_reference_alignment'})
    assert first['ok'], first
    assert first['data']['task_version'] == task['version'] + 1
    second, second_content, _ = _call(stage1a, 'knowledge', {
        'action': 'pack_load', 'name': ' image_reference_alignment , wing_body_blending '})
    assert second['ok'], second
    assert second['data']['task_version'] == first['data']['task_version']
    assert second['data']['locked_packs'] == first['data']['locked_packs']

    union, _, _ = _call(stage1a, 'knowledge', {
        'action': 'pack_load', 'name': 'vortex_lift_delta'})
    assert union['ok'], union
    assert union['data']['task_version'] == first['data']['task_version'] + 1
    assert {lock['id'] for lock in union['data']['locked_packs']} == {
        'wing_body_blending', 'image_reference_alignment', 'vortex_lift_delta'}

    brief = json.loads(task_brief(EngineeringTaskStore(stage1a.store).get(task['id'])))
    assert 'wing_body_blending@1.1.0' in brief['locked_packs']
    assert 'vortex_lift_delta@1.1.0' in brief['locked_packs']
    assert any('Only if Polhamus is selected' in question for question in brief['pack_hints']['decisions'])
    assert 'vortex_breakdown' in brief['pack_hints']['missing']
    assert len(json.dumps(brief, ensure_ascii=False).encode('utf-8')) < 2000

    snapshot = stage1a.tasks.get(task['id'])
    packs = load_registry()
    new_locks = packs.compose(['wing_body_blending', 'image_reference_alignment',
                               'vortex_lift_delta', 'supersonic_area_rule'])['locked_packs']
    updated = stage1a.tasks.lock_packs(task['id'], new_locks,
                                       expected_version=snapshot['version'])
    assert updated['version'] == snapshot['version'] + 1
    with pytest.raises(TaskStateError, match='PACK_TASK_CONFLICT'):
        stage1a.tasks.lock_packs(task['id'], new_locks, expected_version=snapshot['version'])

    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier

    snapshot = stage1a.tasks.get(task['id'])
    barrier = Barrier(2)

    def concurrent(extra):
        barrier.wait()
        locks = load_registry().compose(['wing_body_blending', 'image_reference_alignment',
                                         'vortex_lift_delta', extra])['locked_packs']
        try:
            return stage1a.tasks.lock_packs(task['id'], locks,
                                            expected_version=snapshot['version'])
        except TaskStateError as error:
            return error

    with ThreadPoolExecutor(max_workers=2) as workers:
        outcomes = list(workers.map(concurrent, ['low_observable_shaping', 'vtol_rotor_duct']))
    assert sum(isinstance(item, TaskStateError) for item in outcomes) == 1
    assert 'PACK_TASK_CONFLICT' in str(next(item for item in outcomes
                                             if isinstance(item, TaskStateError)))

    root = _clone_packs(stage1a.tmp_path)
    (root / 'traits' / 'wing_body_blending' / 'guidance.md').write_text('Changed guidance')
    monkeypatch.setattr('app.engineering.pack_loader.load_registry',
                        lambda: registry_class()(root, builtin_capabilities()))
    blocked, blocked_content, _ = _call(stage1a, 'knowledge', {'action': 'pack_catalog'})
    assert blocked['ok'] is False
    assert blocked['data']['code'] == 'PACK_LOCK_MISMATCH'
    assert 'PACK_LOCK_MISMATCH' in blocked_content


def test_scalar_calculation_does_not_add_a_pack_call(stage1a, monkeypatch):
    task = stage1a.tasks.ensure_task(stage1a.thread.id, 'p', 'Scalar conversion')
    loaded = []
    real = load_registry

    def counted():
        loaded.append(1)
        return real()

    monkeypatch.setattr('app.engineering.pack_loader.load_registry', counted)
    result, content, _ = _call(stage1a, 'engineering_math', {
        'action': 'calculate', 'expression': 'speed_ms = 200 / 3.6'})
    assert result['ok'], result
    assert result['data']['value'] == pytest.approx(55.55555555555556)
    assert 'speed_ms' in result['data']['assigned']
    assert loaded == []
    assert not any(name.startswith('pack.') for name in stage1a.runtime._tool_progress)
    assert stage1a.tasks.get(task['id'])['version'] == task['version']
