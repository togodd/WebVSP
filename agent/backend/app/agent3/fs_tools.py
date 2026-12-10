"""Unified read/write filesystem primitives (`fs_read`, `fs_write`) for WebVSP Agent.

Provides line-numbered, paginated reads across:
  - `/work/...`       (project workspace: browser /work or server project directory)
  - `/skills/...`     (read-only enabled skills & reference docs)
  - `/priors/...`     (read-only verified aerospace prior cards)
  - `/docs/api/...`   (live auto-generated `aerolib` & `vspkit` API reference)

And clean CRUD / deterministic line-range editing / atomic candidate saving / live-model
open & promotion under `/work/...`.
"""
from __future__ import annotations

import ast
import base64
import hashlib
import json
import os
import re
import tempfile
from pathlib import Path
from typing import Any, Literal
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field

from app.agent3.design.common import ScopeError, _failure
from app.agent3.design.limits import _BASE_TYPE, _CANDIDATE_TYPE
from app.agent3.models import ToolResult
from app.agent3.tools import ToolError
from app.engineering import aerolib


class FsReadInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    path: str = Field(
        default="/work",
        max_length=4096,
        description=(
            "Path to read or list: '/work' or '/work/...' (project files), "
            "'/skills' or '/skills/<name>/SKILL.md' or '/skills/<name>/references/<file>', "
            "'/priors' (aerospace prior cards), '/docs/api/aerolib', or '/docs/api/vspkit'."
        ),
    )
    line_start: int = Field(default=1, ge=1, le=200_000, description="1-based start line for file reads.")
    line_count: int = Field(default=200, ge=1, le=300, description="Max lines to return (1-300).")
    pattern: str | None = Field(default=None, max_length=200, description="Optional case-insensitive filter/search substring.")
    recursive: bool = Field(default=False, description="List subdirectories recursively when reading a directory.")


class FsWriteInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    action: Literal["write", "edit", "mkdir", "delete", "save_candidate", "open_model", "apply_live"] = Field(
        description=(
            "write: create/overwrite /work text file; "
            "edit: replace exact `old_text` substring (preferred) OR 1-based inclusive [line_start, line_end] lines in /work text file; "
            "mkdir: create folder under /work; "
            "delete: delete a file under /work; "
            "save_candidate: save frozen candidate_ref .vsp3 to /work path; "
            "open_model: load a /work .vsp3 into the live OpenVSP view; "
            "apply_live: promote a frozen candidate_ref to the live OpenVSP view."
        ),
    )
    path: str | None = Field(default=None, max_length=4096, description="Target '/work/...' path.")
    old_text: str | None = Field(default=None, max_length=200_000, description="Exact substring to replace (preferred for action='edit').")
    text: str | None = Field(default=None, max_length=200_000, description="File text (for write) or replacement text (for edit).")
    line_start: int | None = Field(default=None, ge=1, le=200_000, description="1-based inclusive start line (for edit).")
    line_end: int | None = Field(default=None, ge=1, le=200_000, description="1-based inclusive end line (for edit).")
    candidate_ref: str | None = Field(default=None, max_length=160, description="Frozen candidate_ref (for save_candidate / apply_live).")
    replacement_base_ref: str | None = Field(
        default=None,
        max_length=160,
        description="Optional frozen base_ref required when applying a full_model candidate on top of a non-blank live model.",
    )
    overwrite: bool = Field(default=False, description="Allow overwriting an existing file on write/save_candidate.")


def _normalize_rel_work(raw: str | None, *, allow_root: bool = True) -> str:
    text = str(raw or "").strip()
    if text == "/":
        raise ToolError("Use '/work' or '/work/...' instead of '/'.", code="INVALID_PATH")
    while text.startswith("./"):
        text = text[2:]
    if text in {"", "/work", "/work/", "work", "work/", "."}:
        if not allow_root:
            raise ToolError(f"A file path under '/work/...' is required (got {raw!r}).", code="INVALID_PATH")
        return ""
    if text.startswith("/work/"):
        text = text[len("/work/"):]
    elif text.startswith("work/"):
        text = text[len("work/"):]
    if text.startswith("/") or "\x00" in text or "\\" in text:
        raise ToolError(f"Only canonical '/work/...' paths are supported (got {raw!r}).", code="INVALID_PATH")
    parts = [p for p in text.split("/") if p]
    if any(p in {".", ".."} for p in parts):
        raise ToolError(f"Path traversal is forbidden (got {raw!r}).", code="INVALID_PATH")
    if not parts and not allow_root:
        raise ToolError(f"A file path under '/work/...' is required (got {raw!r}).", code="INVALID_PATH")
    return "/".join(parts)


