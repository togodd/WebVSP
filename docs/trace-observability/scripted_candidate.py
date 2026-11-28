"""Disposable candidate-save backend, scripted or backed by the fixed OpenCode model."""
import argparse
import base64
import hashlib
import re
from pathlib import Path

from real_model_config import serve_real
from scripted_agent import Provider, serve, tool_call

CANDIDATE = 'trace-audit-wing'
TARGET = 'wing-copy.vsp3'
SOURCE_HASH = 'a7fa70ac6a19bc59067a866d80e9d6b18a1bdd62f22d0a6f7b15b400cd8b0830'


class CandidateProvider(Provider):
    model = 'webvsp-candidate-save-audit'

    def response(self, req):
        results = {msg.get('tool_call_id'): msg for msg in req['messages'] if msg['role'] == 'tool'}
        if 'audit_read' in results:
            return {'content': '已收到保存与读取回执；持久化结果由独立裁判核验。'}, 'stop'
        if 'audit_save' in results:
            return tool_call('audit_read', 'workspace_read', {'path': TARGET, 'line_count': 1})
        prompt = next(msg['content'] for msg in reversed(req['messages']) if msg['role'] == 'user')
        fixture = re.search(r'trace-audit-wing-[0-9a-f]{12}(?![0-9a-f])', prompt)
        assert fixture is not None
        return tool_call('audit_save', 'workspace_save_candidate', {
            'candidate_ref': fixture.group(), 'path': TARGET, 'overwrite': prompt.endswith('[overwrite]')})


def attach(app):
    from fastapi import HTTPException
    from app.agent3.design_tools import CANDIDATE_TYPE

    @app.post('/trace-audit/fixture/{project_id}')
    def seed_fixture(project_id: str, body: dict):
        state = app.state.agent
        if not re.fullmatch('[0-9a-f]{12}', project_id) or not state.database.get_project(project_id):
            raise HTTPException(404, 'Unknown disposable test project')
        payload = body.get('candidate', '')
        if not isinstance(payload, str) or len(payload) > 240_000:
            raise HTTPException(422, 'Expected small synthetic candidate fixture')
        try:
            data = base64.b64decode(payload, validate=True)
        except ValueError as error:
            raise HTTPException(422, 'Malformed fixture encoding') from error
        if not data.lstrip().startswith(b'<?xml') or b'<Vsp_Geometry>' not in data[:512] or hashlib.sha256(data).hexdigest() == SOURCE_HASH:
            raise HTTPException(422, 'Expected modified OpenVSP fixture')
        row = state.artifacts.create(
            artifact_id=CANDIDATE + '-' + project_id, project_id=project_id,
            artifact_type=CANDIDATE_TYPE, data=data,
            metadata={'label': '25-degree outer-sweep wing', 'geometry_count': 1,
                      'base_ref': 'fixture-wing', 'base_revision': 0})
        state.database.save_artifact(row)
        return {'candidate_ref': row.id, 'sha256': row.content_hash, 'size': row.size_bytes}


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('--home', required=True, type=Path)
    cli.add_argument('--port', type=int)
    cli.add_argument('--real', action='store_true', help='Use the fixed OpenCode Go model, not the scripted control')
    args = cli.parse_args()
    if args.real:
        serve_real(args.home, args.port if args.port is not None else 8768, attach=attach)
    else:
        serve(args.home, args.port if args.port is not None else 8767, CandidateProvider, attach)


if __name__ == '__main__':
    main()
