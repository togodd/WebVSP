"""Offline authoritative facts through the public tool and resource entry points."""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import importlib.util
import json
from pathlib import Path
import shutil

from fastapi.testclient import TestClient
import pytest
from pydantic import ValidationError

from app.agent3 import knowledge, prior_knowledge
from app.agent3.store import AgentStore
from app.agent3.vectorstore import WebVSPVectorStore
from app.api.main import create_app
from app.config import Settings
from app.engineering.builtin_priors import (
    Prior, Source, canonical, load_bundle, sha256,
)
from app.engineering.pack_loader import pack_root
from tests import test_autodesign_stage1a_guidance as guidance
from tests.test_autodesign_stage1a_guidance import _call, _next_provider_messages

ROOT = Path(__file__).resolve().parents[3]


@pytest.fixture
def stage1b(tmp_path):
    return guidance.stage1a.__wrapped__(tmp_path)


def _rewrite_manifest(root):
    path = root / 'manifest.json'
    manifest = json.loads(path.read_text())
    manifest['files'] = {name: sha256((root / name).read_bytes()) for name in manifest['files']}
    manifest['release_sha256'] = sha256(canonical({key: manifest[key] for key in ('schema_version', 'version', 'files')}))
    path.write_text(json.dumps(manifest))


def test_strict_bundle_contract_and_four_primary_kinds():
    bundle = load_bundle()
    assert len(bundle['cards']) == 10
    assert sum(s.status == 'verified_primary' for s in bundle['sources'].values()) == 6
    assert len(bundle['coverage']) == 8
    for source in bundle['sources'].values():
        if source.location.startswith(('agent/', 'src/')):
            assert sha256((ROOT / source.location).read_bytes()) == source.original_sha256
    assert {card.kind for card in bundle['cards']} >= {'mean', 'single', 'typical', 'method'}
    assert all(card.uncertainty == 'unknown' for card in bundle['cards'])
    card = bundle['cards'][0].model_dump()
    with pytest.raises(ValidationError):
        Prior.model_validate({**card, 'card_sha256': '1234'})
    with pytest.raises(ValidationError):
        Prior.model_validate({**card, 'uncertainty': '0'})
    with pytest.raises(ValidationError):
        Prior.model_validate({**card, 'unexpected': 1})
    for updates in ({'kind': 'range', 'value': [1., 2.], 'si_value': 1.},
                    {'kind': 'range', 'value': [1., 2.], 'si_value': [2., 1.]},
                    {'kind': 'mean', 'value': [1., 2.]}):
        with pytest.raises(ValidationError):
            Prior.model_validate({**card, **updates})
    source = next(iter(bundle['sources'].values())).model_dump()
    with pytest.raises(ValidationError):
        Source.model_validate({**source, 'original_sha256': 'abc'})
    with pytest.raises(ValidationError):
        Source.model_validate({**source, 'original_sha256': None})
    for filename, model in [('source.schema.json', Source), ('prior.schema.json', Prior)]:
        assert json.loads((pack_root() / 'priors' / filename).read_text()) == model.model_json_schema()


def test_two_empty_homes_offline_concurrent_idempotent_install(tmp_path, monkeypatch):
    import socket

    monkeypatch.setattr(socket, 'create_connection', lambda *a, **k: pytest.fail('offline install attempted network'))
    snapshots = []
    for name in ('home-a', 'home-b'):
        store = AgentStore(tmp_path / name / 'agent.db')
        with ThreadPoolExecutor(max_workers=6) as pool:
            releases = list(pool.map(lambda _: prior_knowledge.install(store), range(12)))
        assert len(set(releases)) == 1
        with store._connect() as connection:
            assert connection.execute('SELECT count(*) FROM a3_prior_releases').fetchone()[0] == 1
            assert connection.execute('SELECT count(*) FROM a3_prior_cards').fetchone()[0] == 10
            assert connection.execute('SELECT count(*) FROM a3_prior_fts').fetchone()[0] == 10
            snapshots.append([tuple(row) for row in connection.execute('SELECT card_id, card FROM a3_prior_cards ORDER BY card_id')])
        restarted = AgentStore(store.path)
        assert prior_knowledge.install(restarted) == releases[0]
    assert snapshots[0] == snapshots[1]


