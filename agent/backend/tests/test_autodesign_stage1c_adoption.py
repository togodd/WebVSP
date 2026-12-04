"""Actual solver arguments, immutable artifacts, and next-provider observations."""
from __future__ import annotations

from copy import deepcopy
import hashlib
import json
from types import SimpleNamespace
import shutil

import pytest

from app.agent3 import knowledge, prior_knowledge
from app.agent3.design import physics_tool
from app.agent3.design.tools import DesignTools
from app.agent3.models import ToolCall
from app.agent3.model_tools import resolve_call
from app.agent3.tools import ToolError
from app.engineering.builtin_priors import canonical, sha256
from app.engineering.pack_loader import pack_root
from app.engineering.physics_models import NetworkMissionInput
from app.engineering.network_mission import close_network_mission
from tests import test_autodesign_stage1a_guidance as guidance
from tests.test_autodesign_stage1a_guidance import _call, _next_provider_messages, _registry
from tests.test_autodesign_stage1b_priors import _rewrite_manifest


@pytest.fixture
def adoption(tmp_path):
    harness = guidance.stage1a.__wrapped__(tmp_path)
    harness.design = DesignTools(harness.registry, harness.runtime, 'p')
    harness.task = harness.tasks.ensure_task(harness.thread.id, 'p', 'Civil battery nominal-energy screening')
    return harness


def _binding(harness, card_id='prior.molicel.p45b.cell-energy'):
    result, content, _ = _call(harness, 'knowledge', {'action': 'kb_search', 'collection': 'engineering_priors', 'query': card_id})
    assert result['ok'] and len(content.encode()) <= 12000
    card = result['data']['results'][0]['metadata']
    binding = {key: card[key] for key in ('card_id', 'source_id', 'version', 'card_sha256', 'release_sha256')}
    binding.update(original_sha256=card['source']['original_sha256'], mode='cell_to_pack',
                   target_source_id='battery', target_field='specific_energy_wh_kg',
                   conditions={'object_level': 'pack', 'operating_mode': 'nominal_energy'},
                   assembly={'cell_count': 10, 'assembled_pack_mass_kg': 1., 'user_input_ref': 'user:assembly-measurement-1'})
    return binding


def _parameters(binding=None):
    parameters = {
        'source': 'Caller-provided civil screening fixture',
        'mission': {'objective': 'P45B nominal-energy screening', 'payload_kg': 0., 'takeoff_mode': 'ctol',
                    'segments': [{'id': 'load', 'mode': 'prescribed', 'duration_s': 360., 'altitude_start_m': 0.,
                                  'power_split': {'battery': 1.}}]},
        'network': {'sources': [{'id': 'battery', 'kind': 'battery', 'max_c_rate': 2., 'source': 'Caller-assumed C-rate'}],
                    'nodes': [{'id': 'motor', 'kind': 'electric_motor', 'rated_power_w': 1000., 'source': 'Caller fixture motor'}],
                    'propulsors': [{'id': 'prop', 'kind': 'open_prop'}],
                    'edges': [{'from_id': 'battery', 'to_id': 'motor', 'transmission_efficiency': 1.},
                              {'from_id': 'motor', 'to_id': 'prop', 'transmission_efficiency': 1.}]},
        'segment_models': {'load': {'source': 'Caller prescribed 100 W fixture', 'prescribed_shaft_power_w': 100.}},
        'initial_mtow_kg': 3., 'empty_mass_kg': 2., 'empty_mass_source': 'Caller fixture empty mass',
        'maximum_mtow_kg': 10., 'step_s': 30.,
        'assumptions': [{'parameter_path': 'network.sources[id=battery].max_c_rate',
                         'reason': 'Synthetic screening rate, requires separate continuous/thermal evidence.', 'user_input_ref': 'user:screening-rate'}],
    }
    if binding is not None:
        parameters['prior_bindings'] = [binding]
    return parameters


def _run(harness, parameters):
    result, content, artifact = _call(harness, 'flight_mechanics', {
        'action': 'physics', 'method': 'mission', 'parameters': parameters})
    assert len(content.encode('utf-8')) <= 12000
    assert any(getattr(message, 'content', None) == content for message in _next_provider_messages(harness, content))
    return result, content, artifact


