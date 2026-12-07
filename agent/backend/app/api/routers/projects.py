"""Projects endpoints."""

from __future__ import annotations
import shutil
from typing import Any
from fastapi import APIRouter, HTTPException, Query, Request, WebSocket
from app.agent3.persistence.checkpoints import delete_thread_checkpoints
from app.agent3.store import RunEnqueueConflict
from app.domain.schemas import (
    Project,
    ProjectStatus,
    utcnow,
)
from app.tasks.runner import new_id

from app.api.schemas import CreateProject, UpdateProject
from app.bootstrap import AppState


def build_router() -> APIRouter:
    router = APIRouter()

    def agent(request: Request | WebSocket) -> AppState:
        return request.app.state.agent

    @router.post("/api/projects", response_model=Project)
    def create_project(body: CreateProject, request: Request) -> Project:
        current = agent(request)
        project = Project(
            id=new_id(),
            name=body.name.strip(),
            description=body.description.strip(),
            unit_system=body.unit_system,
        )
        current.database.save_project(project)
        current.database.add_event(project.id, "requirements", "project", "项目已创建")
        return project

    @router.get("/api/projects", response_model=list[Project])
    def list_projects(
        request: Request,
        include_archived: bool = Query(default=True),
    ) -> list[Project]:
        return agent(request).database.list_projects(include_archived=include_archived)

    @router.patch("/api/projects/{project_id}", response_model=Project)
    def update_project(project_id: str, body: UpdateProject, request: Request) -> Project:
        current = agent(request)
        project = current.database.get_project(project_id)
        if project is None:
            raise HTTPException(status_code=404, detail="project not found")
        if body.name is not None:
            cleaned = body.name.strip()
            if not cleaned:
                raise HTTPException(status_code=400, detail="project name cannot be empty")
            project.name = cleaned
        if body.description is not None:
            project.description = body.description.strip()
        if body.status is not None:
            project.status = body.status
        if body.unit_system is not None:
            project.unit_system = body.unit_system
        project.updated_at = utcnow()
        current.database.save_project(project)
        return project

    @router.delete("/api/projects/{project_id}")
    def delete_project(
        project_id: str,
        request: Request,
        permanent: bool = Query(default=False),
    ) -> dict[str, Any]:
        current = agent(request)
        project = current.database.get_project(project_id)
        if project is None:
            raise HTTPException(status_code=404, detail="project not found")
        if not permanent:
            project.status = ProjectStatus.archived
            project.updated_at = utcnow()
            current.database.save_project(project)
            return {"ok": True, "archived": True, "deleted": False, "project": project.model_dump(mode="json")}

        # Acquire non-blocking graph locks for every thread in the project to prevent concurrent runs.
        threads = current.a3store.list_threads(project_id)
        acquired = []
        try:
            for th in threads:
                lock = current.a3service.graph_lock(th.id)
                if not lock.acquire(blocking=False):
                    raise HTTPException(
                        status_code=409,
                        detail={"code": "PROJECT_RUNNING", "message": "项目下仍有活跃会话；请先停止后再删除"},
                    )
                acquired.append(lock)
            try:
                thread_ids = current.a3store.delete_project_data(project_id)
            except RunEnqueueConflict as exc:
                raise HTTPException(
                    status_code=409,
                    detail={"code": exc.code, "message": str(exc)},
                ) from exc
            for tid in thread_ids:
                delete_thread_checkpoints(current.a3checkpointer, tid)
            current.database.delete_project_domain(project_id)
            upload_dir = current.settings.home / "uploads" / project_id
            if upload_dir.is_dir():
                shutil.rmtree(upload_dir, ignore_errors=True)
        finally:
            for lock in acquired:
                lock.release()
        return {"ok": True, "archived": False, "deleted": True, "project_id": project_id}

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
            "performance": current.latest_json_artifact(project_id, "performance"),
            "comparison": current.latest_json_artifact(project_id, "concept_comparison"),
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