def server_work_root(state: Any, project_id: str) -> Path:
    settings = getattr(state, "settings", None)
    if settings is not None and hasattr(settings, "project_workspace_dir"):
        try:
            root = settings.project_workspace_dir(project_id).resolve()
        except ValueError as exc:
            raise ToolError(str(exc), code="INVALID_PATH") from exc
        root.mkdir(parents=True, exist_ok=True)
        return root
    safe_id = str(project_id or "").strip()
    if not safe_id or "/" in safe_id or "\\" in safe_id or safe_id in {".", ".."} or "\x00" in safe_id:
        raise ToolError("Invalid project_id for workspace directory.", code="INVALID_PATH")
    home = getattr(state, "home", None) or (Path.cwd() / ".data")
    root = (Path(home) / "projects" / safe_id / "workspace").resolve()
    root.mkdir(parents=True, exist_ok=True)
    return root


def _resolve_server_path(root: Path, rel: str) -> Path:
    root_resolved = root.resolve()
    if not rel:
        return root_resolved
    cursor = root_resolved
    for part in [p for p in rel.split("/") if p]:
        if part in {".", ".."} or "\x00" in part or "\\" in part:
            raise ToolError(f"Path traversal is forbidden (got {rel!r}).", code="INVALID_PATH")
        cursor = cursor / part
        if cursor.is_symlink():
            raise ToolError("Symlinks are forbidden inside the project workspace.", code="INVALID_PATH")
    target = cursor.resolve()
    if target != root_resolved and root_resolved not in target.parents:
        raise ToolError(f"Path {rel!r} escapes project workspace.", code="INVALID_PATH")
    return target


def _format_numbered_slice(text: str, line_start: int, line_count: int, pattern: str | None = None) -> dict[str, Any]:
    lines = text.splitlines()
    total = len(lines)
    if pattern:
        needle = pattern.lower()
        matched = [(idx + 1, ln) for idx, ln in enumerate(lines) if needle in ln.lower()]
        sliced = matched[line_start - 1 : line_start - 1 + line_count]
        rendered = "\n".join(f"L{ln_no}: {ln}" for ln_no, ln in sliced)
        return {
            "total_lines": total,
            "matched_lines": len(matched),
            "line_start": line_start,
            "line_end": sliced[-1][0] if sliced else line_start,
            "returned_lines": len(sliced),
            "has_more": (line_start - 1 + len(sliced)) < len(matched),
            "content": rendered,
        }
    start_idx = max(0, line_start - 1)
    end_idx = min(total, start_idx + line_count)
    rendered = "\n".join(f"L{i + 1}: {lines[i]}" for i in range(start_idx, end_idx))
    return {
        "total_lines": total,
        "line_start": start_idx + 1,
        "line_end": end_idx,
        "has_more": end_idx < total,
        "content": rendered,
    }