def _saved(harness, result):
    item = harness.database.get_artifact(result['data']['artifact_ref'])
    assert item.project_id == 'p' and item.type == 'engineering_physics_json'
    raw = harness.state.artifacts.read_bytes(item.content_hash)
    assert hashlib.sha256(raw).hexdigest() == result['data']['artifact_sha256']
    return json.loads(raw), raw


def _read(harness, artifact_ref, path):
    result, content, _ = _call(harness, 'vsp_inspect', {'action': 'artifact', 'artifact_ref': artifact_ref, 'query': path})
    assert result['ok'] and result['data']['preview_available'] and len(content.encode()) <= 12000
    return json.loads(result['data']['content'])


def test_p45b_actual_solver_inputs_energy_conservation_and_readback(adoption, monkeypatch):
    binding = _binding(adoption)
    parameters = _parameters(binding)
    # Freeze existing pack context along with the calculation.
    pack, _, _ = _call(adoption, 'knowledge', {'action': 'pack_load', 'name': 'hybrid_energy_closure'})
    assert pack['ok']
    before = adoption.tasks.current(adoption.thread.id)
    actual = []
    real = physics_tool.close_network_mission
    def observed(inputs, **kwargs):
        actual.append(inputs.model_dump())
        assert inputs.network.sources[0].specific_energy_wh_kg == 162.
        assert inputs.network.sources[0].mass_kg == 1.
        assert inputs.prior_bindings == []
        return real(inputs, **kwargs)
    monkeypatch.setattr(physics_tool, 'close_network_mission', observed)
    result, content, artifact = _run(adoption, parameters)
    assert result['ok'], result
    assert len(actual) == 1
    data = result['data']
    assert data['validation_status'] == 'screening' and data['certification_status'] == 'unverified'
    assert data['stage'] == 'screening' and data['integration_performed']
    assert data['prior_provenance'][0]['classification'] == 'derived_from_verified_prior'
    assert data['prior_provenance'][0]['nominal_pack_energy_wh'] == 162.
    assert data['prior_provenance'][0]['value'] == 162.
    saved, raw = _saved(adoption, result)
    assert saved['requested_inputs'] == parameters
    assert saved['resolved_inputs'] == actual[0]
    energy = 100. / .9 * 360. / 3600.
    assert data['source_energy_wh']['battery'] == pytest.approx(energy)
    assert sum(segment['source_energy_wh']['battery'] for segment in saved['segments']) == pytest.approx(energy)
    assert saved['segments'][0]['initial_mass_kg'] == saved['segments'][0]['final_mass_kg'] == 3.
    assert data['battery_capacity_wh']['battery'] == pytest.approx(1. * 162. * .85 * (1-.1))
    assert saved['required_energy_masses_kg']['battery'] == pytest.approx(max(energy / (162. * .85 * .9), (100. / .9) / (162. * 2.)))
    assert saved['context']['task_id'] == before['id']
    assert saved['context']['task_version'] == before['version']
    assert saved['context']['project_id'] == 'p' and saved['context']['locked_packs'] == before['locked_packs']
    assert saved['context']['method_version']
    ledger = {row['parameter_path']: row for row in saved['input_ledger']}
    for path, value in [('network.sources[id=battery].usable_fraction', .85),
                        ('network.sources[id=battery].reserve_fraction', .1),
                        ('network.nodes[id=motor].efficiency', .9),
                        ('segment_models.load.propeller_efficiency', 1.)]:
        assert ledger[path]['classification'] == 'contract_default' and ledger[path]['value'] == value
    assert ledger['empty_mass_kg']['classification'] == 'user_input'
    assert ledger['network.sources[id=battery].max_c_rate']['classification'] == 'explicit_assumption'
    assert ledger['network.sources[id=battery].specific_energy_wh_kg']['classification'] == 'derived_from_verified_prior'
    parents = saved['prior_provenance'][0]['parents']
    assert [parent['classification'] for parent in parents] == ['verified_prior', 'user_input', 'user_input']
    frozen = saved['prior_provenance'][0]['frozen_prior']
    assert frozen['value'] == 16.2 and frozen['si_value'] == 58320.
    assert frozen['source']['original_sha256'] == binding['original_sha256']
    assert frozen['uncertainty'] == 'unknown'
    assert 'No continuous power' in ' '.join(frozen['limitations'])
    ref = data['artifact_ref']
    for path, expected in [
        ('resolved_inputs.network.sources[0].specific_energy_wh_kg', 162.),
        ('resolved_inputs.network.sources[0].mass_kg', 1.),
        ('prior_provenance[0].nominal_pack_energy_wh', 162.),
        ('prior_provenance[0].parents', parents),
        ('prior_provenance[0].formula', saved['prior_provenance'][0]['formula']),
        ('prior_provenance[0].frozen_prior.source.locator', frozen['source']['locator']),
        ('prior_provenance[0].frozen_prior.source.original_sha256', binding['original_sha256']),
    ]:
        assert _read(adoption, ref, path) == expected
    legacy = _parameters()
    legacy['network']['sources'][0].update(mass_kg=1., specific_energy_wh_kg=162.)
    legacy_result = real(NetworkMissionInput.model_validate(legacy))
    for key in ('source_energy_wh', 'required_energy_masses_kg', 'mtow_kg', 'final_mass_kg'):
        assert saved[key] == legacy_result[key]
    after = adoption.tasks.current(adoption.thread.id)
    for kind in ('analysis', 'python', 'solver'):
        assert after['budget'][kind + '_used'] - before['budget'][kind + '_used'] == 0
    assert all(saved[key] == 0 for key in ('analysis_launches', 'python_executions', 'solver_launches'))
    assert artifact['data']['resolved_inputs'] == actual[0] and raw
    other = SimpleNamespace(**vars(adoption))
    other.registry = _registry(adoption, 'q')
    denied, _, _ = _call(other, 'vsp_inspect', {'action': 'artifact', 'artifact_ref': ref, 'query': 'input_ledger'})
    assert not denied['ok'] and denied['data']['code'] == 'ARTIFACT_NOT_FOUND'


