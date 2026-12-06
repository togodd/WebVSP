"""Built-in skill publishing, lifecycle registry, and verified loading."""
from __future__ import annotations

import json
import re
import shutil
from pathlib import Path
from typing import Any

from app.agent3.models import new_id
from app.agent3.store import AgentStore

from .skill_parser import (
    SkillPolicyError,
    list_references,
    list_scripts,
    parse_skill,
    validate_package,
)


def _builtin_candidates(store: AgentStore, raw: str) -> list[Path]:
    value = str(raw)
    home = store.path.parent
    candidates = [Path(value), store.resolve_data_path(value)]
    if value.startswith("/data/"):
        candidates.append(home / value[len("/data/"):])
    marker = value.rfind("/.data/")
    if marker >= 0:
        candidates.append(home / value[marker + len("/.data/"):])
    return candidates


def _is_under(root: Path, path: Path) -> bool:
    try:
        path.resolve().relative_to(root.resolve())
    except ValueError:
        return False
    return True


def _is_builtin_path(store: AgentStore, target_root: Path, raw: str) -> bool:
    return any(_is_under(target_root, path) for path in _builtin_candidates(store, raw))


def _builtin_source() -> Path:
    module = Path(__file__).resolve()
    sources = (module.parents[3] / "skills", module.parents[2] / "skills")
    return next(
        (path for path in sources if (path / "aircraft-concept-design" / "SKILL.md").is_file()),
        sources[0],
    )


def _is_builtin_row(row: Any) -> bool:
    return str(row["project_id"]) == "reference"


def _builtin_names(store: AgentStore) -> set[str]:
    names = {
        path.name
        for path in _builtin_source().iterdir()
        if (path / "SKILL.md").is_file()
    } if _builtin_source().is_dir() else set()
    with store._connect() as connection:
        rows = connection.execute(
            "SELECT DISTINCT name FROM a3_skills"
            " WHERE project_id = 'reference' AND enabled = 1 AND state != 'archived'"
        ).fetchall()
    names.update(row["name"] for row in rows)
    return names


def _reserved_name(name: str) -> SkillPolicyError:
    return SkillPolicyError(
        "BUILTIN_SKILL_NAME_RESERVED",
        f"系统内置 Skill「{name}」不可覆盖，请使用其他名称。",
        status_code=409,
    )


def _immutable(name: str) -> SkillPolicyError:
    return SkillPolicyError(
        "BUILTIN_SKILL_IMMUTABLE",
        f"系统内置 Skill「{name}」为只读锁定，不能修改、停用或删除。",
        status_code=403,
    )


def _prune_builtin_history(store: AgentStore, target_root: Path, bundled: set[str]) -> None:
    with store._connect() as connection:
        rows = connection.execute(
            "SELECT rowid,id,name,path,enabled,state FROM a3_skills WHERE project_id='reference' ORDER BY rowid"
        ).fetchall()
        enabled_at = {row["name"]: row["rowid"] for row in rows if row["enabled"]}
        for row in rows:
            if (
                row["state"] != "revoked"
                and _is_builtin_path(store, target_root, row["path"])
                and (row["name"] not in bundled or row["rowid"] < enabled_at.get(row["name"], 0))
            ):
                connection.execute("UPDATE a3_skills SET enabled=0,state='archived' WHERE id=?", (row["id"],))


def ensure_builtin_skills(store: AgentStore) -> None:
    """Publish trusted, method-only packages bundled with this installation."""
    source = _builtin_source()
    target_root = store.path.parent / "builtin-skills"
    target_root.mkdir(exist_ok=True)
    for package in sorted(path for path in source.iterdir() if (path / "SKILL.md").is_file()):
        name = package.name
        manifest = parse_skill(package / "SKILL.md")
        if manifest["allowed_tools"]:
            raise ValueError("Built-in method skills cannot grant executable tools")
        target = target_root / f"{name}-{manifest['digest']}"
        if not target.exists():
            shutil.copytree(package, target)
        with store._connect() as connection:
            existing = connection.execute(
                "SELECT id FROM a3_skills WHERE project_id='reference' AND name=? AND digest=?",
                (name, manifest["digest"]),
            ).fetchone()
            if existing:
                continue
            connection.execute("UPDATE a3_skills SET enabled=0 WHERE project_id='reference' AND name=?", (name,))
            connection.execute(
                "INSERT INTO a3_skills(id,project_id,name,version,path,enabled,digest,permissions,created_at,state)"
                " VALUES(?, 'reference', ?, ?, ?, 1, ?, '[]', datetime('now'), 'enabled')",
                (new_id("sk_"), name, manifest["version"], str(target), manifest["digest"]),
            )
    _prune_builtin_history(store, target_root, {p.name for p in source.iterdir() if (p / "SKILL.md").is_file()})
    with store._connect() as connection:
        stored = [row[0] for row in connection.execute("SELECT path FROM a3_skills")]
    referenced = {
        path.resolve()
        for raw in stored
        for path in _builtin_candidates(store, raw)
        if _is_under(target_root, path)
    }
    for directory in target_root.iterdir():
        if (
            directory.is_dir()
            and not directory.is_symlink()
            and re.fullmatch(r"[a-z0-9]+(?:-[a-z0-9]+)*-[0-9a-f]{16}", directory.name)
            and directory.resolve() not in referenced
        ):
            shutil.rmtree(directory)


