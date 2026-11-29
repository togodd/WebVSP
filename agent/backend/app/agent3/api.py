"""HTTP surface for Agent 3.0: threads, event stream, approvals and resources."""
from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any, AsyncIterator

import shutil
import tempfile
import threading
import zipfile

from fastapi import APIRouter, File, HTTPException, Query, Request, UploadFile
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from app.agent3 import knowledge, skills
from app.agent3.models import MemoryItem, ToolCall, new_id
from app.agent3.runs import RunService
from app.agent3.store import RunEnqueueConflict

# A decision is acknowledged quickly; the graph turn continues on a worker.
_APPROVAL_WAIT_SECONDS = 2.0



class ThreadCreate(BaseModel):
    project_id: str = Field(min_length=1)
    title: str = "新会话"


def _key_hint(key: str) -> str:
    """Last four characters only, so a stored key can be recognised, not reused."""
    return f"…{key[-4:]}" if len(key) >= 8 else ""


class BrowserTargetIn(BaseModel):
    browser_session_id: str | None = Field(default=None, pattern=r"^[0-9a-f-]{36}$")


class TurnIn(BrowserTargetIn):
    text: str = Field(min_length=1)
    client_message_id: str | None = Field(default=None, pattern=r"^[0-9a-f-]{36}$")
    attachment_ids: list[str] = Field(default_factory=list, max_length=8)


class TaskBudgetIn(BaseModel):
    expected_version: int = Field(ge=1)
    analysis_limit: int = Field(ge=0, le=50)
    model_limit: int = Field(ge=0, le=500)


class QuestionAnswerIn(BrowserTargetIn):
    selected: list[str] = Field(default_factory=list, max_length=3)
    custom: str | None = Field(default=None, max_length=4000)


class ApprovalIn(BaseModel):
    approved: bool
    scope: str = "once"  # once | thread | project


class IngestIn(BaseModel):
    project_id: str
    collection: str = "default"
    path: str


class SearchIn(BaseModel):
    project_id: str
    query: str = Field(min_length=1)
    limit: int = 6


class SkillInstallIn(BaseModel):
    project_id: str
    path: str
    enable: bool = False


class ThreadUpdate(BaseModel):
    title: str = Field(min_length=1, max_length=120)


class SkillActionIn(BaseModel):
    project_id: str
    name: str


class AssetIn(BaseModel):
    project_id: str
    name: str
    artifact_id: str
    revision: int = 1
    parent_revision: int | None = None
    units: str = "m"


class AssetFromProjectIn(BaseModel):
    project_id: str
    name: str = ""


class ModelSwitchIn(BaseModel):
    model: str | None = None
    base_url: str | None = None
    api_key: str | None = None


class TestModelIn(BaseModel):
    prompt: str = "Reply with exactly: pong"
    base_url: str | None = None
    model: str | None = None
    api_key: str | None = None


class ProviderModelIn(BaseModel):
    id: str = Field(min_length=1, max_length=120)
    label: str = Field(default="", max_length=120)


class ProviderIn(BaseModel):
    base_url: str = Field(min_length=1, max_length=500)
    model: str = Field(min_length=1, max_length=120)
    api_key: str | None = None
    retry: str = "default"
    models: list[ProviderModelIn] = Field(default_factory=list)


class MemoryIn(BaseModel):
    project_id: str
    text: str = Field(min_length=1)
    kind: str = "preference"


