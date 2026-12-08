from __future__ import annotations

from fastapi import Request

from app.agent3.runs import RunService
from app.api.deps import agent_state


def ctx(request: Request):
    state = agent_state(request)
    return state, state.a3store


def service(request: Request) -> RunService:
    return agent_state(request).a3runs
