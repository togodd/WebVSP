"""Live browser model open and identity-verification operations."""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, ValidationError

from app.agent3.models import ToolResult
from app.agent3.tools import ToolError
from app.compute.host import Cancelled, HostError

from .common import _ROUTE_ERRORS, ScopeError, _bind_model, _result
from .live_contracts import BrowserGeometryRead, BrowserModel, ModelOpen


class LiveInspectionTools:
    def call_browser(
        self, api: str, args: dict[str, Any], shape: type[BaseModel]
    ) -> Any:
        def reject(code: str) -> None:
            raise ScopeError(
                code,
                "The scoped browser read failed.",
                _ROUTE_ERRORS[code],
                retryable=code in {"HOST_OFFLINE", "HOST_TIMEOUT"},
            )

        try:
            value = self.browser_call(api, args)
        except Cancelled:
            raise
        except Exception as error:
            prefix = str(error).partition(":")[0]
            code = getattr(error, "code", None)
            if not code and isinstance(error, ToolError):
                code = (error.data or {}).get("code")
            code = code or prefix
            if isinstance(code, str) and code in _ROUTE_ERRORS:
                reject(code)
            if isinstance(error, HostError):
                reject("HOST_OFFLINE")
            reject("ENGINE_ERROR")
        if isinstance(value, dict) and value.get("ok") is False:
            code = value.get("code")
            if (
                api == "engineering_geometry_inspect_v1"
                and code == "BROWSER_TOOL_FAILED"
                and value.get("message") == "Unknown engineering operation"
            ):
                reject("UNSUPPORTED_BRIDGE")
            reject(
                code
                if isinstance(code, str) and code in _ROUTE_ERRORS
                else "ENGINE_ERROR"
            )
        try:
            return shape.model_validate(value)
        except ValidationError as error:
            raise ScopeError(
                "INVALID_HOST_RESPONSE",
                "The browser returned an invalid engineering read.",
                "Check the connected browser's engineering adapter version.",
            ) from error

    def current_model(
        self, model_ref: str | None = None, *, include_sets: bool = False, include_links: bool = False
    ) -> tuple[BrowserModel, str]:
        model: BrowserModel = self.call_browser(
            "engineering_model_inspect", {"include_sets": include_sets, **({"include_links": True} if include_links else {})}, BrowserModel
        )
        ref = _bind_model(self.project_id, model.identity)
        ids = {geometry.id for geometry in model.geometries}
        if (
            model.context.sessionId != model.identity.sessionId
            or len(ids) != len(model.geometries)
            or not set(model.selectedGeometryIds) <= ids
        ):
            raise ScopeError(
                "INVALID_HOST_RESPONSE",
                "The browser returned inconsistent model identity or geometry IDs.",
                "Read the current browser model again.",
            )
        if model_ref is not None and model_ref != ref:
            raise ScopeError(
                "STALE_MODEL",
                "The reference is not for this project's current browser model.",
                _ROUTE_ERRORS["STALE_MODEL"],
            )
        return model, ref

    def inspect_live(self, geometry=None, parameter_names=None, version=None):
        model, ref = self.current_model(include_sets=True, include_links=True)
        token = f"{ref}:{model.context.engineRevision}"
        if version and version != token:
            raise ToolError("The requested model version is stale.", code="STALE_MODEL")
        result = model.model_dump(exclude_none=True)
        result.update(version=token, geometry_count=len(model.geometries),
                      units="Native model units. Verify length convention before conversion.")
        if model.adv_link_names is not None:
            result['adv_link_count'] = len(model.adv_link_names)
        if geometry:
            matches = [g for g in model.geometries if geometry in (g.id, g.name)]
            if len(matches) != 1:
                raise ToolError("Select one geometry by unique name or ID.", code="INVALID_ARGUMENT")
            row = self.call_browser('engineering_geometry_inspect', {
                'identity': model.identity.model_dump(), 'geometry_id': matches[0].id,
                'include': ['parameters'], 'parameter_names': parameter_names or [],
            }, BrowserGeometryRead)
            if row.identity != model.identity or row.context != model.context or row.geometry.id != matches[0].id:
                raise ToolError("Geometry changed during read.", code="STALE_MODEL")
            result['detail'] = row.model_dump(exclude_none=True)
        after, _ = self.current_model(ref)
        if after.context != model.context:
            raise ToolError("Model changed during read.", code="STALE_MODEL")
        return ToolResult(call_id="", ok=True, summary="Native live model read", data=result)

    def open_model(self, args: ModelOpen) -> ToolResult:
        if not str(args.path).lower().endswith(".vsp3"):
            raise ScopeError(
                "INVALID_ARGUMENT",
                "Only .vsp3 files can be opened.",
                "Pass a .vsp3 path from fs_read(path='/work').",
            )
        reply = self.browser_call("engineering_model_open", {"path": args.path})
        if isinstance(reply, dict) and reply.get("ok") is False:
            code = reply.get("code")
            unknown = reply.get("effect_state") != "no_change"
            raise ScopeError(
                "OUTCOME_UNKNOWN"
                if unknown
                else code
                if isinstance(code, str)
                else "OPEN_FAILED",
                str(reply.get("message") or "The model could not be opened.")[:400],
                "Inspect the original tab before considering another open."
                if unknown
                else "List /work with fs_read and use an existing .vsp3 path.",
                effect="unknown" if unknown else "no_change",
            )
        try:
            model, ref = self.current_model()
        except Cancelled:
            raise
        except ScopeError as error:
            raise ScopeError(
                "OUTCOME_UNKNOWN",
                "The browser completed the open but the replacement model could not be verified.",
                "Inspect the original tab before considering another open.",
                effect="unknown",
            ) from error
        return _result(
            f"Opened {args.path}",
            {
                "model_ref": ref,
                "file_name": model.fileName,
                "geometry_count": len(model.geometries),
                "next": "Use run_python(snapshot_ref='live', ...) or vsp_render(snapshot_ref='live') to inspect this live model.",
            },
        )