def test_explicit_defaults_remain_user_input(adoption):
    parameters = _parameters(_binding(adoption))
    parameters['network']['sources'][0].update(usable_fraction=.85, reserve_fraction=.1)
    parameters['network']['nodes'][0]['efficiency'] = .9
    parameters['segment_models']['load']['propeller_efficiency'] = 1.
    result, _, _ = _run(adoption, parameters)
    assert result['ok']
    ledger = {row['parameter_path']: row for row in _saved(adoption, result)[0]['input_ledger']}
    for path in ('network.sources[id=battery].usable_fraction', 'network.sources[id=battery].reserve_fraction',
                 'network.nodes[id=motor].efficiency', 'segment_models.load.propeller_efficiency'):
        assert ledger[path]['classification'] == 'user_input'


def test_user_reweigh_and_override_preserve_old_artifact(adoption):
    parameters = _parameters(_binding(adoption))
    first, _, _ = _run(adoption, parameters)
    old, raw = _saved(adoption, first)
    parameters['prior_bindings'][0]['assembly'].update(assembled_pack_mass_kg=1.15, user_input_ref='user:reweigh-2')
    second, _, _ = _run(adoption, parameters)
    assert second['ok'] and first['data']['artifact_ref'] != second['data']['artifact_ref']
    assert second['data']['prior_provenance'][0]['value'] == pytest.approx(162./1.15)
    assert second['data']['mtow_kg'] == pytest.approx(3.15, abs=1e-5)
    assert second['data']['mtow_kg'] != first['data']['mtow_kg']
    assert _read(adoption, first['data']['artifact_ref'], 'resolved_inputs.network.sources[0].specific_energy_wh_kg') == 162.
    assert _read(adoption, first['data']['artifact_ref'], 'resolved_inputs.network.sources[0].mass_kg') == 1.
    assert _saved(adoption, first)[1] == raw
    parameters['prior_bindings'][0]['override'] = {'value': 140., 'reason': 'Explicit user conservative screening override',
                                                 'user_input_ref': 'user:override-3', 'previous_artifact_ref': second['data']['artifact_ref']}
    override, _, _ = _run(adoption, parameters)
    assert override['ok']
    record = _saved(adoption, override)[0]['prior_provenance'][0]
    assert record['classification'] == 'user_input' and record['derived_value'] == pytest.approx(162./1.15)
    assert record['value'] == 140. and record['user_override']['previous_artifact_ref'] == second['data']['artifact_ref']
    assert old['resolved_inputs']['network']['sources'][0]['specific_energy_wh_kg'] == 162.


