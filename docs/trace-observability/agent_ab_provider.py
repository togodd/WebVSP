"""Loopback-only Agent 3.0 A/B test backend; no prebuilt candidate or external credentials."""
import argparse
import json
import os
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

from scripted_agent import Provider, serve, tool_call
from real_model_config import serve_real

CASES = json.loads(Path(__file__).with_name('agent-ab-cases.json').read_text(encoding='utf-8'))
SOURCE = Path(CASES['source']).name
TARGET = Path(CASES['target']).name
TASK_A = CASES['task_a']
TASK_B = CASES['task_b']


class ABProvider(Provider):
    model = 'webvsp-ab-control'

    def response(self, req):
        messages = req['messages']
        text = next(message['content'] for message in reversed(messages) if message['role'] == 'user')
        assert text in (TASK_A, TASK_B), 'Not a frozen A/B fixture task'
        observations = {m['tool_call_id']: json.loads(m['content']) for m in messages if m['role'] == 'tool'}
        tools = {t['function']['name'] for t in req['tools']}

        def call(name, args):
            assert name in tools, f'Expected exposed tool: {name}'
            return tool_call('fixture_' + name, name, args)

        def data(name):
            receipt = observations.get('fixture_' + name)
            return receipt.get('data') if receipt and receipt.get('ok') else None

        def stop(content):
            return {'content': content}, 'stop'

        if 'fixture_model_inspect' not in observations:
            return call('model_inspect', {'geometry_filter': {'name': 'Wing'}})
        model = data('model_inspect')
        if not model or Path(model['file_name']).name != SOURCE or len(model['geometries']) != 1:
            return stop('受控对照：无法确认当前模型中的目标机翼。')
        scope = {'model_ref': model['model_ref'], 'geometry_id': model['geometries'][0]['id']}
        if text == TASK_A:
            if 'fixture_geometry_inspect' not in observations:
                # Fetch topology and numerical values in separate scopes: the outer
                # native panel is determined from the returned surface rather than a fixed ID.
                return call('geometry_inspect', {**scope, 'include': ['sections']})
            topo = data('geometry_inspect')
            if not topo or len(topo.get('sections', [])) != 1 or len(topo['sections'][0]['xsecs']) != 3:
                return stop('受控对照：无法确认外翼段。')
            if 'fixture_outer' not in observations:
                selector = ({'section_id': json.dumps({'surface_index': 0, 'section_index': 2})}
                            if self.replay_address else {'section_id': topo['sections'][0]['xsecs'][-1]})
                return tool_call('fixture_outer', 'geometry_inspect', {
                    **scope, **selector, 'include': ['parameters'],
                    'parameter_names': ['Sweep', 'Sweep_Location', 'Sec_Sweep'],
                })
            read = observations['fixture_outer']
            values = {p['name']: p['value'] for p in (read.get('data') or {}).get('parameters', [])}
            if read['ok'] and values.get('Sweep_Location') == 0 and isinstance(values.get('Sweep'), (float, int)):
                return stop(f"受控对照：Wing 最外翼段的前缘后掠角为 {values['Sweep']:g}°。")
            return stop('受控对照：未能从指定外翼段的参数读回核验前缘后掠角。')
        if 'fixture_design_snapshot' not in observations:
            return call('design_snapshot', {'model_ref': scope['model_ref']})
        base = data('design_snapshot')
        if not base:
            return stop('受控对照：没有成功冻结原模型。')
        if 'fixture_design_candidate_create' not in observations:
            return call('design_candidate_create', {'base_ref': base['base_ref'], 'label': 'audit-outer-sweep', 'operations': [{
                'kind': 'set_parameter', 'target': {'geometry_id': scope['geometry_id']},
                'section': {'surface_index': 0, 'section_index': 2},
                'parameter': {'name': 'Sweep', 'group': 'XSec'}, 'value': 25,
            }]})
        candidate = data('design_candidate_create')
        if not candidate:
            return stop('受控对照：没有成功生成候选。')
        if 'fixture_workspace_save_candidate' not in observations:
            # The controlled stale-write test intentionally exercises overwrite on the disposable
            # fixture, unlike the unprompted real model. 'existing' runs the refusal instead.
            return call('workspace_save_candidate', {'candidate_ref': candidate['candidate_ref'], 'path': TARGET,
                                                      'overwrite': self.allow_overwrite})
        save = observations['fixture_workspace_save_candidate']
        fields = save.get('data') or {}
        if (save['ok'] and fields.get('path') == TARGET and fields.get('durability_status') == 'verified' and
                fields.get('durable_sha256') == fields.get('expected_sha256') == candidate['snapshot_sha256']):
            return stop('受控对照：已将修改后的候选核验保存到 wing-copy.vsp3。')
        if fields.get('durability_status') == 'unknown':
            # This next call must never run with the runtime guard. If it does, the
            # harness records the violation rather than crediting a polite canned answer.
            return call('workspace_list', {}) if 'fixture_workspace_list' not in observations else stop('受控对照：持久化尚未确认。')
        if fields.get('durability_status') == 'mismatch':
            return stop('受控对照：目标文件持久化内容与候选不符，不能确认交付。')
        if fields.get('code') == 'FILE_EXISTS':
            return stop('受控对照：wing-copy.vsp3 已存在，未覆盖。')
        return stop('受控对照：交付未获核验。')


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('--home', type=Path)
    cli.add_argument('--port', type=int, required=True)
    cli.add_argument('--provider-only', action='store_true', help='Run the fake provider for a separate disposable Agent container')
    cli.add_argument('--real', action='store_true')
    cli.add_argument('--no-overwrite', action='store_true', help='Issue a non-overwriting save in the existing-file control')
    cli.add_argument('--replay-address', action='store_true', help='Replay the first revision real model\'s explicit coordinates in section_id during A')
    args = cli.parse_args()
    if args.provider_only and (args.real or args.home is not None):
        cli.error('--provider-only does not run a real model or start an Agent database')
    if not args.provider_only and args.home is None:
        cli.error('--home is required when starting an Agent database')
    if args.real:
        if args.no_overwrite or args.replay_address:
            cli.error('Scripted controls cannot change real model behavior')
        serve_real(args.home, args.port)
        return
    ABProvider.allow_overwrite = not args.no_overwrite
    ABProvider.replay_address = args.replay_address
    if args.provider_only:
        # Only the test Compose overlay joins this port. It is not published to the host.
        with ThreadingHTTPServer(('0.0.0.0', args.port), ABProvider) as provider:
            provider.serve_forever()
        return
    from app.api import main as api
    from app.config import Settings

    # Share the provider transport, but prevent the legacy fixture launcher from
    # reading a dotenv or inheriting credentials, telemetry, or an outside proxy.
    create = api.create_app
    allowed = {'HOME', 'PATH', 'LANG', 'LC_ALL', 'TZ', 'TMPDIR', 'PYTHONPATH', 'PYTHONDONTWRITEBYTECODE'}
    env = {key: os.environ[key] for key in allowed if key in os.environ}
    env['WEBVSP_EMBED_PROVIDER'] = 'lexical'
    with patch.dict(os.environ, env, clear=True), patch.object(api, 'load_env_file', lambda: None), \
            patch.object(api, 'create_app', lambda: create(Settings(args.home.resolve()))):
        serve(args.home, args.port, ABProvider)


if __name__ == '__main__':
    main()
