"""Offline per-image contracts, budget persistence, and actual Chromium/WASM reopen."""
from __future__ import annotations

import base64
import hashlib
import io
import json
import os
from pathlib import Path
import subprocess
from types import SimpleNamespace

import httpx
from PIL import Image, ImageDraw
import pytest
from pydantic import ValidationError

from app.agent3.media import ingest_thread_attachment, read_image_attachment
from app.agent3.store import AgentStore
from app.agent3.vision_tools import VisionTools
from app.artifacts.store import ArtifactStore
from app.domain.schemas import Project
from app.engineering.domain.vision import ReferenceImageObservation, ReferenceVisualSpec, ScaleAnchor
from app.engineering.vision import reference_extract, visual_diff
from app.models.capabilities import VisionRouter
from app.models.client import LLMConfig
from app.store.sqlite_store import Database


def png(rect=(50, 50, 250, 150), scale_bar=False):
    im = Image.new('RGB', (400, 300), 'white')
    draw = ImageDraw.Draw(im)
    # Exclusive upper bound: fixture has exactly 200 x 100 foreground pixels.
    draw.rectangle((rect[0], rect[1], rect[2]-1, rect[3]-1), fill='black')
    if scale_bar:
        draw.line((50, 250, 150, 250), fill='black', width=3)
        draw.text((50, 260), '2 m', fill='black')
    data = io.BytesIO()
    im.save(data, format='PNG')
    return data.getvalue()


def observation(attachment_id='a', scaled=False):
    return ReferenceImageObservation(attachment_id=attachment_id, view_type='top_ortho',
        camera_assumptions='Orthographic; nose up; dark filled silhouette; no perspective.',
        landmarks_uv={'nose': [.375, 1/6]},
        alignment_transform={'crop_bottom': .7}, measurement_uncertainty={'boundary_px': 1.0},
        scale_anchors=[ScaleAnchor(point_a_uv=[.125, 250/300], point_b_uv=[.375, 250/300],
            axis='span', value_m=2.0, source='three_view_bar', confirmed_by_human=True)] if scaled else [])


@pytest.fixture
def service(tmp_path, monkeypatch):
    monkeypatch.setenv('WEBVSP_AGENT_HOME', str(tmp_path))
    monkeypatch.setenv('WEBVSP_DISABLE_AUTO_MEMORY', '1')
    monkeypatch.setenv('WEBVSP_DISABLE_HOUSEKEEPING', '1')
    db = Database(tmp_path / 'agent.db')
    db.init()
    db.save_project(Project(id='p', name='Vision fixture'))
    store = AgentStore(db.path)
    thread = store.create_thread('p')
    runtime = SimpleNamespace(store=store, _thread_id=thread.id,
        state=SimpleNamespace(database=db, artifacts=ArtifactStore(tmp_path / 'artifacts')))
    return VisionTools(runtime, 'p')


def upload(service, data):
    return ingest_thread_attachment(None, service.runtime.store, service.runtime._thread_id,
                                    'reference.png', data, 'image/png')['attachment_id']


@pytest.mark.parametrize('uv', [[-.01, .2], [.3, 1.01], [.3], [float('nan'), .2]])
def test_reject_out_of_bounds_and_malformed_uv(uv):
    with pytest.raises(ValidationError):
        ReferenceImageObservation(attachment_id='a', view_type='top_ortho',
            camera_assumptions='ortho', landmarks_uv={'nose': uv})
    with pytest.raises(ValidationError):
        ScaleAnchor(point_a_uv=uv, point_b_uv=[.5, .5], axis='span', source='user_dimension')


def test_landmarks_remain_per_image_and_scale_is_explicit():
    a, b = observation('a'), observation('b')
    b.landmarks_uv['nose'] = [.8, .9]
    spec = ReferenceVisualSpec(images=[a, b], scale_status='unscaled_proportional')
    reopened = ReferenceVisualSpec.model_validate_json(spec.model_dump_json())
    assert reopened.images[0].landmarks_uv['nose'] != reopened.images[1].landmarks_uv['nose']
    assert reference_extract(png(), a)['spec']['scale_status'] == 'unscaled_proportional'
    with pytest.raises(ValidationError):
        ReferenceVisualSpec(images=[a, b], scale_status='confirmed_metric')
    with pytest.raises(ValidationError):
        ReferenceVisualSpec(images=[a, a], scale_status='unscaled_proportional')


