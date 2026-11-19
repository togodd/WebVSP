"""Skill packages: SKILL.md parsing, validation and loading.

A skill is a method, not a permission. The registry stores where it came from and
whether the project enabled it; loading returns the instructions so the runtime can
put them in the system prompt. Scripts inside a skill still go through the normal
tool gateway.
"""
from __future__ import annotations

import hashlib
import re
from pathlib import Path

from app.agent3.models import new_id
from app.agent3.store import AgentStore

NAME = re.compile(r"^[a-z0-9]+(-[a-z0-9]+)*$")


def parse_skill(path: Path) -> dict:
    text = path.read_text(encoding="utf-8")
    if not text.startswith("---"):
        raise ValueError("SKILL.md needs YAML frontmatter")
    _, front, body = text.split("---", 2)
    meta: dict[str, str] = {}
    for line in front.strip().splitlines():
        if ":" in line:
            key, value = line.split(":", 1)
            meta[key.strip()] = value.strip().strip('"')
    name = meta.get("name", "")
    if not name or not NAME.match(name):
        raise ValueError("skill name must be lowercase kebab-case")
    if not meta.get("description"):
        raise ValueError("skill needs a description")
    return {"name": name, "description": meta["description"][:1024],
            "allowed_tools": meta.get("allowed-tools", ""), "body": body.strip(),
            "digest": hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]}


def install(store: AgentStore, project_id: str, skill_dir: Path, enable: bool = False) -> dict:
    manifest = parse_skill(skill_dir / "SKILL.md")
    skill_id = new_id("sk_")
    with store._connect() as connection:
        connection.execute(
            "INSERT INTO a3_skills (id, project_id, name, version, path, enabled, digest, permissions, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, datetime('now'))",
            (skill_id, project_id, manifest["name"], "local", str(skill_dir.resolve()),
             1 if enable else 0, manifest["digest"], manifest["allowed_tools"]),
        )
    return {"id": skill_id, **manifest, "enabled": enable}


def list_skills(store: AgentStore, project_id: str) -> list[dict]:
    with store._connect() as connection:
        rows = connection.execute("SELECT * FROM a3_skills WHERE project_id = ? ORDER BY name",
                                  (project_id,)).fetchall()
    return [dict(row) for row in rows]


def load(store: AgentStore, project_id: str, name: str) -> dict | None:
    with store._connect() as connection:
        row = connection.execute(
            "SELECT * FROM a3_skills WHERE project_id = ? AND name = ? AND enabled = 1 ORDER BY created_at DESC LIMIT 1",
            (project_id, name),
        ).fetchone()
    if row is None:
        return None
    manifest = parse_skill(Path(row["path"]) / "SKILL.md")
    return {"name": row["name"], "version": row["version"], "path": row["path"],
            "digest": row["digest"], "body": manifest["body"]}
