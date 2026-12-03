"""Vision capabilities behind the existing knowledge tool, with project-owned artifacts."""
from __future__ import annotations

import hashlib
import json

from app.agent3.design.tools import DesignTools
from app.agent3.media import read_image_attachment
from app.agent3.models import ToolResult
from app.engineering.domain import Strict
from app.engineering.domain.vision import ReferenceImageObservation, ReferenceVisualSpec, VisualDiffReport
from app.engineering.vision import reference_extract, visual_diff


class DiffInput(Strict):
    spec_ref: str
    snapshot_ref: str
    render_refs: dict[str, str]


class VisionTools:
    def __init__(self, runtime, project_id):
        self.runtime, self.project_id = runtime, project_id
        self.design = DesignTools(None, runtime, project_id)

    def read_json(self, ref, kind):
        artifact = self.design.project_artifact(ref, kind)
        return json.loads(self.runtime.state.artifacts.read_bytes(artifact.content_hash))

    def extract(self, observation):
        observations = [ReferenceImageObservation.model_validate(item)
                        for item in (observation if isinstance(observation, list) else [observation])]
        measured_views = []
        for item in observations:
            raw = read_image_attachment(self.runtime.store, self.runtime._thread_id, item.attachment_id)
            measured_views.append(reference_extract(raw, item))
        states = {item['spec']['scale_status'] for item in measured_views}
        scale_status = ('unscaled_proportional' if states == {'unscaled_proportional'}
                        else 'confirmed_metric' if states == {'confirmed_metric'} else 'assumed_metric')
        spec = ReferenceVisualSpec(images=observations, scale_status=scale_status,
            normalized_geometry={f"{obs.attachment_id}.{key}": value
                for obs, measured in zip(observations, measured_views)
                for key, value in measured['spec']['normalized_geometry'].items()},
            unobservable_items=['aerodynamics', 'propulsion', 'structure', 'radar_cross_section'])
        measured = {**(measured_views[0] if len(observations) == 1 else {}),
                    'spec': spec.model_dump(mode='json'),
                    'per_image_measurements': {obs.attachment_id: item for obs, item in zip(observations, measured_views)}}
        artifact = self.design.save('reference_visual_spec_json', json.dumps(measured, allow_nan=False).encode(),
            {'thread_id': self.runtime._thread_id}, None)
        return ToolResult(call_id='', ok=True, summary='Measured reference silhouettes; appearance only',
            data={'spec_ref': artifact.id, **measured})

    def diff(self, raw):
        args = DiffInput.model_validate(raw)
        spec_artifact = self.design.project_artifact(args.spec_ref, 'reference_visual_spec_json')
        if spec_artifact.metadata.get('thread_id') != self.runtime._thread_id:
            raise ValueError('VISION_THREAD_SCOPE: reference belongs to another thread')
        measured = self.read_json(args.spec_ref, 'reference_visual_spec_json')
        spec = ReferenceVisualSpec.model_validate(measured['spec'])
        if set(args.render_refs) != {image.attachment_id for image in spec.images}:
            raise ValueError('VISION_VIEW_COVERAGE: exactly one render per reference image is required')
        source = self.design.project_snapshot(args.snapshot_ref)
        # One scope per immutable reference. BEGIN IMMEDIATE reserves a round across concurrent runs.
        scope = hashlib.sha256((self.project_id + ':' + spec_artifact.content_hash).encode()).hexdigest()
        store = self.runtime.store
        with store._connect() as connection:
            connection.execute('CREATE TABLE IF NOT EXISTS a3_vision_rounds ('
                               'scope TEXT, iteration INTEGER, report TEXT, PRIMARY KEY(scope, iteration))')
            connection.commit()
            connection.execute('BEGIN IMMEDIATE')
            rows = connection.execute('SELECT iteration, report FROM a3_vision_rounds WHERE scope=? ORDER BY iteration', (scope,)).fetchall()
            if any(row['report'] is None for row in rows):
                raise ValueError('VISION_ROUND_PENDING: a reserved round has no confirmed result')
            history = [json.loads(row['report']) for row in rows]
            if len(rows) >= 3 or (history and history[-1]['report']['converged']):
                return self._result(history)
            iteration = len(rows) + 1
        # Inputs are frozen artifacts. Only complete verified comparisons consume a round.
        # A second transaction below fences concurrent completions before recording history.
        views = []
        for image in spec.images:
            render = self.design.project_artifact(args.render_refs[image.attachment_id], 'engineering_views_png')
            metadata = render.metadata
            if metadata.get('snapshot_sha256') != source.content_hash or metadata.get('view_type') != image.view_type:
                raise ValueError('VISION_RENDER_SOURCE: frozen hash/projection differs')
            bounds = metadata['bounds']
            xyz = [hi - lo for lo, hi in zip(bounds['min'], bounds['max'])]
            indices = {'top_ortho': [1, 0], 'side_ortho': [0, 2], 'front_ortho': [1, 2]}[image.view_type]
            unit = metadata['length_unit']
            extent = [xyz[i] * (0.3048 if unit == 'ft' else 1) for i in indices] if unit != 'native' else None
            reference = read_image_attachment(store, self.runtime._thread_id, image.attachment_id)
            rendered = self.runtime.state.artifacts.read_bytes(render.content_hash)
            view, png = visual_diff(reference, rendered, image, render_extent_m=extent)
            overlay = self.design.save('visual_diff_overlay_png', png,
                {'snapshot_sha256': source.content_hash, 'attachment_id': image.attachment_id,
                 'render_ref': render.id, 'scope': 'appearance_only'}, source.id)
            views.append({**view, 'overlay_artifact_ref': overlay.id})
        converged = all(v['silhouette_iou'] >= .97 and
                        (v['scale_error_frac'] is None or v['scale_error_frac'] <= .02) for v in views)
        report = VisualDiffReport(iteration=iteration, snapshot_sha256=source.content_hash,
            render_artifact_ref=next(iter(args.render_refs.values())), views=views,
            geometry_confidence='high' if converged else 'low', converged=converged,
            stop_reason='converged' if converged else 'budget_exhausted_best_kept' if iteration == 3 else 'in_progress')
        entry = {'report': report.model_dump(mode='json'), 'candidate_ref': source.id}
        with store._connect() as connection:
            connection.execute('BEGIN IMMEDIATE')
            current = connection.execute('SELECT iteration, report FROM a3_vision_rounds WHERE scope=? ORDER BY iteration', (scope,)).fetchall()
            if len(current) != len(history):
                raise ValueError('VISION_CONCURRENT_ROUND: history changed; read current result before retrying')
            connection.execute('INSERT INTO a3_vision_rounds VALUES (?, ?, ?)',
                (scope, iteration, json.dumps(entry, allow_nan=False)))
        return self._result([*history, entry])

    def require_ready_for_analysis(self, snapshot_sha256):
        from app.agent3.vision_gate import require_visual_ready
        require_visual_ready(self.runtime, self.project_id, snapshot_sha256)

    @staticmethod
    def _result(history):
        def score(entry):
            views = entry['report']['views']
            # Fixed, explicit objective: worst-view IoU minus worst available metric scale error.
            return min(v['silhouette_iou'] for v in views) - max((v['scale_error_frac'] or 0) for v in views)
        best = max(history, key=score)
        return ToolResult(call_id='', ok=True, summary='Compared appearance only; engineering validation remains separate',
            data={**history[-1]['report'], 'best_candidate_ref': best['candidate_ref'],
                  'best_snapshot_sha256': best['report']['snapshot_sha256'],
                  'remaining_errors': best['report']['views'], 'best_report': best['report'],
                  'selection_objective': 'min_view_iou - max_view_scale_error'})


def execute(runtime, project_id, args):
    service = VisionTools(runtime, project_id)
    payload = json.loads(args['reference'])
    if args['name'] == 'reference_extract':
        return service.extract(payload)
    if args['name'] == 'visual_diff':
        return service.diff(payload)
    raise ValueError('Unknown vision capability; use reference_extract or visual_diff')