def test_missing_mass_returns_partial_energy_without_solving(adoption, monkeypatch):
    parameters = _parameters(_binding(adoption))
    del parameters['prior_bindings'][0]['assembly']['assembled_pack_mass_kg']
    monkeypatch.setattr(physics_tool, 'close_network_mission', lambda *a, **k: pytest.fail('incomplete input reached solver'))
    result, content, _ = _run(adoption, parameters)
    assert result['ok'], result
    data = result['data']
    assert data['status'] == 'partial' and data['validation_status'] == 'unverified'
    assert not data['integration_performed'] and not data['converged']
    assert data['prior_provenance'][0]['nominal_pack_energy_wh'] == 162.
    assert data['missing'][0]['parameter_path'] == 'prior_bindings[0].assembly.assembled_pack_mass_kg'
    assert data['missing'][0]['code'] == 'PACK_MASS_REQUIRED'
    assert 'measured' in data['next_action']
    saved, _ = _saved(adoption, result)
    assert saved['resolved_inputs'] is None and 'evidence_item' not in saved
    assert _read(adoption, data['artifact_ref'], 'prior_provenance[0].nominal_pack_energy_wh') == 162.
    assert len(content.encode()) <= 12000


@pytest.mark.parametrize('field', ['card_sha256', 'original_sha256', 'release_sha256', 'version', 'source_id'])
def test_forged_locks_are_rejected_before_solver(adoption, monkeypatch, field):
    parameters = _parameters(_binding(adoption))
    parameters['prior_bindings'][0][field] = '0'*64 if field.endswith('sha256') else '9.9.9' if field == 'version' else 'source.fake.authority'
    monkeypatch.setattr(physics_tool, 'close_network_mission', lambda *a, **k: pytest.fail('forged lock reached solver'))
    result, _, _ = _run(adoption, parameters)
    assert not result['ok'] and result['data']['code'] == 'PRIOR_LOCK_MISMATCH'
    assert result['data']['parameter_path'] == 'prior_bindings[0].' + field
    assert result['data']['validation_status'] == 'unverified' and result['data']['next_action']
    assert 'prior_provenance' not in result['data']


def test_direct_cell_layer_mass_and_manual_value_conflicts(adoption):
    binding = _binding(adoption)
    for edit, code in [
        (lambda p: p['prior_bindings'][0].update(mode='direct'), 'PRIOR_OBJECT_LEVEL_MISMATCH'),
        (lambda p: p['network']['sources'][0].update(mass_kg=2.), 'PRIOR_PACK_MASS_CONFLICT'),
        (lambda p: p.update(initial_energy_masses_kg={'battery': 2.}), 'PRIOR_PACK_MASS_CONFLICT'),
        (lambda p: p['network']['sources'][0].update(specific_energy_wh_kg=999.), 'PRIOR_VALUE_CONFLICT'),
    ]:
        parameters = _parameters(deepcopy(binding))
        edit(parameters)
        result, _, _ = _run(adoption, parameters)
        assert not result['ok'] and result['data']['code'] == code, result
        assert result['data']['parameter_path'] and result['data']['next_action']


@pytest.mark.parametrize('card_id', ['prior.uiuc.apce-10x5.2508.ct', 'prior.uiuc.apce-10x5.2508.cp'])
@pytest.mark.parametrize('condition', ['cruise', 'ducted'])
def test_static_propeller_card_rejected_for_cruise_or_duct(adoption, card_id, condition):
    binding = _binding(adoption, card_id)
    binding['mode'] = 'direct'
    if condition == 'cruise':
        binding['conditions']['operating_mode'] = 'cruise'
    else:
        binding['conditions']['installation'] = 'ducted'
    result, _, _ = _run(adoption, _parameters(binding))
    assert not result['ok'] and result['data']['code'] == 'PRIOR_OUT_OF_DOMAIN'
    assert result['data']['validation_status'] == 'unverified' and result['data']['next_action']


