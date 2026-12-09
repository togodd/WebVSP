"""Custom project skill authoring, toggling, deletion, and content readers."""
from __future__ import annotations

import re
import shutil
from pathlib import Path
from typing import Any

from app.agent3.models import new_id
from app.agent3.store import AgentStore

from .skill_parser import (
    MAX_DESCRIPTION_CHARS,
    MAX_INLINE_BODY_BYTES,
    NAME,
    SkillPolicyError,
    build_skill_document,
    list_references,
    list_scripts,
    load_reference,
    parse_skill,
    validate_package,
)
from .skill_registry import (
    _builtin_names,
    _immutable,
    _is_builtin_row,
    _is_under,
    _reserved_name,
    enable,
    install,
    list_skills,
    trial,
)


def _skill_row(store: AgentStore, skill_id: str) -> Any:
    with store._connect() as connection:
        return connection.execute("SELECT * FROM a3_skills WHERE id = ?", (skill_id,)).fetchone()


def _skill_entry(store: AgentStore, project_id: str, skill_id: str) -> dict[str, Any]:
    for item in list_skills(store, project_id, include_archived=True):
        if item["id"] == skill_id:
            return item
    raise SkillPolicyError("SKILL_NOT_FOUND", "未找到该 Skill", 404)


def _slug_name(filename: str) -> str:
    stem = Path(filename or "skill.md").stem.lower()
    name = re.sub(r"[^a-z0-9]+", "-", stem).strip("-")
    return name[:64].strip("-")


def create_inline_skill(
    store: AgentStore,
    uploads_root: Path,
    project_id: str,
    *,
    name: str,
    description: str,
    body: str,
    auto_enable: bool = True,
) -> dict[str, Any]:
    name = name.strip()
    description = description.strip()
    body = body.strip()
    if not NAME.match(name) or not 2 <= len(name) <= 64:
        raise SkillPolicyError(
            "SKILL_NAME_INVALID",
            "Skill 名称必须为 2–64 位小写 kebab-case（字母、数字和连字符）。",
            422,
        )
    if name in _builtin_names(store):
        raise _reserved_name(name)
    if not description or len(description) > MAX_DESCRIPTION_CHARS:
        raise SkillPolicyError("SKILL_DESCRIPTION_INVALID", "适用场景需为 1–300 个字符。", 422)
    if not body:
        raise SkillPolicyError("SKILL_BODY_REQUIRED", "方法正文不能为空。", 422)
    if len(body.encode("utf-8")) > MAX_INLINE_BODY_BYTES:
        raise SkillPolicyError("SKILL_BODY_TOO_LARGE", "方法正文不能超过 24,000 字节。", 422)
    pid = str(project_id or "")
    if (
        not pid
        or pid in {".", "..", "reference", "__builtin_engineering_priors__"}
        or "/" in pid
        or "\\" in pid
        or "\x00" in pid
        or Path(pid).name != pid
    ):
        raise SkillPolicyError("SKILL_PROJECT_INVALID", "无效或只读的项目范围。", 403)
    root = uploads_root.resolve()
    project_dir = (root / pid).resolve()
    if not project_dir.is_relative_to(root) or project_dir == root:
        raise SkillPolicyError("SKILL_PROJECT_INVALID", "拒绝非法项目目录路径。", 403)
    directory = project_dir / new_id("skill_")
    directory.mkdir(parents=True, exist_ok=False)
    (directory / "SKILL.md").write_text(build_skill_document(name, description, body), encoding="utf-8")
    installed = None
    try:
        installed = install(store, project_id, directory, enable=False)
        if auto_enable:
            trial_result = trial(store, project_id, name)
            if not trial_result.get("passed"):
                raise SkillPolicyError("SKILL_TRIAL_FAILED", "Skill 包校验未通过，已保留为待校验状态。", 422)
            enable(store, project_id, name)
        return _skill_entry(store, project_id, installed["id"])
    except Exception:
        shutil.rmtree(directory, ignore_errors=True)
        if installed is not None:
            with store._connect() as connection:
                connection.execute("DELETE FROM a3_skills WHERE id = ?", (installed["id"],))
        raise