def install(store: AgentStore, project_id: str, skill_dir: Path, enable: bool = False) -> dict[str, Any]:
    validate_package(skill_dir)
    manifest = parse_skill(skill_dir / "SKILL.md")
    if manifest["name"] in _builtin_names(store):
        raise _reserved_name(manifest["name"])
    if enable:
        raise ValueError("安装后先试跑包校验，通过后再启用")
    skill_id = new_id("sk_")
    with store._connect() as connection:
        existing = connection.execute(
            "SELECT id FROM a3_skills WHERE project_id = ? AND name = ? AND digest = ?",
            (project_id, manifest["name"], manifest["digest"]),
        ).fetchone()
        if existing is not None:
            connection.execute(
                "UPDATE a3_skills SET path = ?, version = ?, permissions = ?, state = 'installed',"
                " enabled = 0 WHERE id = ?",
                (str(skill_dir.resolve()), manifest["version"], json.dumps(manifest["allowed_tools"]), existing["id"]),
            )
            skill_id = existing["id"]
        else:
            connection.execute(
                "INSERT INTO a3_skills (id, project_id, name, version, path, enabled, digest,"
                " permissions, created_at, state) VALUES (?, ?, ?, ?, ?, 0, ?, ?, datetime('now'), 'installed')",
                (skill_id, project_id, manifest["name"], manifest["version"],
                 str(skill_dir.resolve()), manifest["digest"], json.dumps(manifest["allowed_tools"])),
            )
    return {"id": skill_id, **manifest, "enabled": False, "state": "installed", "scripts": list_scripts(skill_dir)}


def list_skills(store: AgentStore, project_id: str, *, include_archived: bool = False) -> list[dict[str, Any]]:
    query = "SELECT * FROM a3_skills WHERE project_id IN (?, 'reference')"
    if not include_archived:
        query += " AND state != 'archived'"
    query += " ORDER BY CASE WHEN project_id='reference' THEN 1 ELSE 0 END, name, rowid DESC"
    with store._connect() as connection:
        rows = connection.execute(query, (project_id,)).fetchall()
    out = []
    for row in rows:
        item = dict(row)
        builtin = _is_builtin_row(row)
        item.update(
            shared=builtin, builtin=builtin, readonly=builtin,
            source="builtin" if builtin else "custom",
            enabled=bool(row["enabled"]),
            permissions=json.loads(item.get("permissions") or "[]"),
        )
        directory = store.resolve_data_path(row["path"])
        item["path"] = str(directory)
        item.setdefault("description", "")
        try:
            manifest = parse_skill(directory / "SKILL.md", allow_retired=True)
            item["description"] = manifest["description"]
            item["scripts"] = list_scripts(directory)
            item["references"] = list_references(directory)
        except Exception:  # noqa: BLE001
            item["scripts"] = []
            item["references"] = []
        out.append(item)
    return out


def diff(store: AgentStore, project_id: str, name: str) -> dict[str, Any]:
    with store._connect() as connection:
        installed = connection.execute(
            "SELECT * FROM a3_skills WHERE project_id IN (?, 'reference') AND name = ? ORDER BY rowid DESC LIMIT 1",
            (project_id, name),
        ).fetchone()
        enabled = connection.execute(
            "SELECT * FROM a3_skills WHERE project_id IN (?, 'reference') AND name = ? AND enabled = 1 ORDER BY rowid DESC LIMIT 1",
            (project_id, name),
        ).fetchone()
    if installed is None:
        raise ValueError(f"没有名为 {name} 的 Skill")
    new_perms = set(json.loads(installed["permissions"] or "[]"))
    old_perms = set(json.loads(enabled["permissions"] or "[]")) if enabled else set()
    return {
        "name": name,
        "installed": {"id": installed["id"], "version": installed["version"], "digest": installed["digest"], "enabled": bool(installed["enabled"])},
        "enabled": {"id": enabled["id"], "version": enabled["version"], "digest": enabled["digest"]} if enabled else None,
        "added_permissions": sorted(new_perms - old_perms),
        "removed_permissions": sorted(old_perms - new_perms),
    }


