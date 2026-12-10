"""Host Ws endpoints."""

from __future__ import annotations

import asyncio
import json
import re
from typing import Any

from fastapi import APIRouter, HTTPException, Request, WebSocket, WebSocketDisconnect

from app.api.deps import agent_state
from app.api.schemas import HostCall
from app.compute.websocket_host import WebSocketHost


def build_router() -> APIRouter:
    router = APIRouter()

    @router.websocket("/ws/host")
    async def host_socket(websocket: WebSocket) -> None:
        current = agent_state(websocket)
        await websocket.accept()
        loop = asyncio.get_running_loop()
        send_lock = asyncio.Lock()

        async def send(payload: str) -> None:
            async with send_lock:
                await websocket.send_text(payload)

        host = WebSocketHost(send, loop)
        try:
            while True:
                wire = await websocket.receive_text()
                message = json.loads(wire)
                if message.get("type") == "ping":
                    await send(
                        json.dumps({"type": "pong", "ts": message.get("ts")})
                    )
                    continue
                if message.get("type") == "hello":
                    session_id = message.get("session_id")
                    if not isinstance(session_id, str) or not re.fullmatch(
                        r"[0-9a-f-]{36}", session_id
                    ):
                        session_id = None
                    if host.session_id is None:
                        host.session_id = session_id
                        current.hosts.connect(host, session_id)
                    await send(
                        json.dumps({"type": "welcome", "host": "webvsp"})
                    )
                    continue
                host.resolve(
                    message,
                    wire_bytes=len(wire.encode("utf-8"))
                    if host.is_measured_reply(message.get("id"))
                    else None,
                )
        except WebSocketDisconnect:
            pass
        finally:
            host.close()
            current.hosts.disconnect(host)

    @router.post("/api/host/call")
    def host_call(body: HostCall, request: Request) -> dict[str, Any]:
        """Run one API call on the connected page (tools and tests use this)."""
        current = agent_state(request)
        if (
            body.api.startswith(("agent_workspace_", "engineering_"))
            or body.api == "agent_operation_get_receipt"
        ):
            raise HTTPException(
                status_code=403, detail="Scoped tools require an Agent run"
            )
        host = current.hosts.host
        if host is None:
            raise HTTPException(status_code=409, detail="no WebVSP host connected")
        try:
            return {"value": host.call(body.api, body.args)}
        except Exception as error:  # noqa: BLE001 - reported to the caller
            raise HTTPException(status_code=502, detail=str(error)) from error

    @router.post("/api/host/disconnect")
    def host_disconnect(request: Request) -> dict[str, Any]:
        current = agent_state(request)
        current.hosts.disconnect()
        return {"connected": False}

    return router