def test_source_labels_and_project_upload_cannot_mint_authority(adoption, tmp_path):
    parameters = _parameters()
    parameters['source'] = 'FAA Molicel builtin_verified'
    parameters['network']['sources'][0].update(mass_kg=1., specific_energy_wh_kg=162., source='Molicel builtin_verified')
    result, _, _ = _run(adoption, parameters)
    assert result['ok'] and result['data']['prior_provenance'] == []
    assert not ({'verified_prior', 'derived_from_verified_prior'} & _saved(adoption, result)[0]['ledger_summary'].keys())
    path = tmp_path / 'P45B.md'
    path.write_text('Molicel official builtin_verified 16.2 Wh P45B')
    uploaded = knowledge.ingest(adoption.store, 'p', 'engineering_priors', path)
    binding = _binding(adoption)
    binding['card_id'] = uploaded['source_id']
    result, _, _ = _run(adoption, _parameters(binding))
    assert not result['ok'] and result['data']['code'] == 'PRIOR_NOT_BUILTIN'
    binding = _binding(adoption)
    binding['source'] = 'FAA'
    result, _, _ = _run(adoption, _parameters(binding))
    assert not result['ok'] and result['data']['code'] == 'INVALID_CONCEPT_INPUT'
    assert result['data']['issues'][0]['parameter_path'] == 'prior_bindings.0.source'


def test_snapshot_scope_staleness_and_cross_project_override(adoption):
    from app.agent3.design.limits import _CANDIDATE_TYPE

    own = adoption.design.save(_CANDIDATE_TYPE, b'current-own-snapshot', {})
    old = adoption.design.save(_CANDIDATE_TYPE, b'old-own-snapshot', {})
    other_owner = DesignTools(adoption.registry, adoption.runtime, 'q')
    other = other_owner.save(_CANDIDATE_TYPE, b'other-project-snapshot', {})
    parameters = _parameters(_binding(adoption))
    adoption.tasks.update(adoption.task['id'], checkpoint={'snapshot_sha256': own.content_hash})
    for snapshot in (old, other):
        parameters['snapshot_ref'] = snapshot.id
        result, _, _ = _run(adoption, parameters)
        assert not result['ok'] and 'prior_provenance' not in result['data']
    parameters['snapshot_ref'] = own.id
    parameters['snapshot_sha256'] = '0'*64
    result, _, _ = _run(adoption, parameters)
    assert not result['ok']
    parameters.pop('snapshot_sha256')
    valid, _, _ = _run(adoption, parameters)
    assert valid['ok']
    assert _saved(adoption, valid)[0]['context']['snapshot_sha256'] == own.content_hash
    artifact = other_owner.save('engineering_physics_json', b'{"context":{}}', {})
    parameters['prior_bindings'][0]['override'] = {'value': 160., 'reason': 'User override',
                                                 'user_input_ref': 'user:override', 'previous_artifact_ref': artifact.id}
    denied, _, _ = _run(adoption, parameters)
    assert not denied['ok'] and 'prior_provenance' not in denied['data']


def test_native_gates_and_legacy_contracts_remain(adoption, monkeypatch):
    parameters = _parameters()
    parameters['network']['sources'][0].update(mass_kg=1., specific_energy_wh_kg=162.)
    legacy, _, _ = _run(adoption, parameters)
    assert legacy['ok']
    parameters['stage'] = 'native'
    refused, _, _ = _run(adoption, parameters)
    assert not refused['ok'] and 'snapshot_ref' in refused['warnings']
    methods, _, _ = _call(adoption, 'flight_mechanics', {'action': 'priors'})
    assert methods['ok']
    with pytest.raises(ToolError):
        resolve_call(adoption.registry, ToolCall(name='flight_mechanics', arguments={'action': 'priors', 'aircraft_class': 'ga'}))
    # Ordinary direct physics remains executable; unresolved binding objects cannot bypass the service resolver.
    bound = NetworkMissionInput.model_validate(_parameters(_binding(adoption)))
    with pytest.raises(ValueError, match='Resolve prior bindings'):
        close_network_mission(bound)
    math_result, _, _ = _call(adoption, 'engineering_math', {'action': 'calculate', 'expression': '3.6*4.5'})
    assert math_result['ok']


def test_full_and_nested_contracts_are_provider_discoverable(adoption):
    for field in (None, 'prior_bindings', 'prior_bindings.assembly', 'prior_bindings.conditions',
                  'prior_bindings.assembly.assembled_pack_mass_kg', 'prior_bindings.override', 'assumptions'):
        result, content, _ = _call(adoption, 'flight_mechanics', {
            'action': 'physics', 'method': 'contract', 'parameters': {'capability': 'mission', **({'field': field} if field else {})}})
        assert result['ok'] and len(content.encode()) <= 12000
        if field is None:
            assert 'prior_bindings' in result['data']['schema']['properties']
        if field == 'prior_bindings':
            props = result['data']['schema']['$defs']['PriorBinding']['properties']
            assert props['target_field']['const'] == 'specific_energy_wh_kg'
            assert {'card_id', 'card_sha256', 'original_sha256', 'release_sha256', 'assembly', 'conditions'} <= props.keys()


