"""Single-container static frontend hosting with cross-origin isolation and sandbox CSP."""
from __future__ import annotations

import mimetypes
import re
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException, Request, Response
from fastapi.responses import FileResponse, PlainTextResponse

_SANDBOX_WORKER_RE = re.compile(r"^/assets/sandbox\.worker-[\w-]+\.js$")
_IMMUTABLE_ASSET_RE = re.compile(r"^/assets/")
_RUNTIME_ASSET_RE = re.compile(r"^/(?:wasm|pyodide)/")

_MIME_OVERRIDES = {
    ".mjs": "application/javascript; charset=utf-8",
    ".js": "application/javascript; charset=utf-8",
    ".wasm": "application/wasm",
    ".css": "text/css; charset=utf-8",
    ".html": "text/html; charset=utf-8",
    ".svg": "image/svg+xml",
    ".json": "application/json; charset=utf-8",
    ".txt": "text/plain; charset=utf-8",
    ".whl": "application/octet-stream",
    ".zip": "application/zip",
    ".vsp3": "application/xml",
}

_ISOLATION_HEADERS: tuple[tuple[bytes, bytes], ...] = (
    (b"cross-origin-opener-policy", b"same-origin"),
    (b"cross-origin-embedder-policy", b"require-corp"),
    (b"cross-origin-resource-policy", b"same-origin"),
)

_HTTP_SECURITY_HEADERS: tuple[tuple[bytes, bytes], ...] = (
    *_ISOLATION_HEADERS,
    (b"x-content-type-options", b"nosniff"),
    (b"x-frame-options", b"SAMEORIGIN"),
    (b"referrer-policy", b"no-referrer"),
)


def sandbox_csp(origin: str, base_prefix: str = "/") -> str:
    """Build the exact worker CSP matching web/frontend/scripts/build/sandbox-policy.mjs."""
    clean_origin = origin.rstrip("/")
    prefix = "/" + base_prefix.strip("/") + "/" if base_prefix.strip("/") else "/"
    assets_url = f"{clean_origin}{prefix}assets/"
    pyodide_url = f"{clean_origin}{prefix}pyodide/"
    return (
        "default-src 'none'; "
        f"script-src 'unsafe-eval' 'wasm-unsafe-eval' {assets_url} {pyodide_url}; "
        f"connect-src {pyodide_url}; "
        "worker-src 'none'; base-uri 'none'; form-action 'none'"
    )


def cache_control_for(path: str) -> str:
    if _IMMUTABLE_ASSET_RE.match(path):
        return "public, max-age=31536000, immutable"
    if _RUNTIME_ASSET_RE.match(path):
        return "public, max-age=3600, must-revalidate"
    return "no-cache"


def _media_type_for(file_path: Path) -> str:
    override = _MIME_OVERRIDES.get(file_path.suffix.lower())
    if override:
        return override
    guessed, _ = mimetypes.guess_type(str(file_path))
    return guessed or "application/octet-stream"


def _header_value(scope: dict[str, Any], name: bytes) -> str:
    for key, value in scope.get("headers") or ():
        if key.lower() == name:
            return value.decode("latin1").strip()
    return ""


def _request_origin(scope: dict[str, Any]) -> str:
    proto = _header_value(scope, b"x-forwarded-proto").split(",")[0].strip() or str(scope.get("scheme") or "http")
    host = _header_value(scope, b"x-forwarded-host").split(",")[0].strip() or _header_value(scope, b"host")
    if not host:
        server = scope.get("server")
        if server:
            srv_host, srv_port = server
            default_port = 443 if proto == "https" else 80
            host = srv_host if srv_port in (None, default_port) else f"{srv_host}:{srv_port}"
        else:
            host = "localhost"
    return f"{proto}://{host}"


def _base_prefix(scope: dict[str, Any]) -> str:
    forwarded = _header_value(scope, b"x-forwarded-prefix").split(",")[0].strip()
    return forwarded or str(scope.get("root_path") or "/")


class IsolationHeadersMiddleware:
    """Ensure COOP/COEP/CORP and security headers survive 200, 404, 405, and WebSocket 101 responses."""

    def __init__(self, app: Any):
        self.app = app

    async def __call__(self, scope: dict[str, Any], receive: Any, send: Any) -> None:
        scope_type = scope.get("type")
        if scope_type not in {"http", "websocket"}:
            await self.app(scope, receive, send)
            return

        path = str(scope.get("path") or "/")
        is_sandbox = scope_type == "http" and bool(_SANDBOX_WORKER_RE.match(path))

        async def send_with_headers(message: dict[str, Any]) -> None:
            msg_type = message.get("type")
            if msg_type == "http.response.start":
                status_code = int(message.get("status") or 200)
                raw_headers = list(message.get("headers") or [])
                existing = {k.lower() for k, _ in raw_headers}
                for key, value in _HTTP_SECURITY_HEADERS:
                    if key not in existing:
                        raw_headers.append((key, value))
                if b"cache-control" not in existing and not path.startswith("/api/"):
                    cc = "no-store" if status_code >= 400 else cache_control_for(path)
                    raw_headers.append((b"cache-control", cc.encode("ascii")))
                if is_sandbox and status_code < 400 and b"content-security-policy" not in existing:
                    csp = sandbox_csp(_request_origin(scope), _base_prefix(scope))
                    raw_headers.append((b"content-security-policy", csp.encode("ascii")))
                message = {**message, "headers": raw_headers}
            elif msg_type == "websocket.accept":
                raw_headers = list(message.get("headers") or [])
                existing = {k.lower() for k, _ in raw_headers}
                for key, value in _ISOLATION_HEADERS:
                    if key not in existing:
                        raw_headers.append((key, value))
                message = {**message, "headers": raw_headers}
            await send(message)

        await self.app(scope, receive, send_with_headers)


def mount_static_frontend(app: FastAPI, static_root: Path) -> None:
    """Serve prebuilt WebVSP static files, WASM, Pyodide, and /healthz from FastAPI."""
    resolved_root = static_root.resolve()

    @app.api_route("/healthz", methods=["GET", "HEAD"], include_in_schema=False)
    def healthz(request: Request) -> Response:
        if request.method == "HEAD":
            return Response(status_code=200, media_type="text/plain")
        return PlainTextResponse("ok\n", status_code=200)

    @app.api_route("/", methods=["GET", "HEAD"], include_in_schema=False)
    @app.api_route("/{full_path:path}", methods=["GET", "HEAD"], include_in_schema=False)
    def serve_static(full_path: str = "") -> Response:
        rel = full_path.lstrip("/")
        if rel == "api" or rel.startswith("api/") or rel == "ws/host":
            raise HTTPException(status_code=404, detail="Not Found")
        target = (resolved_root / (rel or "index.html")).resolve()
        if not target.is_relative_to(resolved_root):
            raise HTTPException(status_code=404, detail="Not Found")
        if target.is_dir():
            target = (target / "index.html").resolve()
        if not target.is_file() or not target.is_relative_to(resolved_root):
            raise HTTPException(status_code=404, detail="Not Found")
        return FileResponse(target, media_type=_media_type_for(target))