def set_custom_skill_enabled(
    store: AgentStore, project_id: str, skill_id: str, enabled: bool
) -> dict[str, Any]:
    row = _skill_row(store, skill_id)
    if row is None:
        raise SkillPolicyError("SKILL_NOT_FOUND", "未找到该 Skill", 404)
    if _is_builtin_row(row):
        raise _immutable(row["name"])
    if row["project_id"] != project_id:
        raise SkillPolicyError("SKILL_NOT_FOUND", "未找到该 Skill", 404)
    if enabled:
        directory = store.resolve_data_path(row["path"])
        try:
            validate_package(directory)
            manifest = parse_skill(directory / "SKILL.md")
        except (OSError, ValueError) as error:
            raise SkillPolicyError("SKILL_INVALID", str(error)[:300], 422) from error
        if list_scripts(directory):
            raise SkillPolicyError("SKILL_HAS_SCRIPTS", "包含脚本的 Skill 仅支持安装后手动审阅，不能自动启用。", 422)
        if manifest["digest"] != row["digest"]:
            raise SkillPolicyError("SKILL_DIGEST_MISMATCH", "Skill 包已变化，请重新上传。", 409)
        with store._connect() as connection:
            connection.execute("UPDATE a3_skills SET enabled = 0 WHERE project_id = ? AND name = ?", (project_id, row["name"]))
            connection.execute("UPDATE a3_skills SET enabled = 1, state = 'enabled' WHERE id = ?", (skill_id,))
    else:
        with store._connect() as connection:
            connection.execute("UPDATE a3_skills SET enabled = 0, state = 'revoked' WHERE id = ?", (skill_id,))
    return _skill_entry(store, project_id, skill_id)


def delete_custom_skill(store: AgentStore, project_id: str, skill_id: str) -> dict[str, Any]:
    row = _skill_row(store, skill_id)
    if row is None:
        raise SkillPolicyError("SKILL_NOT_FOUND", "未找到该 Skill", 404)
    if _is_builtin_row(row):
        raise _immutable(row["name"])
    if row["project_id"] != project_id:
        raise SkillPolicyError("SKILL_NOT_FOUND", "未找到该 Skill", 404)
    directory = store.resolve_data_path(row["path"])
    with store._connect() as connection:
        connection.execute("DELETE FROM a3_skills WHERE id = ?", (skill_id,))
        remaining = connection.execute("SELECT 1 FROM a3_skills WHERE path = ? LIMIT 1", (row["path"],)).fetchone()
    uploads = store.path.parent / "uploads"
    if remaining is None and _is_under(uploads, directory) and directory != uploads.resolve():
        shutil.rmtree(directory, ignore_errors=True)
    return {"deleted": skill_id, "name": row["name"]}


def _readable_skill(store: AgentStore, project_id: str, skill_id: str):
    with store._connect() as connection:
        row = connection.execute(
            "SELECT * FROM a3_skills WHERE id = ? AND project_id IN (?, 'reference')",
            (skill_id, project_id),
        ).fetchone()
    if row is None:
        raise SkillPolicyError("SKILL_NOT_FOUND", "未找到该 Skill", 404)
    return row, store.resolve_data_path(row["path"])


def read_skill_reference(store: AgentStore, project_id: str, skill_id: str, relative: str) -> dict[str, Any]:
    from app.agent3.skill_parser import MAX_SKILL_FILE_BYTES

    _, directory = _readable_skill(store, project_id, skill_id)
    return load_reference(directory, relative, max_bytes=MAX_SKILL_FILE_BYTES)


def read_skill_content(store: AgentStore, project_id: str, skill_id: str) -> dict[str, Any]:
    from app.agent3.skill_parser import MAX_SKILL_FILE_BYTES

    row, directory = _readable_skill(store, project_id, skill_id)
    raw = (directory / "SKILL.md").read_text(encoding="utf-8")
    manifest = parse_skill(directory / "SKILL.md", allow_retired=True)
    builtin = _is_builtin_row(row)
    return {
        "id": row["id"],
        "name": row["name"],
        "version": row["version"],
        "builtin": builtin,
        "readonly": builtin,
        "description": manifest["description"],
        "body": manifest["body"][:MAX_SKILL_FILE_BYTES],
        "references": list_references(directory),
        "raw_bytes": len(raw.encode("utf-8")),
    }
