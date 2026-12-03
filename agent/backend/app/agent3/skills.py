"""Skills: versioned methods with declared permissions and package validation.

A skill is a method, not a grant. Installing records the package and its declared
`allowed-tools`; nothing runs at install time. Upgrading shows what changed, requires
package validation, and enabling a new version does not alter a running thread.
Revoking is immediate: the next tool call is checked against the current grants.

Effective permission = platform allows ∩ project grant ∩ run scope ∩ skill request.
"""
from __future__ import annotations

import hashlib
import json
import re
import shutil
from pathlib import Path
from typing import Any

from app.agent3.models import new_id
from app.agent3.store import AgentStore

NAME = re.compile(r"^[a-z0-9]+(-[a-z0-9]+)*$")
MAX_INLINE_BODY_BYTES = 24_000
MAX_DESCRIPTION_CHARS = 300


class SkillPolicyError(ValueError):
    """A skill write was refused by an immutable-name or ownership policy."""

    def __init__(self, code: str, message: str, status_code: int = 403):
        super().__init__(message)
        self.code = code
        self.status_code = status_code


# Historical Python sources can be stored and reviewed. Current methods never
# execute package scripts; trial/enable enforce that policy separately.
ALLOWED_SUFFIXES = {".md", ".txt", ".json", ".yaml", ".yml", ".csv", ".py"}
FORBIDDEN_SUFFIXES = {".sh", ".bash", ".zsh", ".ps1", ".js", ".mjs", ".cjs", ".ts",
                      ".rb", ".go", ".rs", ".c", ".cc", ".cpp", ".jar", ".exe", ".bat"}


def validate_package(skill_dir: Path) -> None:
    """Accept documentation/data and historical Python, never other executables."""
    for path in skill_dir.rglob("*"):
        if not path.is_file():
            continue
        suffix = path.suffix.lower()
        if suffix in FORBIDDEN_SUFFIXES:
            raise ValueError(
                f"skill 只能包含 Python 脚本；发现 {path.name}。"
                "Skill 仅作为方法文档加载，不提供 shell 或 Node 执行")
        if suffix not in ALLOWED_SUFFIXES:
            raise ValueError(f"不支持的文件类型：{path.name}")
        if suffix == ".py":
            first = path.read_text(encoding="utf-8", errors="replace").splitlines()[:1]
            if first and first[0].startswith("#!") and "python" not in first[0]:
                raise ValueError(f"{path.name} 的 shebang 不是 Python")
# Canonical registry names a skill may declare it expects. This is a declaration,
# not a grant: loading or running a skill never adds a permission. Keep this list in
# step with the registered specs; names that do not exist teach the model to call
# tools that will fail.
KNOWN_PERMISSIONS = {
    'vsp_inspect', 'vsp_base', 'vsp_design', 'vsp_compare', 'vsp_python',
    'vsp_analyze', 'vsp_trim', 'vsp_study', 'vsp_render', 'flight_mechanics',
    'engineering_math', 'workspace', 'knowledge', 'task_update', 'ask_user',
}


def _builtin_candidates(store: AgentStore, raw: str) -> list[Path]:
    """Every plausible on-disk location for a stored path (host ↔ container)."""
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
    """Return the bundled skill source directory for this checkout or image."""
    module = Path(__file__).resolve()
    sources = (module.parents[3] / "skills", module.parents[2] / "skills")
    return next(
        (path for path in sources if (path / "aircraft-concept-design" / "SKILL.md").is_file()),
        sources[0],
    )


def _is_builtin_row(row: Any) -> bool:
    return str(row["project_id"]) == "reference"


def _builtin_names(store: AgentStore) -> set[str]:
    """Names reserved by the trusted catalogue, including not-yet-migrated installs."""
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


def _skill_entry(store: AgentStore, project_id: str, skill_id: str) -> dict[str, Any]:
    for item in list_skills(store, project_id, include_archived=True):
        if item["id"] == skill_id:
            return item
    raise SkillPolicyError("SKILL_NOT_FOUND", "未找到该 Skill", 404)


