"""Durable task/UI state and stages updated through task_workbench.

All public records are JSON dictionaries. Mutations serialize with BEGIN IMMEDIATE.
Task versions change on task edits (including usage), never on question creation or
answers. The runtime owns when task edits occur around a question's version fence.
A reserved operation is never retried automatically, even with an unknown outcome.
"""
from __future__ import annotations

import hashlib
import json
import threading
from contextlib import contextmanager
from typing import Any, Literal
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.agent3.models import utcnow

TaskStatus = Literal["active", "waiting_question", "waiting_browser", "paused", "stopped", "completed", "blocked"]
UsageKind = Literal["analysis", "model", "tool", "python", "solver"]
Outcome = Literal["succeeded", "failed", "unknown"]


class Schema(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class Stage(Schema):
    content: str = Field(min_length=1)
    status: Literal["pending", "in_progress", "completed"]


class RunBudget(Schema):
    analysis_limit: int = Field(default=12, ge=0)
    analysis_used: int = Field(default=0, ge=0)
    model_limit: int = Field(default=96, ge=0)
    model_used: int = Field(default=0, ge=0)
    tool_limit: int = Field(default=160, ge=0)
    tool_used: int = Field(default=0, ge=0)
    python_limit: int = Field(default=24, ge=0)
    python_used: int = Field(default=0, ge=0)
    solver_limit: int = Field(default=160, ge=0)
    solver_used: int = Field(default=0, ge=0)


Budget = RunBudget  # Historical JSON/API name remains readable.


class EngineeringTask(Schema):
    id: str
    thread_id: str
    project_id: str
    objective: str
    status: TaskStatus = "active"
    version: int = Field(default=1, ge=1)
    stages: list[Stage] = Field(default_factory=list)
    constraints: list[str] = Field(default_factory=list)
    budget: Budget = Field(default_factory=Budget)
    locked_packs: list[dict[str, str]] = Field(default_factory=list)
    checkpoint: dict[str, Any] | None = None
    evidence_refs: list[str] = Field(default_factory=list)
    updated_at: str


class QuestionOption(Schema):
    id: str = Field(min_length=1, max_length=80)
    label: str = Field(min_length=1, max_length=80)
    description: str | None = Field(default=None, max_length=240)
    recommended: bool = False


class QuestionArgs(Schema):
    question: str = Field(min_length=1, max_length=500)
    options: list[QuestionOption] = Field(min_length=2, max_length=3)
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


class UsageLimitError(TaskStateError):
    pass


_SCHEMA = """
CREATE TABLE IF NOT EXISTS a3_engineering_tasks (
    seq INTEGER PRIMARY KEY AUTOINCREMENT, id TEXT UNIQUE NOT NULL,
    thread_id TEXT NOT NULL, data TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS a3_engineering_tasks_thread ON a3_engineering_tasks(thread_id, seq);
CREATE TABLE IF NOT EXISTS a3_task_usage (
    task_id TEXT NOT NULL, kind TEXT NOT NULL, call_key TEXT NOT NULL,
    status TEXT NOT NULL, PRIMARY KEY(task_id, kind, call_key)
);
CREATE TABLE IF NOT EXISTS a3_task_receipts (
    task_id TEXT NOT NULL, receipt_key TEXT NOT NULL, data TEXT NOT NULL,
    PRIMARY KEY(task_id, receipt_key)
);
CREATE TABLE IF NOT EXISTS a3_task_failures (
    task_id TEXT NOT NULL, failure_key TEXT NOT NULL, tool TEXT NOT NULL,
    attempts INTEGER NOT NULL, summary TEXT NOT NULL, data TEXT NOT NULL,
    updated_at TEXT NOT NULL, PRIMARY KEY(task_id, failure_key)
);
CREATE TABLE IF NOT EXISTS a3_task_questions (
    seq INTEGER PRIMARY KEY AUTOINCREMENT, id TEXT UNIQUE NOT NULL,
    run_id TEXT NOT NULL, interrupt_id TEXT NOT NULL, status TEXT NOT NULL,
    data TEXT NOT NULL, UNIQUE(run_id, interrupt_id)
);
CREATE INDEX IF NOT EXISTS a3_task_questions_queue ON a3_task_questions(run_id, status, seq);
"""


def _json(value: Any) -> str:
    return json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":"), allow_nan=False)