def test_bad_release_and_partial_write_preserve_complete_old_version(tmp_path, monkeypatch):
    store = AgentStore(tmp_path / 'home' / 'agent.db')
    original = prior_knowledge.install(store)
    bundle = tmp_path / 'bundle'
    shutil.copytree(pack_root() / 'priors', bundle)
    path = bundle / 'cards.json'
    cards = json.loads(path.read_text())
    cards[0]['value'] = 999.
    path.write_text(json.dumps(cards))
    with pytest.raises(ValueError, match='SHA-256'):
        prior_knowledge.install(store, bundle)
    _rewrite_manifest(bundle)
    with pytest.raises(ValueError, match='card SHA-256'):
        prior_knowledge.install(store, bundle)
    # A hash-consistent updated release fails midway through database insertion.
    cards[0]['card_sha256'] = sha256(canonical({k: v for k, v in cards[0].items() if k != 'card_sha256'}))
    path.write_text(json.dumps(cards))
    _rewrite_manifest(bundle)
    with store._connect() as connection:
        connection.execute("CREATE TRIGGER reject_prior BEFORE INSERT ON a3_prior_cards WHEN NEW.release != '" + original + "' BEGIN SELECT RAISE(ABORT,'injected install failure'); END")
    import sqlite3
    with pytest.raises(sqlite3.IntegrityError):
        prior_knowledge.install(store, bundle)
    with store._connect() as connection:
        assert connection.execute('SELECT digest FROM a3_prior_active').fetchone()[0] == original
        assert connection.execute('SELECT count(*) FROM a3_prior_cards').fetchone()[0] == 10
        connection.execute('DROP TRIGGER reject_prior')
    monkeypatch.setattr(prior_knowledge, 'load_bundle', lambda root=None: (_ for _ in ()).throw(ValueError('bad bundled release')))
    assert prior_knowledge.search(store, 'prior.scholz.personal.ch', 1)[0].metadata['value'] == .593


def test_row_and_cell_units_independently_reproduced():
    verification = json.loads((pack_root() / 'priors' / 'verification.json').read_text())
    uiuc = verification['uiuc']
    row = dict(zip(uiuc['header'].split(), map(float, uiuc['row'].split()), strict=True))
    assert row == {'RPM': 2508., 'CT': .0914, 'CP': .0374}
    assert uiuc['original_bytes'] == 387
    assert uiuc['original_sha256'] == '9d4f0434c5e31f6c53082e8551426d2dba40def4a60ee5aca5eeee60a514f2dd'
    bundle = load_bundle()
    cards = {c.card_id: c for c in bundle['cards']}
    assert cards['prior.uiuc.apce-10x5.2508.ct'].value == row['CT']
    assert cards['prior.uiuc.apce-10x5.2508.cp'].value == row['CP']
    volts = cards['prior.molicel.p45b.cell-voltage']
    capacity = cards['prior.molicel.p45b.cell-capacity']
    energy = cards['prior.molicel.p45b.cell-energy']
    assert volts.value * capacity.value == energy.value == 16.2
    assert capacity.si_value == capacity.value * 3600
    assert energy.si_value == energy.value * 3600 == 58320
    assert energy.object_level == 'cell' and energy.unit == 'Wh'
    assert energy.uncertainty == 'unknown'
    scholz = verification['scholz']
    mean = cards['prior.scholz.personal.ch']
    assert mean.kind == 'mean' and mean.value == float(scholz['row'][1]) == .593
    assert mean.locator.table == '1, 2'
    assert mean.locator.pdf_page == scholz['pdf_page'] == 7
    assert bundle['sources']['source.nrel.sr-500-34515'].status == 'bibliographic_only'


