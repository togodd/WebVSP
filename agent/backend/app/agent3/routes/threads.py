"""Agent threads endpoints."""

from __future__ import annotations

import asyncio
import json
import re
from collections.abc import AsyncIterator
from types import SimpleNamespace
from typing import Any

from fastapi import APIRouter, File, HTTPException, Query, Request, UploadFile
from fastapi.responses import Response, StreamingResponse

from app.agent3.governance import grant_key_for_call
from app.agent3.provider_config import (
    DEFAULT_CONTEXT_WINDOW,
    FIXED_PROVIDER_ID,
    IMPORTED_PROVIDER_SENTINEL,
    build_run_llm_snapshot,
    resolve_run_llm_config,
    resolve_thread_binding,
    validate_provider_model,
)
from app.agent3.routes.context import ctx, service
from app.agent3.routes.schemas import (
    _APPROVAL_WAIT_SECONDS,
    ApprovalIn,
    BrowserTargetIn,
    QuestionAnswerIn,
    TaskBudgetIn,
    ThreadCreate,
    ThreadUpdate,
    TurnIn,
)
from app.agent3.store import RunEnqueueConflict
from app.models.client import (
    clamp_reasoning_effort,
    normalize_thinking_protocol,
    supported_reasoning_efforts,
)


def _serialize_thread(state, store, thread) -> dict[str, Any]:
    """Keep flat `Thread` shape while enriching with resolved model binding & context budget."""
    data = thread.model_dump(mode="json")
    cfg, err_code, err_msg = resolve_thread_binding(state, store, thread)
    data["context_budget"] = cfg.context_window if cfg is not None else DEFAULT_CONTEXT_WINDOW
    data["binding_invalid"] = err_code in {"MODEL_BINDING_UNAVAILABLE", "MODEL_BINDING_IMPORTED"}
    data["binding_error"] = err_msg if data["binding_invalid"] else None
    data["resolved_provider_id"] = cfg.provider_id if cfg is not None else None
    data["resolved_model_id"] = cfg.model if cfg is not None else None
    data["supported_reasoning_efforts"] = (
        supported_reasoning_efforts(cfg.model, cfg.thinking_protocol) if cfg is not None and cfg.model else []
    )
    return data


def _tx_provider_lookup(connection):
    def _lookup(pid: str) -> dict[str, Any] | None:
        row = connection.execute("SELECT * FROM a3_providers WHERE id = ?", (pid,)).fetchone()
        return dict(row) if row else None

    return _lookup


def _tx_active_default_lookup(connection):
    def _lookup() -> dict[str, Any] | None:
        row = connection.execute(
            "SELECT active_provider_id, model FROM a3_provider WHERE id = 1"
        ).fetchone()
        return dict(row) if row else None

    return _lookup


def _prepare_run_snapshot_in_tx(
    state,
    store,
    connection,
    thread_row: dict[str, Any],
    *,
    requested_effort: str | None = None,
) -> tuple[dict[str, Any] | None, tuple[str, str] | None, str | None]:
    """Resolve thread model binding, optional first-use latch, and frozen snapshot inside `BEGIN IMMEDIATE`."""
    fresh_thread = SimpleNamespace(
        id=thread_row["id"],
        provider_id=thread_row.get("provider_id"),
        model_id=thread_row.get("model_id"),
        reasoning_effort=thread_row.get("reasoning_effort"),
    )

    cfg, err_code, err_msg = resolve_thread_binding(
        state,
        store,
        fresh_thread,
        provider_lookup=_tx_provider_lookup(connection),
        active_default_lookup=_tx_active_default_lookup(connection),
    )
    if err_code is not None:
        if err_code == "NO_MODEL_CONFIGURED" and callable(getattr(state, "a3native_client_override", None)):
            return None, None, requested_effort or fresh_thread.reasoning_effort
        status = 409 if err_code in {"MODEL_BINDING_UNAVAILABLE", "MODEL_BINDING_IMPORTED"} else 422
        raise HTTPException(
            status_code=status,
            detail={"code": err_code, "message": err_msg or "请先选择可用模型。"},
        )
    assert cfg is not None
    latch_binding: tuple[str, str] | None = None
    if (
        not getattr(state, "a3provider_fixed", False)
        and not fresh_thread.provider_id
        and not fresh_thread.model_id
        and cfg.provider_id
        and cfg.model
    ):
        latch_binding = (cfg.provider_id, cfg.model)
    effort = clamp_reasoning_effort(
        requested_effort or fresh_thread.reasoning_effort,
        cfg.model,
        cfg.thinking_protocol,
    )
    return build_run_llm_snapshot(cfg, reasoning_effort=effort), latch_binding, effort


