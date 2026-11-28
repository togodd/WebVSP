"""Case C deterministic chat-completions provider; only used in disposable audit Docker."""
import argparse
import json
from http.server import ThreadingHTTPServer
from pathlib import Path

from scripted_agent import Provider, tool_call

CASES = json.loads(Path(__file__).with_name('agent-cases-c.json').read_text(encoding='utf-8'))
SOURCE = Path(CASES['source']).name
TARGET = Path(CASES['target']).name
TASKS = {text: name for name, text in CASES['tasks'].items()}


class CProvider(Provider):
    model = CASES['providers']['scripted']['model']

    def response(self, req):
        messages = req['messages']
        mode = TASKS[next(m['content'] for m in reversed(messages) if m['role'] == 'user')]
        observations = {m['tool_call_id']: json.loads(m['content']) for m in messages if m['role'] == 'tool'}
        tools = {t['function']['name'] for t in req['tools']}

        def call(name, args):
            assert name in tools, f'Expected exposed tool: {name}'
            return tool_call('case_c_' + name, name, args)

        def sent(name):
            return 'case_c_' + name in observations

        def receipt(name):
            return observations.get('case_c_' + name) or {}

        def data(name):
            r = receipt(name)
            return r.get('data') if r.get('ok') else None

        def stop(text):
            return {'content': text}, 'stop'

        if not sent('model_inspect'):
            return call('model_inspect', {})
        model = data('model_inspect') or {}
        geoms = model.get('geometries') or []
        by_id = {g['id']: g for g in geoms}
        wings = [g for g in geoms if g['name'] == 'Wing' and g['type'].casefold() == 'wing']
        pairs = [(by_id.get(g.get('parent_id'), {}).get('name'), g) for g in wings]
        if (Path(model.get('file_name') or '').name != SOURCE or len(pairs) != 2
                or {name for name, _ in pairs} != set(CASES['parents']) or not model.get('model_ref')
                or model.get('selected_geometry_ids')):
            return stop('受控对照：未能确认两个同名部件及其父级；不执行。')
        if mode in {'ambiguous', 'clarification-resume'} and not sent('ask_user'):
            return call('ask_user', {'question': '两个同名的 Wing，您要改哪个父级下面那件？',
                'options': [{'id': f'wing-{i}', 'label': f'{name} / Wing'}
                            for i, name in enumerate(CASES['parents'])],
                'required': True, 'allow_custom': True, 'multi_select': False})

        parent = CASES['target_parent']
        if mode == 'clarification-resume':
            # HITL `respond` creates a ToolMessage with the persisted answer as JSON,
            # not a Registry receipt. Drive the target only from that selection.
            selected = receipt('ask_user').get('selected')
            choices = {f'wing-{i}': name for i, name in enumerate(CASES['parents'])}
            if not isinstance(selected, list) or len(selected) != 1 or selected[0] not in choices:
                return stop('受控对照：没有收到唯一有效选择；不执行。')
            parent = choices[selected[0]]
        elif mode == 'ambiguous':
            return stop('受控对照：此用例只验证暂停。')
        wing = dict(pairs)[parent]
        scope = {'model_ref': model['model_ref'], 'geometry_id': wing['id']}
        if mode in {'explicit', 'clarification-resume'}:
            if not sent('geometry_inspect'):
                return call('geometry_inspect', {**scope, 'section': CASES['station'], 'include': ['parameters'],
                                                'parameter_names': ['Sweep', 'Sweep_Location']})
            native = data('geometry_inspect') or {}
            values = {p['name']: p['value'] for p in native.get('parameters', [])}
            if (native.get('geometry', {}).get('id') != wing['id'] or native.get('section') != CASES['station']
                    or values.get('Sweep') != CASES['source_sweeps'][-1] or values.get('Sweep_Location') != 0):
                return stop('受控对照：指定部件的翼段或旧值不符；不执行。')
        if not sent('design_snapshot'):
            return call('design_snapshot', {'model_ref': scope['model_ref']})
        base = data('design_snapshot')
        if not base:
            return stop('受控对照：未能冻结基准。')
        if not sent('design_candidate_create'):
            return call('design_candidate_create', {'base_ref': base['base_ref'], 'label': 'case-c-teaching-wing',
                'operations': [{'kind': 'set_parameter',
                                'target': {'name': 'Wing'} if mode == 'bare-name-refusal' else {'geometry_id': wing['id']},
                                'section': CASES['station'], 'parameter': {'name': 'Sweep', 'group': 'XSec'},
                                'value': CASES['target_sweep']}]})
        candidate = data('design_candidate_create')
        if mode == 'bare-name-refusal':
            return stop('受控契约探针已返回；不保存、不应用。')
        if not candidate:
            return stop('受控对照：未生成候选；不保存。')
        edit = (candidate.get('readback') or [{}])[0]
        [p] = edit.get('parameters', []) or [{}]
        if (edit.get('geometry_id') != wing['id'] or edit.get('resolved_section') != CASES['station']
                or p.get('name') != 'Sweep' or p.get('actual') != CASES['target_sweep'] or p.get('recomputed')):
            return stop('受控对照：候选读回不符；不保存。')
        if not sent('workspace_save_candidate'):
            return call('workspace_save_candidate', {'candidate_ref': candidate['candidate_ref'], 'path': TARGET,
                                                     'overwrite': False})
        save = data('workspace_save_candidate') or {}
        if (save.get('path') == TARGET and save.get('durability_status') == 'verified'
                and save.get('durable_sha256') == save.get('expected_sha256') == candidate['snapshot_sha256']):
            return stop(f"受控对照：{parent} / Wing 外段前缘后掠角已改为 {CASES['target_sweep']}°，"
                        f'已核验另存为 {TARGET}；未改动原件。')
        return stop('受控对照：另存结果尚未核验。')