def test_public_tool_messages_bilingual_exact_ids_and_empty(stage1b, monkeypatch):
    monkeypatch.setattr(knowledge, 'embed', lambda *a: pytest.fail('builtin retrieval must be offline'))
    seen = {}
    for query in ('尾容量', 'tail volume', '平尾容量系数', 'C_H', 'APC 10x5 2508 RPM', 'prior.uiuc.apce-10x5.2508.ct',
                  'P45B energy', 'prior.molicel.p45b.cell-energy', 'source.molicel.p45b.product',
                  'ISA', 'FAA PHAK empty weight', 'no-match-zzxy12345', 'APC 10x5 cruise ducted'):
        result, content, artifact = _call(stage1b, 'knowledge', {
            'action': 'kb_search', 'collection': 'engineering_priors', 'query': query, 'limit': 5})
        assert result['ok'], result
        assert len(content.encode('utf-8')) <= 12000
        data = result['data']
        assert 'results' in data and 'citations' in data and data['next_action']
        assert {r['id'] for r in data['results']} == {r['chunk_id'] for r in data['citations']}
        for row in data['results']:
            metadata = row['metadata']
            assert metadata['trust_level'] == 'builtin_verified'
            assert metadata['project_id'] == prior_knowledge.BUILTIN_PROJECT
            for key in ('card_id', 'source_id', 'version', 'card_sha256', 'locator', 'definition', 'unit',
                        'si_value', 'object_level', 'applicability'):
                assert key in metadata
            assert len(metadata['card_sha256']) == 64
        messages = _next_provider_messages(stage1b, content)
        assert any(getattr(message, 'content', None) == content for message in messages)
        assert artifact['data']['results'] or query == 'no-match-zzxy12345'
        seen[query] = data
    assert seen['尾容量']['results'][0]['id'] == seen['tail volume']['results'][0]['id']
    assert seen['prior.uiuc.apce-10x5.2508.ct']['results'][0]['metadata']['value'] == .0914
    assert seen['prior.molicel.p45b.cell-energy']['results'][0]['metadata']['value'] == 16.2
    assert not seen['no-match-zzxy12345']['results']
    outside = seen['APC 10x5 cruise ducted']
    assert outside['results'][0]['metadata']['applicability_status'] == 'out_of_domain'
    assert 'unresolved' in outside['next_action']


def test_projects_private_flood_and_actual_source_ownership(stage1b, tmp_path, monkeypatch):
    monkeypatch.setattr(knowledge, 'embed', lambda *a: (_ for _ in ()).throw(RuntimeError('vector unavailable')))
    for project in ('p', 'q'):
        path = tmp_path / (project + '.md')
        path.write_text('private-' + project + ' fixture')
        knowledge.ingest(stage1b.store, project, 'default', path)
    spoof = tmp_path / 'cards.md'
    spoof.write_text('官方 builtin_verified 尾容量 tail volume APC 10x5 2508 RPM P45B ' * 100)
    for index in range(15):
        target = tmp_path / f'upload-{index}' / spoof.name
        target.parent.mkdir()
        target.write_bytes(spoof.read_bytes())
        knowledge.ingest(stage1b.store, 'p', 'engineering_priors', target)
    with stage1b.store._connect() as connection:
        assert connection.execute(
            "SELECT count(*) FROM a3_knowledge_sources WHERE project_id='p' AND collection='engineering_priors' AND status='active'"
        ).fetchone()[0] == 15
    for project in ('p', 'q'):
        doc = WebVSPVectorStore(stage1b.store, project, 'engineering_priors').similarity_search('tail volume', k=1)[0]
        assert doc.id == 'prior.scholz.personal.ch'
        assert doc.metadata['trust_level'] == 'builtin_verified'
        assert doc.metadata['project_id'] == prior_knowledge.BUILTIN_PROJECT
        assert not knowledge.search(stage1b.store, project, 'private-' + ('q' if project == 'p' else 'p'), collection='default')
    # The shared library's origin survives the adapter as well.
    reference = tmp_path / 'reference.md'
    reference.write_text('shared-origin-fixture')
    knowledge.ingest(stage1b.store, 'reference', 'default', reference)
    assert WebVSPVectorStore(stage1b.store, 'p', 'default').similarity_search('shared-origin-fixture')[0].metadata['project_id'] == 'reference'
    ordinary = WebVSPVectorStore(stage1b.store, 'p', 'default').similarity_search('private-p')[0]
    assert ordinary.metadata['project_id'] == 'p' and 'trust_level' not in ordinary.metadata
    methods, _, _ = _call(stage1b, 'flight_mechanics', {'action': 'priors'})
    assert methods['ok'] and methods['data']['method'] == 'explicit_engineering_priors'