def write_workspace_bytes(
    browser_call: Any,
    *,
    path: str,
    data: bytes,
    sha256: str,
    overwrite: bool,
    expected_file_version: str | None = None,
) -> ToolResult:
    """Write binary bytes to the live browser workspace with strict SHA-256 readback verification."""
    try:
        payload: dict[str, Any] = {
            "path": path,
            "base64": base64.b64encode(data).decode("ascii"),
            "sha256": sha256,
            "overwrite": overwrite,
        }
        if expected_file_version is not None:
            payload["expected_file_version"] = expected_file_version
        reply = browser_call("agent_workspace_write_bytes", payload)
    except ToolError as error:
        message = str(error)[:800]
        failure = {**error.data, "ok": False, "path": path, "expected_sha256": sha256, "message": message}
        if failure.get("effect_state") != "no_change":
            failure.setdefault("effect_state", "unknown")
            failure.setdefault("durability_status", "unknown")
            failure.setdefault("durable_sha256", None)
        return ToolResult(call_id="", ok=False, error=message, data=failure)

    if isinstance(reply, dict) and reply.get("ok") is False:
        failure = {**reply}
        if not isinstance(failure.get("code"), str) or not failure["code"]:
            failure["code"] = "WORKSPACE_WRITE_FAILED"
        if not (
            failure.get("effect_state") == "no_change"
            and failure["code"] in ("FILE_EXISTS", "DIGEST_MISMATCH", "STALE_FILE")
            and "durability_status" not in failure
        ):
            failure["effect_state"] = "unknown"
            if failure.get("durability_status") not in ("mismatch", "unknown"):
                failure["durability_status"] = "unknown"
            failure.setdefault("durable_sha256", None)
        failure.setdefault("path", path)
        failure.setdefault("expected_sha256", sha256)
        return ToolResult(
            call_id="",
            ok=False,
            data=failure,
            error=str(failure.get("message") or failure["code"])[:800],
        )

    if isinstance(reply, dict):
        expected = {
            "effect_state": "committed",
            "durability_status": "verified",
            "path": path,
            "expected_sha256": sha256,
            "durable_sha256": sha256,
            "sha256": sha256,
            "file_version": sha256,
            "byte_count": len(data),
        }
        invalid = [
            key
            for key, value in expected.items()
            if type(reply.get(key)) is not type(value) or reply[key] != value
        ]
        if reply.get("ok") is not True:
            invalid.append("ok")
        if not isinstance(reply.get("summary"), str):
            invalid.append("summary")
        if not re.fullmatch(r"[a-f0-9]{64}", sha256):
            invalid.append("digest format")
        if not invalid:
            return ToolResult(call_id="", ok=True, data=reply, summary=reply["summary"][:240])
        detail = ", ".join(invalid)
    else:
        detail = "missing structured result"

    message = (
        f"The browser did not confirm the durable write ({detail}). "
        "Reload the project tab and check the workspace before saving again."
    )
    return ToolResult(
        call_id="",
        ok=False,
        error=message,
        data={
            "ok": False,
            "code": "BROWSER_PROTOCOL_ERROR",
            "effect_state": "unknown",
            "durability_status": "unknown",
            "path": path,
            "expected_sha256": sha256,
            "durable_sha256": None,
            "message": message,
        },
    )


def atomic_write_verified(
    root: Path,
    *,
    rel: str,
    data: bytes,
    sha256: str,
    overwrite: bool,
    expected_file_version: str | None = None,
) -> ToolResult:
    """Atomically write bytes into server project workspace with fsync + SHA-256 readback verification."""
    target = _resolve_server_path(root, rel)
    if not target.exists() and expected_file_version is not None:
        return ToolResult(
            call_id="",
            ok=False,
            error=f"File '/work/{rel}' does not exist on disk.",
            data={"ok": False, "code": "STALE_FILE", "effect_state": "no_change", "path": f"/work/{rel}"},
        )
    if target.exists():
        if target.is_dir():
            return ToolResult(
                call_id="",
                ok=False,
                error=f"Path '/work/{rel}' is a directory.",
                data={"ok": False, "code": "IS_DIRECTORY", "effect_state": "no_change", "path": f"/work/{rel}"},
            )
        current_sha = hashlib.sha256(target.read_bytes()).hexdigest()
        if not overwrite:
            return ToolResult(
                call_id="",
                ok=False,
                error=f"/work/{rel} already exists; pass overwrite=true to replace.",
                data={"ok": False, "code": "FILE_EXISTS", "effect_state": "no_change", "path": f"/work/{rel}", "file_version": current_sha},
            )
        if expected_file_version is not None and current_sha != expected_file_version:
            return ToolResult(
                call_id="",
                ok=False,
                error=f"/work/{rel} changed on disk since last read.",
                data={"ok": False, "code": "STALE_FILE", "effect_state": "no_change", "path": f"/work/{rel}", "file_version": current_sha},
            )
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
    except (FileExistsError, NotADirectoryError) as exc:
        return ToolResult(
            call_id="",
            ok=False,
            error=f"Cannot create parent directory for /work/{rel}: {exc}",
            data={"ok": False, "code": "PARENT_IS_FILE", "effect_state": "no_change", "path": f"/work/{rel}"},
        )
    tmp_path: Path | None = None
    try:
        fd, tmp_name = tempfile.mkstemp(prefix=".webvsp_tmp_", dir=str(target.parent))
        tmp_path = Path(tmp_name)
        with os.fdopen(fd, "wb") as handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_path, target)
        tmp_path = None
        readback_sha = hashlib.sha256(target.read_bytes()).hexdigest()
        if readback_sha != sha256:
            return ToolResult(
                call_id="",
                ok=False,
                error=f"SHA-256 readback mismatch writing /work/{rel}.",
                data={
                    "ok": False,
                    "code": "DIGEST_MISMATCH",
                    "effect_state": "unknown",
                    "durability_status": "mismatch",
                    "path": f"/work/{rel}",
                    "expected_sha256": sha256,
                    "durable_sha256": readback_sha,
                },
            )
        return ToolResult(
            call_id="",
            ok=True,
            summary=f"Saved /work/{rel} ({len(data)} bytes)",
            data={
                "ok": True,
                "path": f"/work/{rel}",
                "sha256": readback_sha,
                "expected_sha256": sha256,
                "durable_sha256": readback_sha,
                "file_version": readback_sha,
                "byte_count": len(data),
                "effect_state": "committed",
                "durability_status": "verified",
            },
        )
    finally:
        if tmp_path is not None:
            try:
                tmp_path.unlink(missing_ok=True)
            except OSError:
                pass


