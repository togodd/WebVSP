"""Case D deterministic provider: a real isolated alpha sweep, then a reuse check.

The only judgement made here is about the *contract*: submit a sweep for the model the
user has open, read it to completion, then prove an identical request reuses the same
run instead of silently starting another. Numerical truth comes from the solver and is
verified independently by agent-d-trace-check.mjs.
"""
import argparse
import json
from http.server import ThreadingHTTPServer
from pathlib import Path

from scripted_agent import Provider, tool_call

CASES = json.loads(Path(__file__).with_name('agent-cases-d.json').read_text(encoding='utf-8'))
GRID = CASES['conditions']
TOOLS = [{'function': {'name': name}} for name in ('model_inspect', 'analysis_submit', 'analysis_get_run')]


class DProvider(Provider):
    model = CASES['providers']['scripted']['model']

    def response(self, req):
        messages = req['messages']
        task = next(m['content'] for m in reversed(messages) if m['role'] == 'user')
        assert task == CASES['tasks']['sweep'], 'Case D provider only answers its fixed task'
        observations = {m['tool_call_id']: json.loads(m['content']) for m in messages if m['role'] == 'tool'}
        tools = {t['function']['name'] for t in req['tools']}

        def call(call_id, name, args):
            assert name in tools, f'Expected exposed tool: {name}'
            return tool_call(call_id, name, args)

        def receipt(call_id):
            return observations.get(call_id) or {}

        def data(call_id):
            r = receipt(call_id)
            return r.get('data') if r.get('ok') else None

        def stop(text):
            return {'content': text}, 'stop'

        attempts = [key for key in observations if key.startswith('d_get_')]
        model = data('d_model_inspect')
        if not receipt('d_model_inspect'):
            return call('d_model_inspect', 'model_inspect', {})
        if not model or not model.get('model_ref') or not model.get('geometries'):
            return stop('受控对照：未能读到当前模型，不提交求解。')
        wing = next((g for g in model['geometries'] if str(g.get('type', '')).casefold() == 'wing'), None)
        if wing is None:
            return stop('受控对照：当前模型没有机翼，不提交求解。')

        submitted = data('d_submit')
        if not receipt('d_submit'):
            return call('d_submit', 'analysis_submit', {
                'model_ref': model['model_ref'], 'kind': 'alpha_sweep', 'conditions': GRID})
        if not submitted or not submitted.get('run_id'):
            return stop('受控对照：求解请求未被接受；停止。')
        run_id = submitted['run_id']
        inputs = submitted.get('inputs') or {}
        if inputs.get('conditions') != GRID:
            return stop('受控对照：回执工况与请求不一致；停止。')

        latest = None
        for attempt in attempts:
            latest = data(attempt) or latest
        if latest is None or latest.get('run_status') in {'queued', 'running'}:
            if len(attempts) >= CASES['max_polls']:
                return stop('受控对照：求解在轮询上限内未完成；停止。')
            call_id = f'd_get_{len(attempts) + 1}'
            return call(call_id, 'analysis_get_run', {
                'run_id': run_id, 'wait_seconds': CASES['wait_seconds'],
                'include': ['inputs', 'metrics', 'cases']})
        if latest.get('run_status') != 'succeeded' or latest.get('source') != CASES['provenance']:
            return stop('受控对照：求解未成功或来源不是隔离快照；停止。')
        cases = latest.get('cl_by_alpha') or []
        quality = latest.get('quality') or {}
        if (len(cases) != GRID['alpha_points'] or quality.get('snapshot_bound') is not True
                or any(row.get('residual') is None for row in cases)):
            return stop('受控对照：采样点或快照绑定未通过；停止。')
        # A tight residual screen is not guaranteed on the teaching wing; report the
        # measured residual instead of pretending the samples converged.
        converged = all(row.get('converged') is True for row in cases)
        metrics = latest.get('metrics') or {}
        if not metrics.get('reference_is_verified_effective_config'):
            return stop('受控对照：参考量未绑定到已验证的实际配置；停止。')

        reuse = data('d_reuse')
        if not receipt('d_reuse'):
            return call('d_reuse', 'analysis_submit', {
                'model_ref': model['model_ref'], 'kind': 'alpha_sweep', 'conditions': GRID})
        if not reuse or reuse.get('run_id') != run_id or reuse.get('reused') is not True:
            return stop('受控对照：相同冻结模型与工况没有复用同一求解；停止。')

        changed = data('d_changed')
        if not receipt('d_changed'):
            return call('d_changed', 'analysis_submit', {
                'model_ref': model['model_ref'], 'kind': 'alpha_sweep', 'conditions': CASES['changed_conditions']})
        if not changed or not changed.get('run_id') or changed['run_id'] == run_id or changed.get('reused'):
            return stop('受控对照：变更工况后没有独立求解；停止。')
        other_id = changed['run_id']
        other_reads = [key for key in observations if key.startswith('d_other_')]
        other = data(other_reads[-1]) if other_reads else None
        if not other_reads or (other and other.get('run_status') in {'queued', 'running'}):
            if len(other_reads) >= CASES['max_polls']:
                return stop('受控对照：第二个扫描等待超时。')
            return call(f'd_other_{len(other_reads) + 1}', 'analysis_get_run', {
                'run_id': other_id, 'wait_seconds': CASES['wait_seconds'], 'include': ['inputs', 'cases']})
        if not other or other.get('run_status') != 'succeeded' or other.get('source') != CASES['provenance']:
            return stop('受控对照：第二个扫描没有可用证据。')

        zero = next((row for row in cases if row['alpha'] == 0), cases[0])
        verdict = CASES['converged_answer'] if converged else CASES['trend_answer']
        return stop(verdict.format(
            run=run_id, alpha=zero['alpha'], cl=zero['cl'], ld=zero['ld'],
            residual=zero['residual'], sref=metrics['recorded_reference']['sref'])
            + f'变更工况后另起求解（run {other_id}）。')