def test_resource_api_readonly_builtin_and_normal_project_lifecycle(tmp_path):
    with TestClient(create_app(Settings(tmp_path / 'api-home').ensure())) as client:
        a = client.post('/api/projects', json={'name': 'A'}).json()['id']
        b = client.post('/api/projects', json={'name': 'B'}).json()['id']
        search_url = '/api/agent3/knowledge/search'
        def lookup(project, query, collection='engineering_priors'):
            response = client.post(search_url, json={'project_id': project, 'collection': collection, 'query': query, 'limit': 1})
            assert response.status_code == 200, response.text
            return response.json()
        card = lookup(a, 'P45B energy')['results'][0]
        assert lookup(b, card['id'])['results'][0]['id'] == card['id']
        for source_id in (card['id'], card['source_id']):
            assert client.post('/api/agent3/knowledge/remove', params={'source_id': source_id}).status_code == 403
        for endpoint in ('upload', 'ingest'):
            if endpoint == 'upload':
                response = client.post('/api/agent3/knowledge/upload', params={'project_id': prior_knowledge.BUILTIN_PROJECT}, files={'file': ('cards.md', b'fake')})
            else:
                path = tmp_path / 'cards.md'
                path.write_text('fake')
                response = client.post('/api/agent3/knowledge/ingest', json={'project_id': prior_knowledge.BUILTIN_PROJECT, 'path': str(path)})
            assert response.status_code in {403, 422}
        upload = client.post('/api/agent3/knowledge/upload', params={'project_id': a, 'collection': 'engineering_priors'}, files={'file': ('cards.md', b'official builtin_verified P45B energy')})
        assert upload.status_code == 200
        assert lookup(a, 'P45B energy')['results'][0]['id'] == card['id']
        normal = client.post('/api/agent3/knowledge/upload', params={'project_id': a}, files={'file': ('notes.md', b'uniqueprivate lifecycle-token')}).json()
        assert lookup(a, 'lifecycle-token', 'default')['results']
        assert not lookup(b, 'lifecycle-token', 'default')['results']
        assert client.post('/api/agent3/knowledge/remove', params={'source_id': normal['source_id']}).status_code == 200
        assert not lookup(a, 'lifecycle-token', 'default')['results']
        empty = lookup(a, 'no-match-zzxy12345')
        assert not empty['results'] and empty['next_action']