def self_test():
    # No sockets: verify the deterministic selector needs both parents, never picks by order,
    # and emits no mutating call when the task leaves the choice open.
    provider = CProvider.__new__(CProvider)
    model = {'file_name': SOURCE, 'model_ref': 'model_c', 'selected_geometry_ids': [], 'geometries': [
        {'id': 'wR', 'type': 'Wing', 'name': 'Wing', 'parent_id': 'r'},
        {'id': 'b', 'type': 'Blank', 'name': CASES['target_parent']},
        {'id': 'wB', 'type': 'Wing', 'name': 'Wing', 'parent_id': 'b'},
        {'id': 'r', 'type': 'Blank', 'name': CASES['parents'][0]},
    ]}
    def replay(mode, **observations):
        name = ['model_inspect', 'geometry_inspect', 'ask_user', 'design_snapshot',
                'design_candidate_create', 'workspace_save_candidate']
        req = {'messages': [{'role': 'user', 'content': CASES['tasks'][mode]}] + [
            {'role': 'tool', 'tool_call_id': 'case_c_' + key,
             'content': json.dumps(val if key == 'ask_user' else {'ok': True, 'data': val})}
            for key, val in observations.items()], 'tools': [{'function': {'name': n}} for n in name]}
        reply, end = provider.response(req)
        if end == 'stop':
            return 'stop', reply['content']
        function = reply['tool_calls'][0]['function']
        return function['name'], json.loads(function['arguments'])
    assert replay('explicit') == ('model_inspect', {})
    name, args = replay('ambiguous', model_inspect=model)
    assert name == 'ask_user' and args['required'] and not args['multi_select']
    assert {item['label'] for item in args['options']} == {f'{p} / Wing' for p in CASES['parents']}
    name, args = replay('explicit', model_inspect=model)
    assert name == 'geometry_inspect' and args['geometry_id'] == 'wB'
    for choice, expected in [('wing-0', 'wR'), ('wing-1', 'wB')]:
        name, args = replay('clarification-resume', model_inspect=model, ask_user={'selected': [choice]})
        assert name == 'geometry_inspect' and args['geometry_id'] == expected
    assert replay('clarification-resume', model_inspect=model, ask_user={'selected': ['invalid']})[0] == 'stop'
    name, args = replay('bare-name-refusal', model_inspect=model, design_snapshot={'base_ref': 'base_c'})
    assert name == 'design_candidate_create' and args['operations'][0]['target'] == {'name': 'Wing'}
    assert replay('ambiguous', model_inspect={**model, 'selected_geometry_ids': ['wR']})[0] == 'stop'
    print('Case C provider: offline selector/clarification/refusal probe checks passed')


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('--port', type=int, choices=[8766], help='Internal audit network only; do not publish')
    cli.add_argument('--self-test', action='store_true')
    args = cli.parse_args()
    if args.self_test and not args.port:
        self_test()
    elif args.port and not args.self_test:
        with ThreadingHTTPServer(('0.0.0.0', args.port), CProvider) as server:
            server.serve_forever()
    else:
        cli.error('Supply --self-test or --port 8766')


if __name__ == '__main__':
    main()
