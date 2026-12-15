"""Threads Repo persistence."""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Callable
from contextlib import closing
from typing import Any

from app.agent3.models import Approval, Event, Run, Thread, utcnow

from .schema import RunEnqueueConflict, _json, vision_round_scope


def _is_missing_table(exc: sqlite3.OperationalError) -> bool:
    return "no such table" in str(exc).lower()


def _delete_vision_rounds(
    connection: sqlite3.Connection, project_id: str, thread_id: str | None = None
) -> None:
    try:
        if thread_id is not None:
            rows = connection.execute(
                "SELECT DISTINCT a.content_hash"
                " FROM artifacts a"
                " WHERE a.project_id = ?"
                " AND a.type = 'reference_visual_spec_json'"
                " AND json_extract(a.payload, '$.metadata.thread_id') = ?"
                " AND NOT EXISTS ("
                "   SELECT 1 FROM artifacts other"
                "   WHERE other.project_id = a.project_id"
                "   AND other.type = 'reference_visual_spec_json'"
                "   AND other.content_hash = a.content_hash"
                "   AND ("
                "     json_extract(other.payload, '$.metadata.thread_id') IS NULL"
                "     OR ("
                "       json_extract(other.payload, '$.metadata.thread_id') != ?"
                "       AND EXISTS ("
                "         SELECT 1 FROM a3_threads t"
                "         WHERE t.id = json_extract(other.payload, '$.metadata.thread_id')"
                "         AND t.project_id = a.project_id"
                "       )"
                "     )"
                "   )"
                " )",
                (project_id, thread_id, thread_id),
            ).fetchall()
        else:
            rows = connection.execute(
                "SELECT DISTINCT content_hash FROM artifacts"
                " WHERE project_id = ? AND type = 'reference_visual_spec_json'",
                (project_id,),
            ).fetchall()
    except sqlite3.OperationalError as exc:
        if not _is_missing_table(exc):
            raise
        return
    scopes = sorted(
        {
            vision_round_scope(project_id, str(row["content_hash"]))
            for row in rows
            if row["content_hash"]
        }
    )
    if not scopes:
        return
    placeholders = ",".join("?" for _ in scopes)
    try:
        connection.execute(
            f"DELETE FROM a3_vision_rounds WHERE scope IN ({placeholders})", scopes
        )
    except sqlite3.OperationalError as exc:
        if not _is_missing_table(exc):
            raise


