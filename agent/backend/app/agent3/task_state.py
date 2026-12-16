"""Durable task state, usage, receipts and questions.

All public records are JSON dictionaries. Mutations serialize with BEGIN IMMEDIATE.
Task versions change on task edits (including usage), never on question creation or
answers. The runtime owns when task edits occur around a question's version fence.
A reserved operation is never retried automatically, even with an unknown outcome.
"""
from __future__ import annotations

import json
from contextlib import contextmanager
from typing import Any, Literal
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.agent3.models import utcnow
from app.config import task_prompt_token_limit

TaskStatus = Literal["active", "waiting_question", "waiting_browser", "paused", "stopped", "completed", "blocked"]


class Schema(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class Stage(Schema):
    content: str = Field(min_length=1)
    status: Literal["pending", "in_progress", "completed"]


class RunBudget(Schema):
    analysis_limit: int = Field(default=64, ge=0)
    analysis_used: int = Field(default=0, ge=0)
    model_limit: int = Field(default=160, ge=0)
    model_used: int = Field(default=0, ge=0)
    tool_limit: int = Field(default=400, ge=0)
    tool_used: int = Field(default=0, ge=0)
    python_limit: int = Field(default=120, ge=0)
    python_used: int = Field(default=0, ge=0)
    solver_limit: int = Field(default=240, ge=0)
    solver_used: int = Field(default=0, ge=0)
    prompt_token_limit: int = Field(default_factory=task_prompt_token_limit, ge=0)
    prompt_tokens_used: int = Field(default=0, ge=0)


Budget = RunBudget  # Historical JSON/API name remains readable.


class EngineeringTask(Schema):
    model_config = ConfigDict(extra="ignore", strict=True)

    id: str
    thread_id: str
    project_id: str
    objective: str
    status: TaskStatus = "active"
    version: int = Field(default=1, ge=1)
    stages: list[Stage] = Field(default_factory=list)
    constraints: list[str] = Field(default_factory=list)
    budget: Budget = Field(default_factory=Budget)
    checkpoint: dict[str, Any] | None = None
    evidence_refs: list[str] = Field(default_factory=list)
    updated_at: str


class QuestionOption(Schema):
    id: str = Field(min_length=1, max_length=80)
    label: str = Field(min_length=1, max_length=120)
    description: str | None = Field(default=None, max_length=240)
    recommended: bool = False


class QuestionArgs(Schema):
    question: str = Field(min_length=1, max_length=2000)
    options: list[QuestionOption] = Field(default_factory=list, max_length=8)
    required: bool = True
    allow_custom: bool = True
    multi_select: bool = False
    unit: str | None = Field(default=None, max_length=40)

    @model_validator(mode="after")
    def unique_options(self):
        if len({option.id for option in self.options}) != len(self.options):
            raise ValueError("question option IDs must be unique")
        if not self.multi_select and sum(option.recommended for option in self.options) > 1:
            raise ValueError('A single-select question can recommend at most one option')
        return self


class QuestionAnswer(Schema):
    selected: list[str] = Field(default_factory=list)
    custom: str | None = None


class TaskStateError(ValueError):
    """Invalid, conflicting, or stale state; safe for the API to report."""


def _json(value: Any) -> str:
    return json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":"), allow_nan=False)