def _prune_builtin_history(store: AgentStore, target_root: Path, bundled: set[str]) -> None:
    """Archive generated versions so existing digest pins remain reviewable/loadable.

    Custom registrations, revoked packages and user-managed paths are never changed.
    Archived packages are omitted from the enabled model catalogue.
    """
    with store._connect() as connection:
        rows = connection.execute("SELECT rowid,id,name,path,enabled,state FROM a3_skills WHERE project_id='reference' ORDER BY rowid").fetchall()
        enabled_at = {row["name"]:row["rowid"] for row in rows if row["enabled"]}
        for row in rows:
            if (row["state"] != "revoked" and _is_builtin_path(store,target_root,row["path"])
                    and (row["name"] not in bundled or row["rowid"] < enabled_at.get(row["name"],0))):
                connection.execute("UPDATE a3_skills SET enabled=0,state='archived' WHERE id=?",(row["id"],))


def ensure_builtin_skills(store: AgentStore) -> None:
    """Publish trusted, method-only packages bundled with this installation."""
    source = _builtin_source()
    target_root = store.path.parent / "builtin-skills"
    target_root.mkdir(exist_ok=True)
    # Publish every bundled package: a hardcoded list silently drops new skills.
    for package in sorted(path for path in source.iterdir() if (path / "SKILL.md").is_file()):
        name = package.name
        manifest = parse_skill(package / "SKILL.md")
        if manifest["allowed_tools"]:
            raise ValueError("Built-in method skills cannot grant executable tools")
        target = target_root / f"{name}-{manifest['digest']}"
        if not target.exists():
            shutil.copytree(package, target)
        with store._connect() as connection:
            existing = connection.execute("SELECT id FROM a3_skills WHERE project_id='reference' AND name=? AND digest=?",
                                          (name, manifest["digest"])).fetchone()
            if existing:
                continue
            connection.execute("UPDATE a3_skills SET enabled=0 WHERE project_id='reference' AND name=?", (name,))
            connection.execute("INSERT INTO a3_skills(id,project_id,name,version,path,enabled,digest,permissions,created_at,state) VALUES(?, 'reference', ?, ?, ?, 1, ?, '[]', datetime('now'), 'enabled')",
                               (new_id("sk_"), name, manifest["version"], str(target), manifest["digest"]))
    _prune_builtin_history(store, target_root, {path.name for path in source.iterdir() if (path / "SKILL.md").is_file()})
    # Orphaned generated directories (including packages just pruned) are reclaimed;
    # custom paths and symlinks are never candidates.
    with store._connect() as connection:
        stored = [row[0] for row in connection.execute("SELECT path FROM a3_skills")]
    referenced = {
        path.resolve()
        for raw in stored
        for path in _builtin_candidates(store, raw)
        if _is_under(target_root, path)
    }
    for directory in target_root.iterdir():
        if (directory.is_dir() and not directory.is_symlink()
                and re.fullmatch(r"[a-z0-9]+(?:-[a-z0-9]+)*-[0-9a-f]{16}", directory.name)
                and directory.resolve() not in referenced):
            shutil.rmtree(directory)


