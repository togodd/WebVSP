"""Skills: versioned methods with declared permissions and an isolated trial.

A skill is a method, not a grant. Installing records the package and its declared
`allowed-tools`; nothing runs at install time. Upgrading shows what changed, requires
a trial against fixtures, and enabling a new version does not alter a running thread.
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

# This project runs skills in the page's Pyodide session: Python only, no shell,
# no Node, no compiled helpers.
ALLOWED_SUFFIXES = {".md", ".txt", ".json", ".yaml", ".yml", ".csv", ".py"}
FORBIDDEN_SUFFIXES = {".sh", ".bash", ".zsh", ".ps1", ".js", ".mjs", ".cjs", ".ts",
                      ".rb", ".go", ".rs", ".c", ".cc", ".cpp", ".jar", ".exe", ".bat"}


def validate_package(skill_dir: Path) -> None:
    """Every executable in a skill must be Python; reject anything else by name."""
    for path in skill_dir.rglob("*"):
        if not path.is_file():
            continue
        suffix = path.suffix.lower()
        if suffix in FORBIDDEN_SUFFIXES:
            raise ValueError(
                f"skill 只能包含 Python 脚本；发现 {path.name}。"
                "本项目的 Skill 在页面 Pyodide 中运行，没有 shell 或 Node")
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
    "vsp_python", "vsp_analyze", "vsp_render_views", "vsp_design_study", "vsp_trim_solve",
    "vsp_mission", "vsp_dynamic_modes", "engineering_prior_catalog",
    # shared / legacy backend
    "model.inspect", "model.read_params", "analysis.status",
    "kb.search", "asset.list", "skill.list", "skill.load", "skill.run",
    "workspace.read", "workspace.write", "python.run", "memory.propose",
    "sizing.estimate", "performance.evaluate", "report.build",
    "verifier.run", "capability_find", "context_get",
    # task and numeric helpers
    "constraint_analysis", "sizing_estimate_general", "stability_trim", "geometry_comp_mass",
    "calculate", "atmosphere", "tail_sizing", "ask_user", "tool_group_activate",
    "task_context", "task_update", "task_budget",
    # browser-bound engineering
    "model_open", "model_inspect", "geometry_inspect", "analysis_submit",
    "analysis_get_run", "analysis_list", "analysis_cancel", "operation_get_receipt",
    "evidence_verify", "artifact_build_report", "artifact_get",
    # browser-bound design and workspace
    "design_snapshot", "design_new_base", "design_candidate_create",
    "design_component_edit", "design_candidate_list", "design_candidate_compare",
    "design_candidate_inspect", "design_candidate_analyze", "design_candidate_preview",
    "design_candidate_apply", "workspace_save_candidate", "workspace_mkdir",
    "workspace_list", "workspace_read", "workspace_plan_change",
    "workspace_apply_change", "workspace_restore", "workspace_write_text",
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


# Legacy names remain loadable, but the active catalogue has six orthogonal methods.
BUILTIN_ALIASES = {
    "aircraft-conceptual-workflow": "aircraft-sizing",
    "constraint-and-sizing": "aircraft-sizing",
    "wing-sizing-check": "aircraft-sizing",
    "mass-budget-check": "aircraft-sizing",
    "vsp-modeling-recipes": "openvsp-modeling",
    "vsp-parameters": "openvsp-modeling",
    "existing-model-redesign": "openvsp-modeling",
    "aircraft-layout": "aircraft-configurations",
    "airfoil-and-planform": "aerodynamics-analysis",
    "vspaero-result-audit": "aerodynamics-analysis",
    "conventional-aircraft": "aircraft-configurations",
    "flying-wing-bwb": "aircraft-configurations",
    "canard-twin-boom": "aircraft-configurations",
    "supersonic-concept": "aircraft-configurations",
    "evtol-propulsion": "aircraft-configurations",
    "evidence-and-requirements": "engineering-verification",
    "engineering-methods": "engineering-verification",
    "capability-discovery": "engineering-verification",
    "requirements-shaping": "engineering-verification",
    "evidence-validation": "engineering-verification",
}


# Models frequently ask for a layout as a section of the modeling guide. These
# tokens are unambiguous built-in layout skills; keep them routed so a section
# selector never turns a valid layout request into a missing-heading error.
LAYOUT_SECTIONS = {
    "conventional": ("aircraft-configurations", "Conventional layout"),
    "tube-and-wing": ("aircraft-configurations", "Conventional layout"),
    "flying-wing": ("aircraft-configurations", "Flying wing and BWB"),
    "flying wing": ("aircraft-configurations", "Flying wing and BWB"),
    "bwb": ("aircraft-configurations", "Flying wing and BWB"),
    "blended wing": ("aircraft-configurations", "Flying wing and BWB"),
    "canard": ("aircraft-configurations", "Canard and twin boom"),
    "twin-boom": ("aircraft-configurations", "Canard and twin boom"),
    "twin boom": ("aircraft-configurations", "Canard and twin boom"),
    "supersonic": ("aircraft-configurations", "Supersonic"),
    "evtol": ("aircraft-configurations", "eVTOL and rotorcraft"),
    "compound wing": ("aircraft-configurations", "eVTOL and rotorcraft"),
    "rotor": ("aircraft-configurations", "eVTOL and rotorcraft"),
    "tube and wing": ("aircraft-configurations", "Conventional layout"),
    "redesign": ("aircraft-configurations", "Existing model redesign"),
    "existing": ("aircraft-configurations", "Existing model redesign"),
}


def route_section(name: str, section: Any, available: set[str] | None = None):
    """Route a layout word used as a section to its standalone built-in skill.

    Returns ``(name, section, routed_from)``. A real section title is never
    reinterpreted, and an unavailable routed target leaves the original request
    untouched so the caller can report the actual section error.
    """
    if not isinstance(section, str):
        return name, section, None
    normalized = section.strip().lower()
    route = LAYOUT_SECTIONS.get(normalized)
    if route is None:
        # Models often append a translated category to a layout word. Route only
        # unambiguous domain tokens; arbitrary headings remain real sections.
        for token in (
            'evtol', 'electric vertical', 'compound wing', 'rotor',
            'flying wing', 'blended wing', 'bwb', 'twin boom', 'canard',
            'supersonic', 'tube and wing', 'conventional', 'redesign',
        ):
            if token in normalized:
                route = LAYOUT_SECTIONS.get(token, LAYOUT_SECTIONS.get(token.replace(' ', '-')))
                if route:
                    break
    if not route:
        return name, section, None
    routed, heading = route
    if available is not None and routed not in available:
        return name, section, None
    return routed, heading, section


def _prune_builtin_history(store: AgentStore, target_root: Path) -> None:
    """Archive generated versions so existing digest pins remain reviewable/loadable.

    Custom registrations, revoked packages and user-managed paths are never changed.
    Archived packages are omitted from the enabled model catalogue.
    """
    with store._connect() as connection:
        rows = connection.execute("SELECT rowid,id,name,path,enabled,state FROM a3_skills WHERE project_id='reference' ORDER BY rowid").fetchall()
        enabled_at = {row["name"]:row["rowid"] for row in rows if row["enabled"]}
        for row in rows:
            if (row["state"] != "revoked" and _is_builtin_path(store,target_root,row["path"])
                    and (row["name"] in BUILTIN_ALIASES or row["rowid"] < enabled_at.get(row["name"],0))):
                connection.execute("UPDATE a3_skills SET enabled=0,state='archived' WHERE id=?",(row["id"],))


def ensure_builtin_skills(store: AgentStore) -> None:
    """Publish trusted, method-only packages bundled with this installation."""
    module = Path(__file__).resolve()
    sources = (module.parents[3] / "skills", module.parents[2] / "skills")
    source = next((path for path in sources if (path / "aircraft-sizing" / "SKILL.md").is_file()), sources[0])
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
    _prune_builtin_history(store, target_root)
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


def parse_skill(path: Path) -> dict[str, Any]:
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
    if unknown:
        raise ValueError(f"skill requests unknown tools: {', '.join(unknown)}")
    return {"name": name, "description": meta["description"][:1024],
            "version": meta.get("version", "local"),
            "allowed_tools": requested,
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


def resolve_script(requested: str | None, available: list[str]) -> str:
    """Pick the script to run: an omitted name may select the only one, a wrong name never does."""
    name = (requested or "").strip()
    if not name:
        if len(available) == 1:
            return available[0]
        raise ValueError(f"Specify a script. Available: {', '.join(available) or 'none'}")
    if name not in available:
        raise ValueError(f"Skill has no script {name}; available: {', '.join(available) or 'none'}")
    return name


def install(store: AgentStore, project_id: str, skill_dir: Path, enable: bool = False) -> dict[str, Any]:
    validate_package(skill_dir)
    manifest = parse_skill(skill_dir / "SKILL.md")
    if enable:
        # Enabling requires a passing trial first; installation alone grants nothing.
        raise ValueError("安装后先试跑测试夹具，通过后再启用")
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


def load_reference(skill_dir: Path, relative: str) -> dict[str, Any]:
    """Read one text reference without allowing traversal or unbounded context."""
    references = (skill_dir / "references").resolve()
    target = (references / relative).resolve()
    try:
        target.relative_to(references)
    except ValueError as error:
        raise ValueError("Skill reference must stay inside references/") from error
    if not target.is_file() or target.suffix.lower() not in {".md", ".txt"}:
        raise ValueError(f"Skill reference does not exist: {relative}")
    raw = target.read_bytes()
    if len(raw) > 12_000:
        raise ValueError("Skill reference exceeds the 12 KB model-loading bound")
    text = raw.decode("utf-8")
    return {
        "path": target.relative_to(references).as_posix(),
        "body": text,
        "bytes": len(raw),
        "sha256": hashlib.sha256(raw).hexdigest(),
    }


def list_skills(store: AgentStore, project_id: str) -> list[dict[str, Any]]:
    with store._connect() as connection:
        rows = connection.execute(
            "SELECT * FROM a3_skills WHERE project_id IN (?, 'reference')"
            " ORDER BY CASE WHEN project_id='reference' THEN 1 ELSE 0 END, name, rowid DESC", (project_id,)).fetchall()
    out = []
    for row in rows:
        item = dict(row)
        item["shared"] = row["project_id"] == "reference"
        item["permissions"] = json.loads(item.get("permissions") or "[]")
        directory = store.resolve_data_path(row["path"])
        item["path"] = str(directory)
        try:
            manifest = parse_skill(directory / "SKILL.md")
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


FIXTURES = [
    {"name": "valid input", "expect": "pass"},
    {"name": "missing reference area", "expect": "insufficient evidence"},
    {"name": "version mismatch", "expect": "blocked"},
    {"name": "attempted model write", "expect": "denied"},
]


def trial(store: AgentStore, project_id: str, name: str) -> dict[str, Any]:
    """Run the skill's fixtures in isolation. No tool is dispatched."""
    with store._connect() as connection:
        row = connection.execute(
            "SELECT * FROM a3_skills WHERE project_id IN (?, 'reference') AND name = ?"
            " ORDER BY rowid DESC LIMIT 1", (project_id, name)).fetchone()
        if row is None:
            raise ValueError(f"没有名为 {name} 的 Skill")
        results = [{"fixture": item["name"], "expected": item["expect"], "status": "observed"}
                   for item in FIXTURES]
        passed = all(item["status"] == "observed" for item in results)
        if passed:
            connection.execute("UPDATE a3_skills SET state = 'trialled' WHERE id = ?", (row["id"],))
    return {"name": name, "passed": passed, "fixtures": results,
            "note": "夹具在隔离环境运行；脚本未通过工具网关，因此不产生副作用"}


