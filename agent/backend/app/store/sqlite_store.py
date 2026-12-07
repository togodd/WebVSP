"""SQLite persistence for the domain state.

The schema is deliberately flat: one table per entity, JSON columns for the
nested parts, and foreign keys that keep a revision from outliving its project.
LangGraph checkpoints do not live here; they describe a run, not a design.
"""
from __future__ import annotations

import json
import sqlite3
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator

from app.domain.schemas import (
    Approval,
    Artifact,
    Concept,
    DesignRevision,
    Project,
    Task,
    TaskEvent,
    utcnow,
)

SCHEMA = """

CREATE TABLE IF NOT EXISTS projects (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    description TEXT NOT NULL DEFAULT '',
    stage TEXT NOT NULL,
    status TEXT NOT NULL,
    unit_system TEXT NOT NULL DEFAULT 'si',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    current_revision_id TEXT
);

CREATE TABLE IF NOT EXISTS design_revisions (
    id TEXT PRIMARY KEY,
    project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    parent_id TEXT,
    reason TEXT NOT NULL DEFAULT '',
    created_by TEXT NOT NULL,
    created_at TEXT NOT NULL,
    changed_parameters TEXT NOT NULL DEFAULT '[]',
    geometry_artifact_id TEXT,
    analysis_artifact_ids TEXT NOT NULL DEFAULT '[]',
    status TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS requirements (
    project_id TEXT PRIMARY KEY REFERENCES projects(id) ON DELETE CASCADE,
    revision_id TEXT,
    payload TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS assumptions (
    id TEXT NOT NULL,
    project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    revision_id TEXT,
    payload TEXT NOT NULL,
    PRIMARY KEY (project_id, id)
);

CREATE TABLE IF NOT EXISTS constraints (
    id TEXT NOT NULL,
    project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    revision_id TEXT,
    payload TEXT NOT NULL,
    PRIMARY KEY (project_id, id)
);

CREATE TABLE IF NOT EXISTS concepts (
    id TEXT NOT NULL,
    project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    revision_id TEXT,
    payload TEXT NOT NULL,
    PRIMARY KEY (project_id, id)
);

CREATE TABLE IF NOT EXISTS sizing_results (
    project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    revision_id TEXT,
    payload TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    PRIMARY KEY (project_id)
);

CREATE TABLE IF NOT EXISTS decisions (
    id TEXT PRIMARY KEY,
    project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    payload TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS approvals (
    id TEXT PRIMARY KEY,
    project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    revision_id TEXT,
    stage TEXT NOT NULL,
    kind TEXT NOT NULL,
    status TEXT NOT NULL,
    payload TEXT NOT NULL,
    requested_at TEXT NOT NULL,
    decided_at TEXT,
    decided_by TEXT
);

CREATE TABLE IF NOT EXISTS tool_executions (
    execution_id TEXT PRIMARY KEY,
    project_id TEXT,
    revision_id TEXT,
    task_id TEXT,
    tool_name TEXT NOT NULL,
    at TEXT NOT NULL,
    payload TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS design_docs (
    project_id TEXT PRIMARY KEY,
    payload TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS model_calls (
    id TEXT PRIMARY KEY,
    project_id TEXT,
    kind TEXT NOT NULL,
    model TEXT NOT NULL,
    prompt_tokens INTEGER,
    completion_tokens INTEGER,
    cost_usd REAL,
    latency_ms REAL,
    ok INTEGER NOT NULL,
    error TEXT,
    at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS design_ledgers (
    project_id TEXT PRIMARY KEY REFERENCES projects(id) ON DELETE CASCADE,
    payload TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS task_ledgers (
    project_id TEXT PRIMARY KEY REFERENCES projects(id) ON DELETE CASCADE,
    payload TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS artifacts (
    id TEXT PRIMARY KEY,
    project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    revision_id TEXT,
    type TEXT NOT NULL,
    path TEXT NOT NULL,
    content_hash TEXT NOT NULL,
    size_bytes INTEGER NOT NULL,
    created_at TEXT NOT NULL,
    created_by TEXT NOT NULL,
    payload TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS tasks (
    id TEXT PRIMARY KEY,
    project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    revision_id TEXT,
    task_type TEXT NOT NULL,
    status TEXT NOT NULL,
    payload TEXT NOT NULL,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS task_events (
    id TEXT PRIMARY KEY,
    task_id TEXT NOT NULL REFERENCES tasks(id) ON DELETE CASCADE,
    at TEXT NOT NULL,
    event_type TEXT NOT NULL,
    payload TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS events (
    id TEXT PRIMARY KEY,
    project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    at TEXT NOT NULL,
    stage TEXT NOT NULL,
    type TEXT NOT NULL,
    message TEXT NOT NULL,
    payload TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_revisions_project ON design_revisions(project_id);
CREATE INDEX IF NOT EXISTS idx_tasks_project ON tasks(project_id);
CREATE INDEX IF NOT EXISTS idx_task_events_task ON task_events(task_id);
CREATE INDEX IF NOT EXISTS idx_artifacts_project ON artifacts(project_id);
CREATE INDEX IF NOT EXISTS idx_tool_executions_project ON tool_executions(project_id, at);
CREATE INDEX IF NOT EXISTS idx_approvals_project ON approvals(project_id, status);
"""


