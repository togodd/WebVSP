"""Live browser model and geometry inspection operations."""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, ValidationError

from app.agent3.models import ToolResult
from app.agent3.tools import ToolError
from app.compute.host import Cancelled, HostError

from .common import _ROUTE_ERRORS, ScopeError, _bind_model, _result
from .live_contracts import (
    BrowserBatchedGeometryRead,
    BrowserGeometryRead,
    BrowserModel,
    GeometryFilter,
    GeometryInspect,
    ModelInspect,
    ModelOpen,
)
from .live_inspection_format import format_geometry_inspection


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
        self, model_ref: str | None = None, *, include_sets: bool = False
    ) -> tuple[BrowserModel, str]:
        model: BrowserModel = self.call_browser(
            "engineering_model_inspect", {"include_sets": include_sets}, BrowserModel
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

    def open_model(self, args: ModelOpen) -> ToolResult:
        if not str(args.path).lower().endswith(".vsp3"):
            raise ScopeError(
                "INVALID_ARGUMENT",
                "Only .vsp3 files can be opened.",
                "Pass a .vsp3 path from workspace(action='list').",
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
                else "List the workspace and use an existing .vsp3 path.",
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
                "next": "Call vsp_inspect(action=live) if you need the geometry list or selection.",
            },
        )

    def inspect_model(self, args: ModelInspect) -> ToolResult:
        snapshot, ref = self.current_model(include_sets=True)
        current = {
            "session_id": snapshot.identity.sessionId,
            "model_epoch": snapshot.identity.modelEpoch,
            "engine_revision": snapshot.context.engineRevision,
            "geometry_ids": [item.id for item in snapshot.geometries],
        }
        previous = getattr(self, "_last_model_inspection", None)
        self._last_model_inspection = current
        delta = None if previous is None else {
            "previous": previous,
            "current": current,
            "changed": current != previous,
            "added_ids": sorted(set(current["geometry_ids"]) - set(previous["geometry_ids"])),
            "removed_ids": sorted(set(previous["geometry_ids"]) - set(current["geometry_ids"])),
            "scope": "Native model changes since this run's previous inspection, including manual GUI edits; origin is not inferred.",
        }
        filt = args.geometry_filter or GeometryFilter()
        selected = set(snapshot.selectedGeometryIds)
        geoms = [
            item
            for item in snapshot.geometries
            if (filt.geometry_id is None or item.id == filt.geometry_id)
            and (filt.name is None or item.name.casefold() == filt.name.casefold())
            and (filt.type is None or item.type.casefold() == filt.type.casefold())
            and (not filt.selected_only or item.id in selected)
        ]
        end = args.offset + args.limit
        requested_detail = sorted(
            set(args.include or ()) & {"parameters", "sections", "dimensions", "constraints"}
        )
        detail_hint = (
            f"vsp_inspect(action='live') only lists geometries/sets and does not return {requested_detail}. "
            "Call vsp_inspect(action='geometry', geometry_id='<id>', include=['parameters']) "
            "(or freeze with workspace(action='freeze_live') and call vsp_inspect(action='candidate', geometry_ids=[...]))."
            if requested_detail
            else None
        )
        return _result(
            f"{len(geoms)} matching geometries",
            {
                "model_ref": ref,
                "changes_since_last_inspection": delta,
                "file_name": snapshot.fileName,
                "engine_context": snapshot.context.model_dump(),
                "model_ref_scope": "current browser model instance; not a revision or frozen snapshot",
                "geometries": [
                    {
                        "id": item.id,
                        "name": item.name,
                        "type": item.type,
                        "parent_id": item.parentId,
                        "child_ids": item.childIds[:100],
                        "child_count": len(item.childIds),
                        "shown": item.shown,
                        "selected": item.id in selected,
                    }
                    for item in geoms[args.offset : end]
                ],
                "selected_geometry_ids": snapshot.selectedGeometryIds[:100],
                "selected_count": len(selected),
                "geometry_count": len(snapshot.geometries),
                "matching_count": len(geoms),
                **({"sets": [item.model_dump() for item in snapshot.sets]} if snapshot.sets else {}),
                **({"next_action": detail_hint} if detail_hint else {}),
                "next_offset": end if end < len(geoms) else None,
            },
        )

    def read_geometry(
        self, args: GeometryInspect, parameter_refs: list[str] | None = None
    ) -> tuple[BrowserGeometryRead, str | None]:
        if args.model_ref is None:
            _, ref = self.current_model()
            args = args.model_copy(update={"model_ref": ref})
        payload = args.model_dump(exclude_none=True)
        if parameter_refs is not None:
            payload["parameter_refs"] = parameter_refs
        try:
            read: BrowserBatchedGeometryRead = self.call_browser(
                "engineering_geometry_inspect_v1", payload, BrowserBatchedGeometryRead
            )
        except ScopeError as error:
            if error.code != "UNSUPPORTED_BRIDGE":
                raise
            return self.read_geometry_legacy(args, parameter_refs)

        if (
            read.context.sessionId != read.identity.sessionId
            or _bind_model(self.project_id, read.identity) != args.model_ref
        ):
            raise ScopeError(
                "STALE_MODEL",
                "The response did not identify the requested model.",
                _ROUTE_ERRORS["STALE_MODEL"],
            )
        has_selector = args.section is not None or args.section_id is not None
        parameter_ids = [p.id for p in read.parameters or []]
        if (
            read.geometry.id != args.geometry_id
            or (
                read.semantic_summary is not None
                and (
                    read.semantic_summary.type.casefold() != read.geometry.type.casefold()
                    or args.parameter_names is not None
                    or parameter_refs is not None
                )
            )
            or len(parameter_ids) != len(set(parameter_ids))
            or any(
                (getattr(read, field) is not None) != (field in args.include)
                for field in ("sections", "parameters", "dimensions")
            )
            or (read.section_id is not None) != has_selector
            or (args.section_id is not None and args.section_id != read.section_id)
            or (
                parameter_refs is not None
                and not set(parameter_ids) <= set(parameter_refs)
            )
        ):
            raise ScopeError(
                "INVALID_HOST_RESPONSE",
                "Geometry, station, or parameter IDs did not match the request.",
                "Read the target's current geometry and section IDs again.",
            )
        if read.sections is not None and read.section_id is not None:
            stations = [[i if isinstance(i, str) else i.id for i in s.xsecs] for s in read.sections]
            if args.section is not None:
                s, i = args.section.surface_index, args.section.section_index
                valid = stations[s][i] == read.section_id if (s < len(stations) and i < len(stations[s])) else "section_results_truncated" in read.missing
            else:
                valid = any(read.section_id in row for row in stations) or "section_results_truncated" in read.missing
            if not valid:
                raise ScopeError("INVALID_HOST_RESPONSE", "The station does not match the sampled topology.", "Read the target's current geometry and section IDs again.")
        return read, read.section_id

    def read_geometry_legacy(
        self, args: GeometryInspect, parameter_refs: list[str] | None = None
    ) -> tuple[BrowserGeometryRead, str | None]:
        model, _ = self.current_model(args.model_ref)
        if not any(geom.id == args.geometry_id for geom in model.geometries):
            raise ScopeError(
                "GEOMETRY_NOT_FOUND",
                f"Geometry {args.geometry_id} is not in the current model ({len(model.geometries)} geometries now).",
                "Call vsp_inspect(action=live) again: the browser model changed since it was read.",
                current_geometry_count=len(model.geometries),
                current_geometries=[{"id": item.id, "name": item.name, "type": item.type} for item in model.geometries[:20]],
            )

        def scoped_read(payload: dict[str, Any]) -> BrowserGeometryRead:
            read: BrowserGeometryRead = self.call_browser(
                "engineering_geometry_inspect",
                {**payload, "identity": model.identity.model_dump(), "geometry_id": args.geometry_id},
                BrowserGeometryRead,
            )
            if read.identity != model.identity or read.context.sessionId != model.identity.sessionId:
                raise ScopeError("STALE_MODEL", "The model identity changed during geometry readback.", _ROUTE_ERRORS["STALE_MODEL"])
            ids = {p.id for p in read.parameters or []}
            if read.geometry.id != args.geometry_id or len(ids) != len(read.parameters or []):
                raise ScopeError("INVALID_HOST_RESPONSE", "Geometry or parameter IDs did not match the request.", "Read the target's current geometry and section IDs again.")
            return read

        payload = args.model_dump(exclude={"model_ref", "section", "geometry_id"}, exclude_none=True)
        topology = None
        if args.section is not None:
            topology = scoped_read({"include": ["sections"]})
            surfaces = topology.sections or []
            if args.section.surface_index >= len(surfaces) or args.section.section_index >= len(surfaces[args.section.surface_index].xsecs):
                raise ScopeError("CROSS_SECTION_NOT_FOUND", "No station at those coordinates on the selected geometry.", _ROUTE_ERRORS["CROSS_SECTION_NOT_FOUND"])
            station = surfaces[args.section.surface_index].xsecs[args.section.section_index]
            payload["section_id"] = station if isinstance(station, str) else station.id
        if parameter_refs is not None:
            payload["parameter_refs"] = parameter_refs
        read = scoped_read(payload)
        if topology is not None and topology.context.engineRevision != read.context.engineRevision:
            raise ScopeError("STALE_MODEL", "The model changed between station resolution and parameter readback.", _ROUTE_ERRORS["STALE_MODEL"])
        return read, payload.get("section_id")

    def inspect_geometry(self, args: GeometryInspect) -> ToolResult:
        read, section_id = self.read_geometry(args)
        data = format_geometry_inspection(
            self.project_id, args, read, section_id, self.read_geometry
        )
        return _result(f"Read geometry {read.geometry.name}", data)
