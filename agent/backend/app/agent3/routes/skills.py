"""Agent skills endpoints."""
from __future__ import annotations
from app.agent3.routes.context import ctx
from pathlib import Path
from typing import Any
import shutil
import tempfile
import zipfile
from fastapi import APIRouter, File, HTTPException, Request, UploadFile
from app.agent3 import skill_custom, skill_parser, skill_registry
from app.agent3.models import new_id

from app.agent3.routes.schemas import (
    SkillInstallIn,
    SkillActionIn,
    SkillCreateIn,
    SkillToggleIn,
    SafeSettingsRoute,
)
from app.agent3.routes.uploads import _uploads_dir, _read_upload, safe_project_dir
MAX_KNOWLEDGE_BYTES = 25 * 1024 * 1024
MAX_SKILL_ZIP_BYTES = 20 * 1024 * 1024
MAX_SKILL_UNPACKED_BYTES = 50 * 1024 * 1024
MAX_SKILL_FILES = 500
MAX_ASSET_BYTES = 128 * 1024 * 1024

def _skill_http(error: Exception, *, fallback: int = 422) -> HTTPException:
    if isinstance(error, skill_parser.SkillPolicyError):
        return HTTPException(
            status_code=error.status_code,
            detail={"code": error.code, "message": str(error)},
        )
    return HTTPException(status_code=fallback, detail={"code": "SKILL_INVALID", "message": str(error)[:300]})