def _read_skills_virtual(runtime: Any, project_id: str, path: str, args: FsReadInput) -> ToolResult:
    from app.agent3 import skill_parser, skill_registry

    rel = path[len("/skills"):].strip("/")
    items = [item for item in skill_registry.list_skills(runtime.store, project_id) if item.get("enabled")]
    if not rel:
        entries = [
            {
                "path": f"/skills/{item['name']}/SKILL.md",
                "name": item["name"],
                "description": (item.get("description") or "")[:240],
                "references": [f"/skills/{item['name']}/references/{r}" for r in (item.get("references") or [])],
            }
            for item in items
        ]
        if args.pattern:
            q = args.pattern.lower()
            entries = [e for e in entries if q in json.dumps(e, ensure_ascii=False).lower()]
        return ToolResult(call_id="", ok=True, summary=f"Listed {len(entries)} enabled skills", data={"path": "/skills", "entries": entries})

    parts = rel.split("/")
    skill_name = parts[0]
    loaded = skill_registry.load(runtime.store, project_id, skill_name)
    if loaded is None:
        avail = [i["name"] for i in items]
        raise ToolError(f"Unknown or disabled skill {skill_name!r}. Available: {avail}", code="NOT_FOUND")
    skill_dir = Path(loaded["path"])
    if len(parts) == 1 or (len(parts) == 2 and parts[1] == "SKILL.md"):
        body = (skill_dir / "SKILL.md").read_text(encoding="utf-8", errors="replace")
        sliced = _format_numbered_slice(body, args.line_start, args.line_count, args.pattern)
        return ToolResult(
            call_id="",
            ok=True,
            summary=f"Read /skills/{skill_name}/SKILL.md ({sliced['line_start']}-{sliced.get('line_end', sliced['line_start'])}/{sliced['total_lines']})",
            data={"path": f"/skills/{skill_name}/SKILL.md", "references": loaded.get("references") or [], **sliced},
        )
    ref_rel = "/".join(parts[1:]).removeprefix("references/")
    try:
        ref_doc = skill_parser.load_reference(skill_dir, ref_rel)
    except ValueError as exc:
        raise ToolError(str(exc), code="NOT_FOUND") from exc
    sliced = _format_numbered_slice(str(ref_doc["body"]), args.line_start, args.line_count, args.pattern)
    return ToolResult(
        call_id="",
        ok=True,
        summary=f"Read /skills/{skill_name}/references/{ref_doc['path']}",
        data={"path": f"/skills/{skill_name}/references/{ref_doc['path']}", **sliced},
    )