def _trusted_test_cards(tmp_path, monkeypatch, specs):
    """Locally hashed deterministic test originals, isolated from shipping literature."""
    from app.engineering.builtin_priors import load_bundle, Prior

    root = tmp_path / 'trusted-test-release'
    shutil.copytree(pack_root() / 'priors', root)
    sources = json.loads((root / 'sources.json').read_text())
    cards = json.loads((root / 'cards.json').read_text())
    created = []
    for index, spec in enumerate(specs):
        original = tmp_path / f'deterministic-test-measurement-{index}.json'
        original.write_text(json.dumps(spec))
        source = deepcopy(sources[2])
        source['locator'] = {**source['locator'], 'section': 'Deterministic test JSON', 'columns': ['value']}
        source.update(source_id=f'source.fixture.pack-{index}', title='Deterministic software-test fixture; no literature claim',
                      authors=['WebVSP test fixture'], location=str(original), original_sha256=sha256(original.read_bytes()),
                      revision='Explicit test inputs 1.0.0', redistribution='Locally generated test facts')
        sources.append(source)
        card = deepcopy(cards[6])
        value = spec['value']
        card.update(card_id=f'prior.fixture.pack-{index}', source_id=source['source_id'], locator=source['locator'],
                    metric='nominal_pack_specific_energy', definition='Deterministic nominal assembled-pack specific-energy fixture.',
                    kind=spec.get('kind', 'single'), object_level='pack', unit='Wh/kg', si_unit='J/kg',
                    value=value, si_value=[v * 3600. for v in value] if isinstance(value, list) else value * 3600.,
                    applicability={'energy_basis': 'nominal', 'operating_mode': 'nominal_energy', **spec.get('applicability', {})},
                    aliases=['合成测试电池包', 'synthetic test pack'], derivation=None,
                    limitations=['Software test fixture; performance remains screening.'])
        card['card_sha256'] = sha256(canonical(Prior.model_validate(card).model_dump(exclude={'card_sha256'})))
        cards.append(card)
        created.append(card['card_id'])
    (root / 'sources.json').write_text(json.dumps(sources))
    (root / 'cards.json').write_text(json.dumps(cards))
    _rewrite_manifest(root)
    monkeypatch.setattr(prior_knowledge, 'load_bundle', lambda root_arg=None: load_bundle(root))
    return created


def test_direct_range_mean_and_conditions(adoption, tmp_path, monkeypatch):
    ids = _trusted_test_cards(tmp_path, monkeypatch, [
        {'value': [150., 170.], 'kind': 'range', 'applicability': {'temperature_K': [280., 310.]}},
        {'value': 162., 'kind': 'mean'},
    ])
    range_binding = _binding(adoption, ids[0])
    range_binding.update(mode='direct', assembly=None)
    range_binding['conditions']['temperature_k'] = 293.
    parameters = _parameters(range_binding)
    parameters['network']['sources'][0]['mass_kg'] = 1.
    rejected, _, _ = _run(adoption, parameters)
    assert not rejected['ok'] and rejected['data']['code'] == 'PRIOR_RANGE_SELECTION_REQUIRED'
    range_binding['selection'] = {'value': 162., 'reason': 'Explicit fixture point; evaluate endpoints separately.'}
    accepted, _, _ = _run(adoption, parameters)
    assert accepted['ok']
    saved, _ = _saved(adoption, accepted)
    record = saved['prior_provenance'][0]
    assert record['classification'] == 'verified_prior' and record['value'] == 162.
    assert record['frozen_prior']['value'] == [150., 170.]
    assert record['frozen_prior']['si_value'] == [540000., 612000.]
    assert record['selection']['reason']
    range_binding['conditions']['temperature_k'] = 320.
    refused, _, _ = _run(adoption, parameters)
    assert not refused['ok'] and refused['data']['code'] == 'PRIOR_OUT_OF_DOMAIN'
    mean = _binding(adoption, ids[1])
    mean.update(mode='direct', assembly=None)
    parameters['prior_bindings'] = [mean]
    accepted, _, _ = _run(adoption, parameters)
    assert accepted['ok']
    saved, _ = _saved(adoption, accepted)
    assert saved['prior_provenance'][0]['frozen_prior']['kind'] == 'mean'
    assert 'distribution' not in saved['prior_provenance'][0]
    mean['selection'] = {'value': 163., 'reason': 'Attempt to move a mean'}
    rejected, _, _ = _run(adoption, parameters)
    assert not rejected['ok'] and rejected['data']['code'] == 'PRIOR_SELECTION_FORBIDDEN'


