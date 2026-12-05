"""Durable task stages, spending limits and deterministic engineering helpers."""
from __future__ import annotations

import json
from typing import Any, Literal

from pydantic import Field, model_validator

from app.agent3.models import ToolResult, ToolSpec
from app.agent3.task_state import EngineeringTaskStore, QuestionArgs, Schema, Stage, TaskStateError
from app.agent3.tools import Registry, ToolError


class TaskContext(Schema):
    pass


class TaskUpdate(Schema):
    @model_validator(mode="before")
    @classmethod
    def parse_wire_json(cls, value):
        """Accept a provider's JSON-string form for list/version fields.

        Some OpenAI-compatible models serialize nested tool arguments as a
        string even when the published schema declares an array. The value is
        still validated field by field after this boundary parse; malformed
        strings remain INVALID_ARGUMENT and never reach the task store.
        """
        if not isinstance(value, dict):
            return value
        parsed = dict(value)
        for field in ("stages", "constraints", "evidence_refs"):
            if isinstance(parsed.get(field), str):
                try:
                    parsed[field] = json.loads(parsed[field])
                except ValueError:
                    pass
        version = parsed.get("expected_version")
        if isinstance(version, str) and version.isdigit():
            parsed["expected_version"] = int(version)
        return parsed

    task_id: str | None = Field(default=None, min_length=1)
    expected_version: int | None = Field(default=None, ge=1)
    objective: str | None = Field(default=None, min_length=1)
    constraints: list[str] | None = None
    status: Literal["active", "completed", "blocked", "waiting_browser"] | None = None
    summary: str | None = Field(default=None, min_length=1, max_length=2000)
    evidence_refs: list[str] | None = None
    checkpoint: dict[str, Any] | None = None
    stages: list[Stage] | None = Field(default=None,max_length=20)

    @model_validator(mode="after")
    def has_update(self):
        if not self.model_fields_set - {"task_id", "expected_version"}:
            raise ValueError("provide at least one task update")
        for field in ("objective", "constraints", "status", "summary", "evidence_refs", "stages"):
            if field in self.model_fields_set and getattr(self, field) is None:
                raise ValueError(f"{field} cannot be null")
        return self


class TaskBudget(Schema):
    task_id: str = Field(min_length=1)
    expected_version: int | None = Field(default=None, ge=1)
    analysis_limit: int | None = Field(default=None, ge=0, le=50)
    model_limit: int | None = Field(default=None, ge=0, le=500)
    tool_limit: int | None = Field(default=None, ge=0, le=2000)
    python_limit: int | None = Field(default=None, ge=0, le=100)
    solver_limit: int | None = Field(default=None, ge=0, le=2000)
    reason: str = Field(min_length=1, max_length=1000)

    @model_validator(mode="after")
    def has_limit(self):
        if all(getattr(self,key) is None for key in ('analysis_limit','model_limit','tool_limit','python_limit','solver_limit')):
            raise ValueError("provide at least one spending limit")
        if not self.reason.strip():
            raise ValueError("budget change requires a reason")
        return self


