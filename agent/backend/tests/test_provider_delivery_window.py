"""Loopback HTTP and TLS checks for the absolute provider request window."""
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import shutil
import ssl
import subprocess
from threading import Event, Thread
import time
from types import SimpleNamespace

import pytest

from app.agent3 import provider_client
from app.agent3.delivery import RequestWindow
from app.compute.host import Cancelled


@pytest.fixture(scope="module")
def tls_pair(tmp_path_factory):
    if not shutil.which("openssl"):
        pytest.skip("openssl is required for the loopback TLS case")
    path = tmp_path_factory.mktemp("provider_tls")
    cert, key = path / "cert.pem", path / "key.pem"
    subprocess.run(
        ["openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "1",
         "-subj", "/CN=localhost", "-addext", "subjectAltName=IP:127.0.0.1",
         "-out", str(cert), "-keyout", str(key)],
        capture_output=True, check=True,
    )
    server = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    server.load_cert_chain(cert, key)
    client = ssl.create_default_context(cafile=str(cert))
    return server, client


@pytest.mark.parametrize("case", ["headers", "heartbeat", "summary", "retry", "stop", "tls"])
def test_provider_deadline_and_disconnect(case, monkeypatch, request):
    entered, disconnected = Event(), Event()
    requests = []

    class Server(ThreadingHTTPServer):
        block_on_close = False

    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, *_):
            pass

        def do_POST(self):
            self.rfile.read(int(self.headers["Content-Length"]))
            requests.append(self.path)
            if case == "retry":
                self.send_response(503)
                self.send_header("Content-Length", "0")
                self.end_headers()
                return
            if case in {"heartbeat", "tls"}:
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                self.end_headers()
                self.wfile.write(b": waiting\n\n")
                self.wfile.flush()
            entered.set()
            self.connection.settimeout(2)
            try:
                data = self.connection.recv(1)
                if not data:
                    disconnected.set()
            except (ConnectionResetError, ssl.SSLEOFError):
                disconnected.set()
            except TimeoutError:
                pass
            self.close_connection = True

    monkeypatch.setattr(provider_client, "proxy_for", lambda _: None)
    server = Server(("127.0.0.1", 0), Handler)
    scheme = "http"
    if case == "tls":
        server_ctx, client_ctx = request.getfixturevalue("tls_pair")
        server.socket = server_ctx.wrap_socket(server.socket, server_side=True)
        class VerifiedClient(provider_client.httpx.AsyncClient):
            def __init__(self, **kwargs):
                super().__init__(verify=client_ctx, **kwargs)

        monkeypatch.setattr(provider_client.httpx, "AsyncClient", VerifiedClient)
        scheme = "https"
    thread = Thread(target=server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
    thread.start()
    config = SimpleNamespace(
        base_url=f"{scheme}://127.0.0.1:{server.server_port}/v1",
        api_key="offline", model="fixture", session="fixture",
    )
    state = SimpleNamespace(llm=SimpleNamespace(config=config))
    stop = Event()
    token = RequestWindow(stop, 0.6 if case != "stop" else 10)
    stopper = None
    if case == "stop":
        def stop_when_connected():
            if entered.wait(2):
                stop.set()
                provider_client.cancel_run(state, "run")

        stopper = Thread(target=stop_when_connected, daemon=True)
        stopper.start()
    try:
        start = time.monotonic()
        with pytest.raises(Cancelled):
            if case == "summary":
                provider_client.complete_text(state, "summary", "fixture", token=token, run_id="run")
            else:
                provider_client.stream_chat_completion(
                    state, [{"role": "user", "content": "fixture"}], [], token=token,
                    run_id="run", max_retries=2, on_delta=lambda *_: pytest.fail("late delta"),
                )
        assert time.monotonic() - start < 1.3
        assert not state.a3clients
        assert len(requests) == 1
        assert stop.is_set() == (case == "stop")
        if case != "retry":
            assert disconnected.wait(0.4)
    finally:
        server.shutdown()
        server.server_close()
        thread.join()
        if stopper is not None:
            stopper.join(2)
