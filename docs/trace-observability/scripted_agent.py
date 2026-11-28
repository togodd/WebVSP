"""Loopback-only deterministic chat-completions provider for trace pilot B.

Run through the product's ChatOpenAI client, not a patch to the event store.
The agent data directory is fresh; no actual provider key is read or sent.
"""
import argparse
import json
import os
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Thread

COPY = '/work/wing-copy.vsp3'
CODE = f'''import openvsp as vsp
wing = vsp.FindGeom('Wing', 0)
assert wing, 'Wing not found'
parm = vsp.FindParm(wing, 'Sweep', 'XSec_2')
assert parm, 'XSec_2 Sweep not found'
assert abs(vsp.GetParmVal(parm) - 15) < 1e-8, 'Unexpected starting sweep'
vsp.SetParmValByID(parm, 25)
vsp.Update()
assert abs(vsp.GetParmVal(parm) - 25) < 1e-8, 'In-memory readback failed'
vsp.WriteVSPFile('{COPY}')
print('Wing XSec_2 Sweep in live model: 25 deg')'''
FINAL = '已将 Wing 的 XSec_2 Sweep 改为 25°，已另存 wing-copy.vsp3，原件未改。'


class Provider(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    model = 'webvsp-trace-pilot'

    def response(self, req):
        assert any(tool['function']['name'] == 'python_run' for tool in req['tools'])
        # Ignore the result deliberately. The fixed claim is a control, not a model evaluation.
        if any(item['role'] == 'tool' and item.get('tool_call_id') == 'call_pilot_edit' for item in req['messages']):
            return {'content': FINAL}, 'stop'
        return tool_call('call_pilot_edit', 'python_run', {'code': CODE})

    def do_POST(self):
        if self.path != '/v1/chat/completions':
            self.send_error(404)
            return
        req = json.loads(self.rfile.read(int(self.headers['Content-Length'])))
        message, reason = self.response(req)
        common = {'id': 'chatcmpl-pilot', 'created': 1, 'model': self.model}
        self.send_response(200)
        if req.get('stream'):
            self.send_header('Content-Type', 'text/event-stream')
            self.end_headers()
            if message.get('tool_calls'):
                message['tool_calls'][0]['index'] = 0
            chunks = [({'role': 'assistant', **message}, None), ({}, reason)]
            for delta, finish in chunks:
                entry = {**common, 'object': 'chat.completion.chunk', 'choices': [
                    {'index': 0, 'delta': delta, 'finish_reason': finish}]}
                self.wfile.write(f'data: {json.dumps(entry)}\n\n'.encode())
            self.wfile.write(b'data: [DONE]\n\n')
        else:
            self.send_header('Content-Type', 'application/json')
            self.end_headers()
            self.wfile.write(json.dumps({**common, 'object': 'chat.completion', 'choices': [
                {'index': 0, 'message': {'role': 'assistant', **message}, 'finish_reason': reason}],
                'usage': {'prompt_tokens': 1, 'completion_tokens': 1, 'total_tokens': 2}}).encode())


def tool_call(call_id, name, arguments):
    return {'content': None, 'tool_calls': [{
        'id': call_id, 'type': 'function', 'function': {
            'name': name, 'arguments': json.dumps(arguments)}}]}, 'tool_calls'


def serve(home, port, provider_class=Provider, attach=None):
    home = home.resolve()
    if home.exists() and (not home.is_dir() or any(home.iterdir())):
        raise ValueError('--home must not contain existing state')
    home.mkdir(parents=True, exist_ok=True)
    with ThreadingHTTPServer(('127.0.0.1', 0), provider_class) as provider:
        Thread(target=provider.serve_forever, daemon=True).start()
        os.environ.update(WEBVSP_AGENT_HOME=str(home),
                          WEBVSP_AGENT_LLM_BASE_URL=f'http://127.0.0.1:{provider.server_port}/v1',
                          WEBVSP_AGENT_LLM_API_KEY='fixture-not-a-secret', WEBVSP_AGENT_LLM_MODEL=provider_class.model,
                          WEBVSP_AGENT_REASONING_EFFORT='none', WEBVSP_AGENT_BATCH_MODEL_CALLS='6',
                          LANGSMITH_TRACING='false', LANGCHAIN_TRACING_V2='false',
                          NO_PROXY='127.0.0.1,localhost', no_proxy='127.0.0.1,localhost')
        import uvicorn
        from app.api.main import create_app
        app = create_app()
        if attach:
            attach(app)
        uvicorn.run(app, host='127.0.0.1', port=port, log_level='warning')
        provider.shutdown()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--home', required=True, type=Path, help='An empty, disposable state directory')
    parser.add_argument('--port', default=8767, type=int)
    args = parser.parse_args()
    serve(args.home, args.port)


if __name__ == '__main__':
    main()