def _parse_frontmatter(front: str) -> dict[str, str]:
    """A small YAML subset: scalars, quoted strings and `>` / `|` block scalars."""
    meta: dict[str, str] = {}
    lines = front.splitlines()
    index = 0
    while index < len(lines):
        line = lines[index]
        index += 1
        if not line.strip() or line.lstrip().startswith("#") or ":" not in line:
            continue
        key, value = line.split(":", 1)
        key = key.strip()
        value = value.strip()
        if value in (">", "|", ">-", "|-"):
            block: list[str] = []
            while index < len(lines) and (not lines[index].strip() or lines[index].startswith(" ")):
                block.append(lines[index].strip())
                index += 1
            joined = " ".join(part for part in block if part) if value.startswith(">") else "\n".join(block)
            meta[key] = joined.strip()
            continue
        if value.startswith("[") and value.endswith("]"):
            # Inline YAML list: allowed-tools: []
            meta[key] = ", ".join(item.strip().strip("'\"") for item in value[1:-1].split(",") if item.strip())
            continue
        if not value:
            # Block list: allowed-tools: followed by "  - tool" lines.
            items: list[str] = []
            while index < len(lines) and lines[index].startswith(" ") and lines[index].strip().startswith("-"):
                items.append(lines[index].strip()[1:].strip().strip("'\""))
                index += 1
            if items:
                meta[key] = ", ".join(items)
                continue
        if len(value) >= 2 and value[0] == value[-1] and value[0] in ("'", '"'):
            value = value[1:-1]
        meta[key] = value
    return meta


def parse_skill(path: Path, *, allow_retired: bool = False) -> dict[str, Any]:
    text = path.read_text(encoding="utf-8")
    if not text.startswith("---"):
        raise ValueError("SKILL.md needs YAML frontmatter")
    _, front, body = text.split("---", 2)
    meta = _parse_frontmatter(front)
    name = meta.get("name", "")
    if not name or not NAME.match(name):
        raise ValueError("skill name must be lowercase kebab-case")
    if not meta.get("description"):
        raise ValueError("skill needs a description")
    raw_tools = meta.get("allowed-tools", meta.get("allowed_tools", "")) or ""
    if raw_tools.strip() in ("[]", ""):
        raw_tools = ""
    requested = [item.strip().strip("'\"") for item in re.split(r"[\s,]+", raw_tools) if item.strip()]
    unknown = [item for item in requested if item not in KNOWN_PERMISSIONS]
    if unknown and not allow_retired:
        raise ValueError(f"skill requests unknown tools: {', '.join(unknown)}")
    return {"name": name, "description": meta["description"][:1024],
            "version": meta.get("version", "local"),
            "allowed_tools": [name for name in requested if name in KNOWN_PERMISSIONS],
            "unavailable_tools": unknown,
            "body": body.strip(),
            "digest": hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]}


_ATX_HEADING = re.compile(r"^ {0,3}(#{1,6})(?:[ \t]+(.*)|$)")
_CODE_FENCE = re.compile(r"^ {0,3}(`{3,}|~{3,})(.*)$")