def _digest(value: Any) -> str:
    return hashlib.sha256(_json(value).encode()).hexdigest()


class EngineeringTaskStore:
    """Use an existing AgentStore's SQLite connection, initializing tables lazily."""

    def __init__(self, store):
        self.store = store
        self._ready = False
        self._schema_lock = threading.Lock()

    @contextmanager
    def _connection(self, write=False):
        connection = self.store._connect(load_vec=False)
        try:
            if not self._ready:
                with self._schema_lock:
                    if not self._ready:
                        connection.executescript(_SCHEMA)
                        self._ready = True
            with connection:
                if write:
                    connection.execute("BEGIN IMMEDIATE")
                yield connection
        finally:
            connection.close()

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

    def ensure_task(self, thread_id: str, project_id: str, objective: str,
                    todos: list[dict] | None = None) -> dict:
        """Reuse current task until completed/stopped. Only a new task consumes todos."""
        with self._connection(write=True) as connection:
            current = self._current(connection, thread_id)
            if current and current["status"] not in {"completed", "stopped"}:
                if current["project_id"] != project_id:
                    raise TaskStateError("task project differs from thread project")
                return current
            task = EngineeringTask(id="task_" + uuid4().hex, thread_id=thread_id,
                                   project_id=project_id, objective=objective, stages=todos or [],
                                   updated_at=utcnow().isoformat()).model_dump(mode="json")
            connection.execute("INSERT INTO a3_engineering_tasks(id, thread_id, data) VALUES (?, ?, ?)",
                               (task["id"], thread_id, _json(task)))
            return task

    def current(self, thread_id: str) -> dict | None:
        with self._connection() as connection:
            return self._current(connection, thread_id)

    def get(self, task_id: str) -> dict | None:
        with self._connection() as connection:
            row = connection.execute("SELECT data FROM a3_engineering_tasks WHERE id = ?", (task_id,)).fetchone()
            return EngineeringTask.model_validate_json(row['data']).model_dump(mode='json') if row else None

    def lock_packs(self, task_id, locks, *, expected_version=None):
        with self._connection(write=True) as connection:
            task = self._task(connection, task_id)
            if expected_version is not None and task['version'] != expected_version:
                raise TaskStateError('PACK_TASK_CONFLICT: task changed during composition')
            existing = {lock['id']: lock for lock in task['locked_packs']}
            for lock in locks:
                if lock['id'] in existing and existing[lock['id']] != lock:
                    raise TaskStateError('PACK_LOCK_MISMATCH: ' + lock['id'])
                existing[lock['id']] = lock
            merged = [existing[key] for key in sorted(existing)]
            if merged == task['locked_packs']:
                # Replaying the same composition is idempotent: no version bump,
                # no question lease invalidation and no duplicate write.
                return task
            task['locked_packs'] = merged
            task['version'] += 1
            task['updated_at'] = utcnow().isoformat()
            return self._save_task(connection, task)

    def update_plan(self, task_id: str, todos: list[dict]) -> dict:
        return self.update(task_id, stages=todos)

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

    def reserve_usage(self, task_id: str, kind: UsageKind = "analysis", call_key: str | None = None,
                      limit: int | None = None) -> dict:
        """Count once; acquired=False means do not execute, including unknown outcomes.

        Pass a stable call_key across delivery retries. Omitting it creates a new
        operation. A per-call limit only tightens the task's configured limit.
        """
        if kind not in {"analysis", "model", "tool", "python", "solver"}:
            raise TaskStateError("invalid usage kind")
        if limit is not None and (type(limit) is not int or limit < 0):
            raise TaskStateError("usage limit must be a nonnegative integer")
        if call_key is not None and (not isinstance(call_key, str) or not call_key):
            raise TaskStateError("call_key must be a nonempty string")
        call_key = call_key or uuid4().hex
        with self._connection(write=True) as connection:
            task = self._task(connection, task_id)
            previous = connection.execute(
                "SELECT status FROM a3_task_usage WHERE task_id = ? AND kind = ? AND call_key = ?",
                (task_id, kind, call_key),
            ).fetchone()
            if previous:
                return {"acquired": False, "call_key": call_key, "status": previous["status"], "task": task}
            budget = task["budget"]
            maximum = budget[kind + "_limit"]
            if limit is not None:
                maximum = min(maximum, limit)
            if budget[kind + "_used"] >= maximum:
                raise UsageLimitError(f"{kind} limit reached ({maximum})")
            budget[kind + "_used"] += 1
            # Usage meters do not edit the task's requirements/plan. Advancing the
            # content version here would make every task_context -> task_update
            # CAS stale merely because the model made its next call.
            task.update(updated_at=utcnow().isoformat())
            task = self._save_task(connection, task)
            connection.execute("INSERT INTO a3_task_usage VALUES (?, ?, ?, 'reserved')", (task_id, kind, call_key))
            return {"acquired": True, "call_key": call_key, "status": "reserved", "task": task}

    def reserve_bundle(self, task_id: str, costs: dict[str,int], call_key: str) -> dict:
        """Atomically reserve all meters; no partial charge on rejection or replay."""
        if not costs or any(kind not in {'model','tool','analysis','python','solver'} or type(units) is not int or units<0 for kind,units in costs.items()):
            raise TaskStateError('Invalid budget reservation')
        with self._connection(write=True) as connection:
            task=self._task(connection,task_id)
            keys=[(kind,f'{call_key}:{i}') for kind,units in costs.items() if units for i in range(units)]
            if any(connection.execute('SELECT 1 FROM a3_task_usage WHERE task_id=? AND kind=? AND call_key=?',(task_id,kind,key)).fetchone() for kind,key in [*keys,*[(kind,call_key) for kind in costs]]):
                return {'acquired':False,'call_key':call_key,'task':task,'keys':keys}
            for kind,units in costs.items():
                if units == 0:
                    continue
                if task['budget'][kind+'_used']+units>task['budget'][kind+'_limit']:
                    raise UsageLimitError(f'{kind} limit reached')
            for kind,units in costs.items():
                if units:
                    task['budget'][kind+'_used']+=units
            for kind,key in keys:connection.execute("INSERT INTO a3_task_usage VALUES (?, ?, ?, 'reserved')",(task_id,kind,key))
            task=self._save_task(connection,task)
            return {'acquired':True,'call_key':call_key,'task':task,'keys':keys}

    def settle_bundle(self, task_id, reservation, outcome, used=None):
        """Release only the slots the caller has verified were not executed.

        ``used`` maps a kind to the number of confirmed executions. Failed
        tools/Python/analyses normally still count; a verified zero-execution
        preflight release passes zero for each released kind. Unknown outcomes
        and unverified counts keep every slot.
        """
        if outcome not in {'succeeded', 'failed', 'unknown'}:
            raise TaskStateError('invalid usage outcome')
        with self._connection(write=True) as connection:
            task=self._task(connection,task_id)
            counts={}
            for kind,key in reservation['keys']:
                index=counts.get(kind,0);counts[kind]=index+1
                confirmed = (outcome in {'succeeded','failed'} and isinstance(used, dict)
                             and type(used.get(kind)) is int
                             and 0 <= used[kind] <= counts[kind])
                refund = confirmed and index >= used[kind]
                updated=connection.execute("UPDATE a3_task_usage SET status=? WHERE task_id=? AND kind=? AND call_key=? AND status='reserved'",('reused' if refund else outcome,task_id,kind,key))
                if refund and updated.rowcount:task['budget'][kind+'_used']-=1
            self._save_task(connection,task)

    def finalize_usage(self, task_id: str, kind: UsageKind, call_key: str, outcome: Outcome) -> dict:
        """Persist an attempt's terminal outcome without refunding/retrying it."""
        if kind not in {"analysis", "model", "tool", "python", "solver"} or outcome not in {"succeeded", "failed", "unknown"}:
            raise TaskStateError("invalid usage kind or outcome")
        with self._connection(write=True) as connection:
            task = self._task(connection, task_id)
            row = connection.execute(
                "SELECT status FROM a3_task_usage WHERE task_id = ? AND kind = ? AND call_key = ?",
                (task_id, kind, call_key),
            ).fetchone()
            if row is None:
                raise TaskStateError("usage reservation not found")
            if row["status"] not in {"reserved", outcome}:
                raise TaskStateError("conflicting usage outcome")
            connection.execute("UPDATE a3_task_usage SET status = ? WHERE task_id = ? AND kind = ? AND call_key = ?",
                               (outcome, task_id, kind, call_key))
            return {"acquired": False, "call_key": call_key, "status": outcome, "task": task}

    @staticmethod
    def receipt_key(tool: str, args: dict, model_ref: Any = None) -> str:
        """Include a model revision/content reference, not merely Python source."""
        return _digest({"tool": tool, "args": args, "model_ref": model_ref})

    def record_receipt(self, task_id: str, tool: str, args: dict, result_summary: str,
                       run_id: str, model_ref: Any = None) -> dict:
        """First receipt wins for identical tool, args, and model revision per task."""
        key = self.receipt_key(tool, args, model_ref)
        with self._connection(write=True) as connection:
            self._task(connection, task_id)
            receipt = {"task_id": task_id, "tool": tool, "args_digest": _digest(args),
                       "model_ref": model_ref, "result_summary": result_summary,
                       "run_id": run_id, "created_at": utcnow().isoformat()}
            connection.execute("INSERT OR IGNORE INTO a3_task_receipts VALUES (?, ?, ?)",
                               (task_id, key, _json(receipt)))
            row = connection.execute("SELECT data FROM a3_task_receipts WHERE task_id = ? AND receipt_key = ?",
                                     (task_id, key)).fetchone()
            return json.loads(row["data"])

    def find_receipt(self, task_id: str, tool: str, args: dict, model_ref: Any = None) -> dict | None:
        with self._connection() as connection:
            row = connection.execute("SELECT data FROM a3_task_receipts WHERE task_id = ? AND receipt_key = ?",
                                     (task_id, self.receipt_key(tool, args, model_ref))).fetchone()
            return json.loads(row["data"]) if row else None

    def failure(self, task_id: str, failure_key: str) -> dict | None:
        """Return the cached deterministic failure for this task and normalized key."""
        with self._connection() as connection:
            row = connection.execute(
                "SELECT data FROM a3_task_failures WHERE task_id = ? AND failure_key = ?",
                (task_id, failure_key),
            ).fetchone()
            return json.loads(row["data"]) if row else None

    def record_failure(self, task_id: str, failure_key: str, tool: str, summary: str,
                       data: dict, aliases: list[str] | None = None) -> dict:
        """Count one deterministic failure once, even through equivalent keys.

        Equivalent requests share one attempt counter. Aliases let an omitted
        geometry-set request join the explicit request that first resolved the
        native default, without treating a corrected explicit set as a repeat.
        """
        keys = list(dict.fromkeys([failure_key, *(aliases or [])]))
        with self._connection(write=True) as connection:
            self._task(connection, task_id)
            previous = 0
            for key in keys:
                row = connection.execute(
                    "SELECT attempts FROM a3_task_failures WHERE task_id = ? AND failure_key = ?",
                    (task_id, key),
                ).fetchone()
                if row:
                    previous = max(previous, int(row["attempts"]))
            record = {
                "task_id": task_id, "failure_key": failure_key, "tool": tool,
                "attempts": previous + 1, "summary": summary[:1200], "data": data,
                "updated_at": utcnow().isoformat(),
            }
            encoded = _json(record)
            for key in keys:
                connection.execute(
                    "INSERT INTO a3_task_failures(task_id,failure_key,tool,attempts,summary,data,updated_at) "
                    "VALUES (?,?,?,?,?,?,?) ON CONFLICT(task_id,failure_key) DO UPDATE SET "
                    "tool=excluded.tool,attempts=excluded.attempts,summary=excluded.summary,"
                    "data=excluded.data,updated_at=excluded.updated_at",
                    (task_id, key, tool, record["attempts"], record["summary"], encoded,
                     record["updated_at"]),
                )
            return record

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

    def claim_answer(self, question_id: str) -> dict | None:
        """Only one worker changes answered to claimed; there is no implicit retry."""
        with self._connection(write=True) as connection:
            question = self._question(connection, question_id)
            if question["status"] != "answered":
                return None
            self._check_question_version(connection, question)
            question["status"] = "claimed"
            return self._save_question(connection, question)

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
