"""Resources Repo persistence."""

from __future__ import annotations

import json
from contextlib import closing
from typing import Any

from app.agent3.models import Approval, MemoryItem, utcnow

from .schema import _json


class ResourcesRepo:
    PROVIDER_PRESETS = {
        "opencode_go": ("OpenCode Go", "openai_compat", "https://opencode.ai/inference/go/openai/v1"),
        "deepseek": ("DeepSeek", "openai_compat", "https://api.deepseek.com/v1"),
        "openai": ("OpenAI", "openai_compat", "https://api.openai.com/v1"),
        "anthropic_compat": ("Anthropic 兼容", "openai_compat", ""),
        "siliconflow": ("SiliconFlow", "openai_compat", "https://api.siliconflow.cn/v1"),
        "openrouter": ("OpenRouter", "openai_compat", "https://openrouter.ai/api/v1"),
        "ollama": ("Ollama", "ollama", "http://127.0.0.1:11434/v1"),
        "custom": ("自定义", "openai_compat", ""),
    }

    def list_providers(self) -> list[dict[str, Any]]:
        with self._connect() as connection:
            rows = connection.execute("SELECT * FROM a3_providers ORDER BY updated_at DESC").fetchall()
        return [dict(row) for row in rows]

    def get_provider(self, provider_id: str) -> dict[str, Any] | None:
        with self._connect() as connection:
            row = connection.execute("SELECT * FROM a3_providers WHERE id=?", (provider_id,)).fetchone()
        return dict(row) if row else None

    def save_named_provider(self, provider_id: str, name: str, kind: str, base_url: str,
                            api_key: str, default_model: str, enabled: bool,
                            models: list[dict[str, Any]], *, activate_retry: str | None = None) -> dict[str, Any]:
        with self._connect() as connection:
            connection.execute(
                "INSERT INTO a3_providers(id,name,kind,base_url,api_key,default_model,enabled,models_json,updated_at) "
                "VALUES(?,?,?,?,?,?,?,?,?) ON CONFLICT(id) DO UPDATE SET name=excluded.name,kind=excluded.kind,"
                "base_url=excluded.base_url,api_key=excluded.api_key,default_model=excluded.default_model,"
                "enabled=excluded.enabled,models_json=excluded.models_json,updated_at=excluded.updated_at",
                (provider_id, name, kind, base_url.rstrip("/"), api_key, default_model, int(enabled), _json(models), utcnow().isoformat()),
            )
            if activate_retry is not None:
                self._write_active_provider(connection, base_url, api_key, default_model, activate_retry, models, provider_id)
        return self.get_provider(provider_id) or {}

    def embedder_settings(self) -> dict[str, Any] | None:
        with self._connect() as connection:
            row = connection.execute("SELECT * FROM a3_embedder_settings WHERE id=1").fetchone()
        return dict(row) if row else None

    def save_embedder_settings(self, mode: str, base_url: str, api_key: str, model: str, dim: int) -> dict[str, Any]:
        with self._connect() as connection:
            connection.execute(
                "INSERT INTO a3_embedder_settings(id,mode,base_url,api_key,model,dim,updated_at) VALUES(1,?,?,?,?,?,?) "
                "ON CONFLICT(id) DO UPDATE SET mode=excluded.mode,base_url=excluded.base_url,api_key=excluded.api_key,"
                "model=excluded.model,dim=excluded.dim,updated_at=excluded.updated_at",
                (mode, base_url.rstrip("/"), api_key, model, dim, utcnow().isoformat()),
            )
        return self.embedder_settings() or {}

    def get_permission_policy(self, project_id: str) -> dict[str, Any]:
        from app.agent3.permissions import DEFAULT_POLICY

        with self._connect() as connection:
            row = connection.execute(
                "SELECT * FROM a3_permission_policy WHERE project_id=?", (project_id,)
            ).fetchone()
        return {**DEFAULT_POLICY, **(dict(row) if row else {}), "readonly_compute": "allow"}

    def save_permission_policy(
        self, project_id: str, values: dict[str, str], *, clear_grants: bool = False,
    ) -> dict[str, Any]:
        from app.agent3.permissions import DEFAULT_POLICY

        policy = {**DEFAULT_POLICY, **values, "readonly_compute": "allow"}
        with self._connect() as connection:
            connection.execute(
                "INSERT INTO a3_permission_policy(project_id,readonly_compute,isolated_modeling,"
                "workspace_write,live_model_edit,updated_at) VALUES(?,?,?,?,?,?)"
                " ON CONFLICT(project_id) DO UPDATE SET readonly_compute='allow',"
                " isolated_modeling=excluded.isolated_modeling,workspace_write=excluded.workspace_write,"
                " live_model_edit=excluded.live_model_edit,updated_at=excluded.updated_at",
                (project_id, *(policy[domain] for domain in DEFAULT_POLICY), utcnow().isoformat()),
            )
            if clear_grants:
                connection.execute("DELETE FROM a3_grants WHERE project_id=?", (project_id,))
        return policy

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
            "active_provider_id": row["active_provider_id"],
            "models": [dict(item) for item in models],
        }

    @staticmethod
    def _write_active_provider(connection, base_url, api_key, model, retry, models, provider_id):
        connection.execute(
            "INSERT INTO a3_provider (id, base_url, api_key, model, retry, updated_at, active_provider_id)"
            " VALUES (1, ?, ?, ?, ?, ?, ?) ON CONFLICT(id) DO UPDATE SET"
            " base_url=excluded.base_url, api_key=excluded.api_key, model=excluded.model,"
            " retry=excluded.retry, updated_at=excluded.updated_at, active_provider_id=excluded.active_provider_id",
            (base_url, api_key, model, retry, utcnow().isoformat(), provider_id),
        )
        connection.execute("DELETE FROM a3_provider_models")
        connection.executemany(
            "INSERT OR REPLACE INTO a3_provider_models (model_id,label,position) VALUES (?,?,?)",
            [(item["id"], item.get("label") or item["id"], position) for position, item in enumerate(models)],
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
                    "reason": approval.reason,
                    "args": approval.call.arguments,
                    "call_id": approval.call.id,
                    "framework": "native_v5",
                },
                approval.run_id,
            )
            connection.execute(
                "UPDATE a3_threads SET status='waiting_approval' WHERE id=?",
                (approval.thread_id,),
            )
        self.event_bus.notify_persisted(approval.thread_id)
        return True

    def get_approval(self, approval_id: str) -> Approval | None:
        with self._connect() as connection:
            row = connection.execute(
                "SELECT payload FROM a3_approvals WHERE id = ?", (approval_id,)
            ).fetchone()
        return Approval.model_validate(json.loads(row["payload"])) if row else None

    def consume_approval(self, approval: Approval) -> bool:
        """Consume a claimed approval once, before invoking its handler, including after restart."""
        with closing(self._connect(load_vec=False)) as connection, connection:
            row = connection.execute(
                "UPDATE a3_approvals SET payload=json_set(payload, '$.dispatched_at', ?) "
                "WHERE id=? AND status='approved' AND thread_id=? AND run_id=? "
                "AND payload=? AND json_extract(payload, '$.dispatched_at') IS NULL "
                "AND EXISTS (SELECT 1 FROM a3_runs r JOIN a3_threads t ON t.id=r.thread_id "
                "WHERE r.id=a3_approvals.run_id AND r.status='running' "
                "AND (t.active_run_id IS NULL OR t.active_run_id=r.id))",
                (utcnow().isoformat(), approval.id, approval.thread_id, approval.run_id,
                 _json(approval.model_dump(mode='json'))),
            )
            return row.rowcount == 1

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

    @staticmethod
    def _insert_memory(connection, item: MemoryItem) -> None:
        connection.execute(
            "INSERT INTO a3_memory (id, project_id, kind, text, status, source_thread, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?)",
            (item.id, item.project_id, item.kind, item.text, item.status,
             item.source_thread, item.created_at.isoformat()),
        )

    def save_memory(self, item: MemoryItem) -> MemoryItem:
        with self._connect() as connection:
            self._insert_memory(connection, item)
        return item

    def list_memory(
        self, project_id: str, status: str | None = None
    ) -> list[MemoryItem]:
        query = "SELECT a3_memory.*, a3_threads.title AS source_thread_title FROM a3_memory LEFT JOIN a3_threads ON a3_threads.id = a3_memory.source_thread WHERE a3_memory.project_id = ?"
        params: list[Any] = [project_id]
        if status:
            query += " AND a3_memory.status = ?"
            params.append(status)
        with self._connect() as connection:
            rows = connection.execute(
                query + " ORDER BY a3_memory.created_at DESC", params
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
                source_thread_title=row["source_thread_title"] if "source_thread_title" in row.keys() else None,
            )
            for row in rows
        ]

    def set_memory_status(self, item_id: str, status: str) -> None:
        with self._connect() as connection:
            connection.execute(
                "UPDATE a3_memory SET status = ? WHERE id = ?", (status, item_id)
            )

    def decide_memory(self, item_id: str, status: str, text: str | None, kind: str | None) -> None:
        with self._connect() as connection:
            connection.execute(
                "UPDATE a3_memory SET status=?, text=COALESCE(?,text), kind=COALESCE(?,kind) WHERE id=?",
                (status, text, kind, item_id),
            )
