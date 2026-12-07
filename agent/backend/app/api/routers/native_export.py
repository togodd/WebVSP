"""Direct HTTP bridge for native vsp-worker health probing and CAD export (STEP/IGES/STL/DegenGeom)."""
from __future__ import annotations

import asyncio
import base64
import hashlib
import io
import json
import os
import re
import threading
import time
import urllib.error
import urllib.request
import zipfile
from typing import Any

from fastapi import APIRouter, File, Form, HTTPException, UploadFile
from fastapi.responses import Response

from app.agent3.design.analysis_products import _verify_export_product


_SUPPORTED_FORMATS = {
    "step", "step_stitch", "iges", "iges_stitch", "stl", "obj",
    "degen_geom", "gmsh", "cart3d", "plot3d", "dxf", "svg", "selig_airfoil",
}

_MIME_BY_EXT = {
    "stp": "application/step",
    "step": "application/step",
    "igs": "model/iges",
    "iges": "model/iges",
    "stl": "model/stl",
    "obj": "text/plain; charset=utf-8",
    "csv": "text/csv; charset=utf-8",
    "m": "text/plain; charset=utf-8",
    "svg": "image/svg+xml",
    "dxf": "application/dxf",
    "zip": "application/zip",
}

_PROBE_LOCK = threading.Lock()
_PROBE_CACHE: dict[str, tuple[float, dict[str, Any]]] = {}
_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def _worker_config() -> tuple[str, str]:
    url = os.environ.get("WEBVSP_NATIVE_WORKER_URL", "").strip().rstrip("/")
    mode = os.environ.get("WEBVSP_ENGINE_EXECUTOR", "").strip().lower()
    if mode not in {"browser", "auto", "native"}:
        mode = "auto" if url else "browser"
    return url, mode


def probe_native_worker(*, force: bool = False) -> dict[str, Any]:
    url, mode = _worker_config()
    if not url or mode == "browser":
        return {
            "configured": bool(url),
            "healthy": False,
            "executor_mode": mode,
            "step_export": False,
        }
    now = time.monotonic()
    with _PROBE_LOCK:
        cached = _PROBE_CACHE.get(url)
        if not force and cached and (now - cached[0]) < 5.0:
            return dict(cached[1])

    result: dict[str, Any] = {
        "configured": True,
        "healthy": False,
        "executor_mode": mode,
        "step_export": False,
    }
    try:
        req = urllib.request.Request(f"{url}/healthz", method="GET")
        with _OPENER.open(req, timeout=2.0) as resp:
            if resp.status == 200:
                payload = json.loads(resp.read().decode("utf-8"))
                result = {
                    "configured": True,
                    "healthy": bool(payload.get("ok", True)),
                    "executor_mode": mode,
                    "version": payload.get("version"),
                    "openmp_threads": payload.get("openmp_threads"),
                    "max_concurrency": payload.get("max_concurrency"),
                    "active_jobs": payload.get("active_jobs"),
                    "cache_bytes": payload.get("cache_bytes"),
                    "cache_max_bytes": payload.get("cache_max_bytes"),
                    "step_export": bool(payload.get("step_export", False)),
                }
    except Exception:
        result["healthy"] = False

    with _PROBE_LOCK:
        _PROBE_CACHE[url] = (now, dict(result))
    return result