def build_router() -> APIRouter:
    router = APIRouter(prefix="/api/agent3")

    def ctx(request: Request):
        state = request.app.state.agent
        return state, state.a3store

    def service(request: Request) -> RunService:
        """The single queue created with the app; it owns the worker thread."""
        return request.app.state.agent.a3runs

    @router.post("/threads")
    def create_thread(body: ThreadCreate, request: Request) -> dict[str, Any]:
        state, store = ctx(request)
        if state.database.get_project(body.project_id) is None:
            raise HTTPException(status_code=404, detail="project not found")
        return store.create_thread(body.project_id, body.title).model_dump(mode="json")

    @router.get("/threads")
    def list_threads(project_id: str, request: Request) -> list[dict[str, Any]]:
        _, store = ctx(request)
        return [thread.model_dump(mode="json") for thread in store.list_threads(project_id)]

    @router.get("/threads/{thread_id}")
    def get_thread(thread_id: str, request: Request) -> dict[str, Any]:
        _, store = ctx(request)
        thread = store.get_thread(thread_id)
        if thread is None:
            raise HTTPException(status_code=404, detail="thread not found")
        return {"thread": thread.model_dump(mode="json"),
                "events": [event.model_dump(mode="json") for event in store.list_events(thread_id)]}

    @router.patch("/threads/{thread_id}")
    def rename_thread(thread_id: str, body: ThreadUpdate, request: Request) -> dict[str, Any]:
        _, store = ctx(request)
        thread = store.rename_thread(thread_id, body.title.strip())
        if thread is None:
            raise HTTPException(status_code=404, detail="thread not found")
        return thread.model_dump(mode="json")

    @router.delete("/threads/{thread_id}")
    def delete_thread(thread_id: str, request: Request) -> dict[str, Any]:
        _, store = ctx(request)
        try:
            store.delete_thread(thread_id)
        except KeyError as error:
            raise HTTPException(status_code=404, detail="thread not found") from error
        except RunEnqueueConflict as error:
            raise HTTPException(status_code=409, detail={"code": error.code, "message": str(error)}) from error
        return {"deleted": thread_id}

    @router.get("/threads/{thread_id}/events")
    async def stream_events(thread_id: str, request: Request, after: int = 0,
                            once: bool = False) -> StreamingResponse:
        _, store = ctx(request)

        async def generator() -> AsyncIterator[bytes]:
            cursor = after
            idle = 0
            while idle < 60:
                if once:
                    for event in store.list_events(thread_id, cursor, 100):
                        yield f"id: {event.seq}\nevent: {event.type}\ndata: {json.dumps(event.model_dump(mode='json'), ensure_ascii=False)}\n\n".encode("utf-8")
                    return  # 30s of silence ends the stream; the client reconnects with after=seq
                if await request.is_disconnected():
                    return
                events = store.list_events(thread_id, cursor, 100)
                for event in events:
                    cursor = event.seq
                    yield f"id: {event.seq}\nevent: {event.type}\ndata: {json.dumps(event.model_dump(mode='json'), ensure_ascii=False)}\n\n".encode("utf-8")
                if events:
                    idle = 0
                else:
                    idle += 1
                    yield b": keep-alive\n\n"
                await asyncio.sleep(0.5)
        return StreamingResponse(generator(), media_type="text/event-stream",
                                 headers={"cache-control": "no-cache", "x-accel-buffering": "no"})

    @router.post("/threads/{thread_id}/turns", status_code=202)
    def run_turn(thread_id: str, body: TurnIn, request: Request) -> dict[str, Any]:
        """Queue a turn; the client follows the thread's event stream."""
        _, store = ctx(request)
        attachment_error = None
        if body.attachment_ids:
            from app.agent3.media import get_thread_attachments, AttachmentError
            try:
                get_thread_attachments(store, thread_id, body.attachment_ids)
            except AttachmentError as error:
                attachment_error = HTTPException(status_code=error.status_code, detail=error.as_detail())

        def validate_new_message() -> None:
            # The media store may initialize its own schema, so validate outside the
            # write lock but apply the result only to a new, otherwise eligible turn.
            if attachment_error is not None:
                raise attachment_error

        payload = {"text": body.text, "attachment_ids": body.attachment_ids}
        if body.client_message_id is not None:
            payload["client_message_id"] = body.client_message_id
        try:
            run, message, created = store.enqueue_run(thread_id, body.browser_session_id, message=payload,
                                                     validate=validate_new_message)
        except KeyError as error:
            raise HTTPException(status_code=404, detail="thread not found") from error
        except RunEnqueueConflict as error:
            raise HTTPException(status_code=409, detail={"code": error.code, "message": str(error)}) from error
        if created:
            service(request).submit(thread_id, run.id)
        assert message is not None
        return {"run": run.model_dump(mode="json"), "thread_id": thread_id, "status": run.status,
                "message": message.model_dump(mode="json")}

    @router.get("/runs/{run_id}")
    def get_run(run_id: str, request: Request) -> dict[str, Any]:
        _, store = ctx(request)
        run = store.get_run(run_id)
        if run is None:
            raise HTTPException(status_code=404, detail="run not found")
        return run.model_dump(mode="json")

    @router.get("/runs/{run_id}/audit")
    def run_audit(run_id: str, request: Request, after: int = Query(0, ge=0),
                  limit: int = Query(100, ge=1, le=250)) -> dict[str, Any]:
        _, store = ctx(request)
        if store.get_run(run_id) is None:
            raise HTTPException(status_code=404, detail="run not found")
        recorded, items, cursor = store.read_audit(run_id, after, limit)
        return {"run_id": run_id, "schema_version": 1, "recorded": recorded, "items": items, "next_after": cursor}

    @router.get("/threads/{thread_id}/engineering-task")
    def engineering_task(thread_id: str, request: Request) -> dict[str, Any]:
        _, store = ctx(request)
        if store.get_thread(thread_id) is None:
            raise HTTPException(status_code=404, detail="thread not found")
        from app.agent3.task_state import EngineeringTaskStore
        return {"task": EngineeringTaskStore(store).current(thread_id)}

    @router.patch("/threads/{thread_id}/engineering-task/budget")
    def update_task_budget(thread_id: str, body: TaskBudgetIn, request: Request) -> dict[str, Any]:
        _, store = ctx(request)
        from app.agent3.task_state import EngineeringTaskStore, TaskStateError
        tasks = EngineeringTaskStore(store)
        task = tasks.current(thread_id)
        if task is None:
            raise HTTPException(status_code=404, detail="task not found")
        budget = task["budget"]
        if body.analysis_limit < budget["analysis_used"] or body.model_limit < budget["model_used"]:
            raise HTTPException(status_code=422, detail="Budget cannot be below already consumed usage")
        try:
            task = tasks.update(task["id"], budget={**budget,"analysis_limit":body.analysis_limit,"model_limit":body.model_limit}, expected_version=body.expected_version)
        except TaskStateError as error:
            raise HTTPException(status_code=409, detail=str(error)) from error
        store.append_event(thread_id, "task_progress", {"task":task})
        return {"task":task}

    @router.post("/questions/{question_id}/answer", status_code=202)
    def answer_question(question_id: str, body: QuestionAnswerIn, request: Request) -> dict[str, Any]:
        _, store = ctx(request)
        from app.agent3.task_state import EngineeringTaskStore, TaskStateError
        tasks = EngineeringTaskStore(store)
        question = tasks.get_question(question_id)
        if question is None:
            raise HTTPException(status_code=404, detail="question not found")
        try:
            answered = tasks.answer_question(question_id, body.selected, body.custom, publish=True,
                                             browser_session_id=body.browser_session_id)
        except TaskStateError as error:
            raise HTTPException(status_code=409, detail={"code":"QUESTION_CONFLICT", "message":str(error)}) from error
        # Identical, unclaimed retries may nudge the queue again (e.g. the first
        # process stopped just after commit). The worker claims at most once.
        if answered["status"] == "answered":
            service(request).queue.submit(answered["thread_id"], "question:" + question_id)
        return {"status":"resumed", "question_id":question_id, "answer":answered["answer"]}

    @router.post("/threads/{thread_id}/resume", status_code=202)
    def resume_thread(thread_id: str, request: Request, body: BrowserTargetIn | None = None) -> dict[str, Any]:
        """Continue a paused thread: a new run over the existing event history."""
        _, store = ctx(request)
        try:
            run, _, _ = store.enqueue_run(thread_id, body.browser_session_id if body else None)
        except KeyError as error:
            raise HTTPException(status_code=404, detail="thread not found") from error
        except RunEnqueueConflict as error:
            raise HTTPException(status_code=409, detail={"code": error.code, "message": str(error)}) from error
        service(request).submit(thread_id, run.id)
        return {"run": run.model_dump(mode="json"), "thread_id": thread_id, "status": "resumed"}

    @router.post("/threads/{thread_id}/stop")
    def stop_thread(thread_id: str, request: Request, mode: str = "stop") -> dict[str, Any]:
        """Abort the in-flight model call and stop taking new steps."""
        state, store = ctx(request)
        thread = store.get_thread(thread_id)
        if thread is None:
            raise HTTPException(status_code=404, detail="thread not found")
        if mode not in {"pause", "stop"}:
            raise HTTPException(status_code=422, detail="mode must be pause or stop")
        from app.agent3.langchain_engine import cancel_run
        from app.agent3.runtime import Runtime

        cancelled = store.stop_runs(thread_id, "用户停止", task_status="paused" if mode == "pause" else "stopped")
        runtime = Runtime(state, store)
        for run_id in cancelled:
            runtime._cancel_token(run_id).set()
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
        # Claim synchronously so a repeated POST can never dispatch twice. The graph
        # turn itself may take minutes (solver, model), so do not hold this request
        # open for it; return as soon as the claim is durable.
        claimed = store.claim_approval(approval.id, body.approved)
        if claimed is None:
            raise HTTPException(status_code=409, detail={
                "code": "APPROVAL_ALREADY_DECIDED",
                "message": "这个批准已经用过；不会再次执行工具",
            })
        runs = service(request)
        outcome: dict[str, Any] = {}
        completed = threading.Event()

        def resume_once() -> None:
            try:
                with runs.graph_lock(claimed.thread_id):
                    outcome["resumed"] = runs.runtime_factory(claimed.thread_id).resume(
                        claimed, body.approved, claimed=True)
            except BaseException as error:  # noqa: BLE001 - surfaced after the wait
                outcome["error"] = error
            finally:
                completed.set()

        threading.Thread(target=resume_once, name=f"approval-{claimed.id}", daemon=True).start()
        completed.wait(_APPROVAL_WAIT_SECONDS)
        if "error" in outcome:
            raise HTTPException(status_code=500, detail={
                "code": "APPROVAL_RESUME_FAILED",
                "message": "The approval was recorded but the turn could not resume.",
            })
        if completed.is_set() and not outcome.get("resumed"):
            raise HTTPException(status_code=409, detail={
                "code": "APPROVAL_NOT_RESUMABLE",
                "message": "这个批准已不可恢复；请检查运行状态。",
            })
        grant = None
        decided_run = store.get_run(claimed.run_id)
        if body.approved and body.scope in ("thread", "project") and decided_run and decided_run.status not in {"cancelled", "failed"}:
            project_id = claimed.project_id or (
                store.get_thread(claimed.thread_id).project_id if store.get_thread(claimed.thread_id) else "")
            grant = store.add_grant(project_id, claimed.thread_id,
                                    claimed.call.name, body.scope)
        return {"approval": store.get_approval(claimed.id).model_dump(mode="json"),
                "status": "resumed" if completed.is_set() else "accepted", "grant": grant}

    # ------------------------------------------------------------- resources

    @router.get("/provider")
    def provider(request: Request) -> dict[str, Any]:
        """The saved connection. The key itself is never returned."""
        state, store = ctx(request)
        config = state.llm.config
        fixed = getattr(state, "a3provider_fixed", False)
        saved = None if fixed else store.provider_settings()
        models = saved["models"] if saved else []
        if not models:
            models = [{"model_id": config.model, "label": config.model}]
        return {
            **config.public(),
            "key_present": bool(config.api_key),
            "key_hint": _key_hint(config.api_key),
            "retry": getattr(state, "a3retry", "default"),
            "persisted": saved is not None,
            "fixed": fixed,
            "models": [{"id": item["model_id"], "label": item["label"],
                        "default": item["model_id"] == config.model} for item in models],
        }

    @router.put("/provider")
    def save_provider(body: ProviderIn, request: Request) -> dict[str, Any]:
        """Persist one connection and its model catalog; apply it to this process."""
        state, store = ctx(request)
        if getattr(state, "a3provider_fixed", False):
            raise HTTPException(status_code=409, detail={"code": "FIXED_PROVIDER", "message": "This deployment fixes the model and endpoint."})
        current = state.llm.config
        key = (body.api_key or "").strip() or current.api_key
        if not key:
            raise HTTPException(status_code=409, detail={
                "code": "NO_KEY", "message": "需要 API key：首次保存请填写，之后留空表示沿用"})
        if body.retry not in ("default", "never", "always"):
            raise HTTPException(status_code=422, detail={
                "code": "INVALID_RETRY", "message": "重试策略只能是 default / never / always"})
        models = [{"id": item.id.strip(), "label": (item.label or item.id).strip()}
                  for item in body.models if item.id.strip()]
        if not any(item["id"] == body.model for item in models):
            models.insert(0, {"id": body.model, "label": body.model})
        from app.models.client import ChatClient, LLMConfig

        updated = LLMConfig(base_url=body.base_url.rstrip("/"), api_key=key, model=body.model,
                            session=current.session, timeout_s=current.timeout_s)
        store.save_provider(updated.base_url, key, body.model, body.retry, models)
        state.llm.config = updated  # type: ignore[misc]
        state.llm = ChatClient(updated, recorder=state._record_model_call)
        state.a3retry = body.retry
        return {**updated.public(), "key_present": True, "key_hint": _key_hint(key),
                "retry": body.retry, "persisted": True,
                "models": [{"id": item["id"], "label": item["label"],
                            "default": item["id"] == body.model} for item in models]}

    @router.post("/provider/test")
    def test_provider(body: TestModelIn, request: Request) -> dict[str, Any]:
        """Test a saved or draft connection without changing it."""
        state, _ = ctx(request)
        import time

        from app.models.client import ChatClient, LLMConfig, LLMError
        from app.models.provider_failure import ProviderFailure

        current = state.llm.config
        base_url = (body.base_url or current.base_url).rstrip("/")
        model = body.model or current.model
        fixed = getattr(state, "a3provider_fixed", False)
        if fixed and (base_url != current.base_url or model != current.model):
            raise HTTPException(status_code=409, detail={"code": "FIXED_PROVIDER", "message": "Test the configured model and endpoint only."})
        key = current.api_key if fixed else (body.api_key or "").strip() or current.api_key
        if not key:
            raise HTTPException(status_code=409, detail={
                "code": "NO_KEY", "message": "没有配置 API key"})
        draft = ChatClient(LLMConfig(base_url=base_url, api_key=key, model=model,
                                     session=current.session, timeout_s=min(current.timeout_s, 20.0)))
        started = time.perf_counter()
        try:
            reply = draft.chat([{"role": "user", "content": body.prompt}], max_tokens=20)
        except Exception as error:  # The provider body and SDK error text are not public.
            failure = (error.failure if isinstance(error, LLMError) else None) or ProviderFailure(
                "PROVIDER_TEST_FAILED", "Could not verify the model provider connection.")
            raise HTTPException(status_code=502, detail=failure.public()) from error
        return {"ok": True, "content": reply["content"].strip()[:120],
                "latency_ms": round((time.perf_counter() - started) * 1000, 1),
                "model": reply.get("model") or model}

    @router.post("/provider/switch")
    def switch_provider(body: ModelSwitchIn, request: Request) -> dict[str, Any]:
        """Compatibility: switch the model and persist it with the current settings."""
        state, store = ctx(request)
        if getattr(state, "a3provider_fixed", False):
            raise HTTPException(status_code=409, detail={"code": "FIXED_PROVIDER", "message": "This deployment fixes the model and endpoint."})
        current = state.llm.config
        model = body.model or current.model
        base_url = (body.base_url or current.base_url).rstrip("/")
        key = body.api_key or current.api_key
        saved = store.provider_settings() or {"models": [], "retry": "default"}
        models = [{"id": item.get("id") or item["model_id"],
                   "label": item.get("label") or item.get("model_id") or item["id"]}
                  for item in saved["models"]]
        existing = next((item for item in models if item["id"] == model), None)
        models = [item for item in models if item["id"] != model]
        models.insert(0, {"id": model, "label": existing["label"] if existing else model})
        store.save_provider(base_url, key, model, saved["retry"], models)
        from app.models.client import ChatClient, LLMConfig

        updated = LLMConfig(base_url=base_url, api_key=key, model=model,
                            session=current.session, timeout_s=current.timeout_s)
        state.llm.config = updated  # type: ignore[misc]
        state.llm = ChatClient(updated, recorder=state._record_model_call)
        return state.llm.config.public()

    @router.post("/knowledge/ingest")
    def ingest(body: IngestIn, request: Request) -> dict[str, Any]:
        _, store = ctx(request)
        try:
            return knowledge.ingest(store, body.project_id, body.collection, store.resolve_data_path(body.path))
        except (OSError, ValueError) as error:
            raise HTTPException(status_code=422, detail=str(error)) from error

    @router.get("/grants")
    def list_grants(project_id: str, request: Request) -> list[dict[str, Any]]:
        _, store = ctx(request)
        return store.list_grants(project_id)

    @router.delete("/grants/{grant_id}")
    def delete_grant(grant_id: str, request: Request) -> dict[str, Any]:
        _, store = ctx(request)
        store.delete_grant(grant_id)
        return {"deleted": grant_id}

    @router.get("/usage")
    def usage(project_id: str, request: Request) -> dict[str, Any]:
        """What the model cost: counts, tokens, latency percentiles, failures."""
        state, _ = ctx(request)
        calls = state.database.list_model_calls(project_id)
        latencies = sorted(call["latency_ms"] for call in calls if call.get("latency_ms"))
        by_kind: dict[str, dict[str, Any]] = {}
        for call in calls:
            kind = call.get("kind") or "chat"
            bucket = by_kind.setdefault(kind, {"calls": 0, "prompt": 0, "completion": 0,
                                               "errors": 0, "cost": 0.0})
            bucket["calls"] += 1
            bucket["prompt"] += call.get("prompt_tokens") or 0
            bucket["completion"] += call.get("completion_tokens") or 0
            bucket["errors"] += 0 if call.get("ok") else 1
            bucket["cost"] += call.get("cost_usd") or 0.0

        def percentile(values: list[float], fraction: float) -> float | None:
            if not values:
                return None
            index = min(len(values) - 1, int(round(fraction * (len(values) - 1))))
            return round(values[index], 1)

        return {
            "calls": len(calls),
            "prompt_tokens": sum(call.get("prompt_tokens") or 0 for call in calls),
            "completion_tokens": sum(call.get("completion_tokens") or 0 for call in calls),
            "errors": sum(1 for call in calls if not call.get("ok")),
            "cost": round(sum(call.get("cost_usd") or 0 for call in calls), 6),
            "latency_p50_ms": percentile(latencies, 0.5),
            "latency_p95_ms": percentile(latencies, 0.95),
            "by_kind": by_kind,
            "recent": calls[-10:],
            "last_prompt_tokens": next((call.get("prompt_tokens") for call in reversed(calls)
                                        if call.get("prompt_tokens")), None),
            "context_budget": int(__import__("os").environ.get("WEBVSP_CONTEXT_TOKENS", "60000")),
        }

    @router.get("/verifier")
    def verifier_state(project_id: str, request: Request) -> dict[str, Any]:
        state, store = ctx(request)
        from app.agent3 import verifier

        report = verifier.verify_project(state, project_id)
        verifier.save(store, report)
        return report.model_dump(mode="json")

    @router.post("/report")
    def build_report(project_id: str, request: Request) -> dict[str, Any]:
        state, store = ctx(request)
        from app.agent3.langchain_engine import LangChainRuntime
        from app.agent3.models import ToolCall
        from app.agent3.tools_impl import build_registry

        runtime = LangChainRuntime(state, store)
        runtime.registry = build_registry(runtime, project_id)

        result = runtime.registry.execute(ToolCall(name="report.build", arguments={}), "")
        if not result.ok:
            raise HTTPException(status_code=422, detail=result.error or "report failed")
        return result.data

    def _uploads_dir(state: Any) -> Path:
        path = state.settings.home / "uploads"
        path.mkdir(parents=True, exist_ok=True)
        return path

    def _upload_target(state: Any, project_id: str, filename: str) -> Path:
        """Keep the original file name inside a per-upload folder."""
        safe = Path(filename or "upload").name.replace("\x00", "")[-120:] or "upload"
        folder = _uploads_dir(state) / project_id / new_id("up_")
        folder.mkdir(parents=True, exist_ok=True)
        return folder / safe

    @router.post("/knowledge/upload")
    async def upload_knowledge(project_id: str, request: Request,
                               file: UploadFile = File(...),
                               collection: str = "default") -> dict[str, Any]:
        state, store = ctx(request)
        suffix = Path(file.filename or "").suffix.lower()
        if suffix not in (".pdf", ".md", ".markdown", ".txt", ".rst", ".csv"):
            raise HTTPException(status_code=415, detail={
                "code": "UNSUPPORTED_TYPE", "message": "知识库支持 PDF、Markdown 或 TXT"})
        target = _upload_target(state, project_id, file.filename or f"upload{suffix}")
        target.write_bytes(await file.read())
        try:
            result = knowledge.ingest(store, project_id, collection, target)
        except ValueError as error:
            target.unlink(missing_ok=True)
            raise HTTPException(status_code=422, detail={"code": "INGEST_FAILED",
                                                         "message": str(error)[:300]})
        return result

    @router.post("/skills/upload")
    async def upload_skill(project_id: str, request: Request,
                           file: UploadFile = File(...)) -> dict[str, Any]:
        state, store = ctx(request)
        if Path(file.filename or "").suffix.lower() != ".zip":
            raise HTTPException(status_code=415, detail={
                "code": "UNSUPPORTED_TYPE", "message": "Skill 需要上传 zip 包"})
        work = Path(tempfile.mkdtemp(prefix="skill-upload-"))
        archive = work / "skill.zip"
        archive.write_bytes(await file.read())
        target = work / "package"
        target.mkdir()
        permanent = _uploads_dir(state) / project_id / new_id("skill_")
        try:
            with zipfile.ZipFile(archive) as bundle:
                for info in bundle.infolist():
                    name = Path(info.filename)
                    if name.is_absolute() or ".." in name.parts:
                        raise ValueError("zip 包含越界路径")
                    if (info.external_attr >> 16) & 0o170000 == 0o120000:
                        raise ValueError("zip 不能包含符号链接")
                bundle.extractall(target)
            roots = [item for item in target.iterdir() if item.is_dir()]
            package = roots[0] if len(roots) == 1 and len(list(target.iterdir())) == 1 else target
            if not (package / "SKILL.md").is_file():
                raise ValueError("zip 根目录需要 SKILL.md")
            permanent.mkdir(parents=True, exist_ok=True)
            shutil.copytree(package, permanent, dirs_exist_ok=True)
            result = skills.install(store, project_id, permanent)
        except (ValueError, zipfile.BadZipFile) as error:
            shutil.rmtree(work, ignore_errors=True)
            shutil.rmtree(permanent, ignore_errors=True)
            raise HTTPException(status_code=422, detail={"code": "SKILL_INVALID",
                                                         "message": str(error)[:300]})
        shutil.rmtree(work, ignore_errors=True)
        result["path"] = str(permanent)
        return result

    @router.post("/assets/upload")
    async def upload_asset(project_id: str, request: Request,
                           file: UploadFile = File(...)) -> dict[str, Any]:
        state, store = ctx(request)
        suffix = Path(file.filename or "").suffix.lower()
        if suffix not in (".vsp3", ".adb"):
            raise HTTPException(status_code=415, detail={
                "code": "UNSUPPORTED_TYPE", "message": "几何资产支持 .vsp3 或 .adb"})
        target = _upload_target(state, project_id, file.filename or f"asset{suffix}")
        target.write_bytes(await file.read())
        asset_id = new_id("as_")
        with store._connect() as connection:
            connection.execute(
                "INSERT INTO a3_assets (id, project_id, name, revision, parent_revision,"
                " artifact_id, sha256, units, created_at) VALUES (?, ?, ?, 1, NULL, ?, NULL, 'm', datetime('now'))",
                (asset_id, project_id, file.filename or target.name, str(target)))
        return {"id": asset_id, "name": file.filename, "path": str(target), "revision": 1}

    @router.post("/threads/{thread_id}/attachments")
    async def attach_file(thread_id: str, request: Request,
                          file: UploadFile = File(...)) -> dict[str, Any]:
        state, store = ctx(request)
        thread = store.get_thread(thread_id)
        if thread is None:
            raise HTTPException(status_code=404, detail="thread not found")
        from app.agent3.media import ingest_thread_attachment, build_attachment_content_blocks, AttachmentError
        data = await file.read(20 * 1024 * 1024 + 1)
        try:
            descriptor = ingest_thread_attachment(state, store, thread_id, file.filename or "attachment", data, file.content_type)
            if descriptor["kind"] == "document":
                blocks = build_attachment_content_blocks(store, thread_id, [descriptor["attachment_id"]])
                descriptor["text"] = "\n\n".join(block.get("text", "") for block in blocks if block.get("type") == "text")
            return descriptor
        except AttachmentError as error:
            raise HTTPException(status_code=error.status_code, detail=error.as_detail()) from error

    @router.get("/knowledge/embedder")
    def embedder_info(request: Request) -> dict[str, Any]:
        _, store = ctx(request)
        from app.agent3.embeddings import current

        active = current()
        return {"provider": active.name, "dim": active.dim,
                "vectors": store.vec_enabled, "rebuilt": store.vec_rebuilt}

    @router.post("/knowledge/reindex")
    def reindex(request: Request, project_id: str | None = None) -> dict[str, Any]:
        _, store = ctx(request)
        try:
            return knowledge.reindex(store, project_id)
        except ValueError as error:
            raise HTTPException(status_code=502, detail=str(error)) from error

    @router.post("/knowledge/remove")
    def remove_source(source_id: str, request: Request) -> dict[str, Any]:
        _, store = ctx(request)
        knowledge.remove(store, source_id)
        return {"source_id": source_id, "status": knowledge.source_status(store, source_id)}

    @router.get("/knowledge/sources")
    def list_sources(project_id: str, request: Request,
                     include_reference: bool = False) -> list[dict[str, Any]]:
        _, store = ctx(request)
        with store._connect() as connection:
            if include_reference:
                rows = connection.execute(
                    "SELECT id, collection, project_id, path, status, generation, created_at"
                    " FROM a3_knowledge_sources WHERE project_id IN (?, ?) ORDER BY created_at DESC",
                    (project_id, knowledge.REFERENCE_PROJECT)).fetchall()
            else:
                rows = connection.execute(
                    "SELECT id, collection, project_id, path, status, generation, created_at"
                    " FROM a3_knowledge_sources WHERE project_id = ? ORDER BY created_at DESC",
                    (project_id,)).fetchall()
        return [dict(row) for row in rows]

    @router.post("/knowledge/search")
    def search(body: SearchIn, request: Request) -> dict[str, Any]:
        _, store = ctx(request)
        chunks = knowledge.search(store, body.project_id, body.query, body.limit)
        return {"results": [chunk.model_dump(mode="json") for chunk in chunks],
                "citations": [knowledge.cite(chunk).model_dump(mode="json") for chunk in chunks]}

    @router.post("/skills/install")
    def install_skill(body: SkillInstallIn, request: Request) -> dict[str, Any]:
        _, store = ctx(request)
        try:
            return skills.install(store, body.project_id, store.resolve_data_path(body.path), body.enable)
        except (OSError, ValueError) as error:
            raise HTTPException(status_code=422, detail=str(error)) from error

    @router.post("/skills/trial")
    def trial_skill(body: SkillActionIn, request: Request) -> dict[str, Any]:
        _, store = ctx(request)
        try:
            return skills.trial(store, body.project_id, body.name)
        except ValueError as error:
            raise HTTPException(status_code=409, detail=str(error)) from error

    @router.post("/skills/diff")
    def diff_skill(body: SkillActionIn, request: Request) -> dict[str, Any]:
        _, store = ctx(request)
        try:
            return skills.diff(store, body.project_id, body.name)
        except ValueError as error:
            raise HTTPException(status_code=404, detail=str(error)) from error

    @router.post("/skills/enable")
    def enable_skill(body: SkillActionIn, request: Request) -> dict[str, Any]:
        _, store = ctx(request)
        try:
            return skills.enable(store, body.project_id, body.name)
        except ValueError as error:
            raise HTTPException(status_code=409, detail=str(error)) from error

    @router.post("/skills/revoke")
    def revoke_skill(body: SkillActionIn, request: Request) -> dict[str, Any]:
        _, store = ctx(request)
        return skills.revoke(store, body.project_id, body.name)

    @router.get("/skills")
    def list_skills(project_id: str, request: Request) -> list[dict[str, Any]]:
        _, store = ctx(request)
        return skills.list_skills(store, project_id)

    @router.post("/assets")
    def add_asset(body: AssetIn, request: Request) -> dict[str, Any]:
        _, store = ctx(request)
        from app.agent3.models import new_id

        asset_id = new_id("as_")
        with store._connect() as connection:
            connection.execute(
                "INSERT INTO a3_assets (id, project_id, name, revision, parent_revision, artifact_id, sha256, units, created_at)"
                " VALUES (?, ?, ?, ?, ?, ?, NULL, ?, datetime('now'))",
                (asset_id, body.project_id, body.name, body.revision, body.parent_revision,
                 body.artifact_id, body.units),
            )
        return {"id": asset_id, "name": body.name, "revision": body.revision}

    @router.post("/assets/from-project")
    def asset_from_project(body: AssetFromProjectIn, request: Request) -> dict[str, Any]:
        """Register the project's latest exported geometry as a versioned asset."""
        state, store = ctx(request)
        project = state.database.get_project(body.project_id)
        if project is None:
            raise HTTPException(status_code=404, detail="project not found")
        geometry = state._latest_geometry(body.project_id)
        if geometry is None:
            raise HTTPException(status_code=409, detail={
                "code": "NO_GEOMETRY", "message": "这个项目还没有导出过几何"})
        from app.agent3.models import new_id

        existing = 0
        with store._connect() as connection:
            row = connection.execute(
                "SELECT MAX(revision) AS r FROM a3_assets WHERE project_id = ? AND name = ?",
                (body.project_id, body.name or project.name)).fetchone()
            existing = int(row["r"] or 0)
        asset_id = new_id("as_")
        revision = existing + 1
        with store._connect() as connection:
            connection.execute(
                "INSERT INTO a3_assets (id, project_id, name, revision, parent_revision,"
                " artifact_id, sha256, units, created_at) VALUES (?, ?, ?, ?, ?, ?, NULL, 'm', datetime('now'))",
                (asset_id, body.project_id, body.name or project.name, revision,
                 existing or None, geometry["id"]),
            )
        return {"id": asset_id, "name": body.name or project.name, "revision": revision,
                "artifact_id": geometry["id"]}

    @router.get("/assets")
    def list_assets(project_id: str, request: Request) -> list[dict[str, Any]]:
        _, store = ctx(request)
        with store._connect() as connection:
            rows = connection.execute("SELECT * FROM a3_assets WHERE project_id = ? ORDER BY created_at DESC",
                                      (project_id,)).fetchall()
        return [dict(row) for row in rows]

    @router.post("/memory")
    def propose_memory(body: MemoryIn, request: Request) -> dict[str, Any]:
        _, store = ctx(request)
        item = MemoryItem(project_id=body.project_id, kind=body.kind, text=body.text)  # type: ignore[arg-type]
        return store.save_memory(item).model_dump(mode="json")

    @router.get("/memory")
    def list_memory(project_id: str, request: Request, status: str | None = None) -> list[dict[str, Any]]:
        _, store = ctx(request)
        return [item.model_dump(mode="json") for item in store.list_memory(project_id, status)]

    @router.post("/memory/{item_id}/forget")
    def forget_memory(item_id: str, request: Request) -> dict[str, Any]:
        _, store = ctx(request)
        store.set_memory_status(item_id, "forgotten")
        return {"ok": True, "status": "forgotten"}

    @router.post("/memory/{item_id}/decide")
    def decide_memory(item_id: str, body: ApprovalIn, request: Request) -> dict[str, Any]:
        _, store = ctx(request)
        store.set_memory_status(item_id, "approved" if body.approved else "rejected")
        return {"ok": True, "status": "approved" if body.approved else "rejected"}

    return router
