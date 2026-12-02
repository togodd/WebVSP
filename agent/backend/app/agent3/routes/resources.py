"""Agent resources endpoints."""

from __future__ import annotations
from pathlib import Path
from typing import Any
import shutil
import tempfile
import zipfile
from fastapi import APIRouter, File, HTTPException, Request, UploadFile
from app.agent3 import knowledge, skills
from app.agent3.models import MemoryItem, new_id

from app.agent3.routes.schemas import (
    ApprovalIn,
    IngestIn,
    SearchIn,
    SkillInstallIn,
    SkillActionIn,
    AssetIn,
    AssetFromProjectIn,
    MemoryIn,
)
from app.agent3.routes.context import ctx


MAX_KNOWLEDGE_BYTES = 25 * 1024 * 1024
MAX_SKILL_ZIP_BYTES = 20 * 1024 * 1024
MAX_SKILL_UNPACKED_BYTES = 50 * 1024 * 1024
MAX_SKILL_FILES = 500
MAX_ASSET_BYTES = 128 * 1024 * 1024


async def _read_upload(file: UploadFile, limit: int, message: str) -> bytes:
    data = await file.read(limit + 1)
    if len(data) > limit:
        raise HTTPException(status_code=413, detail={"code": "PAYLOAD_TOO_LARGE", "message": message})
    return data


