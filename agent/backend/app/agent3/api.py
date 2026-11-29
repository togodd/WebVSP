"""Compose the Agent HTTP surface from resource-owned routers."""
from fastapi import APIRouter
from app.agent3.routes import threads, provider, resources, reports


def build_router() -> APIRouter:
    router = APIRouter(prefix="/api/agent3")
    for module in (threads, provider, resources, reports):
        router.include_router(module.build_router())
    return router