def model_sections(body: str, section: int | str | None = None) -> dict[str, Any]:
    """Outline a verified skill body; a 1-based selector returns only that section.

    Each ATX heading starts a section, including subheadings. A nonempty preface
    (or a headingless body) is a section with no heading and level 0. The
    indices identify text only within this version/digest, not across versions.
    A string selector may be a numeric index or an unambiguous heading.
    """
    sections: list[dict[str, Any]] = []
    starts: list[int] = []

    def add(start: int, heading: str | None, level: int) -> None:
        starts.append(start)
        sections.append({"index": len(starts), "heading": heading, "level": level})

    offset = 0
    fence = ""
    for line in body.splitlines(keepends=True):
        start, offset = offset, offset + len(line)
        line = line.rstrip("\r\n")
        marker = _CODE_FENCE.match(line)
        if fence:
            if marker:
                run, tail = marker.groups()
                if run[0] == fence[0] and len(run) >= len(fence) and not tail.strip():
                    fence = ""
            continue
        if marker:
            run, tail = marker.groups()
            if run[0] == "~" or "`" not in tail:
                fence = run
                continue
        match = _ATX_HEADING.match(line)
        if match:
            hashes, title = match.groups()
            if not starts:
                if body[:start].strip():
                    add(0, None, 0)
                else:
                    start = 0  # Keep any leading whitespace in the first section.
            heading = re.sub(r"(?:^|[ \t]+)#+[ \t]*$", "", title or "").strip()
            add(start, heading, len(hashes))
    if not starts and body.strip():
        add(0, None, 0)

    if section is None:
        return {"body": body, "sections": sections, "section": None}
    if isinstance(section, str):
        requested = section.strip()
        if requested.isdigit():
            section = int(requested)
        else:
            matches = [entry for entry in sections
                       if entry["heading"] and entry["heading"].casefold() == requested.casefold()]
            if not matches:
                matches = [entry for entry in sections
                           if entry["heading"] and requested.casefold() in entry["heading"].casefold()]
            if len(matches) > 1:
                headings = [entry["heading"] for entry in sections if entry["heading"]]
                detail = "匹配多个分节：" + ", ".join(item["heading"] for item in matches)
                raise ValueError(f"无效的 Skill 分节：{section}（{detail}；可用标题：{', '.join(headings)}）")
            if not matches:
                stop = {'and', 'the', 'for', 'with', 'from', 'into', 'skill'}
                requested_words = {
                    word[:-1] if len(word) > 3 and word.endswith('s') else word
                    for word in re.findall(r'[a-z0-9]+|[\u4e00-\u9fff]+', requested.casefold())
                    if word not in stop
                }
                fuzzy = []
                for entry in sections:
                    heading = entry.get("heading")
                    if not heading:
                        continue
                    words = {
                        word[:-1] if len(word) > 3 and word.endswith('s') else word
                        for word in re.findall(r'[a-z0-9]+|[\u4e00-\u9fff]+', heading.casefold())
                    }
                    score = len(requested_words & words)
                    if score:
                        fuzzy.append((score, entry["index"], entry))
                if fuzzy:
                    chosen = [entry for _, _, entry in sorted(fuzzy)[:3]]
                    chosen.sort(key=lambda entry: entry["index"])
                    bodies = []
                    for entry in chosen:
                        start = starts[entry["index"] - 1]
                        end = starts[entry["index"]] if entry["index"] < len(starts) else len(body)
                        bodies.append(body[start:end].strip())
                    return {
                        "body": "\n\n".join(bodies),
                        "sections": sections,
                        "section": requested,
                        "matched_sections": [entry["index"] for entry in chosen],
                    }
            if len(matches) != 1:
                headings = [entry["heading"] for entry in sections if entry["heading"]]
                detail = "匹配多个分节：" + ", ".join(item["heading"] for item in matches) if matches \
                    else "可用标题：" + (", ".join(headings) if headings else "无")
                raise ValueError(f"无效的 Skill 分节：{section}（{detail}）")
            section = matches[0]["index"]
    if type(section) is not int or not 1 <= section <= len(starts):
        raise ValueError(f"无效的 Skill 分段编号：{section}（可用分段数：{len(starts)}）")
    end = starts[section] if section < len(starts) else len(body)
    return {"body": body[starts[section - 1]:end], "sections": sections, "section": section}


def install(store: AgentStore, project_id: str, skill_dir: Path, enable: bool = False) -> dict[str, Any]:
    validate_package(skill_dir)
    manifest = parse_skill(skill_dir / "SKILL.md")
    if manifest["name"] in _builtin_names(store):
        raise _reserved_name(manifest["name"])
    if enable:
        # Enabling requires a passing trial first; installation alone grants nothing.
        raise ValueError("安装后先试跑包校验，通过后再启用")
    skill_id = new_id("sk_")
    with store._connect() as connection:
        existing = connection.execute(
            "SELECT id FROM a3_skills WHERE project_id = ? AND name = ? AND digest = ?",
            (project_id, manifest["name"], manifest["digest"])).fetchone()
        if existing is not None:
            connection.execute(
                "UPDATE a3_skills SET path = ?, version = ?, permissions = ?, state = 'installed',"
                " enabled = 0 WHERE id = ?",
                (str(skill_dir.resolve()), manifest["version"],
                 json.dumps(manifest["allowed_tools"]), existing["id"]))
            skill_id = existing["id"]
        else:
            connection.execute(
                "INSERT INTO a3_skills (id, project_id, name, version, path, enabled, digest,"
                " permissions, created_at, state) VALUES (?, ?, ?, ?, ?, 0, ?, ?, datetime('now'), 'installed')",
                (skill_id, project_id, manifest["name"], manifest["version"],
                 str(skill_dir.resolve()), manifest["digest"],
                 json.dumps(manifest["allowed_tools"])),
            )
    return {"id": skill_id, **manifest, "enabled": False, "state": "installed",
            "scripts": list_scripts(skill_dir)}