class ThreadsRepo:
    def create_thread(self, project_id: str, title: str = "新会话") -> Thread:
        thread = Thread(project_id=project_id, title=title)
        with self._connect() as connection:
            connection.execute(
                "INSERT INTO a3_threads (id, project_id, title, status, last_seq, created_at, updated_at)"
                " VALUES (?, ?, ?, ?, 0, ?, ?)",
                (
                    thread.id,
                    project_id,
                    title,
                    "idle",
                    utcnow().isoformat(),
                    utcnow().isoformat(),
                ),
            )
        return thread

    def get_thread(self, thread_id: str) -> Thread | None:
        with self._connect() as connection:
            row = connection.execute(
                "SELECT * FROM a3_threads WHERE id = ?", (thread_id,)
            ).fetchone()
        return self._thread(row) if row else None

    def list_threads(self, project_id: str) -> list[Thread]:
        with self._connect() as connection:
            rows = connection.execute(
                "SELECT * FROM a3_threads WHERE project_id = ? ORDER BY updated_at DESC",
                (project_id,),
            ).fetchall()
        return [self._thread(row) for row in rows]

    def _thread(self, row: sqlite3.Row) -> Thread:
        return Thread(
            id=row["id"],
            project_id=row["project_id"],
            title=row["title"],
            status=row["status"],
            last_seq=row["last_seq"],
            created_at=row["created_at"],
            updated_at=row["updated_at"],
        )

    def rename_thread(self, thread_id: str, title: str) -> Thread | None:
        with self._connect() as connection:
            connection.execute(
                "UPDATE a3_threads SET title = ?, updated_at = ? WHERE id = ?",
                (title[:120], utcnow().isoformat(), thread_id),
            )
        return self.get_thread(thread_id)

    def delete_thread(self, thread_id: str) -> None:
        with closing(self._connect(load_vec=False)) as connection, connection:
            connection.execute("BEGIN IMMEDIATE")
            row = connection.execute(
                "SELECT t.project_id AS project_id, t.status AS phase, r.status AS owner"
                " FROM a3_threads t LEFT JOIN a3_runs r"
                " ON t.active_run_id=r.id WHERE t.id=?",
                (thread_id,),
            ).fetchone()
            if row is None:
                raise KeyError(thread_id)
            if row["phase"] in {
                "queued",
                "running",
                "waiting_approval",
                "waiting_question",
            } or row["owner"] in {"queued", "running", "waiting_approval"}:
                raise RunEnqueueConflict(
                    "THREAD_RUNNING", "会话仍有活跃任务；先停止再删除"
                )
            _delete_vision_rounds(connection, str(row["project_id"]), thread_id=thread_id)
            connection.execute(
                "DELETE FROM a3_events WHERE thread_id = ?", (thread_id,)
            )
            connection.execute(
                "DELETE FROM a3_messages WHERE thread_id = ?", (thread_id,)
            )
            connection.execute(
                "DELETE FROM a3_run_audit WHERE thread_id = ?", (thread_id,)
            )
            connection.execute(
                "DELETE FROM a3_run_hosts WHERE run_id IN (SELECT id FROM a3_runs WHERE thread_id = ?)",
                (thread_id,),
            )
            for stmt in (
                "DELETE FROM a3_task_questions WHERE run_id IN (SELECT id FROM a3_runs WHERE thread_id = ?)",
                "DELETE FROM a3_thread_attachments WHERE thread_id = ?",
                "DELETE FROM a3_task_usage WHERE task_id IN (SELECT id FROM a3_engineering_tasks WHERE thread_id = ?)",
                "DELETE FROM a3_task_receipts WHERE task_id IN (SELECT id FROM a3_engineering_tasks WHERE thread_id = ?)",
                "DELETE FROM a3_engineering_tasks WHERE thread_id = ?",
            ):
                connection.execute(stmt, (thread_id,))
            connection.execute("DELETE FROM a3_runs WHERE thread_id = ?", (thread_id,))
            connection.execute(
                "DELETE FROM a3_approvals WHERE thread_id = ?", (thread_id,)
            )
            connection.execute(
                "DELETE FROM a3_grants WHERE thread_id = ?", (thread_id,)
            )
            connection.execute("DELETE FROM a3_threads WHERE id = ?", (thread_id,))

    def delete_project_data(self, project_id: str) -> list[str]:
        """Remove all agent3 project-scoped records after verifying no thread is running."""
        load_vec = bool(getattr(self, "vec_enabled", False))
        with closing(self._connect(load_vec=load_vec)) as connection, connection:
            connection.execute("BEGIN IMMEDIATE")
            rows = connection.execute(
                "SELECT t.id AS id, t.status AS phase, r.status AS owner "
                "FROM a3_threads t LEFT JOIN a3_runs r ON t.active_run_id = r.id "
                "WHERE t.project_id = ?",
                (project_id,),
            ).fetchall()
            for row in rows:
                if row["phase"] in {
                    "queued",
                    "running",
                    "waiting_approval",
                    "waiting_question",
                } or row["owner"] in {"queued", "running", "waiting_approval"}:
                    raise RunEnqueueConflict(
                        "PROJECT_RUNNING", "项目下仍有运行中的会话；请先停止后再删除"
                    )
            _delete_vision_rounds(connection, project_id)
            thread_ids = [str(row["id"]) for row in rows]
            for tid in thread_ids:
                connection.execute("DELETE FROM a3_events WHERE thread_id = ?", (tid,))
                connection.execute("DELETE FROM a3_messages WHERE thread_id = ?", (tid,))
                connection.execute("DELETE FROM a3_run_audit WHERE thread_id = ?", (tid,))
                connection.execute(
                    "DELETE FROM a3_run_hosts WHERE run_id IN (SELECT id FROM a3_runs WHERE thread_id = ?)",
                    (tid,),
                )
                for stmt in (
                    "DELETE FROM a3_task_questions WHERE run_id IN (SELECT id FROM a3_runs WHERE thread_id = ?)",
                    "DELETE FROM a3_thread_attachments WHERE thread_id = ?",
                    "DELETE FROM a3_task_usage WHERE task_id IN (SELECT id FROM a3_engineering_tasks WHERE thread_id = ?)",
                    "DELETE FROM a3_task_receipts WHERE task_id IN (SELECT id FROM a3_engineering_tasks WHERE thread_id = ?)",
                    "DELETE FROM a3_engineering_tasks WHERE thread_id = ?",
                ):
                    connection.execute(stmt, (tid,))
                connection.execute("DELETE FROM a3_runs WHERE thread_id = ?", (tid,))
                connection.execute("DELETE FROM a3_approvals WHERE thread_id = ?", (tid,))
                connection.execute("DELETE FROM a3_threads WHERE id = ?", (tid,))
            # Delete project-scoped knowledge/skills/memory/assets/grants/policy (never builtins)
            if project_id not in {"reference", "builtin"}:
                try:
                    connection.execute(
                        "DELETE FROM a3_knowledge_fts WHERE project_id = ?",
                        (project_id,),
                    )
                except sqlite3.OperationalError as exc:
                    if not _is_missing_table(exc):
                        raise
                if load_vec:
                    try:
                        connection.execute(
                            "DELETE FROM vec_chunks WHERE project_id = ?",
                            (project_id,),
                        )
                    except sqlite3.OperationalError as exc:
                        if not _is_missing_table(exc):
                            raise
                for table in (
                    "a3_knowledge_chunks",
                    "a3_knowledge_sources",
                    "a3_skills",
                    "a3_memory",
                    "a3_assets",
                    "a3_grants",
                    "a3_permission_policy",
                ):
                    try:
                        connection.execute(f"DELETE FROM {table} WHERE project_id = ?", (project_id,))
                    except sqlite3.OperationalError as exc:
                        if not _is_missing_table(exc):
                            raise
            return thread_ids

    def set_thread_status(self, thread_id: str, status: str) -> None:
        with self._connect() as connection:
            connection.execute(
                "UPDATE a3_threads SET status = ?, updated_at = ? WHERE id = ?",
                (status, utcnow().isoformat(), thread_id),
            )

    @staticmethod
    def _insert_run(
        connection: sqlite3.Connection, run: Run, browser_session_id: str | None
    ) -> None:
        connection.execute(
            "INSERT INTO a3_runs (id, thread_id, status, step, started_at) VALUES (?, ?, ?, 0, ?)",
            (run.id, run.thread_id, run.status, run.started_at.isoformat()),
        )
        if browser_session_id:
            connection.execute(
                "INSERT INTO a3_run_hosts (run_id, session_id) VALUES (?, ?)",
                (run.id, browser_session_id),
            )

    def create_run(self, thread_id: str, browser_session_id: str | None = None) -> Run:
        run = Run(thread_id=thread_id)
        with self._connect() as connection:
            self._insert_run(connection, run, browser_session_id)
        return run

    def increment_run_step(self, run_id: str) -> int:
        if not run_id:
            return 0
        with closing(self._connect(load_vec=False)) as connection, connection:
            connection.execute("UPDATE a3_runs SET step = step + 1 WHERE id = ?", (run_id,))
            row = connection.execute("SELECT step FROM a3_runs WHERE id = ?", (run_id,)).fetchone()
            return int(row["step"]) if row is not None else 0

    def enqueue_run(
        self,
        thread_id: str,
        browser_session_id: str | None = None,
        *,
        message: dict[str, Any] | None = None,
        validate: Callable[[], None] | None = None,
    ) -> tuple[Run, Event | None, bool]:
        """Reserve the thread, persisting the run and its receipt before publishing to the queue.

        A retry of an accepted message returns that run and event without publishing again.
        `validate` may report a previously collected input error; it must not open a writer.
        """
        with closing(self._connect(load_vec=False)) as connection, connection:
            connection.execute("BEGIN IMMEDIATE")
            thread = connection.execute(
                "SELECT status, active_run_id FROM a3_threads WHERE id = ?",
                (thread_id,),
            ).fetchone()
            if thread is None:
                raise KeyError(thread_id)
            client_id = message.get("client_message_id") if message else None
            if client_id is not None:
                # Keep old databases readable even if earlier versions let an ID through twice.
                prior = connection.execute(
                    "SELECT e.* FROM a3_events e JOIN a3_runs r ON r.id = e.run_id AND r.thread_id = e.thread_id"
                    " WHERE e.thread_id = ? AND e.type = 'user_message'"
                    " AND json_extract(e.payload, '$.client_message_id') = ? ORDER BY e.seq LIMIT 1",
                    (thread_id, client_id),
                ).fetchone()
                if prior:
                    original = self._event(prior)
                    if original.payload.get("text") != message[
                        "text"
                    ] or original.payload.get("attachment_ids", []) != message.get(
                        "attachment_ids", []
                    ):
                        raise RunEnqueueConflict(
                            "CLIENT_MESSAGE_ID_CONFLICT",
                            "该消息 ID 已用于不同的正文或附件",
                        )
                    run = connection.execute(
                        "SELECT * FROM a3_runs WHERE id = ?", (original.run_id,)
                    ).fetchone()
                    return self._run(run), original, False

            owner = connection.execute(
                "SELECT status FROM a3_runs WHERE id = ? AND thread_id = ?",
                (thread["active_run_id"], thread_id),
            ).fetchone()
            busy = owner is not None and owner["status"] in {
                "queued",
                "running",
                "waiting_approval",
            }
            if message is None:
                if busy or thread["status"] not in {
                    "paused",
                    "failed",
                    "idle",
                    "waiting_browser",
                }:
                    raise RunEnqueueConflict(
                        "NOT_PAUSED", "当前会话尚不可继续；请等待这一轮结束"
                    )
            elif busy or thread["status"] in {
                "queued",
                "running",
                "waiting_approval",
                "waiting_question",
            }:
                raise RunEnqueueConflict(
                    "RUN_IN_PROGRESS", "这一轮还没结束；请回答待处理问题、停止或等待"
                )
            if validate is not None:
                validate()

            run = Run(thread_id=thread_id, status="queued")
            self._insert_run(connection, run, browser_session_id)
            connection.execute(
                "UPDATE a3_threads SET status = 'queued', active_run_id = ? WHERE id = ?",
                (run.id, thread_id),
            )
            self._append_event(
                connection,
                thread_id,
                "run_state",
                {"status": "resumed" if message is None else "queued"},
                run.id,
            )
            receipt = (
                self._append_event(
                    connection, thread_id, "user_message", message, run.id
                )
                if message is not None
                else None
            )
        self.event_bus.notify_persisted(thread_id)
        return run, receipt, True

    def claim_queued_run(self, thread_id: str, run_id: str) -> bool:
        """Take the first execution of a queued owner, never a duplicate queue item."""
        with closing(self._connect(load_vec=False)) as connection, connection:
            connection.execute("BEGIN IMMEDIATE")
            updated = connection.execute(
                "UPDATE a3_runs SET status = 'running', started_at = ? WHERE id = ? AND thread_id = ?"
                " AND status = 'queued' AND EXISTS (SELECT 1 FROM a3_threads"
                " WHERE id = ? AND active_run_id = ? AND status = 'queued')",
                (utcnow().isoformat(), run_id, thread_id, thread_id, run_id),
            )
            if updated.rowcount != 1:
                return False
            connection.execute(
                "UPDATE a3_threads SET status = 'running', updated_at = ? WHERE id = ?",
                (utcnow().isoformat(), thread_id),
            )
            return True

    def mark_execution_phase(
        self, thread_id: str, run_id: str, status: str, *, renew: bool = False
    ) -> bool:
        with closing(self._connect(load_vec=False)) as connection, connection:
            connection.execute("BEGIN IMMEDIATE")
            changed = connection.execute(
                "UPDATE a3_threads SET status=?, updated_at=? WHERE id=? AND (active_run_id IS NULL OR active_run_id=?)"
                " AND EXISTS (SELECT 1 FROM a3_runs WHERE id=? AND thread_id=? AND status='running')",
                (status, utcnow().isoformat(), thread_id, run_id, run_id, thread_id),
            ).rowcount
            if changed and renew:
                connection.execute(
                    "UPDATE a3_runs SET started_at=? WHERE id=?",
                    (utcnow().isoformat(), run_id),
                )
            return changed == 1

    def finish_queued_run(
        self, thread_id: str, status: str, reason: str, *, run_id: str | None = None
    ) -> str | None:
        """Stop an unclaimed owner (or retire it at startup) before it can execute."""
        with closing(self._connect(load_vec=False)) as connection, connection:
            connection.execute("BEGIN IMMEDIATE")
            thread = connection.execute(
                "SELECT active_run_id FROM a3_threads WHERE id = ? AND status = 'queued'",
                (thread_id,),
            ).fetchone()
            owner = thread["active_run_id"] if thread else None
            if owner is None or (run_id is not None and owner != run_id):
                return None
            updated = connection.execute(
                "UPDATE a3_runs SET status = ?, error = ?, finished_at = ?"
                " WHERE id = ? AND thread_id = ? AND status = 'queued'",
                (status, reason, utcnow().isoformat(), owner, thread_id),
            )
            if updated.rowcount != 1:
                return None
            connection.execute(
                "UPDATE a3_threads SET status = 'paused' WHERE id = ?", (thread_id,)
            )
            self._append_event(
                connection,
                thread_id,
                "run_state",
                {
                    "status": "cancelled" if status == "cancelled" else "paused",
                    "reason": reason,
                },
                owner,
            )
        self.event_bus.notify_persisted(thread_id)
        return owner

    def finish_execution(
        self,
        thread_id: str,
        run_id: str,
        run_status: str,
        thread_status: str,
        *,
        reason: str | None = None,
        task_status: str | None = None,
        checkpoint: dict[str, Any] | None = None,
        expected_activity: tuple[str, str | None] | None = None,
        failure_details: dict[str, Any] | None = None,
    ) -> bool:
        """Complete/suspend one executing owner and publish its coherent final state."""
        with closing(self._connect(load_vec=False)) as connection, connection:
            connection.execute("BEGIN IMMEDIATE")
            row = connection.execute(
                "SELECT t.active_run_id, t.status AS phase, r.status, r.started_at FROM a3_threads t"
                " JOIN a3_runs r ON r.thread_id=t.id WHERE t.id=? AND r.id=?",
                (thread_id, run_id),
            ).fetchone()
            if (
                not row
                or row["active_run_id"] not in (None, run_id)
                or row["status"] != "running"
                or (
                    row["phase"] != "running"
                    and not (run_status in {"failed", "cancelled"} and row["phase"] in {"waiting_approval", "waiting_question"})
                )
            ):
                return False
            if expected_activity is not None:
                last = connection.execute(
                    "SELECT created_at FROM a3_events WHERE thread_id=? AND run_id=? ORDER BY seq DESC LIMIT 1",
                    (thread_id, run_id),
                ).fetchone()
                if (
                    self._run_started(row["started_at"]),
                    last["created_at"] if last else None,
                ) != expected_activity:
                    return False
            now = utcnow().isoformat()
            connection.execute(
                "UPDATE a3_runs SET status=?, error=?, finished_at=? WHERE id=?",
                (run_status, reason, now, run_id),
            )
            connection.execute(
                "UPDATE a3_threads SET status=? WHERE id=?", (thread_status, thread_id)
            )
            if task_status:
                from app.agent3.task_state import EngineeringTaskStore

                task = EngineeringTaskStore._current(connection, thread_id)
                if task and task["status"] not in {"stopped", "completed"}:
                    task.update(
                        status=task_status, version=task["version"] + 1, updated_at=now
                    )
                    if checkpoint is not None:
                        task["checkpoint"] = {
                            **(task.get("checkpoint") or {}),
                            **checkpoint,
                        }
                    task = EngineeringTaskStore._save_task(connection, task)
                    self._append_event(
                        connection, thread_id, "task_progress", {"task": task}, run_id
                    )
            if run_status == "failed" and reason:
                self._append_event(
                    connection,
                    thread_id,
                    "error",
                    {**(failure_details or {}), "message": reason},
                    run_id,
                )
            elif thread_status in {"paused", "waiting_browser"} and failure_details:
                self._append_event(
                    connection, thread_id, "task_suspended",
                    {**failure_details, "status": thread_status, "message": reason}, run_id,
                )
            self._append_event(
                connection,
                thread_id,
                "run_state",
                {"status": thread_status, **({"reason": reason} if reason else {})},
                run_id,
            )
        self.event_bus.notify_persisted(thread_id)
        return True

    @staticmethod
    def _run_started(raw: str) -> str:
        from datetime import datetime

        return datetime.fromisoformat(raw).isoformat()

    def can_dispatch(self, thread_id: str, run_id: str) -> bool:
        with closing(self._connect(load_vec=False)) as connection:
            row = connection.execute(
                "SELECT t.active_run_id, r.status FROM a3_threads t JOIN a3_runs r ON r.thread_id=t.id "
                "WHERE t.id=? AND r.id=?",
                (thread_id, run_id),
            ).fetchone()
        return bool(
            row
            and row["active_run_id"] in (None, run_id)
            and row["status"] == "running"
        )

    def stop_runs(
        self, thread_id: str, reason: str, *, task_status: str = "stopped"
    ) -> list[str]:
        """Retire the durable owner and its unconsumed human decisions in one transaction."""
        with closing(self._connect(load_vec=False)) as connection, connection:
            connection.execute("BEGIN IMMEDIATE")
            thread = connection.execute(
                "SELECT active_run_id FROM a3_threads WHERE id=?", (thread_id,)
            ).fetchone()
            if not thread:
                return []
            rows = connection.execute(
                "SELECT id FROM a3_runs WHERE thread_id=? AND status IN ('queued','running','waiting_approval')",
                (thread_id,),
            ).fetchall()
            ids = [
                row["id"]
                for row in rows
                if thread["active_run_id"] in (None, row["id"])
            ]
            now = utcnow()
            for run_id in ids:
                connection.execute(
                    "UPDATE a3_runs SET status='cancelled', error=?, finished_at=? WHERE id=?",
                    (reason, now.isoformat(), run_id),
                )
                for row in connection.execute(
                    "SELECT payload FROM a3_approvals WHERE run_id=? AND status='pending'",
                    (run_id,),
                ).fetchall():
                    approval = Approval.model_validate(json.loads(row["payload"]))
                    approval.status, approval.decided_at = "expired", now
                    connection.execute(
                        "UPDATE a3_approvals SET status='expired', decided_at=?, payload=? WHERE id=?",
                        (
                            now.isoformat(),
                            _json(approval.model_dump(mode="json")),
                            approval.id,
                        ),
                    )
                    self._append_event(
                        connection,
                        thread_id,
                        "approval_decided",
                        {
                            "approval_id": approval.id,
                            "approved": False,
                            "expired": True,
                        },
                        run_id,
                    )
                connection.execute(
                    "UPDATE a3_task_questions SET status='expired', data=json_set(data,'$.status','expired')"
                    " WHERE run_id=? AND status IN ('pending','answered')",
                    (run_id,),
                )
                self._append_event(
                    connection,
                    thread_id,
                    "run_state",
                    {"status": "cancelled", "reason": reason},
                    run_id,
                )
            if ids:
                connection.execute(
                    "UPDATE a3_threads SET status='paused' WHERE id=?", (thread_id,)
                )
                from app.agent3.task_state import EngineeringTaskStore

                task = EngineeringTaskStore._current(connection, thread_id)
                if task and task["status"] != "completed":
                    task.update(
                        status=task_status,
                        version=task["version"] + 1,
                        updated_at=now.isoformat(),
                    )
                    task = EngineeringTaskStore._save_task(connection, task)
                    self._append_event(
                        connection,
                        thread_id,
                        "task_progress",
                        {"task": task},
                        ids[-1],
                    )
        if ids:
            self.event_bus.notify_persisted(thread_id)
        return ids

    @staticmethod
    def _set_run_host(
        connection: sqlite3.Connection, run_id: str, session_id: str
    ) -> None:
        connection.execute(
            "INSERT INTO a3_run_hosts (run_id, session_id) VALUES (?, ?)"
            " ON CONFLICT(run_id) DO UPDATE SET session_id = excluded.session_id",
            (run_id, session_id),
        )

    def run_host(self, run_id: str) -> str | None:
        with self._connect() as connection:
            row = connection.execute(
                "SELECT session_id FROM a3_run_hosts WHERE run_id = ?", (run_id,)
            ).fetchone()
        return row["session_id"] if row else None

    def finish_run(self, run_id: str, status: str, error: str | None = None) -> None:
        with self._connect() as connection:
            connection.execute(
                "UPDATE a3_runs SET status = ?, error = ?, finished_at = ? WHERE id = ?"
                " AND status IN ('queued','running','waiting_approval')",
                (status, error, utcnow().isoformat(), run_id),
            )

    def get_run(self, run_id: str) -> Run | None:
        with self._connect() as connection:
            row = connection.execute(
                "SELECT * FROM a3_runs WHERE id = ?", (run_id,)
            ).fetchone()
        return self._run(row) if row else None

    @staticmethod
    def _run(row: sqlite3.Row) -> Run:
        return Run(
            id=row["id"],
            thread_id=row["thread_id"],
            status=row["status"],
            step=row["step"],
            started_at=row["started_at"],
            finished_at=row["finished_at"],
            error=row["error"],
        )

    def list_runs_by_status(self, status: str) -> list[Run]:
        with self._connect() as connection:
            rows = connection.execute(
                "SELECT * FROM a3_runs WHERE status = ? ORDER BY started_at", (status,)
            ).fetchall()
        return [self._run(row) for row in rows]

    # ------------------------------------------------------------- a3_messages

    @staticmethod
    def _message_row(row: sqlite3.Row) -> dict[str, Any]:
        tool_calls = None
        if row["tool_calls_json"]:
            try:
                tool_calls = json.loads(row["tool_calls_json"])
            except ValueError:
                tool_calls = None
        metadata = None
        if row["metadata_json"]:
            try:
                metadata = json.loads(row["metadata_json"])
            except ValueError:
                metadata = None
        return {
            "id": int(row["id"]),
            "thread_id": row["thread_id"],
            "run_id": row["run_id"],
            "role": row["role"],
            "content": row["content"] or "",
            "reasoning_content": row["reasoning_content"],
            "tool_calls": tool_calls,
            "tool_call_id": row["tool_call_id"],
            "tool_name": row["tool_name"],
            "artifact_ref": row["artifact_ref"],
            "ok": None if row["ok"] is None else bool(row["ok"]),
            "metadata": metadata,
            "created_at": row["created_at"],
        }

    def append_message(
        self,
        thread_id: str,
        role: str,
        content: str = "",
        *,
        run_id: str | None = None,
        reasoning_content: str | None = None,
        tool_calls: list[dict[str, Any]] | None = None,
        tool_call_id: str | None = None,
        tool_name: str | None = None,
        artifact_ref: str | None = None,
        ok: bool | None = None,
        metadata: dict[str, Any] | None = None,
    ) -> int:
        now = utcnow().isoformat()
        with closing(self._connect(load_vec=False)) as connection, connection:
            cursor = connection.execute(
                "INSERT INTO a3_messages ("
                "thread_id, run_id, role, content, reasoning_content, tool_calls_json, "
                "tool_call_id, tool_name, artifact_ref, ok, metadata_json, created_at"
                ") VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    thread_id,
                    run_id,
                    role,
                    content,
                    reasoning_content,
                    _json(tool_calls) if tool_calls is not None else None,
                    tool_call_id,
                    tool_name,
                    artifact_ref,
                    None if ok is None else (1 if ok else 0),
                    _json(metadata) if metadata is not None else None,
                    now,
                ),
            )
            return int(cursor.lastrowid or 0)

    def current_candidate(self, thread_id: str, run_id: str, seq: int, ref: str, digest: str) -> bool:
        """Only the latest committed producer after the last user turn can sync."""
        if not (seq and ref and digest):
            return False
        with closing(self._connect(load_vec=False)) as connection:
            row = connection.execute(
                "SELECT seq, payload FROM a3_events WHERE thread_id=? AND run_id=? "
                "AND type='tool_result' AND seq>=? AND json_extract(payload,'$.ok')=1 "
                "AND json_extract(payload,'$.data.effect_state')='committed' "
                "AND json_extract(payload,'$.data.candidate_ref') IS NOT NULL "
                "AND NOT EXISTS (SELECT 1 FROM a3_events WHERE thread_id=? "
                "AND type='user_message' AND seq>?) ORDER BY seq DESC LIMIT 1",
                (thread_id, run_id, seq, thread_id, seq),
            ).fetchone()
        if not row or row['seq'] != seq:
            return False
        payload = json.loads(row['payload'])
        data = payload['data']
        return (
            (payload.get('tool') in {'run_python', 'vsp_edit', 'vsp_python', 'design_candidate_create'}
             or data.get('changed') is True)
            and data['candidate_ref'] == ref and data.get('snapshot_sha256') == digest
            and not any(data.get(k) for k in ('no_change', 'no_new_version', 'snapshot_unchanged'))
        )

    def task_instructions(self, thread_id: str) -> list[str]:
        """Original user turns only. Summaries, tool output and attachments confer no authority."""
        prior, current = self.instruction_windows(thread_id)
        return prior + current

    def instruction_windows(self, thread_id: str) -> tuple[list[str], list[str]]:
        """Read both offsets and the original turns in one SQLite snapshot."""
        prior, current = [], []
        with closing(self._connect(load_vec=False)) as connection:
            rows = connection.execute(
                "WITH task AS (SELECT data FROM a3_engineering_tasks WHERE thread_id=? "
                "ORDER BY seq DESC LIMIT 1) "
                "SELECT e.payload, e.seq < COALESCE(json_extract(task.data, '$.grant_start'), 0) "
                "FROM a3_events e LEFT JOIN task ON 1 WHERE e.thread_id=? AND e.type='user_message' "
                "AND e.seq >= COALESCE(json_extract(task.data, '$.instruction_start'), 0) ORDER BY e.seq",
                (thread_id, thread_id),
            )
            for payload, expired in rows:
                (prior if expired else current).append(json.loads(payload).get('text', ''))
        return prior, current

    def list_all_messages(self, thread_id: str) -> list[dict[str, Any]]:
        with closing(self._connect(load_vec=False)) as connection:
            rows = connection.execute(
                "SELECT * FROM a3_messages WHERE thread_id = ? ORDER BY id ASC",
                (thread_id,),
            ).fetchall()
        return [self._message_row(row) for row in rows]

    def list_messages_since_summary(self, thread_id: str) -> list[dict[str, Any]]:
        """Load messages from the latest durable `role='summary'` compaction onward."""
        with closing(self._connect(load_vec=False)) as connection:
            summary_row = connection.execute(
                "SELECT id FROM a3_messages WHERE thread_id = ? AND role = 'summary' "
                "ORDER BY id DESC LIMIT 1",
                (thread_id,),
            ).fetchone()
            if summary_row is not None:
                rows = connection.execute(
                    "SELECT * FROM a3_messages WHERE thread_id = ? AND id >= ? ORDER BY id ASC",
                    (thread_id, int(summary_row["id"])),
                ).fetchall()
            else:
                rows = connection.execute(
                    "SELECT * FROM a3_messages WHERE thread_id = ? ORDER BY id ASC",
                    (thread_id,),
                ).fetchall()
        return [self._message_row(row) for row in rows]

    def dangling_tool_calls(self, thread_id: str) -> list[dict[str, Any]]:
        """Return any tool calls from the latest assistant turn lacking a subsequent `role='tool'` message."""
        messages = self.list_messages_since_summary(thread_id)
        last_assistant_idx = -1
        for idx in range(len(messages) - 1, -1, -1):
            role = messages[idx]["role"]
            if role == "assistant":
                last_assistant_idx = idx
                break
            if role in {"user", "summary"}:
                return []
        if last_assistant_idx < 0:
            return []
        tool_calls = messages[last_assistant_idx].get("tool_calls") or []
        if not tool_calls:
            return []
        answered = {
            m["tool_call_id"]
            for m in messages[last_assistant_idx + 1 :]
            if m["role"] == "tool" and m.get("tool_call_id")
        }
        return [
            tc
            for tc in tool_calls
            if isinstance(tc, dict) and str(tc.get("id") or "call_0") not in answered
        ]

    def update_message_metadata(self, message_id: int, metadata: dict[str, Any]) -> None:
        """Persist frozen per-message metadata (e.g., turn-scoped `<workspace_state>` for KV-cache immutability)."""
        with closing(self._connect(load_vec=False)) as connection, connection:
            connection.execute(
                "UPDATE a3_messages SET metadata_json = ? WHERE id = ?",
                (_json(metadata), int(message_id)),
            )

    def iter_hydration_events(self, thread_id: str, limit: int = 250) -> list[Event]:
        """Fetch substantive historical events (excluding progress/delta spam) for pre-v5 thread hydration."""
        with closing(self._connect(load_vec=False)) as connection:
            rows = connection.execute(
                "SELECT * FROM a3_events "
                "WHERE thread_id = ? AND type IN "
                "('user_message', 'assistant_message', 'tool_result', 'approval_decided', 'question_answered') "
                "ORDER BY seq DESC LIMIT ?",
                (thread_id, max(1, int(limit))),
            ).fetchall()
        return [self._event(r) for r in reversed(rows)]

    def run_user_payload(self, thread_id: str, run_id: str) -> dict[str, Any] | None:
        """Fetch the exact `user_message` event payload for a run without any tail limit."""
        with closing(self._connect(load_vec=False)) as connection:
            row = connection.execute(
                "SELECT payload FROM a3_events "
                "WHERE thread_id = ? AND run_id = ? AND type = 'user_message' "
                "ORDER BY seq DESC LIMIT 1",
                (thread_id, run_id),
            ).fetchone()
        if row is None:
            return None
        try:
            parsed = json.loads(row["payload"])
            return parsed if isinstance(parsed, dict) else None
        except ValueError:
            return None
