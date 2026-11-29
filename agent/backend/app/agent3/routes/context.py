from __future__ import annotations
from fastapi import Request
from app.agent3.runs import RunService


def ctx(request: Request):
    state = request.app.state.agent
    return state, state.a3store


def service(request: Request) -> RunService:
    return request.app.state.agent.a3runs