def list_scripts(skill_dir: Path) -> list[str]:
    scripts = skill_dir / "scripts"
    if not scripts.is_dir():
        return []
    return sorted(path.name for path in scripts.glob("*.py"))


def list_references(skill_dir: Path) -> list[str]:
    """Return bounded, model-loadable text references in stable order."""
    references = skill_dir / "references"
    if not references.is_dir():
        return []
    return sorted(
        path.relative_to(references).as_posix()
        for path in references.rglob("*")
        if path.is_file() and path.suffix.lower() in {".md", ".txt"} and not path.is_symlink()
    )


def load_reference(skill_dir: Path, relative: str, *, max_bytes: int = 12_000) -> dict[str, Any]:
    """Read one text reference without allowing traversal or unbounded context."""
    name = Path(relative)
    if name.is_absolute() or ".." in name.parts:
        raise ValueError("Skill reference must stay inside references/")
    references = skill_dir.resolve() / "references"
    target = (references / name).resolve()
    try:
        target.relative_to(references)
    except ValueError as error:
        raise ValueError("Skill reference must stay inside references/") from error
    if not target.is_file() or target.suffix.lower() not in {".md", ".txt"}:
        raise ValueError("Skill reference does not exist")
    with target.open("rb") as stream:
        raw = stream.read(max_bytes + 1)
    if len(raw) > max_bytes:
        raise ValueError(f"Skill reference exceeds {max_bytes} bytes")
    text = raw.decode("utf-8")
    return {
        "path": target.relative_to(references).as_posix(),
        "body": text,
        "bytes": len(raw),
        "sha256": hashlib.sha256(raw).hexdigest(),
    }


def list_skills(
    store: AgentStore, project_id: str, *, include_archived: bool = False
) -> list[dict[str, Any]]:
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
        item["shared"] = builtin
        item["builtin"] = builtin
        item["readonly"] = builtin
        item["source"] = "builtin" if builtin else "custom"
        item["enabled"] = bool(row["enabled"])
        item["permissions"] = json.loads(item.get("permissions") or "[]")
        directory = store.resolve_data_path(row["path"])
        item["path"] = str(directory)
        item.setdefault("description", "")
        try:
            manifest = parse_skill(directory / "SKILL.md", allow_retired=True)
            item["description"] = manifest["description"]
            item["scripts"] = list_scripts(directory)
            item["references"] = list_references(directory)
        except Exception:  # noqa: BLE001 - a moved skill still lists, without details
            item["scripts"] = []
            item["references"] = []
        out.append(item)
    return out


def diff(store: AgentStore, project_id: str, name: str) -> dict[str, Any]:
    """Compare the newest installed version with the newest enabled one."""
    with store._connect() as connection:
        installed = connection.execute(
            "SELECT * FROM a3_skills WHERE project_id IN (?, 'reference') AND name = ?"
            " ORDER BY rowid DESC LIMIT 1", (project_id, name)).fetchone()
        enabled = connection.execute(
            "SELECT * FROM a3_skills WHERE project_id IN (?, 'reference') AND name = ? AND enabled = 1"
            " ORDER BY rowid DESC LIMIT 1", (project_id, name)).fetchone()
    if installed is None:
        raise ValueError(f"没有名为 {name} 的 Skill")
    new_permissions = set(json.loads(installed["permissions"] or "[]"))
    old_permissions = set(json.loads(enabled["permissions"] or "[]")) if enabled else set()
    return {
        "name": name,
        "installed": {"id": installed["id"], "version": installed["version"],
                      "digest": installed["digest"], "enabled": bool(installed["enabled"])},
        "enabled": ({"id": enabled["id"], "version": enabled["version"],
                     "digest": enabled["digest"]} if enabled else None),
        "added_permissions": sorted(new_permissions - old_permissions),
        "removed_permissions": sorted(old_permissions - new_permissions),
    }