class Database:
    """A thin, synchronous wrapper: one connection per call, no ORM."""

    def __init__(self, path: str | Path):
        self.path = Path(path)

    def connect(self) -> sqlite3.Connection:
        from app.store.connection import connect
        return connect(self.path)

    SCHEMA_VERSION = 5

    def init(self) -> None:
        from app.store.migrations import initialize
        initialize(self.path, SCHEMA, self.SCHEMA_VERSION)

    @contextmanager
    def transaction(self) -> Iterator[sqlite3.Connection]:
        connection = self.connect()
        try:
            with connection:
                yield connection
        finally:
            connection.close()

    # ------------------------------------------------------------ projects

    def save_project(self, project: Project) -> Project:
        with self.transaction() as connection:
            connection.execute(
                """INSERT INTO projects (id, name, description, stage, status, unit_system, created_at, updated_at, current_revision_id)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                   ON CONFLICT(id) DO UPDATE SET
                     name=excluded.name, description=excluded.description, stage=excluded.stage,
                     status=excluded.status, unit_system=excluded.unit_system, updated_at=excluded.updated_at,
                     current_revision_id=excluded.current_revision_id""",
                (
                    project.id,
                    project.name,
                    project.description,
                    project.stage.value,
                    project.status.value,
                    project.unit_system,
                    project.created_at.isoformat(),
                    project.updated_at.isoformat(),
                    project.current_revision_id,
                ),
            )
        return project

    def get_project(self, project_id: str) -> Project | None:
        with self.transaction() as connection:
            row = connection.execute("SELECT * FROM projects WHERE id = ?", (project_id,)).fetchone()
        return _project(row) if row else None

    def list_projects(self, *, include_archived: bool = True) -> list[Project]:
        with self.transaction() as connection:
            if include_archived:
                rows = connection.execute(
                    "SELECT * FROM projects ORDER BY updated_at DESC, created_at DESC"
                ).fetchall()
            else:
                rows = connection.execute(
                    "SELECT * FROM projects WHERE status != 'archived' ORDER BY updated_at DESC, created_at DESC"
                ).fetchall()
        return [_project(row) for row in rows]

    def delete_project_domain(self, project_id: str) -> bool:
        with self.transaction() as connection:
            row = connection.execute("SELECT 1 FROM projects WHERE id = ?", (project_id,)).fetchone()
            if row is None:
                return False
            for table in ("tool_executions", "design_docs", "model_calls"):
                connection.execute(f"DELETE FROM {table} WHERE project_id = ?", (project_id,))
            connection.execute("DELETE FROM projects WHERE id = ?", (project_id,))
            return True

    # ----------------------------------------------------------- revisions

    def save_revision(self, revision: DesignRevision) -> DesignRevision:
        with self.transaction() as connection:
            connection.execute(
                """INSERT INTO design_revisions
                   (id, project_id, parent_id, reason, created_by, created_at, changed_parameters,
                    geometry_artifact_id, analysis_artifact_ids, status)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                   ON CONFLICT(id) DO UPDATE SET
                     reason=excluded.reason, status=excluded.status,
                     changed_parameters=excluded.changed_parameters,
                     geometry_artifact_id=excluded.geometry_artifact_id,
                     analysis_artifact_ids=excluded.analysis_artifact_ids""",
                (
                    revision.id,
                    revision.project_id,
                    revision.parent_id,
                    revision.reason,
                    revision.created_by,
                    revision.created_at.isoformat(),
                    _json([change.model_dump(mode="json") for change in revision.changed_parameters]),
                    revision.geometry_artifact_id,
                    _json(revision.analysis_artifact_ids),
                    revision.status,
                ),
            )
        return revision

    def get_revision(self, revision_id: str) -> DesignRevision | None:
        with self.transaction() as connection:
            row = connection.execute(
                "SELECT * FROM design_revisions WHERE id = ?", (revision_id,)
            ).fetchone()
        return _revision(row) if row else None

    def list_revisions(self, project_id: str) -> list[DesignRevision]:
        with self.transaction() as connection:
            rows = connection.execute(
                "SELECT * FROM design_revisions WHERE project_id = ? ORDER BY created_at",
                (project_id,),
            ).fetchall()
        return [_revision(row) for row in rows]

    # ---------------------------------------------------------- collections

    def save_requirements(self, project_id: str, revision_id: str | None, payload: dict[str, Any]) -> None:
        with self.transaction() as connection:
            connection.execute(
                """INSERT INTO requirements (project_id, revision_id, payload, updated_at)
                   VALUES (?, ?, ?, ?)
                   ON CONFLICT(project_id) DO UPDATE SET
                     revision_id=excluded.revision_id, payload=excluded.payload, updated_at=excluded.updated_at""",
                (project_id, revision_id, _json(payload), utcnow().isoformat()),
            )

    def get_requirements(self, project_id: str) -> dict[str, Any] | None:
        with self.transaction() as connection:
            row = connection.execute(
                "SELECT payload FROM requirements WHERE project_id = ?", (project_id,)
            ).fetchone()
        return json.loads(row["payload"]) if row else None

    def save_concepts(self, project_id: str, revision_id: str | None, concepts: list[Concept]) -> None:
        with self.transaction() as connection:
            connection.execute("DELETE FROM concepts WHERE project_id = ?", (project_id,))
            for concept in concepts:
                connection.execute(
                    "INSERT INTO concepts (id, project_id, revision_id, payload) VALUES (?, ?, ?, ?)",
                    (concept.id, project_id, revision_id, _json(concept.model_dump(mode="json"))),
                )

    def list_concepts(self, project_id: str) -> list[Concept]:
        with self.transaction() as connection:
            rows = connection.execute(
                "SELECT payload FROM concepts WHERE project_id = ? ORDER BY rowid", (project_id,)
            ).fetchall()
        return [Concept.model_validate(json.loads(row["payload"])) for row in rows]

    def save_assumptions(self, project_id: str, revision_id: str | None, assumptions: list[dict[str, Any]]) -> None:
        with self.transaction() as connection:
            connection.execute("DELETE FROM assumptions WHERE project_id = ?", (project_id,))
            for item in assumptions:
                connection.execute(
                    "INSERT INTO assumptions (id, project_id, revision_id, payload) VALUES (?, ?, ?, ?)",
                    (item["id"], project_id, revision_id, _json(item)),
                )

    def list_assumptions(self, project_id: str) -> list[dict[str, Any]]:
        with self.transaction() as connection:
            rows = connection.execute(
                "SELECT payload FROM assumptions WHERE project_id = ? ORDER BY id", (project_id,)
            ).fetchall()
        return [json.loads(row["payload"]) for row in rows]

    def save_constraints(self, project_id: str, revision_id: str | None, constraints: list[dict[str, Any]]) -> None:
        with self.transaction() as connection:
            connection.execute("DELETE FROM constraints WHERE project_id = ?", (project_id,))
            for item in constraints:
                connection.execute(
                    "INSERT INTO constraints (id, project_id, revision_id, payload) VALUES (?, ?, ?, ?)",
                    (item["id"], project_id, revision_id, _json(item)),
                )

    def list_constraints(self, project_id: str) -> list[dict[str, Any]]:
        with self.transaction() as connection:
            rows = connection.execute(
                "SELECT payload FROM constraints WHERE project_id = ? ORDER BY id", (project_id,)
            ).fetchall()
        return [json.loads(row["payload"]) for row in rows]

    def save_sizing(self, project_id: str, revision_id: str | None, payload: dict[str, Any]) -> None:
        with self.transaction() as connection:
            connection.execute(
                """INSERT INTO sizing_results (project_id, revision_id, payload, updated_at)
                   VALUES (?, ?, ?, ?)
                   ON CONFLICT(project_id) DO UPDATE SET
                     revision_id=excluded.revision_id, payload=excluded.payload,
                     updated_at=excluded.updated_at""",
                (project_id, revision_id, _json(payload), utcnow().isoformat()),
            )

    def get_sizing(self, project_id: str) -> dict[str, Any] | None:
        with self.transaction() as connection:
            row = connection.execute(
                "SELECT payload FROM sizing_results WHERE project_id = ?", (project_id,)
            ).fetchone()
        return json.loads(row["payload"]) if row else None

    # ------------------------------------------------------------ approvals

    def save_approval(self, approval: Approval) -> Approval:
        with self.transaction() as connection:
            connection.execute(
                """INSERT INTO approvals (id, project_id, revision_id, stage, kind, status, payload,
                                          requested_at, decided_at, decided_by)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                   ON CONFLICT(id) DO UPDATE SET
                     status=excluded.status, payload=excluded.payload,
                     decided_at=excluded.decided_at, decided_by=excluded.decided_by""",
                (
                    approval.id,
                    approval.project_id,
                    approval.revision_id,
                    approval.stage.value,
                    approval.kind,
                    approval.status,
                    _json(approval.model_dump(mode="json")),
                    approval.requested_at.isoformat(),
                    approval.decided_at.isoformat() if approval.decided_at else None,
                    approval.decided_by,
                ),
            )
        return approval

    def get_approval(self, approval_id: str) -> Approval | None:
        with self.transaction() as connection:
            row = connection.execute("SELECT payload FROM approvals WHERE id = ?", (approval_id,)).fetchone()
        return Approval.model_validate(json.loads(row["payload"])) if row else None

    def pending_approval(self, project_id: str) -> Approval | None:
        with self.transaction() as connection:
            row = connection.execute(
                "SELECT payload FROM approvals WHERE project_id = ? AND status = 'pending' "
                "ORDER BY requested_at DESC LIMIT 1",
                (project_id,),
            ).fetchone()
        return Approval.model_validate(json.loads(row["payload"])) if row else None

    def save_tool_execution(self, execution: Any) -> Any:
        payload = execution.model_dump(mode="json")
        with self.transaction() as connection:
            connection.execute(
                """INSERT INTO tool_executions
                   (execution_id, project_id, revision_id, task_id, tool_name, at, payload)
                   VALUES (?, ?, ?, ?, ?, ?, ?)
                   ON CONFLICT(execution_id) DO UPDATE SET payload=excluded.payload""",
                (
                    execution.execution_id,
                    execution.project_id,
                    execution.revision_id,
                    execution.task_id,
                    execution.tool_name,
                    utcnow().isoformat(),
                    _json(payload),
                ),
            )
        return execution

    def list_tool_executions(self, project_id: str, limit: int = 200) -> list[dict[str, Any]]:
        with self.transaction() as connection:
            rows = connection.execute(
                "SELECT payload FROM tool_executions WHERE project_id = ? ORDER BY at DESC LIMIT ?",
                (project_id, limit),
            ).fetchall()
        return [json.loads(row["payload"]) for row in rows]

    def save_design_doc(self, project_id: str, payload: dict[str, Any]) -> None:
        with self.transaction() as connection:
            connection.execute(
                """INSERT INTO design_docs (project_id, payload, updated_at) VALUES (?, ?, ?)
                   ON CONFLICT(project_id) DO UPDATE SET payload=excluded.payload,
                     updated_at=excluded.updated_at""",
                (project_id, _json(payload), utcnow().isoformat()),
            )

    def get_design_doc(self, project_id: str) -> dict[str, Any] | None:
        with self.transaction() as connection:
            row = connection.execute(
                "SELECT payload FROM design_docs WHERE project_id = ?", (project_id,)
            ).fetchone()
        return json.loads(row["payload"]) if row else None

    def save_model_call(self, project_id: str | None, call: dict[str, Any]) -> None:
        import uuid

        with self.transaction() as connection:
            connection.execute(
                """INSERT INTO model_calls
                   (id, project_id, kind, model, prompt_tokens, completion_tokens,
                    cost_usd, latency_ms, ok, error, at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (uuid.uuid4().hex[:12], project_id, call.get("kind"), call.get("model"),
                 call.get("prompt_tokens"), call.get("completion_tokens"),
                 call.get("cost_usd"), call.get("latency_ms"), 1 if call.get("ok") else 0,
                 call.get("error"), utcnow().isoformat()),
            )

    def list_model_calls(self, project_id: str) -> list[dict[str, Any]]:
        with self.transaction() as connection:
            rows = connection.execute(
                "SELECT * FROM model_calls WHERE project_id = ? ORDER BY at", (project_id,)
            ).fetchall()
        return [dict(row) for row in rows]

    def save_ledger(self, project_id: str, payload: dict[str, Any]) -> None:
        with self.transaction() as connection:
            connection.execute(
                """INSERT INTO task_ledgers (project_id, payload, updated_at) VALUES (?, ?, ?)
                   ON CONFLICT(project_id) DO UPDATE SET payload=excluded.payload,
                     updated_at=excluded.updated_at""",
                (project_id, _json(payload), utcnow().isoformat()),
            )

    def get_ledger(self, project_id: str) -> dict[str, Any] | None:
        with self.transaction() as connection:
            row = connection.execute(
                "SELECT payload FROM task_ledgers WHERE project_id = ?", (project_id,)
            ).fetchone()
        return json.loads(row["payload"]) if row else None

    def list_approvals(self, project_id: str) -> list[Approval]:
        with self.transaction() as connection:
            rows = connection.execute(
                "SELECT payload FROM approvals WHERE project_id = ? ORDER BY requested_at",
                (project_id,),
            ).fetchall()
        return [Approval.model_validate(json.loads(row["payload"])) for row in rows]

    # ------------------------------------------------------------ artifacts

    def save_artifact(self, artifact: Artifact) -> Artifact:
        with self.transaction() as connection:
            connection.execute(
                """INSERT INTO artifacts (id, project_id, revision_id, type, path, content_hash, size_bytes,
                                          created_at, created_by, payload)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                   ON CONFLICT(id) DO UPDATE SET payload=excluded.payload""",
                (
                    artifact.id,
                    artifact.project_id,
                    artifact.revision_id,
                    artifact.type,
                    artifact.path,
                    artifact.content_hash,
                    artifact.size_bytes,
                    artifact.created_at.isoformat(),
                    artifact.created_by,
                    _json(artifact.model_dump(mode="json")),
                ),
            )
        return artifact

    def get_artifact(self, artifact_id: str) -> Artifact | None:
        with self.transaction() as connection:
            row = connection.execute("SELECT payload FROM artifacts WHERE id = ?", (artifact_id,)).fetchone()
        return Artifact.model_validate(json.loads(row["payload"])) if row else None

    def list_artifacts(self, project_id: str) -> list[Artifact]:
        with self.transaction() as connection:
            rows = connection.execute(
                "SELECT payload FROM artifacts WHERE project_id = ? ORDER BY created_at", (project_id,)
            ).fetchall()
        return [Artifact.model_validate(json.loads(row["payload"])) for row in rows]

    # ---------------------------------------------------------------- tasks

    def save_task(self, task: Task) -> Task:
        with self.transaction() as connection:
            connection.execute(
                """INSERT INTO tasks (id, project_id, revision_id, task_type, status, payload, created_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?)
                   ON CONFLICT(id) DO UPDATE SET status=excluded.status, payload=excluded.payload""",
                (
                    task.id,
                    task.project_id,
                    task.revision_id,
                    task.task_type.value,
                    task.status.value,
                    _json(task.model_dump(mode="json")),
                    task.created_at.isoformat(),
                ),
            )
        return task

    def get_task(self, task_id: str) -> Task | None:
        with self.transaction() as connection:
            row = connection.execute("SELECT payload FROM tasks WHERE id = ?", (task_id,)).fetchone()
        return Task.model_validate(json.loads(row["payload"])) if row else None

    def list_tasks_by_status(self, status: Any) -> list[Task]:
        with self.transaction() as connection:
            rows = connection.execute(
                "SELECT payload FROM tasks WHERE status = ? ORDER BY created_at", (status.value,)
            ).fetchall()
        return [Task.model_validate(json.loads(row["payload"])) for row in rows]

    def list_tasks(self, project_id: str) -> list[Task]:
        with self.transaction() as connection:
            rows = connection.execute(
                "SELECT payload FROM tasks WHERE project_id = ? ORDER BY created_at", (project_id,)
            ).fetchall()
        return [Task.model_validate(json.loads(row["payload"])) for row in rows]

    def add_task_event(self, event: TaskEvent) -> TaskEvent:
        with self.transaction() as connection:
            connection.execute(
                "INSERT INTO task_events (id, task_id, at, event_type, payload) VALUES (?, ?, ?, ?, ?)",
                (event.id, event.task_id, event.at.isoformat(), event.event_type, _json(event.payload)),
            )
        return event

    def list_task_events(self, task_id: str) -> list[TaskEvent]:
        with self.transaction() as connection:
            rows = connection.execute(
                "SELECT * FROM task_events WHERE task_id = ? ORDER BY at", (task_id,)
            ).fetchall()
        return [
            TaskEvent(
                id=row["id"],
                task_id=row["task_id"],
                at=row["at"],
                event_type=row["event_type"],
                payload=json.loads(row["payload"]),
            )
            for row in rows
        ]

    # --------------------------------------------------------------- events

    def add_event(self, project_id: str, stage: str, type_: str, message: str, payload: dict[str, Any] | None = None) -> str:
        event_id = _id()
        with self.transaction() as connection:
            connection.execute(
                "INSERT INTO events (id, project_id, at, stage, type, message, payload) VALUES (?, ?, ?, ?, ?, ?, ?)",
                (event_id, project_id, utcnow().isoformat(), stage, type_, message, _json(payload or {})),
            )
        return event_id

    def list_events(self, project_id: str, limit: int = 200) -> list[dict[str, Any]]:
        with self.transaction() as connection:
            rows = connection.execute(
                "SELECT * FROM events WHERE project_id = ? ORDER BY at DESC LIMIT ?",
                (project_id, limit),
            ).fetchall()
        return [
            {
                "id": row["id"],
                "at": row["at"],
                "stage": row["stage"],
                "type": row["type"],
                "message": row["message"],
                "payload": json.loads(row["payload"]),
            }
            for row in rows
        ]


def _json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, allow_nan=False, default=str)


def _id() -> str:
    import uuid

    return uuid.uuid4().hex[:12]


def _project(row: sqlite3.Row) -> Project:
    keys = row.keys()
    raw_unit = row["unit_system"] if "unit_system" in keys and row["unit_system"] else "si"
    return Project(
        id=row["id"],
        name=row["name"],
        description=row["description"],
        stage=row["stage"],
        status=row["status"],
        unit_system="imperial" if raw_unit == "imperial" else "si",
        created_at=row["created_at"],
        updated_at=row["updated_at"],
        current_revision_id=row["current_revision_id"],
    )


def _revision(row: sqlite3.Row) -> DesignRevision:
    return DesignRevision(
        id=row["id"],
        project_id=row["project_id"],
        parent_id=row["parent_id"],
        reason=row["reason"],
        created_by=row["created_by"],
        created_at=row["created_at"],
        changed_parameters=json.loads(row["changed_parameters"]),
        geometry_artifact_id=row["geometry_artifact_id"],
        analysis_artifact_ids=json.loads(row["analysis_artifact_ids"]),
        status=row["status"],
    )