def test_scale_and_iou_are_independent_and_aspect_ratio_is_preserved():
    view, overlay = visual_diff(png(scale_bar=True), png((60, 60, 160, 110)), observation(scaled=True),
                                render_extent_m=[8., 4.])
    assert view['silhouette_iou'] > .99
    assert view['scale_error_frac'] == pytest.approx(1.0)
    assert overlay.startswith(b'\x89PNG')
    wrong, _ = visual_diff(png(), png((40, 40, 240, 240)), observation())
    assert wrong['silhouette_iou'] < .6
    assert wrong['scale_error_frac'] is None


def test_attachment_scope_and_measurements(service):
    data = png(scale_bar=True)
    att = upload(service, data)
    obs = observation(att, True)
    measured = service.extract(obs.model_dump()).data
    assert measured['extent_m'] == pytest.approx([4, 2])
    assert measured['spec']['scale_status'] == 'confirmed_metric'
    assert len(measured['station_chord_ratios']) == 17
    assert read_image_attachment(service.runtime.store, service.runtime._thread_id, att) == data
    with pytest.raises(ValueError):
        read_image_attachment(service.runtime.store, 'other-thread', att)


def add_round(service, spec_ref, data, extent, snapshot):
    from app.agent3.design.limits import _CANDIDATE_TYPE
    source = service.design.save(_CANDIDATE_TYPE, snapshot, {}, None)
    render = service.design.save('engineering_views_png', data,
        {'snapshot_sha256': source.content_hash, 'view_type': 'top_ortho',
         'length_unit': 'm', 'bounds': {'min': [0., 0., 0.], 'max': [extent[1], extent[0], .1]}}, source.id)
    att = service.read_json(spec_ref, 'reference_visual_spec_json')['spec']['images'][0]['attachment_id']
    return service.diff({'spec_ref': spec_ref, 'snapshot_ref': source.id, 'render_refs': {att: render.id}}).data


def test_three_round_budget_keeps_best_across_restart(service):
    att = upload(service, png(scale_bar=True))
    spec_ref = service.extract(observation(att, True).model_dump()).data['spec_ref']
    a = add_round(service, spec_ref, png((50, 50, 200, 150)), [3., 2.], b'candidate-1')
    b = add_round(service, spec_ref, png((50, 50, 240, 150)), [3.8, 2.], b'candidate-2')
    c = add_round(service, spec_ref, png((50, 50, 150, 150)), [2., 2.], b'candidate-3')
    assert a['iteration'] == 1 and b['iteration'] == 2 and c['iteration'] == 3
    assert c['stop_reason'] == 'budget_exhausted_best_kept'
    assert c['best_snapshot_sha256'] == hashlib.sha256(b'candidate-2').hexdigest()
    restarted = VisionTools(service.runtime, 'p')
    again = add_round(restarted, spec_ref, png(), [4., 2.], b'candidate-4')
    assert again['iteration'] == 3 and again['best_snapshot_sha256'] == c['best_snapshot_sha256']
    assert again['remaining_errors'][0]['scale_error_frac'] == pytest.approx(.05)


def test_vision_router_text_main_gets_validated_json(monkeypatch):
    monkeypatch.setenv('WEBVSP_AGENT_VISION', '0')
    monkeypatch.setenv('WEBVSP_VISION_MODEL', 'independent-vision')
    monkeypatch.setenv('WEBVSP_VISION_BASE_URL', 'https://vision.invalid/v1')
    expected = ReferenceVisualSpec(images=[observation()], scale_status='unscaled_proportional').model_dump(mode='json')
    def handle(request):
        body = json.loads(request.content)
        assert body['model'] == 'independent-vision'
        assert body['messages'][1]['content'][0]['type'] == 'image_url'
        return httpx.Response(200, json={'choices': [{'message': {'content': json.dumps(expected)}}]})
    router = VisionRouter(LLMConfig('https://main.invalid/v1', 'test', 'text', 's'), transport=httpx.MockTransport(handle))
    assert router.extract([{'type': 'image', 'mime_type': 'image/png', 'base64': 'fixture'}]) == expected
    monkeypatch.delenv('WEBVSP_VISION_MODEL')
    assert VisionRouter(router.main).config is None
    monkeypatch.setenv('WEBVSP_AGENT_VISION', '1')
    assert VisionRouter(router.main).config == router.main


