"""Direct HTTP bridge for native CAD export (STEP/IGES/STL/DegenGeom) via EngineExecutor transport."""
from __future__ import annotations

import asyncio
import base64
import hashlib
import io
import json
import re
import zipfile
from typing import Any

from fastapi import APIRouter, File, Form, HTTPException, UploadFile
from fastapi.responses import Response

from app.agent3.design.analysis_products import _verify_export_product
from app.agent3.engine_executor import (
    NativeWorkerUnavailable,
    native_worker_config,
    post_native_execute,
    probe_native_worker as probe_native_worker,
)
from app.agent3.tools import ToolError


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


def _execute_native_export(
    vsp3_bytes: bytes,
    fmt: str,
    geom_set: int,
    file_stem: str,
    export_options: dict[str, Any],
) -> tuple[bytes, str, str, dict[str, Any]]:
    url, mode = native_worker_config()
    if not url or mode == "browser":
        raise HTTPException(
            status_code=503,
            detail={
                "code": "NATIVE_WORKER_UNAVAILABLE",
                "message": "Native OpenVSP worker is not enabled on this server.",
            },
        )
    sha = hashlib.sha256(vsp3_bytes).hexdigest()
    args = {
        "snapshot_sha256": sha,
        "snapshot_base64": base64.b64encode(vsp3_bytes).decode("ascii"),
        "options": {
            "analysis": "export_cad",
            "export_format": fmt,
            "set": geom_set,
            "file_stem": file_stem,
            "export_options": export_options,
        },
    }
    try:
        raw = post_native_execute(url, "native_analysis", args, timeout_s=300)
    except NativeWorkerUnavailable as exc:
        raise HTTPException(
            status_code=503,
            detail={
                "code": "NATIVE_WORKER_UNAVAILABLE",
                "message": str(exc),
            },
        ) from exc
    except ToolError as exc:
        code = str(exc.data.get("code") or "EXPORT_FAILED")
        status = 504 if code == "HOST_TIMEOUT" else 422
        raise HTTPException(
            status_code=status,
            detail={"code": "EXPORT_TIMEOUT" if status == 504 else code, "message": str(exc)},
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

        from app.agent3.routes.uploads import _read_upload

        vsp3_bytes = await _read_upload(file, 128 * 1024 * 1024, "Uploaded .vsp3 model exceeds 128 MiB.")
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