class EngineeringTaskStore:
    """Persist durable task state, usage, receipts, and questions via AgentStore."""

    def __init__(self, store):
        self.store = store

    @contextmanager
    def _connection(self, write=False):
        with self.store.open_connection(load_vec=False) as connection:
            if write:
                connection.execute("BEGIN IMMEDIATE")
            yield connection

    @staticmethod
    def _task(connection, task_id):
        row = connection.execute("SELECT data FROM a3_engineering_tasks WHERE id = ?", (task_id,)).fetchone()
        if row is None:
            raise TaskStateError("task not found")
        return EngineeringTask.model_validate_json(row['data']).model_dump(mode='json')

    @staticmethod
    def _current(connection, thread_id):
        row = connection.execute(
            "SELECT data FROM a3_engineering_tasks WHERE thread_id = ? ORDER BY seq DESC LIMIT 1",
            (thread_id,),
        ).fetchone()
        return EngineeringTask.model_validate_json(row['data']).model_dump(mode='json') if row else None

    @staticmethod
    def _save_task(connection, task):
        task = EngineeringTask.model_validate(task).model_dump(mode="json")
        connection.execute("UPDATE a3_engineering_tasks SET data = ? WHERE id = ?", (_json(task), task["id"]))
        return task

    def ensure_task(self, thread_id: str, project_id: str, objective: str, *, run_id: str | None = None) -> dict:
        """Reuse the current task until it is completed or stopped."""
        del run_id
        with self._connection(write=True) as connection:
            current = self._current(connection, thread_id)
            active = current and current["status"] not in {"completed", "stopped"}
            if active:
                if current["project_id"] != project_id:
                    raise TaskStateError("task project differs from thread project")
                return current
            task = EngineeringTask(
                id="task_" + uuid4().hex,
                thread_id=thread_id,
                project_id=project_id,
                objective=objective,
                updated_at=utcnow().isoformat(),
            ).model_dump(mode="json")
            connection.execute(
                "INSERT INTO a3_engineering_tasks(id, thread_id, data) VALUES (?, ?, ?)",
                (task["id"], thread_id, _json(task)),
            )
            return task

    def current(self, thread_id: str) -> dict | None:
        with self._connection() as connection:
            return self._current(connection, thread_id)

    def get(self, task_id: str) -> dict | None:
        with self._connection() as connection:
            row = connection.execute("SELECT data FROM a3_engineering_tasks WHERE id = ?", (task_id,)).fetchone()
            return EngineeringTask.model_validate_json(row['data']).model_dump(mode='json') if row else None

    def update(self, task_id: str, **fields) -> dict:
        """Patch mutable fields; optional expected_version provides compare-and-swap."""
        expected = fields.pop("expected_version", None)
        allowed = {"objective", "status", "stages", "constraints", "budget", "checkpoint", "evidence_refs"}
        if fields.keys() - allowed:
            raise TaskStateError("unsupported task fields: " + ", ".join(sorted(fields.keys() - allowed)))
        with self._connection(write=True) as connection:
            task = self._task(connection, task_id)
            if expected is not None and expected != task["version"]:
                raise TaskStateError("stale task version")
            if "budget" in fields:
                # Question receipts are bound to this task version. Reject before
                # changing it even if an answer is already queued but not claimed.
                waiting = connection.execute(
                    "SELECT 1 FROM a3_task_questions WHERE status IN ('pending', 'answered') "
                    "AND json_extract(data, '$.task_id') = ? AND json_extract(data, '$.task_version') = ? LIMIT 1",
                    (task_id, task["version"]),
                ).fetchone()
                if waiting:
                    raise TaskStateError("Answer the pending question and let it resume before changing the budget")
                # Limits are editable task content; usage is an atomic meter and
                # must not be rolled back by a stale form or parallel model call.
                fields["budget"] = {**task["budget"], **fields["budget"],
                    **{kind+'_used':task['budget'][kind+'_used'] for kind in ('analysis','model','tool','python','solver')}}
                if any(fields["budget"][kind+"_limit"] < fields["budget"][kind+"_used"] for kind in ("model","analysis","tool","python","solver")):
                    raise TaskStateError("budget cannot be below consumed usage")
            return self._save_task(connection, {**task, **fields, "version": task["version"] + 1,
                                                "updated_at": utcnow().isoformat()})

    def save_kv_receipt(self, task_id: str, receipt_key: str, data: dict[str, Any]) -> None:
        """Persist an arbitrary keyed JSON receipt under `task_id` (used for pending pinned-parm approvals)."""
        with self._connection(write=True) as connection:
            self._task(connection, task_id)
            connection.execute(
                "INSERT OR REPLACE INTO a3_task_receipts (task_id, receipt_key, data) VALUES (?, ?, ?)",
                (task_id, receipt_key, _json(data)),
            )

    def pop_kv_receipt(self, task_id: str, receipt_key: str) -> dict[str, Any] | None:
        """Read and delete a keyed JSON receipt under `task_id`."""
        with self._connection(write=True) as connection:
            row = connection.execute(
                "SELECT data FROM a3_task_receipts WHERE task_id = ? AND receipt_key = ?",
                (task_id, receipt_key),
            ).fetchone()
            if row is None:
                return None
            connection.execute(
                "DELETE FROM a3_task_receipts WHERE task_id = ? AND receipt_key = ?",
                (task_id, receipt_key),
            )
            return json.loads(row["data"])

    @staticmethod
    def _question(connection, question_id):
        row = connection.execute("SELECT data FROM a3_task_questions WHERE id = ?", (question_id,)).fetchone()
        if row is None:
            raise TaskStateError("question not found")
        return json.loads(row["data"])

    @staticmethod
    def _save_question(connection, question):
        connection.execute("UPDATE a3_task_questions SET status = ?, data = ? WHERE id = ?",
                           (question["status"], _json(question), question["id"]))
        return question

    def create_question(self, thread_id: str, run_id: str, interrupt_id: str, args: dict) -> dict:
        """Snapshot the current task/version without changing it; replay is idempotent."""
        parsed = QuestionArgs.model_validate(args).model_dump(mode="json")
        with self._connection(write=True) as connection:
            row = connection.execute("SELECT data FROM a3_task_questions WHERE run_id = ? AND interrupt_id = ?",
                                     (run_id, interrupt_id)).fetchone()
            if row:
                question = json.loads(row["data"])
                if question["thread_id"] != thread_id or any(question[k] != v for k, v in parsed.items()):
                    raise TaskStateError("conflicting question replay")
                return question
            task = self._current(connection, thread_id)
            if task is None or task["status"] in {"completed", "stopped"}:
                raise TaskStateError("question requires a current unfinished task")
            question = {"id": "question_" + uuid4().hex, "thread_id": thread_id, "run_id": run_id,
                        "task_id": task["id"], "task_version": task["version"], "interrupt_id": interrupt_id,
                        **parsed, "status": "pending", "created_at": utcnow().isoformat()}
            connection.execute("INSERT INTO a3_task_questions(id, run_id, interrupt_id, status, data) VALUES (?, ?, ?, ?, ?)",
                               (question["id"], run_id, interrupt_id, "pending", _json(question)))
            return question

    def get_question(self, question_id: str) -> dict | None:
        with self._connection() as connection:
            row = connection.execute("SELECT data FROM a3_task_questions WHERE id = ?", (question_id,)).fetchone()
            return json.loads(row["data"]) if row else None

    def _check_question_version(self, connection, question):
        task = self._current(connection, question["thread_id"])
        if (task is None or task["id"] != question["task_id"] or task["version"] != question["task_version"]
                or task["status"] in {"completed", "stopped"}):
            raise TaskStateError("stale question task version")

    def answer_question(self, question_id: str, selected: list[str], custom: str | None = None, *,
                        publish: bool = False, browser_session_id: str | None = None) -> dict:
        """Validate and answer atomically; only first acceptance may publish or rebind.

        Public submissions commit the event and optional browser binding in the same
        transaction as the answer. Keep unclaimed answers replayable for queue recovery.
        """
        answer = QuestionAnswer(selected=selected, custom=custom).model_dump(mode="json")
        answer["selected"] = sorted(set(answer["selected"]))
        answer["custom"] = answer["custom"].strip() if answer["custom"] else None
        answer["custom"] = answer["custom"] or None
        with self._connection(write=True) as connection:
            question = self._question(connection, question_id)
            if question["status"] == "expired":
                raise TaskStateError("question expired when its Agent run stopped")
            if question["status"] == "claimed" and question.get("answer") == answer:
                return question
            self._check_question_version(connection, question)
            if set(answer["selected"]) - {option["id"] for option in question["options"]}:
                raise TaskStateError("unknown question option")
            if not question["multi_select"] and len(answer["selected"]) > 1:
                raise TaskStateError("question accepts one selected option")
            if answer["custom"] and not question["allow_custom"]:
                raise TaskStateError("custom answers are disabled")
            if question["required"] and not answer["selected"] and not answer["custom"]:
                raise TaskStateError("question requires an answer")
            if question["status"] != "pending":
                if question.get("answer") == answer:
                    return question
                raise TaskStateError("conflicting question answer")
            question.update(status="answered", answer=answer)
            self._save_question(connection, question)
            if browser_session_id:
                self.store._set_run_host(connection, question["run_id"], browser_session_id)
            if publish:
                self.store._append_event(connection, question["thread_id"], "question_answered", {
                    "question_id": question_id, "answer": answer,
                }, question["run_id"])
        if publish:
            self.store.event_bus.notify_persisted(question["thread_id"])
        return question

    def _answered_batch(self, connection, run_id):
        questions = [json.loads(row["data"]) for row in connection.execute(
            "SELECT data FROM a3_task_questions WHERE run_id = ? AND status IN ('pending', 'answered') ORDER BY seq",
            (run_id,))]
        if not questions:
            return []
        for question in questions:
            self._check_question_version(connection, question)
        if any(question["status"] == "pending" for question in questions):
            return []
        return questions

    def claim_answers(self, run_id: str) -> list[dict]:
        """Atomically claim a fully answered batch, or return [] without mutation."""
        with self._connection(write=True) as connection:
            questions = self._answered_batch(connection, run_id)
            for question in questions:
                question["status"] = "claimed"
                self._save_question(connection, question)
            return questions