def trial(store: AgentStore, project_id: str, name: str) -> dict[str, Any]:
    """Validate the installed method package; never fabricate engineering trials."""
    with store._connect() as connection:
        row = connection.execute(
            "SELECT * FROM a3_skills WHERE project_id = ? AND name = ?"
            " ORDER BY rowid DESC LIMIT 1", (project_id, name)).fetchone()
        if row is None:
            if name in _builtin_names(store):
                raise _immutable(name)
            raise ValueError(f"No installed Skill named {name}")
        directory = store.resolve_data_path(row['path'])
        validate_package(directory)
        manifest = parse_skill(directory / 'SKILL.md')
        checks = [
            {'check': 'manifest_identity', 'passed': manifest['name'] == row['name']},
            {'check': 'content_digest', 'passed': manifest['digest'] == row['digest']},
            {'check': 'method_only', 'passed': not list_scripts(directory)},
        ]
        passed = all(item['passed'] for item in checks)
        if passed:
            connection.execute("UPDATE a3_skills SET state = 'trialled' WHERE id = ?", (row['id'],))
    return {'name': name, 'passed': passed, 'checks': checks, 'execution_performed': False,
            'note': 'Package validation only. No script, solver or engineering fixture was executed.'}


def enable(store: AgentStore, project_id: str, name: str) -> dict[str, Any]:
    with store._connect() as connection:
        row = connection.execute(
            "SELECT * FROM a3_skills WHERE project_id = ? AND name = ?"
            " AND state = 'trialled' ORDER BY rowid DESC LIMIT 1", (project_id, name)).fetchone()
        if row is None:
            if name in _builtin_names(store):
                raise _immutable(name)
            raise ValueError("先试跑包校验，通过后才能启用")
        directory = store.resolve_data_path(row["path"])
        manifest = parse_skill(directory / "SKILL.md")
        validate_package(directory)
        if manifest["digest"] != row["digest"] or list_scripts(directory):
            raise ValueError("Skill package changed or contains executable scripts; validate it again.")
        connection.execute("UPDATE a3_skills SET enabled = 0"
                           " WHERE project_id = ? AND name = ?", (project_id, name))
        connection.execute("UPDATE a3_skills SET enabled = 1, state = 'enabled' WHERE id = ?",
                           (row["id"],))
    return {"name": name, "enabled": True, "id": row["id"], "digest": row["digest"]}


def revoke(store: AgentStore, project_id: str, name: str) -> dict[str, Any]:
    with store._connect() as connection:
        row = connection.execute(
            "SELECT id FROM a3_skills WHERE project_id = ? AND name = ?"
            " ORDER BY rowid DESC LIMIT 1", (project_id, name)).fetchone()
        if row is None:
            if name in _builtin_names(store):
                raise _immutable(name)
        else:
            connection.execute("UPDATE a3_skills SET enabled = 0, state = 'revoked'"
                               " WHERE project_id = ? AND name = ?", (project_id, name))
    return {"name": name, "enabled": False}


def _skill_row(store: AgentStore, skill_id: str) -> Any:
    with store._connect() as connection:
        return connection.execute(
            "SELECT * FROM a3_skills WHERE id = ?", (skill_id,)
        ).fetchone()


