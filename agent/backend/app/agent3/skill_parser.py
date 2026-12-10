"""Skill frontmatter parsing, section indexing, package validation, and references."""
from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path
from typing import Any

NAME = re.compile(r"^[a-z0-9]+(-[a-z0-9]+)*$")
MAX_SKILL_FILE_BYTES = 512_000
MAX_INLINE_BODY_BYTES = MAX_SKILL_FILE_BYTES
MAX_DESCRIPTION_CHARS = 300

ALLOWED_SUFFIXES = {".md", ".txt", ".json", ".yaml", ".yml", ".csv", ".py"}
FORBIDDEN_SUFFIXES = {
    ".sh", ".bash", ".zsh", ".ps1", ".js", ".mjs", ".cjs", ".ts",
    ".rb", ".go", ".rs", ".c", ".cc", ".cpp", ".jar", ".exe", ".bat",
}
KNOWN_PERMISSIONS = {
    "run_python", "vsp_analyze", "vsp_render", "fs_read", "fs_write", "ask_user",
    # Legacy names retained for backwards-compatible custom skills
    "vsp_inspect", "vsp_edit", "vsp_compare", "vsp_python",
    "workspace", "knowledge", "design_ledger",
}

_ATX_HEADING = re.compile(r"^ {0,3}(#{1,6})(?:[ \t]+(.*)|$)")
_CODE_FENCE = re.compile(r"^ {0,3}(`{3,}|~{3,})(.*)$")


class SkillPolicyError(ValueError):
    """A skill write was refused by an immutable-name or ownership policy."""

    def __init__(self, code: str, message: str, status_code: int = 403):
        super().__init__(message)
        self.code = code
        self.status_code = status_code


def validate_package(skill_dir: Path) -> None:
    """Accept documentation/data and historical Python, never other executables."""
    for path in skill_dir.rglob("*"):
        if not path.is_file():
            continue
        suffix = path.suffix.lower()
        if suffix in FORBIDDEN_SUFFIXES:
            raise ValueError(
                f"skill 只能包含 Python 脚本；发现 {path.name}。"
                "Skill 仅作为方法文档加载，不提供 shell 或 Node 执行"
            )
        if suffix not in ALLOWED_SUFFIXES:
            raise ValueError(f"不支持的文件类型：{path.name}")
        if suffix == ".py":
            first = path.read_text(encoding="utf-8", errors="replace").splitlines()[:1]
            if first and first[0].startswith("#!") and "python" not in first[0]:
                raise ValueError(f"{path.name} 的 shebang 不是 Python")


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
            meta[key] = ", ".join(item.strip().strip("'\"") for item in value[1:-1].split(",") if item.strip())
            continue
        if not value:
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
    return {
        "name": name,
        "description": meta["description"][:1024],
        "version": meta.get("version", "local"),
        "allowed_tools": [tool for tool in requested if tool in KNOWN_PERMISSIONS],
        "unavailable_tools": unknown,
        "body": body.strip(),
        "digest": hashlib.sha256(text.encode("utf-8")).hexdigest()[:16],
    }