def build_router() -> APIRouter:
    router = APIRouter(route_class=SafeSettingsRoute)

    def _installed_skill(store: Any, project_id: str, skill_id: str) -> dict[str, Any]:
        for item in skill_registry.list_skills(store, project_id, include_archived=True):
            if item["id"] == skill_id:
                return item
        raise HTTPException(
            status_code=500,
            detail={"code": "SKILL_LOOKUP_FAILED", "message": "Skill 已安装但无法读回"},
        )

    def _install_uploaded(
        store: Any, project_id: str, permanent: Path, auto_enable: bool
    ) -> dict[str, Any]:
        result = skill_registry.install(store, project_id, permanent, enable=False)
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
        trial = skill_registry.trial(store, project_id, result["name"])
        if not trial.get("passed"):
            return {
                **result,
                "builtin": False,
                "readonly": False,
                "source": "custom",
                "message": "包校验未通过，已保留为待校验状态。",
            }
        skill_registry.enable(store, project_id, result["name"])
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
            project_dir = safe_project_dir(_uploads_dir(state), project_id)
            permanent = project_dir / new_id("skill_")
            permanent.mkdir(parents=True, exist_ok=True)
            try:
                if text.startswith("---"):
                    (permanent / "SKILL.md").write_text(text, encoding="utf-8")
                else:
                    name = skill_custom._slug_name(file.filename or "skill.md")
                    if not skill_parser.NAME.match(name) or not 2 <= len(name) <= 64:
                        raise ValueError("文件名需能转换为 2–64 位小写 kebab-case 名称")
                    first = next((line.strip().lstrip("#").strip() for line in text.splitlines()
                                  if line.strip()), "")
                    description = (first or f"Methods imported from {Path(file.filename or 'skill.md').name}")[:300]
                    (permanent / "SKILL.md").write_text(
                        skill_parser.build_skill_document(name, description, text), encoding="utf-8"
                    )
                result = _install_uploaded(store, project_id, permanent, auto_enable)
            except skill_parser.SkillPolicyError as error:
                shutil.rmtree(permanent, ignore_errors=True)
                raise _skill_http(error, fallback=error.status_code) from error
            except (OSError, ValueError) as error:
                shutil.rmtree(permanent, ignore_errors=True)
                raise _skill_http(error) from error
            result["path"] = str(permanent)
            return result

        project_dir = safe_project_dir(_uploads_dir(state), project_id)
        work = Path(tempfile.mkdtemp(prefix="skill-upload-"))
        archive = work / "skill.zip"
        archive.write_bytes(await _read_upload(file, MAX_SKILL_ZIP_BYTES, "Skill zip 超过 20 MiB"))
        target = work / "package"
        target.mkdir()
        target_resolved = target.resolve()
        permanent = project_dir / new_id("skill_")
        try:
            with zipfile.ZipFile(archive) as bundle:
                infos = bundle.infolist()
                if len(infos) > MAX_SKILL_FILES:
                    raise ValueError("zip 解压后超过 500 个文件")
                total_unpacked = 0
                for info in infos:
                    if (info.external_attr >> 16) & 0o170000 == 0o120000:
                        raise ValueError("zip 不能包含符号链接")
                    name = Path(info.filename)
                    if name.is_absolute() or ".." in name.parts or "\x00" in info.filename:
                        raise ValueError("zip 包含越界路径")
                    dest = (target / name).resolve()
                    if not dest.is_relative_to(target_resolved):
                        raise ValueError("zip 包含越界路径")
                    if info.is_dir():
                        dest.mkdir(parents=True, exist_ok=True)
                        continue
                    dest.parent.mkdir(parents=True, exist_ok=True)
                    with bundle.open(info, "r") as src, dest.open("wb") as dst:
                        while True:
                            chunk = src.read(65536)
                            if not chunk:
                                break
                            total_unpacked += len(chunk)
                            if total_unpacked > MAX_SKILL_UNPACKED_BYTES:
                                raise ValueError("zip 实际解压体积超过 50 MiB")
                            dst.write(chunk)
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
        except skill_parser.SkillPolicyError as error:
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
            return skill_custom.create_inline_skill(
                store,
                _uploads_dir(state),
                body.project_id,
                name=body.name,
                description=body.description,
                body=body.body,
                auto_enable=body.auto_enable,
            )
        except skill_parser.SkillPolicyError as error:
            raise _skill_http(error, fallback=error.status_code) from error
        except (OSError, ValueError) as error:
            raise _skill_http(error) from error

    @router.post("/skills/install")
    def install_skill(body: SkillInstallIn, request: Request) -> dict[str, Any]:
        _, store = ctx(request)
        try:
            return skill_registry.install(
                store, body.project_id, store.resolve_contained_data_path(body.path), body.enable
            )
        except skill_parser.SkillPolicyError as error:
            raise _skill_http(error, fallback=error.status_code) from error
        except (OSError, ValueError) as error:
            raise _skill_http(error) from error

    @router.post("/skills/trial")
    def trial_skill(body: SkillActionIn, request: Request) -> dict[str, Any]:
        _, store = ctx(request)
        try:
            return skill_registry.trial(store, body.project_id, body.name)
        except skill_parser.SkillPolicyError as error:
            raise _skill_http(error, fallback=error.status_code) from error
        except ValueError as error:
            raise HTTPException(status_code=409, detail=str(error)) from error

    @router.post("/skills/diff")
    def diff_skill(body: SkillActionIn, request: Request) -> dict[str, Any]:
        _, store = ctx(request)
        try:
            return skill_registry.diff(store, body.project_id, body.name)
        except ValueError as error:
            raise HTTPException(status_code=404, detail=str(error)) from error

    @router.post("/skills/enable")
    def enable_skill(body: SkillActionIn, request: Request) -> dict[str, Any]:
        _, store = ctx(request)
        try:
            return skill_registry.enable(store, body.project_id, body.name)
        except skill_parser.SkillPolicyError as error:
            raise _skill_http(error, fallback=error.status_code) from error
        except ValueError as error:
            raise HTTPException(status_code=409, detail=str(error)) from error

    @router.post("/skills/revoke")
    def revoke_skill(body: SkillActionIn, request: Request) -> dict[str, Any]:
        _, store = ctx(request)
        try:
            return skill_registry.revoke(store, body.project_id, body.name)
        except skill_parser.SkillPolicyError as error:
            raise _skill_http(error, fallback=error.status_code) from error
        except ValueError as error:
            raise HTTPException(status_code=409, detail=str(error)) from error

    @router.get("/skills")
    def list_skills(
        project_id: str, request: Request, include_archived: bool = False
    ) -> list[dict[str, Any]]:
        _, store = ctx(request)
        return skill_registry.list_skills(store, project_id, include_archived=include_archived)

    @router.get("/skills/{skill_id}/content")
    def skill_content(
        skill_id: str, project_id: str, request: Request
    ) -> dict[str, Any]:
        _, store = ctx(request)
        try:
            return skill_custom.read_skill_content(store, project_id, skill_id)
        except skill_parser.SkillPolicyError as error:
            raise _skill_http(error, fallback=error.status_code) from error
        except (OSError, ValueError) as error:
            raise _skill_http(error) from error

    @router.get("/skills/{skill_id}/reference")
    def skill_reference(skill_id: str, project_id: str, path: str, request: Request) -> dict[str, Any]:
        _, store = ctx(request)
        try:
            return skill_custom.read_skill_reference(store, project_id, skill_id, path)
        except skill_parser.SkillPolicyError as error:
            raise _skill_http(error, fallback=error.status_code) from None
        except (OSError, ValueError) as error:
            raise _skill_http(error) from None

    @router.post("/skills/{skill_id}/toggle")
    def toggle_skill(
        skill_id: str, body: SkillToggleIn, request: Request
    ) -> dict[str, Any]:
        _, store = ctx(request)
        try:
            return skill_custom.set_custom_skill_enabled(
                store, body.project_id, skill_id, body.enabled
            )
        except skill_parser.SkillPolicyError as error:
            raise _skill_http(error, fallback=error.status_code) from error
        except (OSError, ValueError) as error:
            raise _skill_http(error) from error

    @router.delete("/skills/{skill_id}")
    def delete_skill(
        skill_id: str, project_id: str, request: Request
    ) -> dict[str, Any]:
        _, store = ctx(request)
        try:
            return skill_custom.delete_custom_skill(store, project_id, skill_id)
        except skill_parser.SkillPolicyError as error:
            raise _skill_http(error, fallback=error.status_code) from error
        except (OSError, ValueError) as error:
            raise _skill_http(error) from error

    return router
