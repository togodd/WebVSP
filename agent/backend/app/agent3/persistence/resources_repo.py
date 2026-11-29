"""Resources Repo persistence."""

from __future__ import annotations

import json


from contextlib import closing


from typing import Any

from app.agent3.models import Approval, MemoryItem, utcnow


from .schema import _json


class ResourcesRepo:
    def add_grant(
        self, project_id: str, thread_id: str | None, tool: str, scope: str
    ) -> dict[str, Any]:
        import uuid

        grant_id = uuid.uuid4().hex[:12]
        with self._connect() as connection:
            connection.execute(
                "INSERT INTO a3_grants (id, project_id, thread_id, tool, scope, created_at)"
                " VALUES (?, ?, ?, ?, ?, datetime('now'))",
                (grant_id, project_id, thread_id, tool, scope),
            )
        return {
            "id": grant_id,
            "project_id": project_id,
            "thread_id": thread_id,
            "tool": tool,
            "scope": scope,
        }

    def list_grants(self, project_id: str) -> list[dict[str, Any]]:
        with self._connect() as connection:
            rows = connection.execute(
                "SELECT * FROM a3_grants WHERE project_id = ? ORDER BY created_at DESC",
                (project_id,),
            ).fetchall()
        return [dict(row) for row in rows]

    def provider_settings(self) -> dict[str, Any] | None:
        with self._connect() as connection:
            row = connection.execute(
                "SELECT * FROM a3_provider WHERE id = 1"
            ).fetchone()
            models = connection.execute(
                "SELECT model_id, label FROM a3_provider_models ORDER BY position"
            ).fetchall()
        if row is None:
            return None
        return {
            "base_url": row["base_url"],
            "api_key": row["api_key"],
            "model": row["model"],
            "retry": row["retry"],
            "models": [dict(item) for item in models],
        }

    def save_provider(
        self,
        base_url: str,
        api_key: str,
        model: str,
        retry: str,
        models: list[dict[str, str]],
    ) -> None:
        with self._connect() as connection:
            connection.execute(
                "INSERT INTO a3_provider (id, base_url, api_key, model, retry, updated_at)"
                " VALUES (1, ?, ?, ?, ?, ?) ON CONFLICT(id) DO UPDATE SET"
                " base_url = excluded.base_url, api_key = excluded.api_key, model = excluded.model,"
                " retry = excluded.retry, updated_at = excluded.updated_at",
                (base_url, api_key, model, retry, utcnow().isoformat()),
            )
            connection.execute("DELETE FROM a3_provider_models")
            for position, item in enumerate(models):
                connection.execute(
                    "INSERT OR REPLACE INTO a3_provider_models (model_id, label, position) VALUES (?, ?, ?)",
                    (item["id"], item.get("label") or item["id"], position),
                )

    def granted_tools(self, project_id: str, thread_id: str) -> set[str]:
        with self._connect() as connection:
            rows = connection.execute(
                "SELECT tool FROM a3_grants WHERE project_id = ?"
                " AND (scope = 'project' OR thread_id = ?)",
                (project_id, thread_id),
            ).fetchall()
        return {row["tool"] for row in rows}

    def delete_grant(self, grant_id: str) -> None:
        with self._connect() as connection:
            connection.execute("DELETE FROM a3_grants WHERE id = ?", (grant_id,))

    def publish_approval(self, approval: Approval) -> bool:
        """Publish a native interrupt once, only while its run still owns the thread."""
        with closing(self._connect(load_vec=False)) as connection, connection:
            connection.execute("BEGIN IMMEDIATE")
            thread = connection.execute(
                "SELECT t.active_run_id FROM a3_threads t JOIN a3_runs r ON r.thread_id=t.id"
                " WHERE t.id=? AND r.id=? AND r.status='running'",
                (approval.thread_id, approval.run_id),
            ).fetchone()
            if not thread or thread["active_run_id"] not in (None, approval.run_id):
                return False
            if (
                approval.interrupt_id
                and connection.execute(
                    "SELECT 1 FROM a3_approvals WHERE run_id=? AND json_extract(payload,'$.interrupt_id')=? LIMIT 1",
                    (approval.run_id, approval.interrupt_id),
                ).fetchone()
            ):
                connection.execute(
                    "UPDATE a3_threads SET status='waiting_approval' WHERE id=?",
                    (approval.thread_id,),
                )
                return False
            connection.execute(
                "INSERT INTO a3_approvals (id, thread_id, run_id, payload, status, reason, created_at)"
                " VALUES (?, ?, ?, ?, ?, ?, ?)",
                (
                    approval.id,
                    approval.thread_id,
                    approval.run_id,
                    _json(approval.model_dump(mode="json")),
                    approval.status,
                    approval.reason,
                    utcnow().isoformat(),
                ),
            )
            self._append_event(
                connection,
                approval.thread_id,
                "approval_requested",
                {
                    "approval_id": approval.id,
                    "tool": approval.call.name,
                    "args": approval.call.arguments,
                    "call_id": approval.call.id,
                    "framework": "langchain",
                },
                approval.run_id,
            )
            connection.execute(
                "UPDATE a3_threads SET status='waiting_approval' WHERE id=?",
                (approval.thread_id,),
            )
            return True

    def get_approval(self, approval_id: str) -> Approval | None:
        with self._connect() as connection:
            row = connection.execute(
                "SELECT payload FROM a3_approvals WHERE id = ?", (approval_id,)
            ).fetchone()
        return Approval.model_validate(json.loads(row["payload"])) if row else None

    def claim_approval(self, approval_id: str, approved: bool) -> Approval | None:
        """Atomically move a pending approval to decided; returns None if already used.

        Two concurrent or repeated decisions must not both dispatch the tool, so the
        status transition is the claim: only the caller that wins it may execute.
        """
        approval = self.get_approval(approval_id)
        if approval is None:
            return None
        approval.status = "approved" if approved else "denied"
        approval.decided_at = utcnow()
        with self._connect() as connection:
            cursor = connection.execute(
                "UPDATE a3_approvals SET status = ?, decided_at = ?, payload = ?"
                " WHERE id = ? AND status = 'pending' AND EXISTS (SELECT 1 FROM a3_runs r "
                " JOIN a3_threads t ON r.thread_id=t.id WHERE r.id=a3_approvals.run_id AND r.status='running' "
                " AND t.status='waiting_approval' AND (t.active_run_id IS NULL OR t.active_run_id=r.id))",
                (
                    approval.status,
                    approval.decided_at.isoformat(),
                    _json(approval.model_dump(mode="json")),
                    approval_id,
                ),
            )
            if cursor.rowcount != 1:
                return None
        return approval

    def save_memory(self, item: MemoryItem) -> MemoryItem:
        with self._connect() as connection:
            connection.execute(
                "INSERT INTO a3_memory (id, project_id, kind, text, status, source_thread, created_at)"
                " VALUES (?, ?, ?, ?, ?, ?, ?)",
                (
                    item.id,
                    item.project_id,
                    item.kind,
                    item.text,
                    item.status,
                    item.source_thread,
                    item.created_at.isoformat(),
                ),
            )
        return item

    def list_memory(
        self, project_id: str, status: str | None = None
    ) -> list[MemoryItem]:
        query = "SELECT * FROM a3_memory WHERE project_id = ?"
        params: list[Any] = [project_id]
        if status:
            query += " AND status = ?"
            params.append(status)
        with self._connect() as connection:
            rows = connection.execute(
                query + " ORDER BY created_at DESC", params
            ).fetchall()
        return [
            MemoryItem(
                id=row["id"],
                project_id=row["project_id"],
                kind=row["kind"],
                text=row["text"],
                status=row["status"],
                source_thread=row["source_thread"],
                created_at=row["created_at"],
            )
            for row in rows
        ]

    def set_memory_status(self, item_id: str, status: str) -> None:
        with self._connect() as connection:
            connection.execute(
                "UPDATE a3_memory SET status = ? WHERE id = ?", (status, item_id)
            )