def test_scaled_attachment_native_model_render_freeze_independent_reopen(service, tmp_path):
    """Core oracle uses shipped WASM and installed Chromium, never mocks native results."""
    root = Path(__file__).resolve().parents[3]
    source = png(scale_bar=True)
    attachment = upload(service, source)
    measured = service.extract(observation(attachment, True).model_dump()).data
    request = tmp_path / 'native-input.json'
    request.write_text(json.dumps({'span': measured['extent_m'][0], 'chord': measured['extent_m'][1]}))
    output = tmp_path / 'native-output.json'
    script = root / 'web/frontend/scripts/e2e/universal-slice-a-vision.mjs'
    env = dict(os.environ)
    if not env.get('WEBVSP_TEST_CHROMIUM'):
        candidates = sorted((Path.home() / '.cache/ms-playwright').glob('chromium-*/chrome-linux*/chrome'))
        if candidates:
            env['WEBVSP_TEST_CHROMIUM'] = str(candidates[-1])
    completed = subprocess.run(['node', str(script), str(request), str(output)], env=env,
        capture_output=True, text=True, timeout=150)
    assert completed.returncode == 0, completed.stdout + completed.stderr
    native = json.loads(output.read_text())
    built, reopened = native['built'], native['reopened']
    frozen = base64.b64decode(built['snapshot'])
    assert hashlib.sha256(frozen).hexdigest() == built['sha256']
    assert built['parameters'] == reopened['parameters']
    span = next(p['value'] for p in reopened['parameters'] if p['name'] == 'TotalSpan')
    assert span == pytest.approx(4.)
    top = built['renders']['top_ortho']
    extent = [top['bounds']['max'][i] - top['bounds']['min'][i] for i in (1, 0)]
    result = add_round(service, measured['spec_ref'], base64.b64decode(top['png']), extent, frozen)
    assert result['snapshot_sha256'] == built['sha256']
    assert result['views'][0]['silhouette_iou'] > .97
    assert result['views'][0]['scale_error_frac'] < .02
    assert result['stop_reason'] == 'converged'
    assert native['external_requests'] == []
    evidence = {'snapshot_sha256': built['sha256'], 'independent_reopen': True,
        'native_span_m': span, 'visual_diff': result, 'native_parameters': reopened['parameters']}
    # Full trace lives in a project-owned content-addressed artifact, not deployment data.
    artifact = service.design.save('slice_a_replay_json', json.dumps(evidence).encode(), {}, None)
    assert service.read_json(artifact.id, artifact.type)['independent_reopen']
    destination = os.getenv('WEBVSP_SLICE_A_EVIDENCE')
    if destination:
        Path(destination).write_text(json.dumps(evidence, indent=2))


def test_visual_stage_gate_blocks_unscaled_pending_and_changed_sources(service):
    from app.agent3.engineering.contracts import ScopeError
    att = upload(service, png(scale_bar=True))
    service.extract(observation(att).model_dump())
    with pytest.raises(ScopeError, match='Metric scale'):
        service.require_ready_for_analysis('a' * 64)
    scaled = service.extract(observation(att, True).model_dump()).data
    with pytest.raises(ScopeError, match='bounded visual loop'):
        service.require_ready_for_analysis('a' * 64)
    report = add_round(service, scaled['spec_ref'], png(), [4., 2.], b'aligned')
    service.require_ready_for_analysis(report['best_snapshot_sha256'])
    with pytest.raises(ScopeError, match='best visually verified'):
        service.require_ready_for_analysis('a' * 64)


def test_multiple_views_and_duplicate_reference_budget_are_independent(service):
    a, b = upload(service, png()), upload(service, png())
    observations = [observation(a), observation(b)]
    observations[1].landmarks_uv = {'tail': [.8, .9]}
    measured = service.extract([obs.model_dump() for obs in observations]).data
    assert len(measured['spec']['images']) == 2
    assert measured['spec']['images'][0]['landmarks_uv'] == {'nose': [.375, 1/6]}
    assert measured['spec']['images'][1]['landmarks_uv'] == {'tail': [.8, .9]}
    assert set(measured['per_image_measurements']) == {a, b}
    single = service.extract(observation(a).model_dump()).data
    first = add_round(service, single['spec_ref'], png((50, 50, 150, 150)), [2., 2.], b'first')
    equivalent = service.extract(observation(a).model_dump()).data
    second = add_round(service, equivalent['spec_ref'], png((50, 50, 160, 150)), [2.2, 2.], b'second')
    assert first['iteration'] == 1 and second['iteration'] == 2


def test_closed_orthographic_linework_extracts_outer_silhouette():
    image = Image.new('L', (400, 300), 255)
    ImageDraw.Draw(image).rectangle((50, 50, 249, 149), outline=0, width=1)
    raw = io.BytesIO()
    image.save(raw, format='PNG')
    measured = reference_extract(raw.getvalue(), observation())
    assert measured['foreground_pixels'] == 20_000
    diff, _ = visual_diff(raw.getvalue(), png(), observation())
    assert diff['silhouette_iou'] == 1.0