def build_router() -> APIRouter:
    router = APIRouter()

    @router.post("/threads")
    def create_thread(body: ThreadCreate, request: Request) -> dict[str, Any]:
        state, store = ctx(request)
        if state.database.get_project(body.project_id) is None:
            raise HTTPException(status_code=404, detail="project not found")

        def _resolve_initial_binding(connection) -> tuple[str | None, str | None]:
            cur_cfg, err_code, _ = resolve_thread_binding(
                state,
                store,
                None,
                provider_lookup=_tx_provider_lookup(connection),
                active_default_lookup=_tx_active_default_lookup(connection),
            )
            if err_code is None and cur_cfg is not None and cur_cfg.model:
                pid = cur_cfg.provider_id or (FIXED_PROVIDER_ID if state.a3provider_fixed else None)
                return pid, cur_cfg.model
            return None, None

        thread = store.create_thread(
            body.project_id,
            body.title,
            reasoning_effort="default",
            resolve_binding=_resolve_initial_binding,
        )
        return _serialize_thread(state, store, thread)

    @router.get("/threads")
    def list_threads(project_id: str, request: Request) -> list[dict[str, Any]]:
        state, store = ctx(request)
        return [
            _serialize_thread(state, store, thread) for thread in store.list_threads(project_id)
        ]

    @router.get("/threads/{thread_id}")
    def get_thread(thread_id: str, request: Request) -> dict[str, Any]:
        state, store = ctx(request)
        thread = store.get_thread(thread_id)
        if thread is None:
            raise HTTPException(status_code=404, detail="thread not found")
        return {
            "thread": _serialize_thread(state, store, thread),
            "events": [
                event.model_dump(mode="json") for event in store.tail_events(thread_id, 600)
            ],
        }

    @router.get("/threads/{thread_id}/effect")
    def effect(thread_id: str, project_id: str, action: str, request: Request,
               run_id: str = "", automatic: bool = False, event_seq: int = 0,
               candidate_ref: str = "", snapshot_sha256: str = "") -> dict[str, bool]:
        from app.agent3.governance import browser_effect_allowed
        _, store = ctx(request)
        allowed = browser_effect_allowed(store, project_id, thread_id, action, run_id, automatic)
        if allowed and automatic:
            allowed = store.current_candidate(thread_id, run_id, event_seq, candidate_ref, snapshot_sha256)
        return {"allowed": allowed}

    @router.get("/threads/{thread_id}/export.md")
    def export_thread_markdown(thread_id: str, request: Request) -> Response:
        _, store = ctx(request)
        thread = store.get_thread(thread_id)
        if thread is None:
            raise HTTPException(status_code=404, detail="thread not found")
        events = store.iter_all_events(thread_id)
        lines: list[str] = [
            f"# {thread.title or 'Design Thread'}",
            "",
            f"- **Thread ID**: `{thread.id}`",
            f"- **Project ID**: `{thread.project_id}`",
            f"- **Created**: `{thread.created_at}`",
            f"- **Updated**: `{thread.updated_at}`",
            "",
            "---",
            "",
        ]
        for ev in events:
            p = ev.payload if isinstance(ev.payload, dict) else {}
            if ev.type == "user_message":
                text = str(p.get("text") or p.get("content") or "").strip()
                if text:
                    lines.extend([f"## User ({ev.created_at})", "", text, ""])
            elif ev.type == "assistant_message":
                text = str(p.get("text") or p.get("content") or "").strip()
                if text:
                    lines.extend([f"## Assistant ({ev.created_at})", "", text, ""])
            elif ev.type == "tool_call":
                tool = str(p.get("tool") or p.get("name") or "tool")
                lines.append(f"- **Tool Call**: `{tool}`")
            elif ev.type == "tool_result":
                tool = str(p.get("tool") or p.get("name") or "tool")
                status = "ok" if p.get("ok", True) else "error"
                summary = str(p.get("summary") or p.get("message") or "").strip()[:240]
                lines.append(f"- **Tool Result** (`{tool}`, {status}): {summary}")
        md = "\n".join(lines).rstrip() + "\n"
        slug = re.sub(r"[^A-Za-z0-9._-]+", "_", (thread.title or "thread")).strip("._-") or "thread"
        return Response(
            content=md.encode("utf-8"),
            media_type="text/markdown; charset=utf-8",
            headers={
                "Content-Disposition": f'attachment; filename="{slug[:64]}.md"',
            },
        )

    @router.get("/threads/{thread_id}/trace")
    def thread_trace(thread_id: str, request: Request) -> dict[str, Any]:
        _, store = ctx(request)
        if store.get_thread(thread_id) is None:
            raise HTTPException(status_code=404, detail="thread not found")
        from app.agent3.trace import build_thread_trace

        return build_thread_trace(store, thread_id)

    @router.post("/threads/{thread_id}/extract-memory")
    def extract_memory(thread_id: str, request: Request) -> dict[str, Any]:
        state, store = ctx(request)
        if store.get_thread(thread_id) is None:
            raise HTTPException(status_code=404, detail="thread not found")
        from app.agent3.memory_extractor import extract_thread_memory

        skipped: list[int] = []
        created = extract_thread_memory(state, store, thread_id, manual=True, skipped=skipped)
        return {"created": created, "skipped": sum(skipped)}

    @router.patch("/threads/{thread_id}")
    def update_thread(
        thread_id: str, body: ThreadUpdate, request: Request
    ) -> dict[str, Any]:
        state, store = ctx(request)
        set_binding = body.provider_id is not None or body.model_id is not None

        def _prepare_update_in_tx(
            connection, fresh_row: dict[str, Any]
        ) -> tuple[str | None, str | None, str | None]:
            next_pid: str | None = None
            next_mid: str | None = None
            next_effort: str | None = body.reasoning_effort
            if set_binding:
                next_pid = (body.provider_id or "").strip()
                next_mid = (body.model_id or "").strip()
                if state.a3provider_fixed:
                    cur_cfg = state.llm.config
                    expected_pid = cur_cfg.provider_id or FIXED_PROVIDER_ID
                    if (
                        fresh_row.get("provider_id") == IMPORTED_PROVIDER_SENTINEL
                        and cur_cfg.configured
                        and next_pid == expected_pid
                        and next_mid == cur_cfg.model
                    ):
                        raw_eff = (
                            body.reasoning_effort
                            if body.reasoning_effort is not None
                            else fresh_row.get("reasoning_effort")
                        )
                        next_effort = clamp_reasoning_effort(raw_eff, next_mid, cur_cfg.thinking_protocol)
                    else:
                        raise HTTPException(
                            status_code=409,
                            detail={"code": "FIXED_PROVIDER", "message": "当前部署已固定模型与网关。"},
                        )
                else:
                    if not next_pid or not next_mid:
                        raise HTTPException(
                            status_code=422,
                            detail={"code": "INVALID_MODEL_BINDING", "message": "请同时指定网关与模型。"},
                        )
                    row = _tx_provider_lookup(connection)(next_pid)
                    err_code, err_msg = validate_provider_model(row, next_mid, subject="目标模型")
                    if err_code is not None:
                        raise HTTPException(
                            status_code=422,
                            detail={"code": err_code, "message": err_msg or "目标模型不可用。"},
                        )
                    assert row is not None
                    proto = normalize_thinking_protocol(row.get("thinking_protocol"))
                    raw_eff = (
                        body.reasoning_effort
                        if body.reasoning_effort is not None
                        else fresh_row.get("reasoning_effort")
                    )
                    next_effort = clamp_reasoning_effort(raw_eff, next_mid, proto)
            elif body.reasoning_effort is not None:
                fresh_thread = SimpleNamespace(
                    id=fresh_row["id"],
                    provider_id=fresh_row.get("provider_id"),
                    model_id=fresh_row.get("model_id"),
                    reasoning_effort=fresh_row.get("reasoning_effort"),
                )
                cur_cfg, _, _ = resolve_thread_binding(
                    state,
                    store,
                    fresh_thread,
                    provider_lookup=_tx_provider_lookup(connection),
                    active_default_lookup=_tx_active_default_lookup(connection),
                )
                if cur_cfg is not None and cur_cfg.model:
                    next_effort = clamp_reasoning_effort(
                        body.reasoning_effort, cur_cfg.model, cur_cfg.thinking_protocol
                    )
                else:
                    next_effort = "default"
            return next_pid, next_mid, next_effort

        try:
            thread = store.update_thread(
                thread_id,
                title=body.title.strip() if body.title is not None else None,
                reasoning_effort=body.reasoning_effort,
                set_binding=set_binding,
                prepare_in_tx=_prepare_update_in_tx if (set_binding or body.reasoning_effort is not None) else None,
            )
        except RunEnqueueConflict as error:
            raise HTTPException(
                status_code=409, detail={"code": error.code, "message": str(error)}
            ) from error
        if thread is None:
            raise HTTPException(status_code=404, detail="thread not found")
        return _serialize_thread(state, store, thread)

    @router.delete("/threads/{thread_id}")
    def delete_thread(thread_id: str, request: Request) -> dict[str, Any]:
        state, store = ctx(request)
        lock = service(request).graph_lock(thread_id)
        if not lock.acquire(blocking=False):
            raise HTTPException(status_code=409, detail={
                "code": "THREAD_RUNNING", "message": "会话仍有活跃任务；请等当前作业停止后再删除",
            })
        try:
            store.delete_thread(thread_id)
        except KeyError as error:
            raise HTTPException(status_code=404, detail="thread not found") from error
        except RunEnqueueConflict as error:
            raise HTTPException(
                status_code=409, detail={"code": error.code, "message": str(error)}
            ) from error
        finally:
            lock.release()
        return {"deleted": thread_id}

    @router.get("/threads/{thread_id}/events")
    async def stream_events(
        thread_id: str, request: Request, after: int = 0, once: bool = False
    ) -> StreamingResponse:
        _, store = ctx(request)
        if await asyncio.to_thread(store.get_thread, thread_id) is None:
            raise HTTPException(status_code=404, detail="thread not found")

        async def generator() -> AsyncIterator[bytes]:
            cursor = after
            if not once:
                try:
                    cursor = max(after, int(request.headers.get("last-event-id", "")))
                except ValueError:
                    pass
            closed_draft_seq = 0

            async def drain() -> AsyncIterator[bytes]:
                nonlocal cursor, closed_draft_seq
                while True:
                    events = await asyncio.to_thread(store.list_events, thread_id, cursor, 100)
                    for event in events:
                        cursor = event.seq
                        if event.type in {"assistant_message", "tool_call", "error", "question_requested", "approval_requested"} or (
                            event.type == "run_state" and event.payload.get("status") not in {"running", "queued", "resumed"}
                        ):
                            closed_draft_seq = cursor
                        data = json.dumps(event.model_dump(mode="json"), ensure_ascii=False)
                        yield f"id: {event.seq}\nevent: {event.type}\ndata: {data}\n\n".encode()
                    if once or len(events) < 100:
                        return

            if once:
                async for frame in drain():
                    yield frame
                return

            async with store.event_bus.subscribe(thread_id) as queue:
                async for frame in drain():
                    yield frame
                idle = 0
                while idle < 4:
                    try:
                        kind, item = await asyncio.wait_for(queue.get(), timeout=15.0)
                    except TimeoutError:
                        if await request.is_disconnected():
                            return
                        idle += 1
                        yield b": keep-alive\n\n"
                        continue
                    idle = 0
                    if kind == "persisted":
                        async for frame in drain():
                            yield frame
                    elif item is not None:
                        event_type, payload = item
                        # A history read can overtake a queued delta. Never
                        # recreate a draft already closed by that read.
                        floor = payload.get("_after")
                        if floor is not None and floor < closed_draft_seq:
                            continue
                        data = json.dumps({k: v for k, v in payload.items() if k != "_after"}, ensure_ascii=False)
                        yield f"event: {event_type}\ndata: {data}\n\n".encode()

        return StreamingResponse(
            generator(),
            media_type="text/event-stream",
            headers={"cache-control": "no-cache", "x-accel-buffering": "no"},
        )

    @router.post("/threads/{thread_id}/turns", status_code=202)
    def run_turn(thread_id: str, body: TurnIn, request: Request) -> dict[str, Any]:
        """Queue a turn; the client follows the thread's event stream."""
        state, store = ctx(request)
        thread = store.get_thread(thread_id)
        if thread is None:
            raise HTTPException(status_code=404, detail="thread not found")
        attachment_error = None
        if body.attachment_ids:
            from app.agent3.media import AttachmentError, get_thread_attachments

            try:
                get_thread_attachments(store, thread_id, body.attachment_ids)
            except AttachmentError as error:
                attachment_error = HTTPException(
                    status_code=error.status_code, detail=error.as_detail()
                )

        def validate_new_message() -> None:
            # The media store may initialize its own schema, so validate outside the
            # write lock but apply the result only to a new, otherwise eligible turn.
            if attachment_error is not None:
                raise attachment_error

        def prepare_execution(connection, thread_row: dict[str, Any]):
            return _prepare_run_snapshot_in_tx(
                state,
                store,
                connection,
                thread_row,
                requested_effort=body.reasoning_effort,
            )

        payload = {"text": body.text, "attachment_ids": body.attachment_ids}
        if body.browser_context is not None:
            payload['browser_context'] = body.browser_context.model_dump(mode='json')
        if body.ui_context is not None:
            payload['ui_context'] = body.ui_context.model_dump(mode='json', exclude_none=True)
        if body.reasoning_effort is not None:
            payload['reasoning_effort'] = body.reasoning_effort
        elif thread.reasoning_effort:
            payload['reasoning_effort'] = thread.reasoning_effort
        if body.client_message_id is not None:
            payload["client_message_id"] = body.client_message_id
        try:
            run, message, created = store.enqueue_run(
                thread_id,
                body.browser_session_id,
                message=payload,
                validate=validate_new_message,
                prepare_execution=prepare_execution,
            )
        except KeyError as error:
            raise HTTPException(status_code=404, detail="thread not found") from error
        except RunEnqueueConflict as error:
            raise HTTPException(
                status_code=409, detail={"code": error.code, "message": str(error)}
            ) from error
        if created:
            service(request).submit(thread_id, run.id)
        assert message is not None
        return {
            "run": run.model_dump(mode="json"),
            "thread_id": thread_id,
            "status": run.status,
            "message": message.model_dump(mode="json"),
        }

    @router.get("/runs/{run_id}")
    def get_run(run_id: str, request: Request) -> dict[str, Any]:
        _, store = ctx(request)
        run = store.get_run(run_id)
        if run is None:
            raise HTTPException(status_code=404, detail="run not found")
        return run.model_dump(mode="json")

    @router.get("/runs/{run_id}/audit")
    def run_audit(
        run_id: str,
        request: Request,
        after: int = Query(0, ge=0),
        limit: int = Query(100, ge=1, le=250),
    ) -> dict[str, Any]:
        _, store = ctx(request)
        if store.get_run(run_id) is None:
            raise HTTPException(status_code=404, detail="run not found")
        recorded, items, cursor = store.read_audit(run_id, after, limit)
        return {
            "run_id": run_id,
            "schema_version": 1,
            "recorded": recorded,
            "items": items,
            "next_after": cursor,
        }

    @router.get("/threads/{thread_id}/engineering-task")
    def engineering_task(thread_id: str, request: Request) -> dict[str, Any]:
        _, store = ctx(request)
        if store.get_thread(thread_id) is None:
            raise HTTPException(status_code=404, detail="thread not found")
        from app.agent3.task_state import EngineeringTaskStore

        return {"task": EngineeringTaskStore(store).current(thread_id)}

    @router.patch("/threads/{thread_id}/engineering-task/budget")
    def update_task_budget(
        thread_id: str, body: TaskBudgetIn, request: Request
    ) -> dict[str, Any]:
        _, store = ctx(request)
        from app.agent3.task_state import EngineeringTaskStore, TaskStateError

        tasks = EngineeringTaskStore(store)
        task = tasks.current(thread_id)
        if task is None:
            raise HTTPException(status_code=404, detail="task not found")
        budget = task["budget"]
        if (
            body.analysis_limit < budget["analysis_used"]
            or body.model_limit < budget["model_used"]
            or (
                body.python_limit is not None
                and body.python_limit < int(budget.get("python_used", 0))
            )
        ):
            raise HTTPException(
                status_code=422, detail="Budget cannot be below already consumed usage"
            )
        updated_budget = {
            **budget,
            "analysis_limit": body.analysis_limit,
            "model_limit": body.model_limit,
            **({"python_limit": body.python_limit} if body.python_limit is not None else {}),
        }
        try:
            task = tasks.update(
                task["id"],
                budget=updated_budget,
                expected_version=body.expected_version,
            )
        except TaskStateError as error:
            raise HTTPException(status_code=409, detail=str(error)) from error
        store.append_event(thread_id, "task_progress", {"task": task})
        return {"task": task}

    @router.post("/questions/{question_id}/answer", status_code=202)
    def answer_question(
        question_id: str, body: QuestionAnswerIn, request: Request
    ) -> dict[str, Any]:
        state, store = ctx(request)
        from app.agent3.task_state import EngineeringTaskStore, TaskStateError

        tasks = EngineeringTaskStore(store)
        question = tasks.get_question(question_id)
        if question is None:
            raise HTTPException(status_code=404, detail="question not found")
        # Validate frozen Run gateway binding BEFORE consuming the pending question.
        q_thread = store.get_thread(str(question["thread_id"]))
        q_run = store.get_run(str(question["run_id"])) if question.get("run_id") else None
        _, _, bind_err_code, bind_err_msg = resolve_run_llm_config(state, store, q_run, q_thread)
        if bind_err_code is not None and not (
            bind_err_code == "NO_MODEL_CONFIGURED" and callable(getattr(state, "a3native_client_override", None))
        ):
            raise HTTPException(
                status_code=409,
                detail={"code": bind_err_code, "message": bind_err_msg or "原模型配置已失效，请先停止旧任务并重选模型。"},
            )
        try:
            answered = tasks.answer_question(
                question_id,
                body.selected,
                body.custom,
                publish=True,
                browser_session_id=body.browser_session_id,
            )
        except TaskStateError as error:
            raise HTTPException(
                status_code=409,
                detail={"code": "QUESTION_CONFLICT", "message": str(error)},
            ) from error
        # Identical, unclaimed retries may nudge the queue again (e.g. the first
        # process stopped just after commit). The worker claims at most once.
        if answered["status"] == "answered":
            if body.ui_context is not None and question.get("run_id"):
                store.save_run_ui_context(
                    answered["thread_id"],
                    str(question["run_id"]),
                    body.ui_context.model_dump(mode="json", exclude_none=True),
                )
            service(request).queue.submit(
                answered["thread_id"], "question:" + question_id
            )
        return {
            "status": "resumed",
            "question_id": question_id,
            "answer": answered["answer"],
        }

    @router.post("/threads/{thread_id}/resume", status_code=202)
    def resume_thread(
        thread_id: str, request: Request, body: BrowserTargetIn | None = None
    ) -> dict[str, Any]:
        """Continue a paused thread: a new run over the existing event history."""
        state, store = ctx(request)
        thread = store.get_thread(thread_id)
        if thread is None:
            raise HTTPException(status_code=404, detail="thread not found")
        try:
            run, _, _ = store.enqueue_run(
                thread_id,
                body.browser_session_id if body else None,
                prepare_execution=lambda conn, row: _prepare_run_snapshot_in_tx(
                    state, store, conn, row
                ),
            )
        except KeyError as error:
            raise HTTPException(status_code=404, detail="thread not found") from error
        except RunEnqueueConflict as error:
            raise HTTPException(
                status_code=409, detail={"code": error.code, "message": str(error)}
            ) from error
        if body and body.ui_context is not None:
            store.save_run_ui_context(
                thread_id,
                run.id,
                body.ui_context.model_dump(mode="json", exclude_none=True),
            )
        service(request).submit(thread_id, run.id)
        return {
            "run": run.model_dump(mode="json"),
            "thread_id": thread_id,
            "status": "resumed",
        }

    @router.post("/threads/{thread_id}/stop")
    def stop_thread(
        thread_id: str, request: Request, mode: str = "stop"
    ) -> dict[str, Any]:
        """Abort the in-flight model call and stop taking new steps."""
        state, store = ctx(request)
        thread = store.get_thread(thread_id)
        if thread is None:
            raise HTTPException(status_code=404, detail="thread not found")
        if mode not in {"pause", "stop"}:
            raise HTTPException(status_code=422, detail="mode must be pause or stop")
        from app.agent3.provider_client import cancel_run
        from app.agent3.runtime import Runtime

        cancelled = store.stop_runs(
            thread_id,
            "Stopped by user",
            task_status="paused" if mode == "pause" else "stopped",
        )
        runtime = Runtime(state, store)
        for run_id in cancelled:
            runtime._signal_terminal_cancel(run_id)
            cancel_run(state, run_id)
        for run_id in cancelled:
            run = store.get_run(run_id)
            if run:
                runtime.cancel_owned_jobs(thread, run)
        return {"thread_id": thread_id, "status": "stopping", "cancelled": cancelled}

    @router.post("/approvals/{approval_id}")
    def decide(approval_id: str, body: ApprovalIn, request: Request) -> dict[str, Any]:
        state, store = ctx(request)
        approval = store.get_approval(approval_id)
        if approval is None:
            raise HTTPException(status_code=404, detail="approval not found")
        # Validate frozen Run gateway binding & connection_uid BEFORE claiming approval so
        # a deleted/changed gateway never consumes the approval or deadlocks the user.
        a_thread = store.get_thread(approval.thread_id)
        a_run = store.get_run(approval.run_id)
        _, _, bind_err_code, bind_err_msg = resolve_run_llm_config(state, store, a_run, a_thread)
        if bind_err_code is not None and not (
            bind_err_code == "NO_MODEL_CONFIGURED" and callable(getattr(state, "a3native_client_override", None))
        ):
            raise HTTPException(
                status_code=409,
                detail={"code": bind_err_code, "message": bind_err_msg or "原模型配置已失效，请先停止旧任务并重选模型。"},
            )
        # Claim synchronously so a repeated POST can never dispatch twice. The turn
        # itself may take minutes (solver, model), so do not hold this request
        # open for it; return as soon as the claim is durable.
        claimed = store.claim_approval(
            approval.id,
            body.approved,
            browser_session_id=body.browser_session_id,
        )
        if claimed is None:
            raise HTTPException(
                status_code=409,
                detail={
                    "code": "APPROVAL_ALREADY_DECIDED",
                    "message": "This approval was already decided; the tool will not execute again.",
                },
            )
        if body.ui_context is not None:
            store.save_run_ui_context(
                claimed.thread_id,
                claimed.run_id,
                body.ui_context.model_dump(mode="json", exclude_none=True),
            )
        runs = service(request)
        reason = body.reason.strip() if isinstance(body.reason, str) and body.reason.strip() else None
        grant = None
        is_pinned_override = isinstance(claimed.call.arguments, dict) and "pinned_conflicts" in claimed.call.arguments
        if body.approved and body.scope in ("thread", "project") and not is_pinned_override:
            project_id = claimed.project_id or (
                store.get_thread(claimed.thread_id).project_id
                if store.get_thread(claimed.thread_id)
                else ""
            )
            grant = store.add_grant(
                project_id,
                claimed.thread_id,
                grant_key_for_call(claimed.call.name, claimed.call.arguments),
                body.scope,
            )
        completed, outcome = runs.submit_approval(claimed, body.approved, reason=reason)
        completed.wait(_APPROVAL_WAIT_SECONDS)
        if "error" in outcome:
            if grant:
                store.delete_grant(grant["id"])
            raise HTTPException(
                status_code=500,
                detail={
                    "code": "APPROVAL_RESUME_FAILED",
                    "message": "The approval was recorded but the turn could not resume.",
                },
            )
        if completed.is_set() and not outcome.get("resumed"):
            if grant:
                store.delete_grant(grant["id"])
            raise HTTPException(
                status_code=409,
                detail={
                    "code": "APPROVAL_NOT_RESUMABLE",
                    "message": "This approval is no longer resumable; check the run status.",
                },
            )
        decided_run = store.get_run(claimed.run_id)
        if grant and decided_run and decided_run.status in {"cancelled", "failed"}:
            store.delete_grant(grant["id"])
            grant = None
        return {
            "approval": store.get_approval(claimed.id).model_dump(mode="json"),
            "status": "resumed" if completed.is_set() else "accepted",
            "grant": grant,
        }

    @router.post("/threads/{thread_id}/attachments")
    async def attach_file(
        thread_id: str, request: Request, file: UploadFile = File(...)
    ) -> dict[str, Any]:
        state, store = ctx(request)
        thread = store.get_thread(thread_id)
        if thread is None:
            raise HTTPException(status_code=404, detail="thread not found")
        from app.agent3.media import (
            AttachmentError,
            build_attachment_content_blocks,
            ingest_thread_attachment,
        )

        data = await file.read(20 * 1024 * 1024 + 1)
        try:
            descriptor = ingest_thread_attachment(
                state,
                store,
                thread_id,
                file.filename or "attachment",
                data,
                file.content_type,
            )
            if descriptor["kind"] == "document":
                blocks = build_attachment_content_blocks(
                    store, thread_id, [descriptor["attachment_id"]]
                )
                descriptor["text"] = "\n\n".join(
                    block.get("text", "")
                    for block in blocks
                    if block.get("type") == "text"
                )
            return descriptor
        except AttachmentError as error:
            raise HTTPException(
                status_code=error.status_code, detail=error.as_detail()
            ) from error

    return router