def trial(store: AgentStore, project_id: str, name: str) -> dict[str, Any]:
    with store._connect() as connection:
        row = connection.execute(
            "SELECT * FROM a3_skills WHERE project_id = ? AND name = ? ORDER BY rowid DESC LIMIT 1",
            (project_id, name),
        ).fetchone()
        if row is None:
            if name in _builtin_names(store):
                raise _immutable(name)
            raise ValueError(f"No installed Skill named {name}")
        directory = store.resolve_data_path(row["path"])
        validate_package(directory)
        manifest = parse_skill(directory / "SKILL.md")
        checks = [
            {"check": "manifest_identity", "passed": manifest["name"] == row["name"]},
            {"check": "content_digest", "passed": manifest["digest"] == row["digest"]},
            {"check": "method_only", "passed": not list_scripts(directory)},
        ]
        passed = all(item["passed"] for item in checks)
        if passed:
            connection.execute("UPDATE a3_skills SET state = 'trialled' WHERE id = ?", (row["id"],))
    return {"name": name, "passed": passed, "checks": checks, "execution_performed": False,
            "note": "Package validation only. No script, solver or engineering fixture was executed."}


def enable(store: AgentStore, project_id: str, name: str) -> dict[str, Any]:
    with store._connect() as connection:
        row = connection.execute(
            "SELECT * FROM a3_skills WHERE project_id = ? AND name = ? AND state = 'trialled' ORDER BY rowid DESC LIMIT 1",
            (project_id, name),
        ).fetchone()
        if row is None:
            if name in _builtin_names(store):
                raise _immutable(name)
            raise ValueError("先试跑包校验，通过后才能启用")
        directory = store.resolve_data_path(row["path"])
        manifest = parse_skill(directory / "SKILL.md")
        validate_package(directory)
        if manifest["digest"] != row["digest"] or list_scripts(directory):
            raise ValueError("Skill package changed or contains executable scripts; validate it again.")
        connection.execute("UPDATE a3_skills SET enabled = 0 WHERE project_id = ? AND name = ?", (project_id, name))
        connection.execute("UPDATE a3_skills SET enabled = 1, state = 'enabled' WHERE id = ?", (row["id"],))
    return {"name": name, "enabled": True, "id": row["id"], "digest": row["digest"]}


def revoke(store: AgentStore, project_id: str, name: str) -> dict[str, Any]:
    with store._connect() as connection:
        row = connection.execute(
            "SELECT id FROM a3_skills WHERE project_id = ? AND name = ? ORDER BY rowid DESC LIMIT 1",
            (project_id, name),
        ).fetchone()
        if row is None:
            if name in _builtin_names(store):
                raise _immutable(name)
        else:
            connection.execute(
                "UPDATE a3_skills SET enabled = 0, state = 'revoked' WHERE project_id = ? AND name = ?",
                (project_id, name),
            )
    return {"name": name, "enabled": False}


def load(store: AgentStore, project_id: str, name: str, digest: str | None = None) -> dict[str, Any] | None:
    with store._connect() as connection:
        if digest:
            row = connection.execute(
                "SELECT * FROM a3_skills WHERE project_id IN (?, 'reference') AND name = ? AND digest = ?"
                " AND (enabled = 1 OR state = 'archived') AND state != 'revoked' ORDER BY project_id = ? DESC, rowid DESC LIMIT 1",
                (project_id, name, digest, project_id),
            ).fetchone()
        else:
            row = connection.execute(
                "SELECT * FROM a3_skills WHERE project_id IN (?, 'reference') AND name = ?"
                " AND enabled = 1 AND state != 'revoked' ORDER BY project_id = ? DESC, rowid DESC LIMIT 1",
                (project_id, name, project_id),
            ).fetchone()
    if row is None:
        return None
    if not row["enabled"] and not (
        digest and row["state"] == "archived" and _is_builtin_path(store, store.path.parent / "builtin-skills", row["path"])
    ):
        return None
    directory = store.resolve_data_path(row["path"])
    try:
        manifest = parse_skill(directory / "SKILL.md", allow_retired=True)
    except FileNotFoundError as error:
        raise ValueError(
            f"Skill {row['name']} is registered at {row['path']}, which is missing from the "
            f"current data directory ({store.path.parent}). Re-upload the skill package."
        ) from error
    if manifest["digest"] != row["digest"]:
        return None
    return {
        "name": row["name"], "version": row["version"], "path": str(directory),
        "digest": row["digest"], "allowed_tools": manifest["allowed_tools"],
        "unavailable_tools": manifest["unavailable_tools"],
        "scripts": list_scripts(directory), "references": list_references(directory),
        "body": manifest["body"],
    }
