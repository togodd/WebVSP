"""Projects endpoints."""

from __future__ import annotations
import json
from typing import Any
from fastapi import HTTPException, Request, WebSocket
from app.domain.schemas import (
    Project,
)
from app.tasks.runner import new_id

from app.api.schemas import CreateProject
from app.bootstrap import AppState
from fastapi import APIRouter


def build_router() -> APIRouter:
    router = APIRouter()

    def agent(request: Request | WebSocket) -> AppState:
        return request.app.state.agent

    @router.post("/api/projects", response_model=Project)
    def create_project(body: CreateProject, request: Request) -> Project:
        current = agent(request)
        project = Project(id=new_id(), name=body.name, description=body.description)
        current.database.save_project(project)
        current.database.add_event(project.id, "requirements", "project", "项目已创建")
        return project

    @router.get("/api/projects", response_model=list[Project])
    def list_projects(request: Request) -> list[Project]:
        return agent(request).database.list_projects()

    @router.get("/api/projects/{project_id}")
    def get_project(project_id: str, request: Request) -> dict[str, Any]:
        current = agent(request)
        project = current.database.get_project(project_id)
        if project is None:
            raise HTTPException(status_code=404, detail="project not found")
        approval = current.database.pending_approval(project_id)
        return {
            "project": project,
            "requirements": current.database.get_requirements(project_id),
            "concepts": [
                concept.model_dump(mode="json")
                for concept in current.database.list_concepts(project_id)
            ],
            "sizing": current.database.get_sizing(project_id),
            "performance": next(
                (
                    json.loads(
                        current.artifacts.read_bytes(artifact.content_hash).decode(
                            "utf-8"
                        )
                    )
                    for artifact in reversed(
                        current.database.list_artifacts(project_id)
                    )
                    if artifact.type == "performance"
                ),
                None,
            ),
            "comparison": next(
                (
                    json.loads(
                        current.artifacts.read_bytes(artifact.content_hash).decode(
                            "utf-8"
                        )
                    )
                    for artifact in reversed(
                        current.database.list_artifacts(project_id)
                    )
                    if artifact.type == "concept_comparison"
                ),
                None,
            ),
            "geometry": next(
                (
                    artifact.model_dump(mode="json")
                    for artifact in reversed(
                        current.database.list_artifacts(project_id)
                    )
                    if artifact.type == "geometry_vsp3"
                ),
                None,
            ),
            "assumptions": current.database.list_assumptions(project_id),
            "constraints": current.database.list_constraints(project_id),
            "tasks": [
                task.model_dump(mode="json")
                for task in current.database.list_tasks(project_id)
            ],
            "revisions": [
                revision.model_dump(mode="json")
                for revision in current.database.list_revisions(project_id)
            ],
            "pending_approval": approval.model_dump(mode="json") if approval else None,
            "events": current.database.list_events(project_id, limit=50),
            "tool_executions": current.database.list_tool_executions(project_id),
            "constraints_summary": current.constraint_summary(project_id),
        }

    @router.get("/api/projects/{project_id}/sizing")
    def get_sizing(project_id: str, request: Request) -> dict[str, Any]:
        current = agent(request)
        sizing = current.database.get_sizing(project_id)
        if sizing is None:
            raise HTTPException(status_code=404, detail="no sizing result yet")
        return sizing

    @router.get("/api/projects/{project_id}/constraints")
    def project_constraints(project_id: str, request: Request) -> dict[str, Any]:
        """Every constraint the design has produced, with its source and the gate."""
        current = agent(request)
        project = current.database.get_project(project_id)
        if project is None:
            raise HTTPException(status_code=404, detail="project not found")
        return current.constraint_summary(project_id)

    @router.get("/api/projects/{project_id}/tool-executions")
    def list_tool_executions(project_id: str, request: Request) -> list[dict[str, Any]]:
        return agent(request).database.list_tool_executions(project_id)

    return router
