"""Agent 3.0 data model: threads, runs, events, approvals, resources.

A thread is a durable conversation. A run is one user turn inside it. Every action
the agent takes becomes an event, so the UI renders a stream and the model gets a
replayable history rather than a single opaque answer.
"""
from __future__ import annotations

import uuid
from datetime import datetime, timezone
from typing import Any, Literal

from pydantic import BaseModel, Field


def new_id(prefix: str = "") -> str:
    return f"{prefix}{uuid.uuid4().hex[:16]}"


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


EventType = Literal[
    "user_message", "assistant_message", "reasoning", "plan",
    "tool_call", "tool_result", "approval_requested", "approval_decided",
    "artifact", "checkpoint", "error", "run_state", "task_progress",
    "question_requested", "question_answered", "checkpoint_saved", "waiting_browser", "task_suspended",
    "verification_warning", "tool_progress",
    "memory_proposed", "model_step",
]

Effect = Literal["read", "write", "execute", "network", "model", "artifact"]

# Canonical circuit-breaker error tokens shared by tool_adapter, task_middleware, and model_tools.
LOOP_BLOCK_TOKENS: tuple[str, ...] = (
    "REPEATED_FAILURE_BLOCKED",
    "DUPLICATE_PYTHON_SCRIPT",
    "DUPLICATE_ANALYSIS_SKIPPED",
    "DUPLICATE_ARTIFACT_READ",
    "DUPLICATE_NOOP_EDIT_BLOCKED",
    "REPEATED_PYTHON_ERROR_BLOCKED",
    "SWEEP_CONVERGENCE_CHURN_BLOCKED",
    "DUPLICATE_INSPECT_BLOCKED",
    "DUPLICATE_LEDGER_MUTATION_BLOCKED",
    "DUPLICATE_PYTHON_API_BLOCKED",
    "MISSING_ARTIFACT_BLOCKED",
)
HARD_STRIP_TOKENS: tuple[str, ...] = (
    "REPEATED_PYTHON_ERROR_BLOCKED",
    "DUPLICATE_NOOP_EDIT_BLOCKED",
    "SWEEP_CONVERGENCE_CHURN_BLOCKED",
)
BREAKER_CODES: tuple[str, ...] = (*LOOP_BLOCK_TOKENS, "TASK_BUDGET")


class Thread(BaseModel):
    id: str = Field(default_factory=lambda: new_id("th_"))
    project_id: str
    title: str = "新会话"
    created_at: datetime = Field(default_factory=utcnow)
    updated_at: datetime = Field(default_factory=utcnow)
    status: Literal["idle", "queued", "running", "waiting_approval", "waiting_question", "waiting_browser", "paused", "failed"] = "idle"
    last_seq: int = 0


class Run(BaseModel):
    id: str = Field(default_factory=lambda: new_id("run_"))
    thread_id: str
    status: Literal["queued", "running", "waiting_approval", "done", "failed", "cancelled"] = "running"
    step: int = 0
    started_at: datetime = Field(default_factory=utcnow)
    finished_at: datetime | None = None
    error: str | None = None


class Event(BaseModel):
    thread_id: str
    seq: int
    type: EventType
    payload: dict[str, Any] = Field(default_factory=dict)
    run_id: str | None = None
    created_at: datetime = Field(default_factory=utcnow)


class ToolSpec(BaseModel):
    name: str
    description: str
    family: str
    effect: Effect
    parameters: dict[str, Any] = Field(default_factory=dict)  # JSON schema
    host: Literal["backend", "page"] = "backend"
    requires_approval: bool = False
    approval: Literal["default", "auto", "once"] = "default"
    # Cost class retains duplicate/failure protection. Spending is metered only
    # by durable RunBudget; max_per_run remains for old persisted tool specs.
    cost: Literal["cheap", "normal", "expensive"] = "cheap"
    max_per_run: int | None = None
    timeout_s: float | None = 120.0


class ToolCall(BaseModel):
    id: str = Field(default_factory=lambda: new_id("call_"))
    name: str
    arguments: dict[str, Any] = Field(default_factory=dict)
    status: Literal["proposed", "pending_approval", "running", "done", "failed", "denied"] = "proposed"


class ToolResult(BaseModel):
    call_id: str
    ok: bool
    summary: str = ""
    data: Any = None
    error: str | None = None
    duration_ms: float | None = None
    evidence_id: str | None = None


class Approval(BaseModel):
    id: str = Field(default_factory=lambda: new_id("ap_"))
    project_id: str = ""
    thread_id: str
    run_id: str
    call: ToolCall
    reason: str = ""
    interrupt_id: str | None = None
    status: Literal["pending", "approved", "denied", "expired"] = "pending"
    created_at: datetime = Field(default_factory=utcnow)
    decided_at: datetime | None = None


class KnowledgeChunk(BaseModel):
    project_id: str = ""
    metadata: dict[str, Any] = Field(default_factory=dict)
    id: str
    source_id: str
    source_path: str
    page: int | None = None
    heading: str = ""
    text: str
    score: float = 0.0
    generation: int | None = None
    status: str = "active"
    ordinal: int | None = None


class Citation(BaseModel):
    """Where an answer came from: path, page, heading and the index generation."""
    chunk_id: str
    source_path: str
    page: int | None = None
    heading: str = ""
    generation: int | None = None
    status: str = "active"
    quote: str = ""


class MemoryItem(BaseModel):
    id: str = Field(default_factory=lambda: new_id("mem_"))
    project_id: str
    kind: Literal["preference", "decision", "assumption", "rejected", "fact"] = "preference"
    text: str
    status: Literal["proposed", "approved", "rejected", "forgotten"] = "proposed"
    source_thread: str | None = None
    created_at: datetime = Field(default_factory=utcnow)
    source_thread_title: str | None = None
