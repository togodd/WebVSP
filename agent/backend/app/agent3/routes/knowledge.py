"""Agent knowledge endpoints."""
from __future__ import annotations
from app.agent3.routes.context import ctx
from codecs import getincrementaldecoder
from pathlib import Path
from typing import Any
from fastapi import APIRouter, File, HTTPException, Request, UploadFile
from app.agent3 import knowledge

from app.agent3.routes.schemas import (
    IngestIn,
    SearchIn,
    SafeSettingsRoute,
)
from app.agent3.routes.uploads import _read_upload, _upload_target
MAX_KNOWLEDGE_BYTES = 25 * 1024 * 1024
MAX_SKILL_ZIP_BYTES = 20 * 1024 * 1024
MAX_SKILL_UNPACKED_BYTES = 50 * 1024 * 1024
MAX_SKILL_FILES = 500
MAX_ASSET_BYTES = 128 * 1024 * 1024


def build_router() -> APIRouter:
    router = APIRouter(route_class=SafeSettingsRoute)

    @router.post("/knowledge/ingest")
    def ingest(body: IngestIn, request: Request) -> dict[str, Any]:
        _, store = ctx(request)
        try:
            return knowledge.ingest(
                store,
                body.project_id,
                body.collection,
                store.resolve_contained_data_path(body.path),
            )
        except (OSError, ValueError) as error:
            raise HTTPException(status_code=422, detail=str(error)) from error

    @router.post("/knowledge/upload")
    async def upload_knowledge(
        project_id: str,
        request: Request,
        file: UploadFile = File(...),
        collection: str = "default",
    ) -> dict[str, Any]:
        state, store = ctx(request)
        suffix = Path(file.filename or "").suffix.lower()
        if suffix not in (".pdf", ".md", ".markdown", ".txt", ".rst", ".csv"):
            raise HTTPException(
                status_code=415,
                detail={
                    "code": "UNSUPPORTED_TYPE",
                    "message": "知识库支持 PDF、Markdown 或 TXT",
                },
            )
        target = _upload_target(state, project_id, file.filename or f"upload{suffix}")
        target.write_bytes(await _read_upload(file, MAX_KNOWLEDGE_BYTES, "知识文件超过 25 MiB"))
        try:
            result = knowledge.ingest(store, project_id, collection, target)
        except ValueError as error:
            target.unlink(missing_ok=True)
            raise HTTPException(
                status_code=422,
                detail={"code": "INGEST_FAILED", "message": str(error)[:300]},
            )
        return result

    @router.post("/knowledge/reindex")
    def reindex(request: Request, project_id: str | None = None) -> dict[str, Any]:
        _, store = ctx(request)
        try:
            return knowledge.reindex(store, project_id)
        except ValueError:
            raise HTTPException(status_code=502, detail={
                "code": "REINDEX_FAILED", "message": "无法重建嵌入索引。",
            }) from None

    @router.post("/knowledge/remove")
    def remove_source(source_id: str, request: Request, project_id: str | None = None) -> dict[str, Any]:
        _, store = ctx(request)
        with store._connect() as connection:
            row = connection.execute(
                "SELECT project_id FROM a3_knowledge_sources WHERE id = ?", (source_id,)
            ).fetchone()
        if row is not None and project_id is not None and row["project_id"] != project_id:
            raise HTTPException(status_code=404, detail="Knowledge source not found in this project")
        if row is not None and row["project_id"] == knowledge.REFERENCE_PROJECT:
            raise HTTPException(
                status_code=403,
                detail={"code": "REFERENCE_SOURCE_IMMUTABLE", "message": "系统参考库资料为只读，不能移除。"},
            )
        from app.agent3.prior_knowledge import is_builtin_id

        if is_builtin_id(store, source_id):
            raise HTTPException(status_code=403, detail={"code": "BUILTIN_SOURCE_IMMUTABLE", "message": "Built-in engineering priors are read-only"})
        knowledge.remove(store, source_id)
        return {
            "source_id": source_id,
            "status": knowledge.source_status(store, source_id),
        }

    @router.get("/knowledge/sources")
    def list_sources(
        project_id: str,
        request: Request,
        include_reference: bool = False,
        include_inactive: bool = False,
    ) -> list[dict[str, Any]]:
        _, store = ctx(request)
        query = (
            "SELECT id, collection, project_id, path, status, generation, created_at"
            " FROM a3_knowledge_sources WHERE project_id"
        )
        params: list[Any] = []
        if include_reference:
            query += " IN (?, ?)"
            params.extend((project_id, knowledge.REFERENCE_PROJECT))
        else:
            query += " = ?"
            params.append(project_id)
        if not include_inactive:
            query += " AND status = 'active'"
        query += " ORDER BY created_at DESC"
        with store._connect() as connection:
            rows = connection.execute(query, params).fetchall()
        return [dict(row) for row in rows]

    @router.post("/knowledge/search")
    def search(body: SearchIn, request: Request) -> dict[str, Any]:
        _, store = ctx(request)
        chunks = knowledge.search(store, body.project_id, body.query, body.limit, collection=body.collection)
        from app.agent3.prior_knowledge import COLLECTION, NEXT_ACTION, NO_MATCH

        return {
            **({"collection": COLLECTION, "next_action": NEXT_ACTION if chunks else NO_MATCH}
               if body.collection == COLLECTION else {}),
            "results": [chunk.model_dump(mode="json") for chunk in chunks],
            "citations": [
                knowledge.cite(chunk).model_dump(mode="json") for chunk in chunks
            ],
        }

    @router.get("/knowledge/sources/{source_id}/content")
    def knowledge_content(source_id: str, project_id: str, request: Request) -> dict[str, Any]:
        _, store = ctx(request)
        with store._connect() as connection:
            row = connection.execute(
                "SELECT project_id, path FROM a3_knowledge_sources WHERE id=? AND project_id IN (?, ?) AND status='active'",
                (source_id, project_id, knowledge.REFERENCE_PROJECT),
            ).fetchone()
        if row is None:
            raise HTTPException(status_code=404, detail="Knowledge source not found")
        raw_path = row["path"]
        try:
            path = store.resolve_contained_data_path(raw_path)
        except ValueError:
            if row["project_id"] == knowledge.REFERENCE_PROJECT:
                agent_root = Path(__file__).resolve().parents[4]
                allowed_roots = ((agent_root / "docs").resolve(), (agent_root / "packs").resolve())
                candidate = store.resolve_data_path(raw_path)
                try:
                    resolved = candidate.resolve(strict=True)
                except OSError:
                    raise HTTPException(status_code=404, detail="Knowledge source file not found") from None
                if not any(resolved.is_relative_to(r) for r in allowed_roots):
                    raise HTTPException(status_code=403, detail="Knowledge source path outside allowed directory") from None
                path = resolved
            else:
                raise HTTPException(status_code=403, detail="Knowledge source path outside agent data directory") from None
        if path.suffix.lower() not in {".md", ".markdown", ".txt"}:
            raise HTTPException(status_code=415, detail="Only Markdown and plain text can be previewed")
        limit = 64 * 1024
        try:
            if not path.is_file() or path.is_symlink():
                raise FileNotFoundError
            with path.open("rb") as stream:
                raw = stream.read(limit + 1)
        except OSError:
            raise HTTPException(status_code=404, detail="Knowledge source file not found") from None
        truncated = len(raw) > limit
        try:
            body = getincrementaldecoder("utf-8-sig")().decode(raw[:limit], final=not truncated)
        except UnicodeDecodeError:
            raise HTTPException(status_code=415, detail="Preview requires UTF-8 text") from None
        if "\0" in body:
            raise HTTPException(status_code=415, detail="Preview requires text")
        return {"id": source_id, "name": path.name, "body": body, "truncated": truncated}

    return router
