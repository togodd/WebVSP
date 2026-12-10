"""Workspace tools executed by the bound browser or server-side project workspace in headless mode."""
from __future__ import annotations

import base64
import hashlib
import os
import re
import tempfile
from pathlib import Path as FsPath
from typing import Annotated, Any, Literal
from uuid import uuid4

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    StringConstraints,
    ValidationError,
    field_validator,
    model_validator,
)

from app.agent3.coerce import FlexBool, FlexInt
from app.agent3.models import ToolResult, ToolSpec
from app.agent3.tools import Registry, ToolError

Path = Annotated[str, StringConstraints(min_length=1, max_length=4096)]
Ref = Annotated[str, StringConstraints(min_length=1, max_length=160)]


class Input(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")

    @staticmethod
    def _relative_path(value: Any) -> Any:
        """Accept the native /work spelling while persisting only relative paths."""
        if not isinstance(value, str):
            return value
        if value in {"/work", "work", ".", "./"}:
            return ""
        if value.startswith("/work/"):
            value = value[len("/work/"):]
        elif value.startswith("work/"):
            value = value[len("work/"):]
        while value.startswith("./"):
            value = value[2:]
        if value.startswith("/"):
            raise ValueError("Only paths inside /work are supported.")
        return value

    @model_validator(mode="before")
    @classmethod
    def normalise_workspace_paths(cls, value: Any) -> Any:
        if not isinstance(value, dict):
            return value
        data = dict(value)
        if "path" in data:
            data["path"] = cls._relative_path(data["path"])
        for field in ("paths", "exclude_paths"):
            if isinstance(data.get(field), list):
                data[field] = [cls._relative_path(item) for item in data[field]]
        return data


class ListFiles(Input):
    path: str = Field(default="", max_length=4096, description="Workspace-relative directory. Empty means workspace root.")
    recursive: FlexBool = False
    pattern: str | None = Field(default=None, max_length=200, description="Case-insensitive substring of the relative path.")
    limit: FlexInt = Field(default=50, ge=1, le=500, description="Entries per page (1-500).")
    cursor: str | None = Field(default=None, max_length=200)


class ReadFile(Input):
    path: Path
    line_start: FlexInt = Field(default=1, ge=1, le=100_000)
    line_count: FlexInt = Field(default=50, ge=1, le=200)


class AllFiles(Input):
    kind: Literal["all_files"]


class Paths(Input):
    kind: Literal["paths"]
    paths: list[Path] = Field(min_length=1, max_length=100)


class Plan(Input):
    operation: Literal["trash"]
    scope: Annotated[AllFiles | Paths, Field(discriminator="kind")]
    exclude_paths: list[Path] = Field(default_factory=list, max_length=100)
    expected_revision: Ref | None = None


class Apply(Input):
    plan_id: Ref


class Restore(Input):
    receipt_id: Ref


class Receipt(Input):
    operation_ref: Ref


class MakeDir(Input):
    path: str = Field(default="", max_length=4096, description="Workspace-relative folder to create (note: /work root already exists).")


class SaveCandidate(Input):
    candidate_ref: Ref = Field(description="candidate_ref from vsp_python or vsp_inspect(action='candidates').")
    path: Path = Field(description="Workspace-relative .vsp3 path. Its folders are created as needed.")
    overwrite: bool = Field(default=False, description="Replace an existing file at that path.")
    expected_file_version: str | None = Field(default=None, max_length=128,
        description="When overwriting, the current file_version from workspace(action='read'); a stale value is refused.")

    @field_validator("path")
    @classmethod
    def native_model_extension(cls, value: str) -> str:
        if not value.casefold().endswith(".vsp3"):
            raise ValueError("A native candidate must be saved with a .vsp3 extension.")
        return value


class WriteText(Input):
    path: Path
    text: str = Field(max_length=64_000)
    mode: Literal["create", "overwrite"] = "create"
    expected_file_version: Ref | None = None

    @field_validator("path")
    @classmethod
    def text_not_native_model(cls, value: str) -> str:
        if value.casefold().endswith(".vsp3"):
            raise ValueError("Write .vsp3 files only with workspace(action='save_candidate') from a native candidate; "
                             "this text writer would corrupt the model bytes.")
        return value


def write_workspace_bytes(browser_call: Any, *, path: str, data: bytes, sha256: str,
                          overwrite: bool, expected_file_version: str | None = None) -> ToolResult:
    """Only a matching durable receipt proves the requested candidate was saved."""
    try:
        payload = {"path": path, "base64": base64.b64encode(data).decode("ascii"),
                   "sha256": sha256, "overwrite": overwrite}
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
        if not (failure.get("effect_state") == "no_change"
                and failure["code"] in ("FILE_EXISTS", "DIGEST_MISMATCH", "STALE_FILE")
                and "durability_status" not in failure):
            # A refused or legacy reply cannot confirm a commit or promise that nothing changed.
            failure["effect_state"] = "unknown"
            if failure.get("durability_status") not in ("mismatch", "unknown"):
                failure["durability_status"] = "unknown"
            failure.setdefault("durable_sha256", None)
        failure.setdefault("path", path)
        failure.setdefault("expected_sha256", sha256)
        return ToolResult(call_id="", ok=False, data=failure,
                          error=str(failure.get("message") or failure["code"])[:800])

    if isinstance(reply, dict):
        expected = {"effect_state": "committed", "durability_status": "verified", "path": path,
                    "expected_sha256": sha256, "durable_sha256": sha256, "sha256": sha256,
                    "file_version": sha256, "byte_count": len(data)}
        invalid = [key for key, value in expected.items()
                   if type(reply.get(key)) is not type(value) or reply[key] != value]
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

    message = (f"The browser did not confirm the durable write ({detail}). "
               "Reload the project tab and check the workspace before saving again.")
    return ToolResult(call_id="", ok=False, error=message, data={
        "ok": False, "code": "BROWSER_PROTOCOL_ERROR", "effect_state": "unknown",
        "durability_status": "unknown", "path": path, "expected_sha256": sha256,
        "durable_sha256": None, "message": message,
    })


def _resolve_server_path(root: FsPath, rel_path: str, *, allow_root: bool = False) -> tuple[FsPath, str]:
    """Resolve a canonical relative workspace path strictly inside ``root`` without symlink traversal."""
    cleaned = rel_path.strip()
    if "\0" in cleaned or "\\" in cleaned:
        raise ToolError("Workspace path contains forbidden characters.", code="INVALID_PATH", effect_state="no_change")
    parts = [part for part in cleaned.split("/") if part]
    if any(part in {".", ".."} for part in parts):
        raise ToolError("Workspace path must not contain '.' or '..' traversal segments.", code="INVALID_PATH", effect_state="no_change")
    if not parts:
        if allow_root:
            root.mkdir(parents=True, exist_ok=True)
            return root.resolve(), ""
        raise ToolError("Workspace path must not be empty.", code="INVALID_PATH", effect_state="no_change")
    root.mkdir(parents=True, exist_ok=True)
    root_resolved = root.resolve()
    cursor = root_resolved
    for part in parts:
        cursor = cursor / part
        if cursor.is_symlink():
            raise ToolError("Symlinks are forbidden inside the project workspace.", code="INVALID_PATH", effect_state="no_change")
    target = cursor.resolve()
    try:
        rel_norm = target.relative_to(root_resolved).as_posix()
    except ValueError as error:
        raise ToolError("Workspace path escapes the project workspace.", code="INVALID_PATH", effect_state="no_change") from error
    return target, rel_norm


def _atomic_write_verified(
    root: FsPath,
    *,
    path: str,
    data: bytes,
    sha256: str,
    overwrite: bool,
    expected_file_version: str | None = None,
) -> ToolResult:
    """Atomically write bytes into server project workspace with fsync + SHA-256 readback verification."""
    target, rel_norm = _resolve_server_path(root, path)
    if not target.exists() and expected_file_version is not None:
        return ToolResult(
            call_id="",
            ok=False,
            error=f"File '{rel_norm}' does not exist on disk (expected version {expected_file_version[:12]}).",
            data={
                "ok": False,
                "code": "STALE_FILE",
                "effect_state": "no_change",
                "path": rel_norm,
                "expected_sha256": sha256,
                "file_version": None,
            },
        )
    if target.exists():
        if target.is_dir():
            return ToolResult(
                call_id="",
                ok=False,
                error=f"Path '{rel_norm}' is a directory.",
                data={"ok": False, "code": "IS_DIRECTORY", "effect_state": "no_change", "path": rel_norm, "expected_sha256": sha256},
            )
        current_sha = hashlib.sha256(target.read_bytes()).hexdigest()
        if not overwrite:
            return ToolResult(
                call_id="",
                ok=False,
                error=f"File '{rel_norm}' already exists; pass overwrite=true to replace it.",
                data={
                    "ok": False,
                    "code": "FILE_EXISTS",
                    "effect_state": "no_change",
                    "path": rel_norm,
                    "expected_sha256": sha256,
                    "file_version": current_sha,
                },
            )
        if expected_file_version is not None and current_sha != expected_file_version:
            return ToolResult(
                call_id="",
                ok=False,
                error=f"File '{rel_norm}' changed on disk (expected version {expected_file_version[:12]}, actual {current_sha[:12]}).",
                data={
                    "ok": False,
                    "code": "STALE_FILE",
                    "effect_state": "no_change",
                    "path": rel_norm,
                    "expected_sha256": sha256,
                    "file_version": current_sha,
                },
            )
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
    except OSError as error:
        message = f"Cannot create parent directory for '{rel_norm}': {error}"
        return ToolResult(
            call_id="",
            ok=False,
            error=message,
            data={
                "ok": False,
                "code": "INVALID_PATH",
                "effect_state": "no_change",
                "path": rel_norm,
                "expected_sha256": sha256,
                "message": message,
            },
        )
    tmp_path: FsPath | None = None
    try:
        fd, tmp_name = tempfile.mkstemp(prefix=".webvsp_tmp_", dir=str(target.parent))
        tmp_path = FsPath(tmp_name)
        with os.fdopen(fd, "wb") as handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        if overwrite:
            os.replace(tmp_path, target)
            tmp_path = None
        else:
            try:
                os.link(tmp_path, target)
            except FileExistsError:
                tmp_path.unlink(missing_ok=True)
                tmp_path = None
                existing_sha = hashlib.sha256(target.read_bytes()).hexdigest() if target.is_file() else None
                return ToolResult(
                    call_id="",
                    ok=False,
                    error=f"File '{rel_norm}' already exists; pass overwrite=true to replace it.",
                    data={
                        "ok": False,
                        "code": "FILE_EXISTS",
                        "effect_state": "no_change",
                        "path": rel_norm,
                        "expected_sha256": sha256,
                        "file_version": existing_sha,
                    },
                )
            tmp_path.unlink(missing_ok=True)
            tmp_path = None
        readback = target.read_bytes()
    except OSError as error:
        if tmp_path is not None:
            tmp_path.unlink(missing_ok=True)
        message = f"Server workspace write failed: {error}"
        return ToolResult(
            call_id="",
            ok=False,
            error=message,
            data={
                "ok": False,
                "code": "WORKSPACE_WRITE_FAILED",
                "effect_state": "unknown",
                "durability_status": "unknown",
                "path": rel_norm,
                "expected_sha256": sha256,
                "durable_sha256": None,
                "message": message,
            },
        )
    durable_sha = hashlib.sha256(readback).hexdigest()
    if durable_sha != sha256 or len(readback) != len(data):
        message = f"Readback SHA-256 mismatch for '{rel_norm}'."
        return ToolResult(
            call_id="",
            ok=False,
            error=message,
            data={
                "ok": False,
                "code": "DIGEST_MISMATCH",
                "effect_state": "unknown",
                "durability_status": "mismatch",
                "path": rel_norm,
                "expected_sha256": sha256,
                "durable_sha256": durable_sha,
                "message": message,
            },
        )
    receipt = {
        "ok": True,
        "effect_state": "committed",
        "durability_status": "verified",
        "storage_scope": "server_project",
        "path": rel_norm,
        "expected_sha256": sha256,
        "durable_sha256": durable_sha,
        "sha256": durable_sha,
        "file_version": durable_sha,
        "byte_count": len(readback),
        "summary": f"Saved {rel_norm} ({len(readback)} bytes) to server project workspace.",
    }
    return ToolResult(call_id="", ok=True, data=receipt, summary=receipt["summary"])


def register_workspace_tools(
    registry: Registry,
    browser_call: Any,
    artifact_reader: Any = None,
    *,
    project_id: str | None = None,
    state: Any = None,
    has_live_browser: bool = True,
    runtime: Any = None,
) -> None:
    def _server_root() -> FsPath:
        settings = getattr(state, "settings", None)
        if settings is None or not project_id:
            raise ToolError("Server project workspace is unavailable in this runtime.", code="WORKSPACE_UNAVAILABLE", effect_state="no_change")
        return settings.project_workspace_dir(project_id)

    def _server_list(args: dict[str, Any]) -> ToolResult:
        parsed = ListFiles.model_validate(args)
        root = _server_root()
        target, rel_norm = _resolve_server_path(root, parsed.path, allow_root=True)
        if not target.is_dir():
            raise ToolError(f"Directory '{rel_norm}' does not exist.", code="NOT_FOUND", effect_state="no_change")
        entries: list[dict[str, Any]] = []
        root_resolved = root.resolve()
        iterator = sorted(target.rglob("*")) if parsed.recursive else sorted(target.iterdir())
        pat = parsed.pattern.casefold() if parsed.pattern else None
        file_count = 0
        folder_count = 0
        for item in iterator:
            if item.is_symlink() or item.name.startswith(".webvsp_tmp_"):
                continue
            rel = item.resolve().relative_to(root_resolved).as_posix()
            if pat and pat not in rel.casefold():
                continue
            is_dir = item.is_dir()
            if is_dir:
                folder_count += 1
            else:
                file_count += 1
            entries.append({
                "path": rel,
                "kind": "folder" if is_dir else "file",
                **({"size": item.stat().st_size} if not is_dir else {}),
            })
        page = entries[: parsed.limit]
        data = {
            "ok": True,
            "storage_scope": "server_project",
            "path": rel_norm,
            "entries": page,
            "returned_count": len(page),
            "entry_count": len(entries),
            "file_count": file_count,
            "folder_count": folder_count,
            "workspace_revision": hashlib.sha256(
                "\n".join(f"{e['path']}:{e.get('size', '')}" for e in entries).encode("utf-8")
            ).hexdigest()[:16],
        }
        return ToolResult(call_id="", ok=True, data=data, summary=f"Listed {len(page)} server workspace entries.")

    def _server_read(args: dict[str, Any]) -> ToolResult:
        parsed = ReadFile.model_validate(args)
        root = _server_root()
        target, rel_norm = _resolve_server_path(root, parsed.path)
        if not target.is_file():
            raise ToolError(f"File '{rel_norm}' does not exist in server project workspace.", code="NOT_FOUND", effect_state="no_change")
        raw = target.read_bytes()
        file_version = hashlib.sha256(raw).hexdigest()
        lines = raw.decode("utf-8", errors="replace").splitlines()
        start_idx = parsed.line_start - 1
        selected = lines[start_idx : start_idx + parsed.line_count]
        data = {
            "ok": True,
            "storage_scope": "server_project",
            "path": rel_norm,
            "file_version": file_version,
            "byte_count": len(raw),
            "total_lines": len(lines),
            "line_start": parsed.line_start,
            "text": "\n".join(selected),
        }
        return ToolResult(call_id="", ok=True, data=data, summary=f"Read {len(selected)} lines from {rel_norm}.")

    def _server_mkdir(args: dict[str, Any]) -> ToolResult:
        parsed = MakeDir.model_validate(args)
        root = _server_root()
        if not parsed.path.strip():
            return ToolResult(
                call_id="",
                ok=True,
                data={"ok": True, "effect_state": "no_change", "storage_scope": "server_project", "path": ""},
                summary="Workspace root /work already exists; save files directly under /work/<filename>.vsp3.",
            )
        target, rel_norm = _resolve_server_path(root, parsed.path)
        try:
            target.mkdir(parents=True, exist_ok=True)
        except OSError as error:
            raise ToolError(f"Cannot create folder '{rel_norm}': {error}", code="INVALID_PATH", effect_state="no_change") from error
        return ToolResult(
            call_id="",
            ok=True,
            data={"ok": True, "effect_state": "committed", "storage_scope": "server_project", "path": rel_norm},
            summary=f"Created server workspace folder {rel_norm}.",
        )

    def _server_write_text(args: dict[str, Any]) -> ToolResult:
        parsed = WriteText.model_validate(args)
        if parsed.mode == "overwrite" and not parsed.expected_file_version:
            raise ToolError("Read the file first and pass its current file_version.", code="FILE_VERSION_REQUIRED")
        raw = parsed.text.encode("utf-8")
        sha = hashlib.sha256(raw).hexdigest()
        return _atomic_write_verified(
            _server_root(),
            path=parsed.path,
            data=raw,
            sha256=sha,
            overwrite=(parsed.mode == "overwrite"),
            expected_file_version=parsed.expected_file_version,
        )

    def register(name: str, description: str, schema: type[Input], effect: str = "read", approval: str = "auto",
                 handler: Any = None, *, host: Literal["backend", "page"] = "page") -> None:
        def execute(args: dict[str, Any]) -> ToolResult:
            if handler is not None:
                return handler(args)
            try:
                validated = schema.model_validate(args).model_dump(exclude_none=True)
            except ValidationError as error:
                fields = ", ".join(sorted(field for field in schema.model_fields if field != "cursor"))
                detail = "; ".join(f"{'.'.join(map(str, item['loc'])) or 'arguments'}: {item['msg']}"
                                   for item in error.errors(include_input=True, include_url=False)[:4])
                raise ToolError(f"{detail}. Allowed arguments: {fields}", code="INVALID_ARGUMENT",
                                allowed=list(schema.model_fields)) from error
            if name == "workspace_write_text" and validated["mode"] == "overwrite" and not validated.get("expected_file_version"):
                raise ToolError("Read the file first and pass its current file_version.", code="FILE_VERSION_REQUIRED")
            reply = browser_call("agent_" + name, validated)
            if not isinstance(reply, dict):
                raise ToolError("The browser did not return a structured result.", code="BROWSER_PROTOCOL_ERROR")
            ok = reply.get("ok", True) is not False and reply.get("effect_state") != "unknown"
            return ToolResult(call_id="", ok=ok, data=reply,
                              summary=str(reply.get("summary") or reply.get("message") or "")[:240],
                              error=str(reply.get("message") or reply.get("code")) if not ok else None)

        registry.register(ToolSpec(name=name, description=description, family="workspace", host=host,
                                   effect=effect, approval=approval, parameters=schema.model_json_schema()), execute, validator=schema.model_validate)

    def save_candidate(args: dict[str, Any]) -> ToolResult:
        parsed = SaveCandidate.model_validate(args).model_dump()
        if artifact_reader is None:
            raise ToolError("Candidate storage is unavailable in this runtime.", code="CANDIDATE_UNAVAILABLE")
        artifact = artifact_reader(parsed["candidate_ref"])
        if artifact is None:
            raise ToolError("No such frozen base or candidate in this project. Use vsp_inspect(action='candidates').",
                            code="DESIGN_NOT_FOUND", candidate_ref=parsed["candidate_ref"])
        if has_live_browser:
            result = write_workspace_bytes(browser_call, path=parsed["path"], data=artifact["bytes"],
                                           sha256=artifact["sha256"], overwrite=parsed["overwrite"],
                                           expected_file_version=parsed.get("expected_file_version"))
        else:
            result = _atomic_write_verified(
                _server_root(),
                path=parsed["path"],
                data=artifact["bytes"],
                sha256=artifact["sha256"],
                overwrite=parsed["overwrite"],
                expected_file_version=parsed.get("expected_file_version"),
            )
        if result.ok and state is not None and project_id and getattr(state, "artifacts", None) is not None and getattr(state, "database", None) is not None:
            try:
                saved_art = state.artifacts.create(
                    artifact_id="ws_" + uuid4().hex,
                    project_id=project_id,
                    artifact_type="workspace_saved_vsp3",
                    data=artifact["bytes"],
                    metadata={
                        "path": result.data.get("path") or parsed["path"],
                        "candidate_ref": parsed["candidate_ref"],
                        "snapshot_sha256": artifact["sha256"],
                        "storage_scope": "browser_workspace" if has_live_browser else "server_project",
                        "label": (artifact.get("metadata") or {}).get("label"),
                        **(
                            {"thread_id": getattr(runtime, "_thread_id", None)}
                            if getattr(runtime, "_thread_id", None)
                            else {}
                        ),
                    },
                    parent_artifact_id=parsed["candidate_ref"],
                )
                state.database.save_artifact(saved_art)
                result.data = {**result.data, "artifact_id": saved_art.id}
            except Exception:
                pass
        metadata = artifact.get("metadata") or {}
        result.data = {**result.data, "candidate_ref": parsed["candidate_ref"],
                       **({"candidate": metadata} if metadata else {})}
        if result.ok:
            totals = metadata.get("totals")
            detail = ""
            if isinstance(totals, list) and totals and isinstance(totals[0], dict):
                values = totals[0].get("totals")
                if isinstance(values, dict):
                    detail = " · " + ", ".join(f"{key}={value}" for key, value in values.items())
            result.summary = f"已保存候选到 {parsed['path']}{detail}"
        return result

    ws_host: Literal["backend", "page"] = "page" if has_live_browser else "backend"
    register("workspace_save_candidate", "Save a frozen base or candidate .vsp3. Pass its ID as candidate_ref. "
             "Do not preview/inspect unless asked. Create folders as needed; omit overwrite or set false for a new path; use true only to replace. "
             "Quote the returned candidate block (label, derived_from, totals) for the exact saved bytes. "
             "Claim verified delivery only for the requested path with durability_status=verified and matching SHA-256; on unknown say durability is unconfirmed. "
             "Do not retry automatically or use Python/live read as verification.",
             SaveCandidate, "write", "once", handler=save_candidate, host=ws_host)
    register("workspace_mkdir", "Create a folder and any missing parents in the workspace. Use it to keep intermediate models, notes and results in a named project folder.",
             MakeDir, "write", "auto", handler=(None if has_live_browser else _server_mkdir), host=ws_host)
    register("workspace_list", "List files and folders in the workspace. Use recursive=true to check all subfolders.",
             ListFiles, handler=(None if has_live_browser else _server_list), host=ws_host)
    register("workspace_read", "Read a bounded slice of a UTF-8 file in the workspace and obtain its file_version. Paths are workspace-relative.",
             ReadFile, handler=(None if has_live_browser else _server_read), host=ws_host)
    register("workspace_write_text", "Create or overwrite a text file. Overwrite requires a current file_version obtained from workspace(action='read').",
             WriteText, "write", "once", handler=(None if has_live_browser else _server_write_text), host=ws_host)
    if has_live_browser:
        register("workspace_plan_change", "Prepare a reversible cleanup. Use all_files to remove ordinary files recursively while keeping folders and the associated live model file; explicit paths are honored as given. Pass the revision returned by workspace(action='list'). Returns a plan_id and affected counts without modifying files.", Plan)
        register("workspace_apply_change", "Apply a reversible cleanup using the plan_id returned in this run. Inspect remaining_count and the durable receipt before reporting completion. On uncertain effect call workspace(action='receipt') with the plan_id.", Apply, "write", "once")
        register("workspace_restore", "Restore one batch from its receipt_id. If an original path is occupied, report the conflict and preserve both versions.", Restore, "write", "once")
        register("operation_get_receipt", "Check whether a workspace operation committed after a timeout or reconnect. Use the original plan ID or receipt ID as operation_ref.", Receipt)