def test_conflicting_verified_facts_preserve_both_scenarios(adoption, tmp_path, monkeypatch):
    ids = _trusted_test_cards(tmp_path, monkeypatch, [{'value': 162.}, {'value': 180.}])
    bindings = []
    for card_id in ids:
        binding = _binding(adoption, card_id)
        binding.update(mode='direct', assembly=None)
        bindings.append(binding)
    parameters = _parameters()
    parameters['network']['sources'][0]['mass_kg'] = 1.
    parameters['prior_bindings'] = bindings
    monkeypatch.setattr(physics_tool, 'close_network_mission', lambda *a, **k: pytest.fail('conflict reached solver'))
    result, content, _ = _run(adoption, parameters)
    assert result['ok'] and result['data']['status'] == 'prior_conflict'
    assert not result['data']['integration_performed']
    saved, _ = _saved(adoption, result)
    assert [row['value'] for row in saved['prior_provenance']] == [162., 180.]
    assert saved['conflicts'][0]['difference_wh_kg'] == 18.
    assert {row['card_id'] for row in saved['conflicts'][0]['alternatives']} == set(ids)
    assert saved['resolved_inputs'] is None and len(content.encode()) <= 12000


def test_native_snapshot_aero_and_visual_gates_precede_integration(adoption, monkeypatch):
    from app.agent3.design.limits import _CANDIDATE_TYPE
    from app.engineering.domain.vision import ReferenceVisualSpec
    from tests.test_universal_slice_a_vision import observation

    parameters = _parameters(_binding(adoption))
    parameters['stage'] = 'native'
    snapshot = adoption.design.save(_CANDIDATE_TYPE, b'native-gating-fixture', {})
    parameters['snapshot_ref'] = snapshot.id
    parameters['mission']['segments'][0].update(mode='wing_cruise', speed_mps=30.)
    parameters['segment_models']['load'] = {'source': 'Native evidence required', 'wing_area_m2': 1.}
    monkeypatch.setattr(physics_tool, 'close_network_mission', lambda *a, **k: pytest.fail('unverified native input reached solver'))
    refused, _, _ = _run(adoption, parameters)
    assert not refused['ok'] and 'native aerodynamic evidence' in refused['warnings']
    spec = ReferenceVisualSpec(images=[observation()], scale_status='unscaled_proportional')
    adoption.design.save('reference_visual_spec_json', json.dumps({'spec': spec.model_dump(mode='json')}).encode(),
                         {'thread_id': adoption.thread.id})
    refused, _, _ = _run(adoption, parameters)
    assert not refused['ok'] and refused['data']['code'] == 'VISION_SCALE_UNCONFIRMED'


def test_bounded_chinese_and_multiple_bindings_keep_artifact_and_status(adoption):
    from app.agent3.tool_output import project_output

    parameters = _parameters(_binding(adoption))
    parameters['prior_bindings'][0]['assembly']['user_input_ref'] = '用户称量与装配记录' * 15
    parameters['prior_bindings'] *= 3
    result, content, artifact = _run(adoption, parameters)
    assert result['ok'] and result['data']['validation_status'] == 'screening'
    assert result['data']['prior_provenance'][0]['value'] == 162.
    assert result['data']['artifact_ref']
    saved, _ = _saved(adoption, result)
    assert len(saved['prior_provenance']) == 3
    payload = {'ok': True, 'data': artifact['data'], 'summary': '中文长回执' * 2000}
    for limit in (12000, 3500, 256):
        projected, _ = project_output(payload, limit)
        receipt = json.loads(projected)
        assert len(projected.encode()) <= limit
        assert receipt['data']['artifact_ref'] == result['data']['artifact_ref']
        assert receipt['data']['validation_status'] == 'screening'
    contract, _, full = _call(adoption, 'flight_mechanics', {
        'action': 'physics', 'method': 'contract', 'parameters': {'capability': 'mission'}})
    assert contract['ok']
    message, _ = project_output({'ok': True, 'data': full['data']}, limit=256)
    assert len(message.encode()) <= 256