def _read_priors_virtual(path: str, args: FsReadInput) -> ToolResult:
    from app.engineering.builtin_priors import load_bundle

    bundle = load_bundle()
    cards = bundle.get("cards") or []
    rel = path[len("/priors"):].strip("/")
    if not rel:
        rows = [
            {
                "path": f"/priors/{c.card_id}",
                "card_id": c.card_id,
                "metric": c.metric,
                "definition": str(c.definition)[:200],
                "si_value": c.si_value,
                "si_unit": c.si_unit,
                "aliases": list(c.aliases[:4]),
                "source_id": c.source_id,
            }
            for c in cards
        ]
        if args.pattern:
            q = args.pattern.lower()
            rows = [r for r in rows if q in json.dumps(r, ensure_ascii=False).lower()]
        return ToolResult(call_id="", ok=True, summary=f"Listed {len(rows)} verified prior cards", data={"path": "/priors", "entries": rows})

    match = next((c for c in cards if c.card_id == rel), None)
    if match is None:
        raise ToolError(f"Unknown prior card {rel!r}. List '/priors' first.", code="NOT_FOUND")
    text = json.dumps(match.model_dump(mode="json") if hasattr(match, "model_dump") else match.__dict__, indent=2, ensure_ascii=False)
    sliced = _format_numbered_slice(text, args.line_start, args.line_count, args.pattern)
    return ToolResult(call_id="", ok=True, summary=f"Read /priors/{rel}", data={"path": f"/priors/{rel}", **sliced})


def _read_docs_api_virtual(runtime: Any, project_id: str, path: str, args: FsReadInput) -> ToolResult:
    rel = path[len("/docs/api"):].strip("/").lower()
    if not rel:
        return ToolResult(
            call_id="",
            ok=True,
            summary="Listed API reference docs",
            data={"path": "/docs/api", "entries": ["/docs/api/aerolib", "/docs/api/vspkit", "/docs/api/components"]},
        )
    if rel == "aerolib" or rel.startswith("aerolib/"):
        topic = rel.split("/", 1)[1] if "/" in rel else None
        text = aerolib.help(topic)
        sliced = _format_numbered_slice(text, args.line_start, args.line_count, args.pattern)
        return ToolResult(call_id="", ok=True, summary=f"Read /docs/api/{rel}", data={"path": f"/docs/api/{rel}", **sliced})
    if rel == "vspkit" or rel.startswith("vspkit/"):
        from app.agent3.design.python_api import inspect_python_api

        query = args.pattern or (rel.split("/", 1)[1] if "/" in rel else "")
        res = inspect_python_api({"module": "vspkit", "query": query})
        if isinstance(res, dict) and isinstance(res.get("matches"), list):
            lines = [f"vspkit API ({len(res['matches'])} functions; import vspkit as vk):"]
            for m in res["matches"]:
                sig = str(m.get("signature") or m.get("name") or "")
                desc_lines = str(m.get("description") or "").splitlines()
                desc = desc_lines[0][:140] if desc_lines else ""
                lines.append(f"- vk.{sig} — {desc}" if desc else f"- vk.{sig}")
            text = "\n".join(lines)
        else:
            text = json.dumps(res, indent=2, ensure_ascii=False) if isinstance(res, dict) else str(res)
        sliced = _format_numbered_slice(text, args.line_start, args.line_count)
        return ToolResult(call_id="", ok=True, summary=f"Read /docs/api/{rel}", data={"path": f"/docs/api/{rel}", **sliced})
    if rel == "components" or rel.startswith("components/"):
        from app.agent3.component_library import inspect_component_catalog

        comp_id = path[len("/docs/api"):].strip("/").split("/", 1)[1] if "/" in rel else None
        query_args: dict[str, Any] = {}
        if comp_id:
            query_args["component_id"] = comp_id
        elif args.pattern:
            query_args["query"] = args.pattern
        res = inspect_component_catalog(query_args, runtime.state, project_id)
        text = json.dumps(res, indent=2, ensure_ascii=False)
        sliced = _format_numbered_slice(text, args.line_start, args.line_count, args.pattern if comp_id else None)
        return ToolResult(call_id="", ok=True, summary=f"Read /docs/api/{rel}", data={"path": f"/docs/api/{rel}", **sliced})
    raise ToolError(f"Unknown API doc {path!r}. Use '/docs/api/aerolib', '/docs/api/vspkit', or '/docs/api/components'.", code="NOT_FOUND")