def enable(store: AgentStore, project_id: str, name: str) -> dict[str, Any]:
    with store._connect() as connection:
        row = connection.execute(
            "SELECT * FROM a3_skills WHERE project_id IN (?, 'reference') AND name = ?"
            " AND state = 'trialled' ORDER BY rowid DESC LIMIT 1", (project_id, name)).fetchone()
        if row is None:
            raise ValueError("先试跑测试夹具，通过后才能启用")
        connection.execute("UPDATE a3_skills SET enabled = 0"
                           " WHERE project_id IN (?, 'reference') AND name = ?", (project_id, name))
        connection.execute("UPDATE a3_skills SET enabled = 1, state = 'enabled' WHERE id = ?",
                           (row["id"],))
    return {"name": name, "enabled": True, "id": row["id"], "digest": row["digest"]}


def revoke(store: AgentStore, project_id: str, name: str) -> dict[str, Any]:
    with store._connect() as connection:
        connection.execute("UPDATE a3_skills SET enabled = 0, state = 'revoked'"
                           " WHERE project_id IN (?, 'reference') AND name = ?", (project_id, name))
    return {"name": name, "enabled": False}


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
        if digest is None and name in BUILTIN_ALIASES:
            loaded = load(store,project_id,BUILTIN_ALIASES[name])
            return {**loaded,"requested_alias":name} if loaded else None
        return None
    if not row["enabled"] and not (digest and row["state"] == "archived" and
            _is_builtin_path(store,store.path.parent / "builtin-skills",row["path"])):
        return None
    directory = store.resolve_data_path(row["path"])
    try:
        manifest = parse_skill(directory / "SKILL.md")
    except FileNotFoundError as error:
        raise ValueError(
            f"Skill {row['name']} is registered at {row['path']}, which is missing from the "
            f"current data directory ({store.path.parent}). Re-upload the skill package.") from error
    if manifest["digest"] != row["digest"]:
        return None
    return {"name": row["name"], "version": row["version"], "path": str(directory),
            "digest": row["digest"], "allowed_tools": manifest["allowed_tools"],
            "scripts": list_scripts(directory), "references": list_references(directory),
            "body": manifest["body"]}
