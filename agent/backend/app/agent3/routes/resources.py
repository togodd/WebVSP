"""Agent resources endpoints."""

from __future__ import annotations
from codecs import getincrementaldecoder
from pathlib import Path
from typing import Any
import shutil
import tempfile
import zipfile
from fastapi import APIRouter, File, HTTPException, Request, UploadFile
from app.agent3 import embeddings, knowledge, skills
from app.agent3.models import MemoryItem, new_id

from app.agent3.routes.schemas import (
    ApprovalIn,
    IngestIn,
    SearchIn,
    SkillInstallIn,
    SkillActionIn,
    SkillCreateIn,
    SkillToggleIn,
    AssetIn,
    AssetFromProjectIn,
    MemoryIn, EmbedderIn, PermissionPolicyIn, SafeSettingsRoute, endpoint_url, _key_hint,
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


def _skill_http(error: Exception, *, fallback: int = 422) -> HTTPException:
    if isinstance(error, skills.SkillPolicyError):
        return HTTPException(
            status_code=error.status_code,
            detail={"code": error.code, "message": str(error)},
        )
    return HTTPException(status_code=fallback, detail={"code": "SKILL_INVALID", "message": str(error)[:300]})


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

    def permission_payload(store, project_id):
        from app.agent3.permissions import DEFAULT_POLICY, DOMAINS

        policy = store.get_permission_policy(project_id)
        return {"project_id": project_id, **{domain: policy[domain] for domain in DEFAULT_POLICY},
                "domains": DOMAINS, "grants_count": len(store.list_grants(project_id))}

    @router.get("/permissions")
    def permissions(project_id: str, request: Request) -> dict[str, Any]:
        _, store = ctx(request)
        return permission_payload(store, project_id)

    @router.put("/permissions")
    def save_permissions(body: PermissionPolicyIn, request: Request) -> dict[str, Any]:
        _, store = ctx(request)
        store.save_permission_policy(body.project_id, body.model_dump(exclude={"project_id"}))
        return permission_payload(store, body.project_id)

    @router.post("/permissions/reset")
    def reset_permissions(project_id: str, request: Request, clear_grants: bool = False) -> dict[str, Any]:
        _, store = ctx(request)
        store.save_permission_policy(project_id, {}, clear_grants=clear_grants)
        return permission_payload(store, project_id)

    def _uploads_dir(state: Any) -> Path:
        path = state.settings.home / "uploads"
        path.mkdir(parents=True, exist_ok=True)
        return path

    def _upload_target(state: Any, project_id: str, filename: str) -> Path:
        """Keep the original file name inside a per-upload folder."""
        from app.agent3.prior_knowledge import BUILTIN_PROJECT

        if project_id == BUILTIN_PROJECT or Path(project_id).name != project_id or project_id in {"", ".", ".."}:
            raise HTTPException(status_code=403, detail="Invalid or read-only project scope")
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

    def _installed_skill(store: Any, project_id: str, skill_id: str) -> dict[str, Any]:
        for item in skills.list_skills(store, project_id, include_archived=True):
            if item["id"] == skill_id:
                return item
        raise HTTPException(
            status_code=500,
            detail={"code": "SKILL_LOOKUP_FAILED", "message": "Skill 已安装但无法读回"},
        )

    def _install_uploaded(
        store: Any, project_id: str, permanent: Path, auto_enable: bool
    ) -> dict[str, Any]:
        result = skills.install(store, project_id, permanent, enable=False)
        if not auto_enable:
            return {**result, "builtin": False, "readonly": False, "source": "custom"}
        if result.get("scripts"):
            return {
                **result,
                "builtin": False,
                "readonly": False,
                "source": "custom",
                "message": "包含脚本，仅支持纯方法文档；已保留为待校验状态。",
            }
        trial = skills.trial(store, project_id, result["name"])
        if not trial.get("passed"):
            return {
                **result,
                "builtin": False,
                "readonly": False,
                "source": "custom",
                "message": "包校验未通过，已保留为待校验状态。",
            }
        skills.enable(store, project_id, result["name"])
        return _installed_skill(store, project_id, result["id"])

    @router.post("/skills/upload")
    async def upload_skill(
        project_id: str,
        request: Request,
        file: UploadFile = File(...),
        auto_enable: bool = True,
    ) -> dict[str, Any]:
        state, store = ctx(request)
        suffix = Path(file.filename or "").suffix.lower()
        if suffix not in (".md", ".markdown", ".zip"):
            raise HTTPException(
                status_code=415,
                detail={"code": "UNSUPPORTED_TYPE", "message": "Skill 支持 .md、.markdown 或 .zip"},
            )
        if suffix in (".md", ".markdown"):
            raw = await _read_upload(file, 256 * 1024, "Skill Markdown 超过 256 KiB")
            try:
                text = raw.decode("utf-8")
            except UnicodeDecodeError as error:
                raise HTTPException(
                    status_code=422,
                    detail={"code": "SKILL_INVALID", "message": "Skill Markdown 必须是 UTF-8"},
                ) from error
            permanent = _uploads_dir(state) / project_id / new_id("skill_")
            permanent.mkdir(parents=True, exist_ok=True)
            try:
                if text.startswith("---"):
                    (permanent / "SKILL.md").write_text(text, encoding="utf-8")
                else:
                    name = skills._slug_name(file.filename or "skill.md")
                    if not skills.NAME.match(name) or not 2 <= len(name) <= 64:
                        raise ValueError("文件名需能转换为 2–64 位小写 kebab-case 名称")
                    first = next((line.strip().lstrip("#").strip() for line in text.splitlines()
                                  if line.strip()), "")
                    description = (first or f"Methods imported from {Path(file.filename or 'skill.md').name}")[:300]
                    (permanent / "SKILL.md").write_text(
                        skills.build_skill_document(name, description, text), encoding="utf-8"
                    )
                result = _install_uploaded(store, project_id, permanent, auto_enable)
            except skills.SkillPolicyError as error:
                shutil.rmtree(permanent, ignore_errors=True)
                raise _skill_http(error, fallback=error.status_code) from error
            except (OSError, ValueError) as error:
                shutil.rmtree(permanent, ignore_errors=True)
                raise _skill_http(error) from error
            result["path"] = str(permanent)
            return result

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
            result = _install_uploaded(store, project_id, permanent, auto_enable)
        except skills.SkillPolicyError as error:
            shutil.rmtree(work, ignore_errors=True)
            shutil.rmtree(permanent, ignore_errors=True)
            raise _skill_http(error, fallback=error.status_code) from error
        except (OSError, ValueError, zipfile.BadZipFile) as error:
            shutil.rmtree(work, ignore_errors=True)
            shutil.rmtree(permanent, ignore_errors=True)
            raise _skill_http(error) from error
        shutil.rmtree(work, ignore_errors=True)
        result["path"] = str(permanent)
        return result

    @router.post("/skills/create")
    def create_skill(body: SkillCreateIn, request: Request) -> dict[str, Any]:
        state, store = ctx(request)
        try:
            return skills.create_inline_skill(
                store,
                _uploads_dir(state),
                body.project_id,
                name=body.name,
                description=body.description,
                body=body.body,
                auto_enable=body.auto_enable,
            )
        except skills.SkillPolicyError as error:
            raise _skill_http(error, fallback=error.status_code) from error
        except (OSError, ValueError) as error:
            raise _skill_http(error) from error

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

    def embedder_payload(store):
        active = store.embedder
        saved = store.embedder_settings()
        key = (saved or {}).get("api_key", "")
        mode = ("ollama" if isinstance(active, embeddings.OllamaEmbedder) else
                "openai_compat" if isinstance(active, embeddings.OpenAICompatEmbedder) else "lexical")
        return {"mode": mode, "base_url": getattr(active, "base_url", ""), "model": getattr(active, "model", ""),
                "dim": active.dim, "key_present": bool(key), "key_hint": _key_hint(key),
                "active_provider": active.name, "vectors": store.vec_enabled}

    def embedder_draft(state, store, body):
        if body.mode == "lexical":
            return body.mode, "", "", "", embeddings.FALLBACK_DIM
        saved = store.embedder_settings() or {}
        url = endpoint_url(body.base_url or (saved.get("base_url", "") if saved.get("mode") == body.mode else ""))
        model = body.model.strip() or (saved.get("model", "") if saved.get("mode") == body.mode else "")
        if not model:
            raise HTTPException(status_code=422, detail={"code": "NO_MODEL", "message": "请输入嵌入模型。"})
        from app.agent3.routes.provider import _active_provider, _key_for

        key = (body.api_key or "").strip() or _key_for(url, saved.get("base_url", ""), saved.get("api_key", ""))
        if body.reuse_provider_id:
            legacy = None if state.a3provider_fixed else store.provider_settings()
            if body.reuse_provider_id == _active_provider(state, store, legacy):
                selected = state.llm.config
                key = _key_for(url, selected.base_url, selected.api_key)
            else:
                provider = store.get_provider(body.reuse_provider_id)
                key = _key_for(url, provider["base_url"], provider["api_key"]) if provider else ""
            if not key:
                raise HTTPException(status_code=422, detail={
                    "code": "PROVIDER_KEY_UNAVAILABLE", "message": "该地址没有可复用的服务密钥。",
                })
        return body.mode, url, key if body.mode == "openai_compat" else "", model, body.dim

    def probe_embedder(mode, url, key, model):
        from app.models.provider_failure import ProviderFailure, classify

        try:
            if mode == "lexical":
                return embeddings.FALLBACK_DIM, 0
            if mode == "ollama":
                return embeddings.probe_ollama(url, model)
            return embeddings.probe_openai_compat(url, key, model)
        except Exception as error:
            failure = classify(error) or ProviderFailure("EMBEDDER_TEST_FAILED", "嵌入模型连接失败。")
            raise HTTPException(status_code=502, detail=failure.public()) from None

    @router.get("/embedder/config")
    def get_embedder(request: Request) -> dict[str, Any]:
        _, store = ctx(request)
        return embedder_payload(store)

    @router.put("/embedder/config")
    def save_embedder(body: EmbedderIn, request: Request) -> dict[str, Any]:
        state, store = ctx(request)
        mode, url, key, model, dim = embedder_draft(state, store, body)
        if dim is None:
            dim, _ = probe_embedder(mode, url, key, model)
        with state.a3embedder_lock:
            previous_dim = store.embedder.dim
            saved = store.save_embedder_settings(mode, url, key, model, dim)
            active = embeddings.from_settings(saved)
            store.apply_embedder(active)
            embeddings.set_embedder(active)
            return {**embedder_payload(store), "reindex_recommended": dim != previous_dim or store.vec_mismatch is not None}

    @router.post("/embedder/test")
    def test_embedder(request: Request, body: EmbedderIn | None = None) -> dict[str, Any]:
        state, store = ctx(request)
        payload = embedder_payload(store)
        mode, url, key, model, _ = embedder_draft(state, store, body or EmbedderIn.model_validate(payload))
        dim, latency = probe_embedder(mode, url, key, model)
        return {"ok": True, "dim": dim, "latency_ms": round(latency), "mode": mode, "model": model}

    @router.get("/knowledge/embedder")
    def embedder_info(request: Request) -> dict[str, Any]:
        _, store = ctx(request)
        active = store.embedder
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
        except ValueError:
            raise HTTPException(status_code=502, detail={
                "code": "REINDEX_FAILED", "message": "无法重建嵌入索引。",
            }) from None

    @router.post("/knowledge/remove")
    def remove_source(source_id: str, request: Request) -> dict[str, Any]:
        _, store = ctx(request)
        with store._connect() as connection:
            row = connection.execute(
                "SELECT project_id FROM a3_knowledge_sources WHERE id = ?", (source_id,)
            ).fetchone()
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
                "SELECT path FROM a3_knowledge_sources WHERE id=? AND project_id IN (?, ?) AND status='active'",
                (source_id, project_id, knowledge.REFERENCE_PROJECT),
            ).fetchone()
        if row is None:
            raise HTTPException(status_code=404, detail="Knowledge source not found")
        path = store.resolve_data_path(row["path"])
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

    @router.post("/skills/install")
    def install_skill(body: SkillInstallIn, request: Request) -> dict[str, Any]:
        _, store = ctx(request)
        try:
            return skills.install(
                store, body.project_id, store.resolve_data_path(body.path), body.enable
            )
        except skills.SkillPolicyError as error:
            raise _skill_http(error, fallback=error.status_code) from error
        except (OSError, ValueError) as error:
            raise _skill_http(error) from error

    @router.post("/skills/trial")
    def trial_skill(body: SkillActionIn, request: Request) -> dict[str, Any]:
        _, store = ctx(request)
        try:
            return skills.trial(store, body.project_id, body.name)
        except skills.SkillPolicyError as error:
            raise _skill_http(error, fallback=error.status_code) from error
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
        except skills.SkillPolicyError as error:
            raise _skill_http(error, fallback=error.status_code) from error
        except ValueError as error:
            raise HTTPException(status_code=409, detail=str(error)) from error

    @router.post("/skills/revoke")
    def revoke_skill(body: SkillActionIn, request: Request) -> dict[str, Any]:
        _, store = ctx(request)
        try:
            return skills.revoke(store, body.project_id, body.name)
        except skills.SkillPolicyError as error:
            raise _skill_http(error, fallback=error.status_code) from error
        except ValueError as error:
            raise HTTPException(status_code=409, detail=str(error)) from error

    @router.get("/skills")
    def list_skills(
        project_id: str, request: Request, include_archived: bool = False
    ) -> list[dict[str, Any]]:
        _, store = ctx(request)
        return skills.list_skills(store, project_id, include_archived=include_archived)

    @router.get("/skills/{skill_id}/content")
    def skill_content(
        skill_id: str, project_id: str, request: Request
    ) -> dict[str, Any]:
        _, store = ctx(request)
        try:
            return skills.read_skill_content(store, project_id, skill_id)
        except skills.SkillPolicyError as error:
            raise _skill_http(error, fallback=error.status_code) from error
        except (OSError, ValueError) as error:
            raise _skill_http(error) from error

    @router.get("/skills/{skill_id}/reference")
    def skill_reference(skill_id: str, project_id: str, path: str, request: Request) -> dict[str, Any]:
        _, store = ctx(request)
        try:
            return skills.read_skill_reference(store, project_id, skill_id, path)
        except skills.SkillPolicyError as error:
            raise _skill_http(error, fallback=error.status_code) from None
        except (OSError, ValueError) as error:
            raise _skill_http(error) from None

    @router.post("/skills/{skill_id}/toggle")
    def toggle_skill(
        skill_id: str, body: SkillToggleIn, request: Request
    ) -> dict[str, Any]:
        _, store = ctx(request)
        try:
            return skills.set_custom_skill_enabled(
                store, body.project_id, skill_id, body.enabled
            )
        except skills.SkillPolicyError as error:
            raise _skill_http(error, fallback=error.status_code) from error
        except (OSError, ValueError) as error:
            raise _skill_http(error) from error

    @router.delete("/skills/{skill_id}")
    def delete_skill(
        skill_id: str, project_id: str, request: Request
    ) -> dict[str, Any]:
        _, store = ctx(request)
        try:
            return skills.delete_custom_skill(store, project_id, skill_id)
        except skills.SkillPolicyError as error:
            raise _skill_http(error, fallback=error.status_code) from error
        except (OSError, ValueError) as error:
            raise _skill_http(error) from error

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
        item = MemoryItem(
            project_id=body.project_id,
            kind=body.kind,
            text=body.text,
            status="approved" if body.auto_approve else "proposed",
        )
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
        status = "approved" if body.approved else "rejected"
        edited = body.text.strip() if body.text is not None else None
        if body.approved and edited == "":
            raise HTTPException(status_code=422, detail={"code": "EMPTY_MEMORY", "message": "请输入记忆正文。"})
        store.decide_memory(item_id, status, edited if body.approved else None, body.kind if body.approved else None)
        return {"ok": True, "status": status}

    return router
