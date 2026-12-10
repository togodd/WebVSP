"""Component library, airfoil presets, and user-owned VSP component files."""
from __future__ import annotations

import json
from typing import Any

from fastapi import APIRouter, File, Form, HTTPException, Query, Request, UploadFile
from fastapi.responses import FileResponse

from app.api import component_library as library
from app.api.deps import agent_state, read_upload


def _json_form(value: str | None, field: str, default: Any = None) -> Any:
    if value is None or not value.strip():
        return default
    try:
        return json.loads(value)
    except json.JSONDecodeError as error:
        raise HTTPException(status_code=422, detail=f"{field} must be valid JSON") from error


def build_router() -> APIRouter:
    router = APIRouter()

    @router.get("/api/components/catalog")
    def get_catalog() -> dict[str, Any]:
        try:
            return library.catalog()
        except (ImportError, RuntimeError) as error:
            raise HTTPException(status_code=503, detail=str(error)) from error

    @router.get("/api/components")
    def list_catalog_components(
        domain: str | None = Query(default=None),
        regime: str | None = Query(default=None),
        q: str | None = Query(default=None),
    ) -> dict[str, Any]:
        try:
            return {"components": library.filter_components(domain, regime, q)}
        except (ImportError, RuntimeError) as error:
            raise HTTPException(status_code=503, detail=str(error)) from error

    @router.get("/api/components/airfoils")
    def list_airfoils(
        q: str | None = Query(default=None, max_length=200),
        category: str | None = Query(default=None, max_length=80),
        limit: int | None = Query(default=None, ge=1, le=500),
    ) -> dict[str, Any]:
        try:
            return {"airfoils": library.list_airfoils(q, category, limit)}
        except (ImportError, RuntimeError) as error:
            raise HTTPException(status_code=503, detail=str(error)) from error

    @router.get("/api/components/airfoils/{name}/cst")
    def airfoil_cst(name: str, airfoil_2d: bool = Query(default=False)) -> dict[str, Any]:
        if not library.AIRFOIL_NAME_RE.fullmatch(name) or ".." in name:
            raise HTTPException(status_code=400, detail="Invalid airfoil name")
        try:
            builtin = library.get_builtin_airfoil(name)
            result = builtin if builtin is not None else dict(library.fit_uiuc_airfoil(name))
        except KeyError as error:
            raise HTTPException(status_code=404, detail="Airfoil not found") from error
        except FileNotFoundError as error:
            raise HTTPException(status_code=404, detail="Airfoil not found") from error
        except (ImportError, RuntimeError) as error:
            raise HTTPException(status_code=503, detail=str(error)) from error
        except ValueError as error:
            raise HTTPException(status_code=422, detail=str(error)) from error
        if airfoil_2d:
            coordinates = result.get("preview_xy") or result.get("coordinates")
            result["airfoil_2d"] = library.airfoil_2d_summary(
                result.get("name", name),
                coordinates if isinstance(coordinates, list) else [],
            )
        return result

    @router.get("/api/components/user")
    def list_user_components(request: Request, project_id: str | None = Query(default=None)) -> dict[str, Any]:
        current = agent_state(request)
        try:
            return {
                "components": library.list_user_components(current.settings.home, project_id),
                "project_id": project_id,
            }
        except ValueError as error:
            raise HTTPException(status_code=400, detail=str(error)) from error

    @router.post("/api/components/user", status_code=201)
    async def upload_user_component(
        request: Request,
        file: UploadFile = File(...),
        name: str = Form(...),
        scope: str = Form("global"),
        project_id: str | None = Form(None),
        domain: str = Form(...),
        description: str = Form(""),
        tags: str | None = Form(None),
        geom_count: int | None = Form(None, ge=0),
        source_geom_name: str | None = Form(None),
        params_json: str | None = Form(None),
    ) -> dict[str, Any]:
        current = agent_state(request)
        cleaned_id = (file.filename or "").strip()
        # Upload clients may use either the bare ID or its on-disk .vsp3 name.
        if cleaned_id.casefold().endswith(".vsp3"):
            cleaned_id = cleaned_id[:-5]
        try:
            library.validate_component_id(cleaned_id)
            library.validate_project_id(project_id)
        except ValueError as error:
            raise HTTPException(status_code=400, detail=str(error)) from error
        cleaned_name = name.strip()
        if not cleaned_name or len(cleaned_name) > 200:
            raise HTTPException(status_code=422, detail="name must contain 1..200 characters")
        cleaned_domain = domain.strip()
        if not cleaned_domain or len(cleaned_domain) > 80:
            raise HTTPException(status_code=422, detail="domain must contain 1..80 characters")
        if scope not in {"global", "project"}:
            raise HTTPException(status_code=422, detail="scope must be 'global' or 'project'")
        if scope == "project" and project_id is None:
            raise HTTPException(status_code=422, detail="project_id is required for project scope")
        parsed_tags = _json_form(tags, "tags", [])
        if not isinstance(parsed_tags, list) or any(not isinstance(tag, str) for tag in parsed_tags):
            raise HTTPException(status_code=422, detail="tags must be a JSON array of strings")
        if len(parsed_tags) > 64 or any(len(tag) > 128 for tag in parsed_tags):
            raise HTTPException(status_code=422, detail="tags must contain at most 64 strings of 128 characters")
        params = _json_form(params_json, "params_json", {})
        if not isinstance(params, dict):
            raise HTTPException(status_code=422, detail="params_json must be a JSON object")
        data = await read_upload(
            file,
            library.MAX_KNOWLEDGE_BYTES,
            "Component file exceeds the 25 MiB limit",
        )
        if not data or b"<Vsp_Geometry>" not in data[:512]:
            raise HTTPException(status_code=422, detail="Component must be an OpenVSP .vsp3 geometry file")
        try:
            return library.save_user_component(
                current.settings.home,
                scope=scope,
                project_id=project_id,
                component_id=cleaned_id,
                name=cleaned_name,
                domain=cleaned_domain,
                description=description.strip()[:4000],
                tags=parsed_tags,
                geom_count=geom_count,
                source_geom_name=(source_geom_name or "").strip()[:200] or None,
                params=params,
                data=data,
            )
        except ValueError as error:
            raise HTTPException(status_code=400, detail=str(error)) from error
        except OSError as error:
            raise HTTPException(status_code=500, detail="Could not store component") from error

    @router.get("/api/components/user/{scope}/{component_id}/file")
    def download_user_component(
        scope: str,
        component_id: str,
        request: Request,
        project_id: str | None = Query(default=None),
    ) -> FileResponse:
        current = agent_state(request)
        try:
            path = library.read_user_component(current.settings.home, scope, component_id, project_id)
        except ValueError as error:
            raise HTTPException(status_code=400, detail=str(error)) from error
        except FileNotFoundError as error:
            raise HTTPException(status_code=404, detail="Component not found") from error
        return FileResponse(
            path,
            media_type="application/octet-stream",
            headers={"X-Content-Type-Options": "nosniff", "Cache-Control": "no-store"},
            filename=f"{component_id}.vsp3",
        )

    @router.delete("/api/components/user/{scope}/{component_id}")
    def delete_user_component(
        scope: str,
        component_id: str,
        request: Request,
        project_id: str | None = Query(default=None),
    ) -> dict[str, Any]:
        current = agent_state(request)
        try:
            library.delete_user_component(current.settings.home, scope, component_id, project_id)
        except ValueError as error:
            raise HTTPException(status_code=400, detail=str(error)) from error
        except FileNotFoundError as error:
            raise HTTPException(status_code=404, detail="Component not found") from error
        return {"ok": True, "deleted": component_id}

    return router