def model_sections(body: str, section: int | str | None = None) -> dict[str, Any]:
    """Outline a verified skill body; a 1-based selector returns only that section."""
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
                    start = 0
            heading = re.sub(r"(?:^|[ \t]+)#+[ \t]*$", "", title or "").strip()
            add(start, heading, len(hashes))
    if not starts and body.strip():
        add(0, None, 0)

    if section is None:
        return {"body": body, "sections": sections, "section": None}

    def _slice_entries(entries: list[dict[str, Any]], label: str, *, mode: str | None = None) -> dict[str, Any]:
        ordered = sorted(entries, key=lambda entry: entry["index"])
        bodies = [
            body[starts[e["index"] - 1]: (starts[e["index"]] if e["index"] < len(starts) else len(body))].strip()
            for e in ordered
        ]
        out: dict[str, Any] = {
            "body": "\n\n".join(bodies),
            "sections": sections,
            "section": label,
            "matched_sections": [e["index"] for e in ordered],
        }
        if mode:
            out["section_match_mode"] = mode
        return out

    if isinstance(section, str):
        requested = section.strip()
        if not requested:
            return {"body": body, "sections": sections, "section": None}
        if requested.isdigit():
            section = int(requested)
        else:
            matches = [e for e in sections if e["heading"] and e["heading"].casefold() == requested.casefold()]
            if not matches:
                matches = [e for e in sections if e["heading"] and requested.casefold() in e["heading"].casefold()]
            if len(matches) == 1:
                section = matches[0]["index"]
            elif len(matches) > 1:
                return _slice_entries(matches[:3], requested, mode="heading_multi")
            else:
                stop = {"and", "the", "for", "with", "from", "into", "skill"}
                req_words = {
                    w[:-1] if len(w) > 3 and w.endswith("s") else w
                    for w in re.findall(r"[a-z0-9]+|[\u4e00-\u9fff]+", requested.casefold())
                    if w not in stop
                }
                fuzzy = []
                for entry in sections:
                    heading = entry.get("heading")
                    if not heading:
                        continue
                    words = {
                        w[:-1] if len(w) > 3 and w.endswith("s") else w
                        for w in re.findall(r"[a-z0-9]+|[\u4e00-\u9fff]+", heading.casefold())
                    }
                    score = len(req_words & words)
                    if score:
                        fuzzy.append((score, entry["index"], entry))
                if fuzzy:
                    chosen = [entry for _, _, entry in sorted(fuzzy, key=lambda item: (-item[0], item[1]))[:3]]
                    return _slice_entries(chosen, requested, mode="heading_fuzzy")

                # Search section bodies when the caller passed a topic keyword (e.g. "bwb", "convergence").
                needle = requested.casefold()
                body_hits = []
                for entry in sections:
                    idx = entry["index"]
                    chunk = body[starts[idx - 1]: (starts[idx] if idx < len(starts) else len(body))].casefold()
                    if needle in chunk:
                        body_hits.append((10, idx, entry))
                    elif req_words:
                        chunk_words = {
                            w[:-1] if len(w) > 3 and w.endswith("s") else w
                            for w in re.findall(r"[a-z0-9]+|[\u4e00-\u9fff]+", chunk)
                        }
                        overlap = len(req_words & chunk_words)
                        if overlap:
                            body_hits.append((overlap, idx, entry))
                if body_hits:
                    chosen = [entry for _, _, entry in sorted(body_hits, key=lambda item: (-item[0], item[1]))[:3]]
                    return _slice_entries(chosen, requested, mode="body_keyword")

                # Graceful fallback: never fail a skill load on a topic guess; return the full compact SKILL.md.
                headings = [e["heading"] for e in sections if e["heading"]]
                return {
                    "body": body,
                    "sections": sections,
                    "section": None,
                    "requested_section": requested,
                    "section_fallback": True,
                    "note": (
                        f"No heading or body passage matched {requested!r}; returned full SKILL.md "
                        f"(headings: {', '.join(headings) if headings else 'none'})."
                    ),
                }
    if type(section) is not int or not 1 <= section <= len(starts):
        raise ValueError(f"无效的 Skill 分段编号：{section}（可用分段数：{len(starts)}）")
    end = starts[section] if section < len(starts) else len(body)
    return {"body": body[starts[section - 1]:end], "sections": sections, "section": section}


def list_scripts(skill_dir: Path) -> list[str]:
    scripts = skill_dir / "scripts"
    return sorted(path.name for path in scripts.glob("*.py")) if scripts.is_dir() else []


def list_references(skill_dir: Path) -> list[str]:
    references = skill_dir / "references"
    if not references.is_dir():
        return []
    return sorted(
        path.relative_to(references).as_posix()
        for path in references.rglob("*")
        if path.is_file() and path.suffix.lower() in {".md", ".txt"} and not path.is_symlink()
    )


def load_reference(skill_dir: Path, relative: str, *, max_bytes: int = MAX_SKILL_FILE_BYTES) -> dict[str, Any]:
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


def build_skill_document(name: str, description: str, body: str) -> str:
    return (
        "---\n"
        f"name: {name}\n"
        f"description: {json.dumps(description, ensure_ascii=False)}\n"
        "version: 1.0.0\n"
        "allowed-tools: []\n"
        "---\n\n"
        f"{body.strip()}\n"
    )
