"""Candidates: an isolated change plus its evidence, promoted only when still valid.

A candidate never edits the live model. It records the base revision, the intended
change and the evidence produced against a copy. Promotion re-checks that the
project is still on the same revision and that the write reads back as expected;
otherwise it fails with a code the model can act on instead of writing blind.
"""
from __future__ import annotations

import hashlib
import json
import uuid
from datetime import datetime, timezone
from typing import Any, Literal

from pydantic import BaseModel, Field


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class CandidateChange(BaseModel):
    geom_id: str
    key: str
    from_value: float | None = None
    to_value: float


class Candidate(BaseModel):
    id: str = Field(default_factory=lambda: f"cd_{uuid.uuid4().hex[:12]}")
    project_id: str
    base_revision: str | None = None
    objective: str = ""
    changes: list[CandidateChange] = Field(default_factory=list)
    evidence_ids: list[str] = Field(default_factory=list)
    status: Literal["open", "selected", "promoted", "rejected", "stale"] = "open"
    created_at: str = Field(default_factory=_now)
    promoted_revision: str | None = None

    def fingerprint(self) -> str:
        payload = json.dumps([change.model_dump(mode="json") for change in self.changes],
                             sort_keys=True, ensure_ascii=False)
        return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:16]


class PromotionError(RuntimeError):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code
        self.message = message


SCHEMA = """
CREATE TABLE IF NOT EXISTS a3_candidates (
    id TEXT PRIMARY KEY, project_id TEXT NOT NULL, base_revision TEXT,
    payload TEXT NOT NULL, status TEXT NOT NULL, created_at TEXT NOT NULL
);
"""


class CandidateStore:
    """Candidate persistence on the agent SQLite database."""

    def __init__(self, store: Any):
        self.store = store
        with store._connect() as connection:
            connection.executescript(SCHEMA)

    def save(self, candidate: Candidate) -> Candidate:
        with self.store._connect() as connection:
            connection.execute(
                "INSERT INTO a3_candidates (id, project_id, base_revision, payload, status, created_at)"
                " VALUES (?, ?, ?, ?, ?, ?)"
                " ON CONFLICT(id) DO UPDATE SET payload=excluded.payload, status=excluded.status",
                (candidate.id, candidate.project_id, candidate.base_revision,
                 json.dumps(candidate.model_dump(mode="json"), ensure_ascii=False),
                 candidate.status, candidate.created_at),
            )
        return candidate

    def get(self, candidate_id: str) -> Candidate | None:
        with self.store._connect() as connection:
            row = connection.execute("SELECT payload FROM a3_candidates WHERE id = ?",
                                     (candidate_id,)).fetchone()
        return Candidate.model_validate(json.loads(row["payload"])) if row else None

    def list(self, project_id: str) -> list[Candidate]:
        with self.store._connect() as connection:
            rows = connection.execute(
                "SELECT payload FROM a3_candidates WHERE project_id = ? ORDER BY created_at DESC",
                (project_id,)).fetchall()
        return [Candidate.model_validate(json.loads(row["payload"])) for row in rows]


def create(project_id: str, base_revision: str | None, changes: list[dict[str, Any]],
           objective: str = "") -> Candidate:
    if not changes:
        raise PromotionError("EMPTY_CANDIDATE", "候选至少需要一个参数改动")
    parsed = [CandidateChange.model_validate(change) for change in changes]
    return Candidate(project_id=project_id, base_revision=base_revision,
                     objective=objective, changes=parsed)


def check_promotable(candidate: Candidate, current_revision: str | None) -> None:
    """Refuse to promote a candidate whose base has moved."""
    if candidate.status in ("promoted", "rejected"):
        raise PromotionError("ALREADY_FINAL", f"候选已经是 {candidate.status} 状态")
    if candidate.base_revision != current_revision:
        raise PromotionError(
            "STALE_BASE",
            f"候选基于 {candidate.base_revision}，当前已是 {current_revision}；"
            "请基于新版本重新比较，不要直接写回",
        )
    if not candidate.changes:
        raise PromotionError("EMPTY_CANDIDATE", "候选没有参数改动")


def compare(candidates: list[Candidate], evidence: dict[str, dict[str, Any]]) -> dict[str, Any]:
    """Rank candidates by objective evidence, marking candidates without data."""
    rows = []
    for candidate in candidates:
        metrics = evidence.get(candidate.id) or {}
        rows.append({
            "candidate_id": candidate.id,
            "status": candidate.status,
            "objective": candidate.objective,
            "changes": [change.model_dump(mode="json") for change in candidate.changes],
            "metrics": metrics,
            "ranked": bool(metrics),
        })
    ranked = sorted((row for row in rows if row["ranked"]),
                    key=lambda row: row["metrics"].get("score", 0), reverse=True)
    return {"candidates": rows, "ranking": [row["candidate_id"] for row in ranked],
            "unranked": [row["candidate_id"] for row in rows if not row["ranked"]]}