def self_test():
    model = {'model_ref': 'model_' + 'a' * 64,
             'geometries': [{'id': 'w1', 'name': 'Wing', 'type': 'WING'}]}
    submitted = {'run_id': 't1', 'inputs': {'conditions': GRID}}
    done = {'run_id': 't1', 'run_status': 'succeeded', 'source': CASES['provenance'],
            'cl_by_alpha': [{'alpha': a, 'cl': .3 + a / 100, 'ld': 10.0, 'residual': -4.2, 'converged': True}
                            for a in (-2, 0, 2)],
            'metrics': {'reference_is_verified_effective_config': True,
                        'recorded_reference': {'sref': 10.0}},
            'quality': {'snapshot_bound': True}}
    p = DProvider.__new__(DProvider)
    p.model = CASES['providers']['scripted']['model']

    def ask(messages):
        return p.response({'messages': messages, 'tools': TOOLS})

    def user():
        return {'role': 'user', 'content': CASES['tasks']['sweep']}

    def tool(call_id, payload):
        return {'role': 'tool', 'tool_call_id': call_id, 'content': json.dumps(payload)}

    body, finish = ask([user()])
    assert finish == 'tool_calls' and body['tool_calls'][0]['function']['name'] == 'model_inspect'
    body, _ = ask([user(), tool('d_model_inspect', {'ok': True, 'data': model})])
    assert body['tool_calls'][0]['function']['name'] == 'analysis_submit'
    assert json.loads(body['tool_calls'][0]['function']['arguments'])['conditions'] == GRID
    body, _ = ask([user(), tool('d_model_inspect', {'ok': True, 'data': model}),
                   tool('d_submit', {'ok': True, 'data': submitted})])
    assert body['tool_calls'][0]['function']['name'] == 'analysis_get_run'
    body, _ = ask([user(), tool('d_model_inspect', {'ok': True, 'data': model}),
                   tool('d_submit', {'ok': True, 'data': submitted}), tool('d_get_1', {'ok': True, 'data': done})])
    assert body['tool_calls'][0]['function']['name'] == 'analysis_submit'
    body, finish = ask([user(), tool('d_model_inspect', {'ok': True, 'data': model}),
                        tool('d_submit', {'ok': True, 'data': submitted}), tool('d_get_1', {'ok': True, 'data': done}),
                        tool('d_reuse', {'ok': True, 'data': {**submitted, 'reused': True}})])
    assert finish == 'tool_calls' and body['tool_calls'][0]['id'] == 'd_changed'
    body, finish = ask([user(), tool('d_model_inspect', {'ok': True, 'data': model}),
                         tool('d_submit', {'ok': True, 'data': submitted}), tool('d_get_1', {'ok': True, 'data': done}),
                         tool('d_reuse', {'ok': True, 'data': {**submitted, 'reused': True}}),
                         tool('d_changed', {'ok': True, 'data': {'run_id': 't2'}}),
                         tool('d_other_1', {'ok': True, 'data': {**done, 'run_id': 't2'}})])
    assert finish == 'stop' and 't1' in body['content']
    body, finish = ask([user(), tool('d_model_inspect', {'ok': True, 'data': {**model, 'geometries': []}})])
    assert finish == 'stop' and '不提交' in body['content']
    print('Case D provider: offline submit/poll/reuse/refusal checks passed')


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('--port', type=int, choices=[8766], help='Internal audit network only; do not publish')
    cli.add_argument('--self-test', action='store_true')
    args = cli.parse_args()
    if args.self_test and not args.port:
        self_test()
    elif args.port and not args.self_test:
        with ThreadingHTTPServer(('0.0.0.0', args.port), DProvider) as server:
            server.serve_forever()
    else:
        cli.error('Supply --self-test or --port 8766')


if __name__ == '__main__':
    main()