def read_work_text_with_version(runtime: Any, project_id: str, rel: str) -> tuple[str, str | None]:
    """Read a full UTF-8 text file from the authoritative project `/work` directory."""
    root = server_work_root(runtime.state, project_id)
    target = _resolve_server_path(root, rel)
    if not target.is_file():
        raise ToolError(f"File not found: /work/{rel}", code="NOT_FOUND")
    raw_bytes = target.read_bytes()
    return raw_bytes.decode("utf-8", errors="replace"), hashlib.sha256(raw_bytes).hexdigest()


def read_work_text(runtime: Any, project_id: str, rel: str) -> str:
    """Read a full UTF-8 text file from the authoritative project `/work` directory."""
    text, _ = read_work_text_with_version(runtime, project_id, rel)
    return text


def _ensure_browser_parent_dirs(runtime: Any, rel: str) -> None:
    if "/" not in rel:
        return
    parts = rel.split("/")[:-1]
    accum = ""
    for part in parts:
        accum = f"{accum}/{part}" if accum else part
        try:
            runtime.browser_call("agent_workspace_mkdir", {"path": accum})
        except ToolError:
            pass


def execute_fs_read(runtime: Any, project_id: str, raw_args: dict[str, Any]) -> ToolResult:
    args = FsReadInput.model_validate(raw_args)
    path = args.path.strip()
    if path == "/skills" or path.startswith("/skills/"):
        return _read_skills_virtual(runtime, project_id, path, args)
    if path == "/priors" or path.startswith("/priors/"):
        return _read_priors_virtual(path, args)
    if path == "/docs/api" or path.startswith("/docs/api/"):
        return _read_docs_api_virtual(runtime, project_id, path, args)

    rel = _normalize_rel_work(path, allow_root=True)
    root = server_work_root(runtime.state, project_id)
    target = _resolve_server_path(root, rel)
    if not target.exists():
        raise ToolError(f"Path not found: /work/{rel}".rstrip("/"), code="NOT_FOUND")
    if target.is_dir():
        iterator = sorted(target.rglob("*") if args.recursive else target.iterdir())
        entries = []
        needle = args.pattern.lower() if args.pattern else None
        for entry in iterator:
            if entry.is_symlink() or entry.name.startswith(".webvsp_tmp_"):
                continue
            entry_rel = entry.relative_to(root).as_posix()
            if needle and needle not in entry_rel.lower():
                continue
            entries.append({
                "path": f"/work/{entry_rel}",
                "kind": "dir" if entry.is_dir() else "file",
                **({"size_bytes": entry.stat().st_size} if entry.is_file() else {}),
            })
            if len(entries) >= 200:
                break
        return ToolResult(
            call_id="",
            ok=True,
            summary=f"Listed /work/{rel}".rstrip("/"),
            data={"path": f"/work/{rel}".rstrip("/"), "entries": entries},
        )

    text = target.read_text(encoding="utf-8", errors="replace")
    sliced = _format_numbered_slice(text, args.line_start, args.line_count, args.pattern)
    return ToolResult(
        call_id="",
        ok=True,
        summary=f"Read /work/{rel} ({sliced['line_start']}-{sliced.get('line_end', sliced['line_start'])}/{sliced['total_lines']})",
        data={"path": f"/work/{rel}", **sliced},
    )


def _check_python_syntax_if_py(rel: str, text: str) -> str | None:
    if not rel.lower().endswith(".py"):
        return None
    try:
        ast.parse(text, filename=f"/work/{rel}")
        return None
    except SyntaxError as error:
        return f"SyntaxError at line {error.lineno}: {error.msg}"