def register_task_tools(registry: Registry, runtime: Any, project_id: str) -> None:
    tasks = getattr(runtime, "tasks", None)
    if tasks is None:
        tasks = EngineeringTaskStore(runtime.store)

    def current(task_id: str | None = None):
        thread_id = getattr(runtime, "_thread_id", None)
        if not thread_id:
            raise ToolError("No active thread.", code="TASK_CONTEXT_REQUIRED")
        task = tasks.current(thread_id)
        if task is not None and task["project_id"] != project_id:
            raise ToolError("Task belongs to another project.", code="TASK_SCOPE_MISMATCH")
        if task_id is not None:
            if task is None or task["id"] != task_id:
                raise ToolError(
                    "Use the current task ID from runtime_data or task_update(action='get'). Skip updates if there is no task.",
                    code="TASK_SCOPE_MISMATCH", task_id=task["id"] if task else None,
                )
            if task["status"] in {"completed", "stopped"}:
                raise ToolError("Task has already ended.", code="TASK_FINISHED")
        return task

    def emit(task):
        active_run = getattr(runtime, "_active_run", None)
        run_id = getattr(active_run, "id", active_run)
        runtime.store.append_event(runtime._thread_id, "task_progress", {"task": task}, run_id)

    def context(args):
        TaskContext.model_validate(args)
        return ToolResult(call_id="", ok=True, summary="Current engineering task.", data={"task": current()})

    def update(args):
        parsed = TaskUpdate.model_validate(args)
        task = current(parsed.task_id)
        if task is None:
            raise ToolError("No active task in this thread.", code="TASK_CONTEXT_REQUIRED")
        if task["status"] in {"completed", "stopped"}:
            raise ToolError("Task has already ended.", code="TASK_FINISHED")
        if parsed.task_id is None and task["status"] != "active":
            raise ToolError("Pass the task ID explicitly to update a suspended task.", code="TASK_NOT_ACTIVE")
        fields = parsed.model_dump(exclude_unset=True)
        fields.pop("task_id", None)
        fields["expected_version"] = parsed.expected_version or task["version"]
        summary = fields.pop("summary", None)
        status = fields.get("status")
        stages=fields.get('stages',task['stages'])
        if stages is not None and sum(stage['status']=='in_progress' for stage in stages)>1:
            raise ToolError('Only one stage may be in progress.',code='INVALID_PLAN')
        if status == "completed" and (not stages or any(stage["status"] != "completed" for stage in stages)):
            raise ToolError("Complete all durable task stages before completing the task.", code="TASK_INCOMPLETE")
        if status == "blocked" and not (summary and summary.strip()):
            raise ToolError("Describe the concrete blocker in summary.", code="TASK_BLOCKER_REQUIRED")
        if summary is not None:
            checkpoint = fields.get("checkpoint", task.get("checkpoint")) or {}
            fields["checkpoint"] = {**checkpoint, "summary": summary.strip()}
        try:
            updated = tasks.update(task["id"], **fields)
        except TaskStateError as error:
            if "stale task version" not in str(error):
                raise
            if parsed.expected_version is not None:
                raise ToolError(
                    "Task version changed. Read task_update(action='get') before retrying.",
                    code="TASK_VERSION_CONFLICT",
                ) from error
            # A concurrent plan update moved the version after the model read
            # it. These updates are field patches, so rebase on the current version
            # instead of failing the call and forcing a redundant task_context.
            latest = current(task["id"])
            if parsed.task_id is None and latest["status"] != "active":
                raise ToolError("The task is no longer active.", code="TASK_NOT_ACTIVE") from error
            fields["expected_version"] = latest["version"]
            updated = tasks.update(task["id"], **fields)
            emit(updated)
            return ToolResult(call_id="", ok=True, summary=(summary or "Task updated.")
                              + f" (rebased on version {latest['version']} after a concurrent plan/usage update)",
                              data={"task": updated,
                                    "note": "A todo/usage update changed the task version; this patch was applied to the latest version.",
                                    "rebased_from": parsed.expected_version, "rebased_to": latest["version"],
                                    "result_version": updated["version"]})
        emit(updated)
        data = {"task": updated}
        if status == "completed" and not updated["evidence_refs"]:
            data["warning"] = "No evidence references were recorded; describe verification limits in the response."
        return ToolResult(call_id="", ok=True, summary=summary or "Task updated.", data=data)

    def budget(args):
        parsed = TaskBudget.model_validate(args)
        task = current(parsed.task_id)
        limits = {key: value for key, value in parsed.model_dump().items()
                  if key in {"analysis_limit", "model_limit", "tool_limit", "python_limit", "solver_limit"} and value is not None}
        for name, value in limits.items():
            if value < task["budget"][name.replace("_limit", "_used")]:
                raise ToolError("A budget limit cannot be below usage already consumed.", code="TASK_BUDGET_BELOW_USAGE")
        previous = {key: task["budget"][key] for key in ("analysis_limit", "analysis_used", "model_limit", "model_used")}
        updated = tasks.update(task["id"], budget={**task["budget"], **limits},
                               expected_version=parsed.expected_version or task["version"])
        emit(updated)
        return ToolResult(call_id="", ok=True, summary="Approved task budget updated.",
                          data={"task": updated, "previous": previous, "changed": limits, "reason": parsed.reason})

    def ask(args):
        QuestionArgs.model_validate(args)
        raise ToolError("ask_user must be intercepted by LangChain human-in-the-loop middleware.",
                        code="ASK_USER_INTERRUPT_REQUIRED")

    for name, description, schema, handler, effect, approval in [
        ("task_context", "Read the current engineering task, durable stages, constraints, budget, checkpoint and evidence references.", TaskContext, context, "read", "auto"),
        ("task_update", "Update durable task stages, constraints, evidence and status. stages use content/status (pending, in_progress, completed); at most one in progress. Completion requires all stages completed; blocked requires summary.", TaskUpdate, update, "write", "auto"),
        ("task_budget", "Request approval to change task spending limits. Explain why; limits cannot be below consumed usage, analysis maximum 50 and model maximum 500.", TaskBudget, budget, "write", "once"),
        ("ask_user", "Pause for a decision with 2-3 choices (label <=80, description <=240); required=false allows skip.", QuestionArgs, ask, "read", "auto"),
    ]:
        registry.register(ToolSpec(name=name, description=description, family="task", effect=effect,
                                   approval=approval, parameters=schema.model_json_schema()), handler, validator=schema.model_validate)