def build_skill_document(name: str, description: str, body: str) -> str:
    """Build a SKILL.md without allowing frontmatter injection through the form."""
    return (
        "---\n"
        f"name: {name}\n"
        f"description: {json.dumps(description, ensure_ascii=False)}\n"
        "version: 1.0.0\n"
        "allowed-tools: []\n"
        "---\n\n"
        f"{body.strip()}\n"
    )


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
    directory = uploads_root / project_id / new_id("skill_")
    directory.mkdir(parents=True, exist_ok=False)
    (directory / "SKILL.md").write_text(
        build_skill_document(name, description, body), encoding="utf-8"
    )
    installed = None
    try:
        installed = install(store, project_id, directory, enable=False)
        if auto_enable:
            trial_result = trial(store, project_id, name)
            if not trial_result.get("passed"):
                raise SkillPolicyError(
                    "SKILL_TRIAL_FAILED",
                    "Skill 包校验未通过，已保留为待校验状态。",
                    422,
                )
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
            raise SkillPolicyError(
                "SKILL_HAS_SCRIPTS", "包含脚本的 Skill 仅支持安装后手动审阅，不能自动启用。", 422
            )
        if manifest["digest"] != row["digest"]:
            raise SkillPolicyError("SKILL_DIGEST_MISMATCH", "Skill 包已变化，请重新上传。", 409)
        with store._connect() as connection:
            connection.execute(
                "UPDATE a3_skills SET enabled = 0 WHERE project_id = ? AND name = ?",
                (project_id, row["name"]),
            )
            connection.execute(
                "UPDATE a3_skills SET enabled = 1, state = 'enabled' WHERE id = ?",
                (skill_id,),
            )
    else:
        with store._connect() as connection:
            connection.execute(
                "UPDATE a3_skills SET enabled = 0, state = 'revoked' WHERE id = ?",
                (skill_id,),
            )
    return _skill_entry(store, project_id, skill_id)


def delete_custom_skill(
    store: AgentStore, project_id: str, skill_id: str
) -> dict[str, Any]:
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
        remaining = connection.execute(
            "SELECT 1 FROM a3_skills WHERE path = ? LIMIT 1", (row["path"],)
        ).fetchone()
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
    _, directory = _readable_skill(store, project_id, skill_id)
    return load_reference(directory, relative, max_bytes=32 * 1024)


def read_skill_content(
    store: AgentStore, project_id: str, skill_id: str
) -> dict[str, Any]:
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
        "body": manifest["body"][:32_000],
        "references": list_references(directory),
        "raw_bytes": len(raw.encode("utf-8")),
    }


def load(store: AgentStore, project_id: str, name: str,
         digest: str | None = None) -> dict[str, Any] | None:
    with store._connect() as connection:
        if digest:
            row = connection.execute(
                "SELECT * FROM a3_skills WHERE project_id IN (?, 'reference') AND name = ? AND digest = ?"
                " AND (enabled = 1 OR state = 'archived') AND state != 'revoked' ORDER BY project_id = ? DESC, rowid DESC LIMIT 1",
                (project_id, name, digest, project_id)).fetchone()
        else:
            row = connection.execute(
                "SELECT * FROM a3_skills WHERE project_id IN (?, 'reference') AND name = ?"
                " AND enabled = 1 AND state != 'revoked' ORDER BY project_id = ? DESC, rowid DESC LIMIT 1",
                (project_id, name, project_id)).fetchone()
    if row is None:
        return None
    if not row["enabled"] and not (digest and row["state"] == "archived" and
            _is_builtin_path(store,store.path.parent / "builtin-skills",row["path"])):
        return None
    directory = store.resolve_data_path(row["path"])
    try:
        manifest = parse_skill(directory / "SKILL.md", allow_retired=True)
    except FileNotFoundError as error:
        raise ValueError(
            f"Skill {row['name']} is registered at {row['path']}, which is missing from the "
            f"current data directory ({store.path.parent}). Re-upload the skill package.") from error
    if manifest["digest"] != row["digest"]:
        return None
    return {"name": row["name"], "version": row["version"], "path": str(directory),
            "digest": row["digest"], "allowed_tools": manifest["allowed_tools"],
            "unavailable_tools": manifest["unavailable_tools"],
            "scripts": list_scripts(directory), "references": list_references(directory),
            "body": manifest["body"]}
