"""Audit Repo persistence."""

from __future__ import annotations

import json
import sqlite3
from contextlib import closing
from typing import Any

from app.agent3.models import Event, utcnow

from .schema import _json


class AuditRepo:
    def append_event(
        self,
        thread_id: str,
        type: str,
        payload: dict[str, Any],
        run_id: str | None = None,
    ) -> Event:
        """Append one event with an atomic sequence number.

        The worker and an HTTP request (for example a stop) can append at the same
        time; reading `last_seq` outside a write transaction lets both pick the same
        number and one insert dies. BEGIN IMMEDIATE serialises them.
        """
        for _attempt in range(5):
            connection = self._connect(load_vec=False)
            try:
                connection.execute("BEGIN IMMEDIATE")
                event = self._append_event(connection, thread_id, type, payload, run_id)
                connection.commit()
                self.event_bus.notify_persisted(thread_id)
                return event
            except sqlite3.IntegrityError:
                connection.rollback()
                continue
            finally:
                connection.close()
        raise sqlite3.IntegrityError("could not append event after retries")

    @staticmethod
    def _append_event(
        connection: sqlite3.Connection,
        thread_id: str,
        type: str,
        payload: dict[str, Any],
        run_id: str | None,
    ) -> Event:
        """Append under the caller's write transaction, including its sequence update."""
        row = connection.execute(
            "SELECT last_seq FROM a3_threads WHERE id = ?", (thread_id,)
        ).fetchone()
        if row is None:
            raise KeyError(thread_id)
        seq = row["last_seq"] + 1
        now = utcnow()
        connection.execute(
            "INSERT INTO a3_events (thread_id, seq, type, payload, run_id, created_at) VALUES (?, ?, ?, ?, ?, ?)",
            (thread_id, seq, type, _json(payload), run_id, now.isoformat()),
        )
        connection.execute(
            "UPDATE a3_threads SET last_seq = ?, updated_at = ? WHERE id = ?",
            (seq, now.isoformat(), thread_id),
        )
        return Event(
            thread_id=thread_id,
            seq=seq,
            type=type,  # type: ignore[arg-type]
            payload=payload,
            run_id=run_id,
            created_at=now,
        )

    @staticmethod
    def _event(row: sqlite3.Row) -> Event:
        return Event(
            thread_id=row["thread_id"],
            seq=row["seq"],
            type=row["type"],
            payload=json.loads(row["payload"]),
            run_id=row["run_id"],
            created_at=row["created_at"],
        )

    def run_user_message(self, thread_id: str, run_id: str) -> str | None:
        payload = self.run_user_payload(thread_id, run_id)
        return str(payload.get("text", "")) if payload is not None else None

    def run_user_payload(self, thread_id: str, run_id: str) -> dict | None:
        with closing(self._connect(load_vec=False)) as connection:
            row = connection.execute(
                "SELECT payload FROM a3_events WHERE thread_id = ? AND run_id = ? AND type = 'user_message' "
                "ORDER BY seq DESC LIMIT 1",
                (thread_id, run_id),
            ).fetchone()
        return json.loads(row["payload"]) if row else None

    def run_activity(self, thread_id: str, run_id: str) -> str | None:
        with closing(self._connect(load_vec=False)) as connection:
            row = connection.execute(
                "SELECT created_at FROM a3_events WHERE thread_id=? AND run_id=? ORDER BY seq DESC LIMIT 1",
                (thread_id, run_id),
            ).fetchone()
        return row["created_at"] if row else None

    def run_tool_results(self, thread_id: str, run_id: str, tool: str) -> list[Event]:
        """Read one tool's receipts without scanning/paging unrelated thread history."""
        with closing(self._connect(load_vec=False)) as connection:
            rows = connection.execute(
                "SELECT * FROM a3_events WHERE thread_id=? AND run_id=? AND type='tool_result' "
                "AND json_extract(payload, '$.tool')=? ORDER BY seq",
                (thread_id, run_id, tool),
            ).fetchall()
        return [self._event(row) for row in rows]

    def list_events(
        self, thread_id: str, after: int = 0, limit: int = 500
    ) -> list[Event]:
        with closing(self._connect()) as connection:
            rows = connection.execute(
                "SELECT * FROM a3_events WHERE thread_id = ? AND seq > ? ORDER BY seq LIMIT ?",
                (thread_id, after, limit),
            ).fetchall()
        return [self._event(row) for row in rows]

    def iter_all_events(self, thread_id: str, page_size: int = 500) -> list[Event]:
        """Paginate every persisted event for a thread without a 500-event ceiling."""
        out: list[Event] = []
        cursor = 0
        while True:
            batch = self.list_events(thread_id, after=cursor, limit=page_size)
            if not batch:
                break
            out.extend(batch)
            cursor = batch[-1].seq
            if len(batch) < page_size:
                break
        return out

    def tail_events(self, thread_id: str, limit: int = 500) -> list[Event]:
        """Return the most recent ``limit`` events in ascending ``seq`` order."""
        with closing(self._connect(load_vec=False)) as connection:
            rows = connection.execute(
                "SELECT * FROM a3_events WHERE thread_id = ? ORDER BY seq DESC LIMIT ?",
                (thread_id, max(1, int(limit))),
            ).fetchall()
        return [self._event(row) for row in reversed(rows)]

    def published_tool_call_keys(self, thread_id: str) -> set[tuple[str, str]]:
        """Query all published (type, call_id) keys across the entire thread (no 500-row cap)."""
        with closing(self._connect(load_vec=False)) as connection:
            rows = connection.execute(
                "SELECT type, json_extract(payload, '$.call_id') AS call_id "
                "FROM a3_events WHERE thread_id = ? AND type IN ('tool_call', 'tool_result') "
                "AND json_extract(payload, '$.call_id') IS NOT NULL",
                (thread_id,),
            ).fetchall()
        return {(str(row["type"]), str(row["call_id"])) for row in rows if row["call_id"]}

    def save_run_ui_context(
        self, thread_id: str, run_id: str, ui_context: dict[str, Any]
    ) -> None:
        """Persist fresh UI context attached on resume / approval / question answer."""
        if not isinstance(ui_context, dict):
            return
        self.append_audit(thread_id, run_id, "ui_context_snapshot", {"ui_context": ui_context})

    def latest_run_ui_context(
        self, thread_id: str, run_id: str
    ) -> dict[str, Any] | None:
        """Return the latest UI context snapshot recorded for `(thread_id, run_id)`, if any."""
        with closing(self._connect(load_vec=False)) as connection:
            row = connection.execute(
                "SELECT metadata FROM a3_run_audit WHERE thread_id = ? AND run_id = ? "
                "AND kind = 'ui_context_snapshot' ORDER BY seq DESC LIMIT 1",
                (thread_id, run_id),
            ).fetchone()
        if not row:
            return None
        try:
            payload = json.loads(row["metadata"])
        except ValueError:
            return None
        ui_ctx = payload.get("ui_context") if isinstance(payload, dict) else None
        return ui_ctx if isinstance(ui_ctx, dict) else None

    def latest_thread_pinned_parms(self, thread_id: str) -> list[dict[str, Any]] | None:
        """Recover user-pinned parameters from the latest UI context snapshot or user turn."""
        with closing(self._connect(load_vec=False)) as connection:
            audit_row = connection.execute(
                "SELECT metadata, created_at FROM a3_run_audit WHERE thread_id = ? "
                "AND kind = 'ui_context_snapshot' ORDER BY seq DESC LIMIT 1",
                (thread_id,),
            ).fetchone()
            ev_row = connection.execute(
                "SELECT payload, created_at FROM a3_events WHERE thread_id = ? AND type = 'user_message' "
                "ORDER BY seq DESC LIMIT 1",
                (thread_id,),
            ).fetchone()
        candidates: list[tuple[str, dict[str, Any]]] = []
        if audit_row:
            try:
                p = json.loads(audit_row["metadata"])
                if isinstance(p, dict) and isinstance(p.get("ui_context"), dict):
                    candidates.append((str(audit_row["created_at"] or ""), p["ui_context"]))
            except ValueError:
                pass
        if ev_row:
            try:
                p = json.loads(ev_row["payload"])
                if isinstance(p, dict) and isinstance(p.get("ui_context"), dict):
                    candidates.append((str(ev_row["created_at"] or ""), p["ui_context"]))
            except ValueError:
                pass
        candidates.sort(key=lambda item: item[0], reverse=True)
        for _, ui_ctx in candidates:
            pinned = ui_ctx.get("pinned_parms")
            if isinstance(pinned, list):
                return pinned if pinned else None
        return None

    def append_audit(
        self, thread_id: str, run_id: str, kind: str, metadata: dict[str, Any]
    ) -> None:
        content = _json(metadata)
        if len(content.encode("utf-8")) > 16_384:
            raise ValueError("Audit metadata is not bounded")
        with closing(self._connect(load_vec=False)) as connection, connection:
            connection.execute(
                "INSERT INTO a3_run_audit(thread_id,run_id,kind,metadata,created_at) "
                "SELECT thread_id,id,?,?,? FROM a3_runs WHERE id=? AND thread_id=?",
                (kind, content, utcnow().isoformat(), run_id, thread_id),
            )

    def read_audit(
        self, run_id: str, after: int, limit: int
    ) -> tuple[bool, list[dict[str, Any]], int | None]:
        with closing(self._connect(load_vec=False)) as connection:
            rows = connection.execute(
                "SELECT seq,kind,metadata,created_at FROM a3_run_audit "
                "WHERE run_id=? AND seq>? ORDER BY seq LIMIT ?",
                (run_id, after, limit + 1),
            ).fetchall()
            recorded = bool(rows) or bool(
                connection.execute(
                    "SELECT 1 FROM a3_run_audit WHERE run_id=? LIMIT 1", (run_id,)
                ).fetchone()
            )
        items = [
            {
                "seq": row["seq"],
                "kind": row["kind"],
                "created_at": row["created_at"],
                "metadata": json.loads(row["metadata"]),
            }
            for row in rows[:limit]
        ]
        return recorded, items, items[-1]["seq"] if len(rows) > limit else None
