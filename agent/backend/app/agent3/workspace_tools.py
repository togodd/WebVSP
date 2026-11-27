"""Workspace tools executed by the browser bound to the current Agent run."""
from __future__ import annotations

import base64

from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, ValidationError

from app.agent3.coerce import FlexBool, FlexInt
from app.agent3.models import ToolResult, ToolSpec
from app.agent3.tools import Registry, ToolError

Path = Annotated[str, StringConstraints(min_length=1, max_length=4096)]
Ref = Annotated[str, StringConstraints(min_length=1, max_length=160)]


class Input(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")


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
    path: Path = Field(description="Workspace-relative folder to create; its parent must exist.")


class SaveCandidate(Input):
    candidate_ref: Ref = Field(description="candidate_ref from design_candidate_create or design_candidate_list.")
    path: Path = Field(description="Workspace-relative .vsp3 path. Its folders are created as needed.")
    overwrite: bool = Field(default=False, description="Replace an existing file at that path.")


class WriteText(Input):
    path: Path
    text: str = Field(max_length=64_000)
    mode: Literal["create", "overwrite"] = "create"
    expected_file_version: Ref | None = None


def register_workspace_tools(registry: Registry, browser_call: Any,
                            artifact_reader: Any = None) -> None:
    def register(name: str, description: str, schema: type[Input], effect: str = "read", approval: str = "auto",
                 handler: Any = None) -> None:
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

        registry.register(ToolSpec(name=name, description=description, family="workspace", host="page",
                                   effect=effect, approval=approval, parameters=schema.model_json_schema()), execute)

    def save_candidate(args: dict[str, Any]) -> ToolResult:
        parsed = SaveCandidate.model_validate(args).model_dump()
        if artifact_reader is None:
            raise ToolError("Candidate storage is unavailable in this runtime.", code="CANDIDATE_UNAVAILABLE")
        artifact = artifact_reader(parsed["candidate_ref"])
        if artifact is None:
            raise ToolError("No such candidate in this project. Use design_candidate_list.",
                            code="DESIGN_NOT_FOUND", candidate_ref=parsed["candidate_ref"])
        data = artifact["bytes"]
        reply = browser_call("agent_workspace_write_bytes", {
            "path": parsed["path"], "base64": base64.b64encode(data).decode("ascii"),
            "sha256": artifact["sha256"], "overwrite": parsed["overwrite"],
        })
        if not isinstance(reply, dict):
            raise ToolError("The browser did not return a structured result.", code="BROWSER_PROTOCOL_ERROR")
        if reply.get("ok") is False:
            raise ToolError(str(reply.get("message") or reply.get("code") or "Save failed."),
                            code=str(reply.get("code") or "WORKSPACE_WRITE_FAILED"))
        return ToolResult(call_id="", ok=True, summary=f"已保存候选到 {parsed['path']}", data={
            **reply, "candidate_ref": parsed["candidate_ref"], "path": parsed["path"],
            "byte_count": len(data), "sha256": artifact["sha256"]})

    register("workspace_save_candidate", "Save a stored design candidate as a .vsp3 file in the workspace, so intermediate designs survive reloads and can be reopened or compared later. Folders are created as needed; existing files are only replaced with overwrite=true. Returns the path, byte count and digest.", SaveCandidate, "write", "auto", handler=save_candidate)
    register("workspace_mkdir", "Create a folder in the browser workspace (parent must exist). Use it to keep intermediate models, notes and results in a named project folder.", MakeDir, "write", "auto")

    register("workspace_list", "List files and folders in the current browser workspace. Use recursive=true to check all subfolders. Returns file_count, workspace_revision, and a cursor for more results.", ListFiles)
    register("workspace_read", "Read a bounded slice of a UTF-8 workspace file and obtain its file version. Paths are relative to the workspace.", ReadFile)
    register("workspace_plan_change", "Prepare a reversible cleanup. Use all_files to remove ordinary files recursively while keeping folders and the live model. Pass the revision returned by workspace_list. Returns a plan_id and affected counts without modifying files.", Plan)
    register("workspace_apply_change", "Apply a reversible cleanup using the plan_id returned in this run. Inspect remaining_count and the durable receipt before reporting completion. On uncertain effect call operation_get_receipt with the plan_id.", Apply, "write")
    register("workspace_restore", "Restore one batch from its receipt_id. If an original path is occupied, report the conflict and preserve both versions.", Restore, "write")
    register("workspace_write_text", "Create or overwrite a text file. Overwrite requires a current file_version obtained from workspace_read. Use cleanup tools to remove files.", WriteText, "write", "once")
    register("operation_get_receipt", "Check whether a workspace operation committed after a timeout or reconnect. Use the original plan ID or receipt ID as operation_ref.", Receipt)
