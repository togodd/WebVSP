"""HTTP surface for Agent 3.0: threads, event stream, approvals and resources."""
from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any, AsyncIterator

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from app.agent3 import knowledge, skills
from app.agent3.models import MemoryItem, ToolCall
from app.agent3.runs import RunService



class ThreadCreate(BaseModel):
    project_id: str = Field(min_length=1)
    title: str = "新会话"


class TurnIn(BaseModel):
    text: str = Field(min_length=1)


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
        thread = store.get_thread(thread_id)
        if thread is None:
            raise HTTPException(status_code=404, detail="thread not found")
        if thread.status == "running":
            raise HTTPException(status_code=409, detail={
                "code": "THREAD_RUNNING", "message": "会话正在运行；先停止再删除"})
        store.delete_thread(thread_id)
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
        thread = store.get_thread(thread_id)
        if thread is None:
            raise HTTPException(status_code=404, detail="thread not found")
        if thread.status == "running":
            raise HTTPException(status_code=409, detail={
                "code": "RUN_IN_PROGRESS", "message": "这一轮还没结束；可以先停止或等待"})
        run = store.create_run(thread_id)
        store.append_event(thread_id, "run_state", {"status": "queued"}, run.id)
        store.append_event(thread_id, "user_message", {"text": body.text}, run.id)
        service(request).submit(thread_id, run.id)
        return {"run": run.model_dump(mode="json"), "thread_id": thread_id, "status": "queued"}

    @router.get("/runs/{run_id}")
    def get_run(run_id: str, request: Request) -> dict[str, Any]:
        _, store = ctx(request)
        run = store.get_run(run_id)
        if run is None:
            raise HTTPException(status_code=404, detail="run not found")
        return run.model_dump(mode="json")

    @router.post("/threads/{thread_id}/resume", status_code=202)
    def resume_thread(thread_id: str, request: Request) -> dict[str, Any]:
        """Continue a paused thread: a new run over the existing event history."""
        _, store = ctx(request)
        thread = store.get_thread(thread_id)
        if thread is None:
            raise HTTPException(status_code=404, detail="thread not found")
        if thread.status not in ("paused", "failed", "idle"):
            raise HTTPException(status_code=409, detail={
                "code": "NOT_PAUSED", "message": f"线程状态是 {thread.status}，不需要继续"})
        run = store.create_run(thread_id)
        store.append_event(thread_id, "run_state", {"status": "resumed"}, run.id)
        service(request).submit(thread_id, run.id)
        return {"run": run.model_dump(mode="json"), "thread_id": thread_id, "status": "resumed"}

    @router.post("/threads/{thread_id}/stop")
    def stop_thread(thread_id: str, request: Request) -> dict[str, Any]:
        """Abort the in-flight model call and stop taking new steps."""
        state, store = ctx(request)
        thread = store.get_thread(thread_id)
        if thread is None:
            raise HTTPException(status_code=404, detail="thread not found")
        tokens = getattr(state, "a3cancel", None)
        if tokens is None:
            tokens = {}
            state.a3cancel = tokens
        cancelled = []
        from app.agent3.langchain_engine import cancel_run

        for run in store.list_runs_by_status("running"):
            if run.thread_id == thread_id:
                tokens.setdefault(run.id, __import__("threading").Event()).set()
                cancel_run(state, run.id)  # closes the in-flight HTTP stream
                cancelled.append(run.id)
        # The worker aborts the in-flight model request and marks the run itself;
        # this only reports what was signalled.
        state.a3store.set_thread_status(thread_id, "paused")
        store.append_event(thread_id, "run_state", {"status": "stopping", "runs": cancelled})
        return {"thread_id": thread_id, "status": "stopping", "cancelled": cancelled}

    @router.post("/approvals/{approval_id}")
    def decide(approval_id: str, body: ApprovalIn, request: Request) -> dict[str, Any]:
        state, store = ctx(request)
        approval = store.get_approval(approval_id)
        if approval is None:
            raise HTTPException(status_code=404, detail="approval not found")
        runtime = service(request).runtime_factory(approval.thread_id)
        if not runtime.resume(approval, body.approved):
            raise HTTPException(status_code=409, detail={
                "code": "APPROVAL_ALREADY_DECIDED",
                "message": "这个批准已经用过；不会再次执行工具",
            })
        grant = None
        if body.approved and body.scope in ("thread", "project"):
            project_id = approval.project_id or (
                store.get_thread(approval.thread_id).project_id if store.get_thread(approval.thread_id) else "")
            grant = store.add_grant(project_id, approval.thread_id,
                                    approval.call.name, body.scope)
        return {"approval": store.get_approval(approval_id).model_dump(mode="json"),
                "status": "resumed", "grant": grant}

    # ------------------------------------------------------------- resources

    @router.get("/provider")
    def provider(request: Request) -> dict[str, Any]:
        """Current model configuration. The key itself is never returned."""
        state, _ = ctx(request)
        info = state.llm.config.public()
        info["key_present"] = bool(state.llm.config.api_key)
        return info

    @router.post("/provider/test")
    def test_provider(body: TestModelIn, request: Request) -> dict[str, Any]:
        state, _ = ctx(request)
        if not state.llm.config.configured:
            raise HTTPException(status_code=409, detail={
                "code": "NO_KEY", "message": "没有配置 API key"})
        import time

        started = time.perf_counter()
        try:
            reply = state.llm.chat([{"role": "user", "content": body.prompt}], max_tokens=20)
        except Exception as error:  # noqa: BLE001 - reported to the caller
            raise HTTPException(status_code=502, detail=str(error)) from error
        return {"ok": True, "content": reply["content"].strip()[:120],
                "latency_ms": round((time.perf_counter() - started) * 1000, 1),
                "model": reply.get("model")}

    @router.post("/provider/switch")
    def switch_provider(body: ModelSwitchIn, request: Request) -> dict[str, Any]:
        """Change the model for this process (env stays the source of truth on restart)."""
        state, _ = ctx(request)
        current = state.llm.config
        from app.models.client import ChatClient, LLMConfig

        updated = LLMConfig(
            base_url=(body.base_url or current.base_url).rstrip("/"),
            api_key=body.api_key or current.api_key,
            model=body.model or current.model,
            session=current.session,
            timeout_s=current.timeout_s,
        )
        state.llm.config = updated  # type: ignore[misc]
        state.llm = ChatClient(updated, recorder=state._record_model_call)
        return state.llm.config.public()

    @router.post("/knowledge/ingest")
    def ingest(body: IngestIn, request: Request) -> dict[str, Any]:
        _, store = ctx(request)
        try:
            return knowledge.ingest(store, body.project_id, body.collection, Path(body.path))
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
        }

    @router.get("/verifier")
    def verifier_state(project_id: str, request: Request) -> dict[str, Any]:
        state, store = ctx(request)
        from app.agent3 import verifier

        report = verifier.latest(store, project_id) or verifier.verify_project(state, project_id)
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
    def list_sources(project_id: str, request: Request) -> list[dict[str, Any]]:
        _, store = ctx(request)
        with store._connect() as connection:
            rows = connection.execute(
                "SELECT id, collection, path, status, generation, created_at"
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
            return skills.install(store, body.project_id, Path(body.path), body.enable)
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