def _execute_native_export(
    vsp3_bytes: bytes,
    fmt: str,
    geom_set: int,
    file_stem: str,
    export_options: dict[str, Any],
) -> tuple[bytes, str, str, dict[str, Any]]:
    url, mode = _worker_config()
    if not url or mode == "browser":
        raise HTTPException(
            status_code=503,
            detail={
                "code": "NATIVE_WORKER_UNAVAILABLE",
                "message": "Native OpenVSP worker is not enabled on this server.",
            },
        )
    sha = hashlib.sha256(vsp3_bytes).hexdigest()
    payload = json.dumps({
        "operation": "native_analysis",
        "timeout_s": 300,
        "args": {
            "snapshot_sha256": sha,
            "snapshot_base64": base64.b64encode(vsp3_bytes).decode("ascii"),
            "options": {
                "analysis": "export_cad",
                "export_format": fmt,
                "set": geom_set,
                "file_stem": file_stem,
                "export_options": export_options,
            },
        },
    }).encode("utf-8")
    req = urllib.request.Request(
        f"{url}/execute",
        data=payload,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with _OPENER.open(req, timeout=310) as resp:
            raw = json.loads(resp.read().decode("utf-8"))
    except urllib.error.URLError as exc:
        with _PROBE_LOCK:
            _PROBE_CACHE.pop(url, None)
        raise HTTPException(
            status_code=503,
            detail={
                "code": "NATIVE_WORKER_UNAVAILABLE",
                "message": f"Native OpenVSP worker unreachable: {exc.reason}",
            },
        ) from exc
    except TimeoutError as exc:
        raise HTTPException(
            status_code=504,
            detail={
                "code": "EXPORT_TIMEOUT",
                "message": "Native CAD export timed out.",
            },
        ) from exc

    if raw.get("ok") is False:
        code = str(raw.get("code") or "EXPORT_FAILED")
        status = 504 if code == "HOST_TIMEOUT" else 422
        raise HTTPException(
            status_code=status,
            detail={"code": code, "message": str(raw.get("message") or "Native CAD export failed.")},
        )

    products = raw.get("products") or []
    if not products:
        raise HTTPException(
            status_code=422,
            detail={"code": "EMPTY_EXPORT", "message": "Native CAD export produced no output file."},
        )

    if len(products) == 1:
        item = products[0]
        data = base64.b64decode(item["snapshot_base64"])
        filename = str(item.get("name") or f"{file_stem}.{fmt}")
        ext = filename.rsplit(".", 1)[-1].lower() if "." in filename else ""
        verification = _verify_export_product(filename, data)
        return data, filename, _MIME_BY_EXT.get(ext, "application/octet-stream"), verification

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for item in products:
            zf.writestr(str(item["name"]), base64.b64decode(item["snapshot_base64"]))
    out_bytes = buf.getvalue()
    return (
        out_bytes,
        f"{file_stem}_{fmt}.zip",
        "application/zip",
        {"format": "zip", "files": [str(item["name"]) for item in products], "size_bytes": len(out_bytes)},
    )


def build_router() -> APIRouter:
    router = APIRouter()

    @router.post("/api/native/export")
    async def native_export(
        file: UploadFile = File(...),
        format: str = Form("step"),
        set: int = Form(0),
        file_stem: str = Form("model"),
        options: str = Form("{}"),
    ) -> Response:
        fmt = format.strip().lower()
        if fmt not in _SUPPORTED_FORMATS:
            raise HTTPException(
                status_code=400,
                detail={"code": "INVALID_FORMAT", "message": f"Unsupported export format: {fmt}"},
            )
        if set < 0 or set > 999:
            raise HTTPException(
                status_code=400,
                detail={"code": "INVALID_SET", "message": "Geometry set must be between 0 and 999"},
            )
        try:
            parsed_opts = json.loads(options) if options.strip() else {}
            if not isinstance(parsed_opts, dict):
                raise ValueError("options must be a JSON object")
        except Exception as exc:
            raise HTTPException(
                status_code=400,
                detail={"code": "INVALID_OPTIONS", "message": f"Invalid export options JSON: {exc}"},
            ) from exc

        vsp3_bytes = await file.read()
        if not vsp3_bytes:
            raise HTTPException(
                status_code=400,
                detail={"code": "EMPTY_MODEL", "message": "Uploaded .vsp3 model is empty."},
            )
        safe_stem = re.sub(r"[^A-Za-z0-9._-]+", "_", file_stem.strip()).strip("._-") or "model"

        out_bytes, filename, media_type, verification = await asyncio.to_thread(
            _execute_native_export, vsp3_bytes, fmt, set, safe_stem, parsed_opts,
        )
        out_sha = hashlib.sha256(out_bytes).hexdigest()
        return Response(
            content=out_bytes,
            media_type=media_type,
            headers={
                "Content-Disposition": f'attachment; filename="{filename}"',
                "X-WebVSP-Export-Engine": "native_worker",
                "X-WebVSP-Export-Format": fmt,
                "X-WebVSP-Export-Filename": filename,
                "X-WebVSP-Export-SHA256": out_sha,
                "X-WebVSP-Export-Summary": json.dumps(verification, separators=(",", ":")),
                "Access-Control-Expose-Headers": (
                    "Content-Disposition, X-WebVSP-Export-Engine, X-WebVSP-Export-Format, "
                    "X-WebVSP-Export-Filename, X-WebVSP-Export-SHA256, X-WebVSP-Export-Summary"
                ),
            },
        )

    return router
