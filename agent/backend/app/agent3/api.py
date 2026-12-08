"""Compose the Agent HTTP surface from resource-owned routers."""
from fastapi import APIRouter

from app.agent3.routes import (
    assets,
    embedder,
    knowledge,
    ledger,
    memory,
    permissions,
    provider,
    reports,
    skills,
    threads,
)


def build_router() -> APIRouter:
    router = APIRouter(prefix="/api/agent3")
    for module in (assets, embedder, knowledge, ledger, memory, permissions, provider, reports, skills, threads):
        router.include_router(module.build_router())
    return router