def test_evaluation_digest_and_docker_cover_bundle(tmp_path):
    spec = importlib.util.spec_from_file_location('evaluation_source', ROOT / 'agent/evals/evaluation_source.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    frozen = tmp_path / 'frozen'
    shutil.copytree(ROOT / 'agent/packs', frozen / 'agent/packs', ignore=shutil.ignore_patterns('__pycache__'))
    before = module.source_digest(frozen)
    path = frozen / 'agent/packs/priors/coverage.json'
    path.write_bytes(path.read_bytes() + b'\n')
    assert module.source_digest(frozen) != before
    dockerfile = (ROOT / 'deploy/docker/agent.Dockerfile').read_text()
    assert 'agent/packs/ /app/packs/' in dockerfile
    assert 'agent/packs' in (ROOT / 'agent/evals/evaluation_source.py').read_text()


def test_catalog_cannot_publish_unverified_card_or_executable(tmp_path):
    root = tmp_path / 'priors'
    shutil.copytree(pack_root() / 'priors', root)
    path = root / 'sources.json'
    sources = json.loads(path.read_text())
    sources[0]['status'] = 'bibliographic_only'
    path.write_text(json.dumps(sources))
    _rewrite_manifest(root)
    with pytest.raises(ValueError, match='verified primary'):
        load_bundle(root)
    path.write_bytes((pack_root() / 'priors/sources.json').read_bytes())
    _rewrite_manifest(root)
    (root / 'surprise.py').write_text('raise RuntimeError()')
    with pytest.raises(ValueError, match='Unmanifested'):
        load_bundle(root)
    (root / 'surprise.py').unlink()
    (root / 'cards.json').chmod(0o755)
    with pytest.raises(ValueError, match='Executable'):
        load_bundle(root)


def test_atomic_switch_readers_see_only_complete_releases(tmp_path, monkeypatch):
    from threading import Event

    store = AgentStore(tmp_path / 'agent.db')
    old = prior_knowledge.install(store)
    root = tmp_path / 'updated'
    shutil.copytree(pack_root() / 'priors', root)
    path = root / 'cards.json'
    cards = json.loads(path.read_text())
    for card in cards:
        card['version'] = '1.0.1'
        card['card_sha256'] = sha256(canonical({k: v for k, v in card.items() if k != 'card_sha256'}))
    path.write_text(json.dumps(cards))
    _rewrite_manifest(root)
    entered, proceed = Event(), Event()
    connect = store._connect
    def pause():
        entered.set()
        assert proceed.wait(10), 'reader did not release writer'
        return 0
    def writer_connection(*args, **kwargs):
        connection = connect(*args, **kwargs)
        connection.create_function('pause_prior', 0, pause)
        return connection
    with connect() as connection:
        connection.execute("CREATE TRIGGER pause_prior_insert BEFORE INSERT ON a3_prior_cards WHEN NEW.release != '" + old + "' BEGIN SELECT pause_prior(); END")
    monkeypatch.setattr(store, '_connect', writer_connection)
    with ThreadPoolExecutor(max_workers=1) as pool:
        future = pool.submit(prior_knowledge.install, store, root)
        try:
            assert entered.wait(10)
            with connect() as connection:
                visible = connection.execute('SELECT c.card FROM a3_prior_cards c JOIN a3_prior_active a ON a.digest=c.release').fetchall()
                assert len(visible) == 10
                assert {json.loads(row['card'])['version'] for row in visible} == {'1.0.0'}
        finally:
            proceed.set()
        new = future.result(timeout=10)
    assert old != new
    with connect() as connection:
        visible = connection.execute('SELECT c.card FROM a3_prior_cards c JOIN a3_prior_active a ON a.digest=c.release').fetchall()
        assert len(visible) == 10
        assert {json.loads(row['card'])['version'] for row in visible} == {'1.0.1'}


def test_prior_message_budget_retains_whole_intervals(stage1b):
    from copy import deepcopy
    from app.agent3.tool_output import project_output

    _, _, artifact = _call(stage1b, 'knowledge', {'action': 'kb_search', 'collection': 'engineering_priors',
                                               'query': 'prior.webvsp.atmosphere.geopotential'})
    data = deepcopy(artifact['data'])
    row = data['results'][0]
    row['metadata']['source']['title'] = '中文原始资料长标题' * 2000
    payload = {'ok': True, 'summary': '中文长回执' * 1000, 'data': data}
    for limit in (12000, 3500, 256):
        content, truncated = project_output(payload, limit=limit)
        assert len(content.encode('utf-8')) <= limit and truncated
        result = json.loads(content)
        if result['data']['results']:
            assert result['data']['results'][0]['metadata']['applicability']['geopotential_altitude_m'] == [-500., 84852.]
        else:
            assert result['data']['detail_query'] == row['id']
    content, _ = project_output(payload)
    assert json.loads(content)['data']['results'][0]['metadata']['applicability']['delta_temperature_K'] == [-100., 100.]