def build_router() -> APIRouter:
    router = APIRouter()

    @router.post("/knowledge/ingest")
    def ingest(body: IngestIn, request: Request) -> dict[str, Any]:
        _, store = ctx(request)
        try:
            return knowledge.ingest(
                store,
                body.project_id,
                body.collection,
                store.resolve_data_path(body.path),
            )
        except (OSError, ValueError) as error:
            raise HTTPException(status_code=422, detail=str(error)) from error

    @router.get("/grants")
    def list_grants(project_id: str, request: Request) -> list[dict[str, Any]]:
        _, store = ctx(request)
        return store.list_grants(project_id)

    @router.delete("/grants/{grant_id}")
    def delete_grant(grant_id: str, request: Request) -> dict[str, Any]:
        _, store = ctx(request)
        store.delete_grant(grant_id)
        return {"deleted": grant_id}

    def _uploads_dir(state: Any) -> Path:
        path = state.settings.home / "uploads"
        path.mkdir(parents=True, exist_ok=True)
        return path

    def _upload_target(state: Any, project_id: str, filename: str) -> Path:
        """Keep the original file name inside a per-upload folder."""
        safe = Path(filename or "upload").name.replace("\x00", "")[-120:] or "upload"
        folder = _uploads_dir(state) / project_id / new_id("up_")
        folder.mkdir(parents=True, exist_ok=True)
        return folder / safe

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

    @router.post("/skills/upload")
    async def upload_skill(
        project_id: str, request: Request, file: UploadFile = File(...)
    ) -> dict[str, Any]:
        state, store = ctx(request)
        if Path(file.filename or "").suffix.lower() != ".zip":
            raise HTTPException(
                status_code=415,
                detail={"code": "UNSUPPORTED_TYPE", "message": "Skill 需要上传 zip 包"},
            )
        work = Path(tempfile.mkdtemp(prefix="skill-upload-"))
        archive = work / "skill.zip"
        archive.write_bytes(await _read_upload(file, MAX_SKILL_ZIP_BYTES, "Skill zip 超过 20 MiB"))
        target = work / "package"
        target.mkdir()
        permanent = _uploads_dir(state) / project_id / new_id("skill_")
        try:
            with zipfile.ZipFile(archive) as bundle:
                infos = bundle.infolist()
                if len(infos) > MAX_SKILL_FILES or sum(max(0, info.file_size) for info in infos) > MAX_SKILL_UNPACKED_BYTES:
                    raise ValueError("zip 解压后超过 50 MiB 或 500 个文件")
                for info in infos:
                    name = Path(info.filename)
                    if name.is_absolute() or ".." in name.parts:
                        raise ValueError("zip 包含越界路径")
                    if (info.external_attr >> 16) & 0o170000 == 0o120000:
                        raise ValueError("zip 不能包含符号链接")
                bundle.extractall(target)
            roots = [item for item in target.iterdir() if item.is_dir()]
            package = (
                roots[0]
                if len(roots) == 1 and len(list(target.iterdir())) == 1
                else target
            )
            if not (package / "SKILL.md").is_file():
                raise ValueError("zip 根目录需要 SKILL.md")
            permanent.mkdir(parents=True, exist_ok=True)
            shutil.copytree(package, permanent, dirs_exist_ok=True)
            result = skills.install(store, project_id, permanent)
        except (ValueError, zipfile.BadZipFile) as error:
            shutil.rmtree(work, ignore_errors=True)
            shutil.rmtree(permanent, ignore_errors=True)
            raise HTTPException(
                status_code=422,
                detail={"code": "SKILL_INVALID", "message": str(error)[:300]},
            )
        shutil.rmtree(work, ignore_errors=True)
        result["path"] = str(permanent)
        return result

    @router.post("/assets/upload")
    async def upload_asset(
        project_id: str, request: Request, file: UploadFile = File(...)
    ) -> dict[str, Any]:
        state, store = ctx(request)
        suffix = Path(file.filename or "").suffix.lower()
        if suffix not in (".vsp3", ".adb"):
            raise HTTPException(
                status_code=415,
                detail={
                    "code": "UNSUPPORTED_TYPE",
                    "message": "几何资产支持 .vsp3 或 .adb",
                },
            )
        target = _upload_target(state, project_id, file.filename or f"asset{suffix}")
        target.write_bytes(await _read_upload(file, MAX_ASSET_BYTES, "几何资产超过 128 MiB"))
        asset_id = new_id("as_")
        with store._connect() as connection:
            connection.execute(
                "INSERT INTO a3_assets (id, project_id, name, revision, parent_revision,"
                " artifact_id, sha256, units, created_at) VALUES (?, ?, ?, 1, NULL, ?, NULL, 'm', datetime('now'))",
                (asset_id, project_id, file.filename or target.name, str(target)),
            )
        return {
            "id": asset_id,
            "name": file.filename,
            "path": str(target),
            "revision": 1,
        }

    @router.get("/knowledge/embedder")
    def embedder_info(request: Request) -> dict[str, Any]:
        _, store = ctx(request)
        from app.agent3.embeddings import current

        active = current()
        return {
            "provider": active.name,
            "dim": active.dim,
            "vectors": store.vec_enabled,
            "rebuilt": store.vec_rebuilt,
        }

    @router.post("/knowledge/reindex")
    def reindex(request: Request, project_id: str | None = None) -> dict[str, Any]:
        _, store = ctx(request)
        try:
            return knowledge.reindex(store, project_id)
        except ValueError as error:
            raise HTTPException(status_code=502, detail=str(error)) from error

    @router.post("/knowledge/remove")
    def remove_source(source_id: str, request: Request) -> dict[str, Any]:
        _, store = ctx(request)
        knowledge.remove(store, source_id)
        return {
            "source_id": source_id,
            "status": knowledge.source_status(store, source_id),
        }

    @router.get("/knowledge/sources")
    def list_sources(
        project_id: str, request: Request, include_reference: bool = False
    ) -> list[dict[str, Any]]:
        _, store = ctx(request)
        with store._connect() as connection:
            if include_reference:
                rows = connection.execute(
                    "SELECT id, collection, project_id, path, status, generation, created_at"
                    " FROM a3_knowledge_sources WHERE project_id IN (?, ?) ORDER BY created_at DESC",
                    (project_id, knowledge.REFERENCE_PROJECT),
                ).fetchall()
            else:
                rows = connection.execute(
                    "SELECT id, collection, project_id, path, status, generation, created_at"
                    " FROM a3_knowledge_sources WHERE project_id = ? ORDER BY created_at DESC",
                    (project_id,),
                ).fetchall()
        return [dict(row) for row in rows]

    @router.post("/knowledge/search")
    def search(body: SearchIn, request: Request) -> dict[str, Any]:
        _, store = ctx(request)
        chunks = knowledge.search(store, body.project_id, body.query, body.limit, collection=body.collection)
        return {
            "results": [chunk.model_dump(mode="json") for chunk in chunks],
            "citations": [
                knowledge.cite(chunk).model_dump(mode="json") for chunk in chunks
            ],
        }

    @router.post("/skills/install")
    def install_skill(body: SkillInstallIn, request: Request) -> dict[str, Any]:
        _, store = ctx(request)
        try:
            return skills.install(
                store, body.project_id, store.resolve_data_path(body.path), body.enable
            )
        except (OSError, ValueError) as error:
            raise HTTPException(status_code=422, detail=str(error)) from error

    @router.post("/skills/trial")
    def trial_skill(body: SkillActionIn, request: Request) -> dict[str, Any]:
        _, store = ctx(request)
        try:
            return skills.trial(store, body.project_id, body.name)
        except ValueError as error:
            raise HTTPException(status_code=409, detail=str(error)) from error

    @router.post("/skills/diff")
    def diff_skill(body: SkillActionIn, request: Request) -> dict[str, Any]:
        _, store = ctx(request)
        try:
            return skills.diff(store, body.project_id, body.name)
        except ValueError as error:
            raise HTTPException(status_code=404, detail=str(error)) from error

    @router.post("/skills/enable")
    def enable_skill(body: SkillActionIn, request: Request) -> dict[str, Any]:
        _, store = ctx(request)
        try:
            return skills.enable(store, body.project_id, body.name)
        except ValueError as error:
            raise HTTPException(status_code=409, detail=str(error)) from error

    @router.post("/skills/revoke")
    def revoke_skill(body: SkillActionIn, request: Request) -> dict[str, Any]:
        _, store = ctx(request)
        return skills.revoke(store, body.project_id, body.name)

    @router.get("/skills")
    def list_skills(project_id: str, request: Request) -> list[dict[str, Any]]:
        _, store = ctx(request)
        return skills.list_skills(store, project_id)

    @router.post("/assets")
    def add_asset(body: AssetIn, request: Request) -> dict[str, Any]:
        _, store = ctx(request)
        from app.agent3.models import new_id

        asset_id = new_id("as_")
        with store._connect() as connection:
            connection.execute(
                "INSERT INTO a3_assets (id, project_id, name, revision, parent_revision, artifact_id, sha256, units, created_at)"
                " VALUES (?, ?, ?, ?, ?, ?, NULL, ?, datetime('now'))",
                (
                    asset_id,
                    body.project_id,
                    body.name,
                    body.revision,
                    body.parent_revision,
                    body.artifact_id,
                    body.units,
                ),
            )
        return {"id": asset_id, "name": body.name, "revision": body.revision}

    @router.post("/assets/from-project")
    def asset_from_project(
        body: AssetFromProjectIn, request: Request
    ) -> dict[str, Any]:
        """Register the project's latest exported geometry as a versioned asset."""
        state, store = ctx(request)
        project = state.database.get_project(body.project_id)
        if project is None:
            raise HTTPException(status_code=404, detail="project not found")
        geometry = state._latest_geometry(body.project_id)
        if geometry is None:
            raise HTTPException(
                status_code=409,
                detail={"code": "NO_GEOMETRY", "message": "这个项目还没有导出过几何"},
            )
        from app.agent3.models import new_id

        existing = 0
        with store._connect() as connection:
            row = connection.execute(
                "SELECT MAX(revision) AS r FROM a3_assets WHERE project_id = ? AND name = ?",
                (body.project_id, body.name or project.name),
            ).fetchone()
            existing = int(row["r"] or 0)
        asset_id = new_id("as_")
        revision = existing + 1
        with store._connect() as connection:
            connection.execute(
                "INSERT INTO a3_assets (id, project_id, name, revision, parent_revision,"
                " artifact_id, sha256, units, created_at) VALUES (?, ?, ?, ?, ?, ?, NULL, 'm', datetime('now'))",
                (
                    asset_id,
                    body.project_id,
                    body.name or project.name,
                    revision,
                    existing or None,
                    geometry["id"],
                ),
            )
        return {
            "id": asset_id,
            "name": body.name or project.name,
            "revision": revision,
            "artifact_id": geometry["id"],
        }

    @router.get("/assets")
    def list_assets(project_id: str, request: Request) -> list[dict[str, Any]]:
        _, store = ctx(request)
        with store._connect() as connection:
            rows = connection.execute(
                "SELECT * FROM a3_assets WHERE project_id = ? ORDER BY created_at DESC",
                (project_id,),
            ).fetchall()
        return [dict(row) for row in rows]

    @router.post("/memory")
    def propose_memory(body: MemoryIn, request: Request) -> dict[str, Any]:
        _, store = ctx(request)
        item = MemoryItem(project_id=body.project_id, kind=body.kind, text=body.text)  # type: ignore[arg-type]
        return store.save_memory(item).model_dump(mode="json")

    @router.get("/memory")
    def list_memory(
        project_id: str, request: Request, status: str | None = None
    ) -> list[dict[str, Any]]:
        _, store = ctx(request)
        return [
            item.model_dump(mode="json")
            for item in store.list_memory(project_id, status)
        ]

    @router.post("/memory/{item_id}/forget")
    def forget_memory(item_id: str, request: Request) -> dict[str, Any]:
        _, store = ctx(request)
        store.set_memory_status(item_id, "forgotten")
        return {"ok": True, "status": "forgotten"}

    @router.post("/memory/{item_id}/decide")
    def decide_memory(
        item_id: str, body: ApprovalIn, request: Request
    ) -> dict[str, Any]:
        _, store = ctx(request)
        store.set_memory_status(item_id, "approved" if body.approved else "rejected")
        return {"ok": True, "status": "approved" if body.approved else "rejected"}

    return router
