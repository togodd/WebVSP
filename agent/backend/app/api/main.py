"""FastAPI application factory."""
from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.agent3.api import build_router as build_agent3_router
from app.api.routers import (
    artifacts,
    blueprints,
    components,
    health,
    host_ws,
    native_export,
    project_bundle,
    projects,
    tasks,
    workspace_files,
)
from app.api.static_frontend import IsolationHeadersMiddleware, mount_static_frontend
from app.bootstrap import AppState
from app.config import Settings, load_env_file, load_settings, static_dir


def create_app(settings: Settings | None = None) -> FastAPI:
    if settings is None:
        # Resolve the data home after agent/.env, matching the other settings that
        # AppState reads from the same file. An explicit Settings still wins.
        load_env_file()
        settings = load_settings()
    state = AppState(settings)

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        app.state.agent = state
        try:
            yield
        finally:
            await asyncio.to_thread(state.close)

    app = FastAPI(title="WebVSP Aircraft Design Agent", version="0.1.0", lifespan=lifespan)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins,
        allow_methods=["*"],
        allow_headers=["*"],
    )
    app.state.agent = state
    app.include_router(build_agent3_router())

    # Register the static component library before broader API routes.
    app.include_router(components.build_router())
    app.include_router(health.build_router())
    app.include_router(host_ws.build_router())
    app.include_router(native_export.build_router())
    app.include_router(project_bundle.build_router())
    app.include_router(projects.build_router())
    app.include_router(workspace_files.build_router())
    app.include_router(artifacts.build_router())
    app.include_router(blueprints.build_router())
    app.include_router(tasks.build_router())

    frontend_dir = static_dir()
    if frontend_dir is not None:
        app.add_middleware(IsolationHeadersMiddleware)
        mount_static_frontend(app, frontend_dir)
    return app