def execute_fs_write(runtime: Any, project_id: str, raw_args: dict[str, Any], *, design_tools: Any = None) -> ToolResult:
    args = FsWriteInput.model_validate(raw_args)
    has_live = runtime.has_live_browser() if hasattr(runtime, "has_live_browser") else False

    if args.action == "apply_live":
        if not args.candidate_ref:
            raise ToolError("candidate_ref is required for action='apply_live'.", code="INVALID_ARGUMENT")
        if not has_live or design_tools is None:
            raise ToolError("No live browser tab is connected for apply_live.", code="BROWSER_UNAVAILABLE")
        from app.agent3.design.request_schemas import ApplyCandidate

        try:
            return design_tools.apply(
                ApplyCandidate(
                    candidate_ref=args.candidate_ref,
                    replacement_base_ref=args.replacement_base_ref,
                )
            )
        except ScopeError as err:
            return _failure(err)

    if args.action == "open_model":
        rel = _normalize_rel_work(args.path, allow_root=False)
        if not re.search(r"\.vsp3$", rel, re.IGNORECASE):
            raise ToolError("open_model path must end with .vsp3.", code="INVALID_ARGUMENT")
        if not has_live or design_tools is None:
            raise ToolError("No live browser tab is connected for open_model.", code="BROWSER_UNAVAILABLE")
        # Ensure the browser /work copy matches the authoritative server file before opening in live viewport.
        root = server_work_root(runtime.state, project_id)
        target = _resolve_server_path(root, rel)
        if target.is_file():
            raw_bytes = target.read_bytes()
            _ensure_browser_parent_dirs(runtime, rel)
            mirror_res = write_workspace_bytes(
                runtime.browser_call,
                path=rel,
                data=raw_bytes,
                sha256=hashlib.sha256(raw_bytes).hexdigest(),
                overwrite=True,
            )
            if not mirror_res.ok:
                return mirror_res
        from app.agent3.design.live_contracts import ModelOpen

        try:
            return design_tools.open_model(ModelOpen(path=rel))
        except ScopeError as err:
            return _failure(err)

    if args.action == "save_candidate":
        if not args.candidate_ref or not args.path:
            raise ToolError("candidate_ref and path are required for action='save_candidate'.", code="INVALID_ARGUMENT")
        rel = _normalize_rel_work(args.path, allow_root=False)
        if not re.search(r"\.vsp3$", rel, re.IGNORECASE):
            raise ToolError("save_candidate path must end with .vsp3.", code="INVALID_ARGUMENT")
        item = runtime.state.database.get_artifact(args.candidate_ref)
        if item is None or item.project_id != project_id or item.type not in {_BASE_TYPE, _CANDIDATE_TYPE}:
            raise ToolError(
                f"Unknown frozen model candidate_ref {args.candidate_ref!r}.",
                code="DESIGN_NOT_FOUND",
            )
        raw_bytes = runtime.state.artifacts.read_bytes(item.content_hash)
        root = server_work_root(runtime.state, project_id)
        result = atomic_write_verified(
            root,
            rel=rel,
            data=raw_bytes,
            sha256=item.content_hash,
            overwrite=args.overwrite,
        )
        if result.ok and getattr(runtime.state, "artifacts", None) is not None and getattr(runtime.state, "database", None) is not None:
            try:
                saved_art = runtime.state.artifacts.create(
                    artifact_id="ws_" + uuid4().hex,
                    project_id=project_id,
                    artifact_type="workspace_saved_vsp3",
                    data=raw_bytes,
                    metadata={
                        "path": f"/work/{rel}",
                        "candidate_ref": args.candidate_ref,
                        "snapshot_sha256": item.content_hash,
                        "storage_scope": "server_project",
                        "label": (item.metadata or {}).get("label"),
                    },
                    parent_artifact_id=args.candidate_ref,
                )
                runtime.state.database.save_artifact(saved_art)
                result.data = {**(result.data or {}), "artifact_id": saved_art.id}
            except Exception:
                pass
        if isinstance(result.data, dict):
            result.data = {
                **result.data,
                "path": f"/work/{rel}",
                "candidate_ref": args.candidate_ref,
                "storage_scope": "server_project",
            }
        return result

    rel = _normalize_rel_work(args.path, allow_root=False)

    if args.action == "mkdir":
        root = server_work_root(runtime.state, project_id)
        target = _resolve_server_path(root, rel)
        if target.exists() and not target.is_dir():
            raise ToolError(f"A file already exists at /work/{rel}.", code="CONFLICT")
        try:
            target.mkdir(parents=True, exist_ok=True)
        except (FileExistsError, NotADirectoryError) as exc:
            raise ToolError(f"Cannot create directory /work/{rel}: {exc}", code="CONFLICT") from exc
        return ToolResult(
            call_id="",
            ok=True,
            summary=f"Created directory /work/{rel}",
            data={"path": f"/work/{rel}", "action": "mkdir", "storage_scope": "server_project"},
        )

    if args.action == "delete":
        root = server_work_root(runtime.state, project_id)
        target = _resolve_server_path(root, rel)
        if not target.is_file():
            raise ToolError(f"File not found: /work/{rel}", code="NOT_FOUND")
        target.unlink()
        return ToolResult(
            call_id="",
            ok=True,
            summary=f"Deleted /work/{rel}",
            data={"path": f"/work/{rel}", "action": "delete", "deleted": True, "storage_scope": "server_project"},
        )

    if rel.casefold().endswith(".vsp3"):
        raise ToolError(
            "Write .vsp3 files only via fs_write(action='save_candidate', candidate_ref=..., path='/work/....vsp3'); "
            "text writes would corrupt binary OpenVSP models.",
            code="INVALID_PATH",
        )

    expected_version: str | None = None
    if args.action == "edit":
        if args.text is None:
            raise ToolError("action='edit' requires `text` (plus either `old_text` or `line_start`+`line_end`).", code="INVALID_ARGUMENT")
        existing, expected_version = read_work_text_with_version(runtime, project_id, rel)
        if args.old_text is not None:
            if not args.old_text:
                raise ToolError("`old_text` must be non-empty for action='edit'.", code="INVALID_ARGUMENT")
            count = existing.count(args.old_text)
            if count == 0:
                raise ToolError(
                    f"`old_text` was not found in /work/{rel}. Read the file with fs_read first to copy the exact target block.",
                    code="TARGET_NOT_FOUND",
                )
            if count > 1:
                raise ToolError(
                    f"`old_text` matched {count} locations in /work/{rel}; include more surrounding context lines to make it unique.",
                    code="AMBIGUOUS_TARGET",
                )
            next_text = existing.replace(args.old_text, args.text, 1)
        else:
            if args.line_start is None or args.line_end is None:
                raise ToolError("action='edit' requires either `old_text` or both `line_start` and `line_end`.", code="INVALID_ARGUMENT")
            if args.line_end < args.line_start:
                raise ToolError("line_end must be >= line_start.", code="INVALID_ARGUMENT")
            lines = existing.splitlines()
            if args.line_start > len(lines) + 1 or args.line_end > max(len(lines), 1):
                raise ToolError(
                    f"Line range [{args.line_start}, {args.line_end}] exceeds file length ({len(lines)} lines).",
                    code="INVALID_RANGE",
                )
            replacement = args.text.splitlines() if args.text else []
            updated_lines = lines[: args.line_start - 1] + replacement + lines[args.line_end :]
            next_text = "\n".join(updated_lines) + ("\n" if updated_lines else "")
    else:
        if args.text is None:
            raise ToolError("action='write' requires text.", code="INVALID_ARGUMENT")
        next_text = args.text

    syntax_err = _check_python_syntax_if_py(rel, next_text)
    if syntax_err:
        raise ToolError(f"Refused to save /work/{rel}: {syntax_err}", code="PYTHON_SYNTAX_ERROR")

    root = server_work_root(runtime.state, project_id)
    raw_bytes = next_text.encode("utf-8")
    res = atomic_write_verified(
        root,
        rel=rel,
        data=raw_bytes,
        sha256=hashlib.sha256(raw_bytes).hexdigest(),
        overwrite=(args.action == "edit" or args.overwrite),
        expected_file_version=expected_version if args.action == "edit" else None,
    )
    if not res.ok:
        raise ToolError(res.error or "Write failed", code=str((res.data or {}).get("code") or "FS_WRITE_FAILED"))
    return ToolResult(
        call_id="",
        ok=True,
        summary=f"Saved /work/{rel} ({len(next_text.splitlines())} lines)",
        data={
            "path": f"/work/{rel}",
            "action": args.action,
            "lines": len(next_text.splitlines()),
            "size_bytes": len(raw_bytes),
            "storage_scope": "server_project",
        },
    )
