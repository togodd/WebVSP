"""Agent permissions endpoints."""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException, Request

from app.agent3.routes.context import ctx
from app.agent3.routes.schemas import PermissionPolicyIn, SafeSettingsRoute


def build_router() -> APIRouter:
    router = APIRouter(route_class=SafeSettingsRoute)

    @router.get("/grants")
    def list_grants(project_id: str, request: Request) -> list[dict[str, Any]]:
        _, store = ctx(request)
        return store.list_grants(project_id)

    @router.delete("/grants/{grant_id}")
    def delete_grant(
        grant_id: str, request: Request, project_id: str | None = None
    ) -> dict[str, Any]:
        _, store = ctx(request)
        if project_id is not None:
            with store._connect() as connection:
                row = connection.execute(
                    "SELECT project_id FROM a3_grants WHERE id = ?", (grant_id,)
                ).fetchone()
            if row is None or row["project_id"] != project_id:
                raise HTTPException(status_code=404, detail="grant not found in project")
        store.delete_grant(grant_id)
        return {"deleted": grant_id}

    def permission_payload(store, project_id):
        from app.agent3.permissions import DEFAULT_POLICY, DOMAINS

        policy = store.get_permission_policy(project_id)
        return {"project_id": project_id, **{domain: policy[domain] for domain in DEFAULT_POLICY},
                "domains": DOMAINS, "grants_count": len(store.list_grants(project_id))}

    @router.get("/permissions")
    def permissions(project_id: str, request: Request) -> dict[str, Any]:
        _, store = ctx(request)
        return permission_payload(store, project_id)

    @router.put("/permissions")
    def save_permissions(body: PermissionPolicyIn, request: Request) -> dict[str, Any]:
        _, store = ctx(request)
        store.save_permission_policy(body.project_id, body.model_dump(exclude={"project_id"}))
        return permission_payload(store, body.project_id)

    @router.post("/permissions/reset")
    def reset_permissions(project_id: str, request: Request, clear_grants: bool = False) -> dict[str, Any]:
        _, store = ctx(request)
        store.save_permission_policy(project_id, {}, clear_grants=clear_grants)
        return permission_payload(store, project_id)

    return router
