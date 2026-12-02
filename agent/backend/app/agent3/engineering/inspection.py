"""Inspection operations for engineering tools."""

from __future__ import annotations


from typing import Any


from pydantic import BaseModel, ValidationError


from app.agent3.models import ToolResult


from app.agent3.tools import ToolError

from app.compute.host import Cancelled, HostError


from app.agent3.engineering.contracts import (
    _ROUTE_ERRORS,
    GeometryFilter,
    ModelOpen,
    ModelInspect,
    GeometryInspect,
    BrowserModel,
    BrowserParameter,
    BrowserSection,
    BrowserSurface,
    BrowserGeometryRead,
    BrowserBatchedGeometryRead,
    ScopeError,
    _result,
    _bind_model,
)


class InspectionTools:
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
                # An older page received the new operation before its dispatcher was updated.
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

    def current_model(self, model_ref: str | None = None) -> tuple[BrowserModel, str]:
        model: BrowserModel = self.call_browser(
            "engineering_model_inspect", {}, BrowserModel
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
            # Legacy adapters may not say whether the native open was attempted.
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
        snapshot, ref = self.current_model()
        current = {"session_id": snapshot.identity.sessionId, "model_epoch": snapshot.identity.modelEpoch,
                   "engine_revision": snapshot.context.engineRevision, "geometry_ids": [item.id for item in snapshot.geometries]}
        previous = getattr(self, "_last_model_inspection", None)
        self._last_model_inspection = current
        delta = None if previous is None else {
            "previous": previous, "current": current,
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

        # Revalidate the browser receipt at the tool boundary. The epoch is from
        # the same engine job as the geometry and parameter values.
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
                and (read.semantic_summary.type.casefold() != read.geometry.type.casefold()
                     or args.parameter_names is not None or parameter_refs is not None)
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

            def station_id(item: str | BrowserSection) -> str:
                return item if isinstance(item, str) else item.id

            stations = [
                [station_id(item) for item in surface.xsecs]
                for surface in read.sections
            ]
            if args.section is not None:
                s, i = args.section.surface_index, args.section.section_index
                visible = s < len(stations) and i < len(stations[s])
                valid = (
                    stations[s][i] == read.section_id
                    if visible
                    else "section_results_truncated" in read.missing
                )
            else:
                valid = (
                    any(read.section_id in row for row in stations)
                    or "section_results_truncated" in read.missing
                )
            if not valid:
                raise ScopeError(
                    "INVALID_HOST_RESPONSE",
                    "The station does not match the sampled topology.",
                    "Read the target's current geometry and section IDs again.",
                )
        return read, read.section_id

    def read_geometry_legacy(
        self, args: GeometryInspect, parameter_refs: list[str] | None = None
    ) -> tuple[BrowserGeometryRead, str | None]:
        model, _ = self.current_model(args.model_ref)
        if not any(geom.id == args.geometry_id for geom in model.geometries):
            # The tab's model may have been replaced or cleared since the last read.
            # Report what actually exists now so one call can re-orient.
            raise ScopeError(
                "GEOMETRY_NOT_FOUND",
                f"Geometry {args.geometry_id} is not in the current model ({len(model.geometries)} geometries now).",
                "Call vsp_inspect(action=live) again: the browser model changed since it was read.",
                current_geometry_count=len(model.geometries),
                current_geometries=[
                    {"id": item.id, "name": item.name, "type": item.type}
                    for item in model.geometries[:20]
                ],
            )

        def scoped_read(payload: dict[str, Any]) -> BrowserGeometryRead:
            read: BrowserGeometryRead = self.call_browser(
                "engineering_geometry_inspect",
                {
                    **payload,
                    "identity": model.identity.model_dump(),
                    "geometry_id": args.geometry_id,
                },
                BrowserGeometryRead,
            )
            if (
                read.identity != model.identity
                or read.context.sessionId != model.identity.sessionId
            ):
                raise ScopeError(
                    "STALE_MODEL",
                    "The model identity changed during geometry readback.",
                    _ROUTE_ERRORS["STALE_MODEL"],
                )
            ids = {p.id for p in read.parameters or []}
            if read.geometry.id != args.geometry_id or len(ids) != len(
                read.parameters or []
            ):
                raise ScopeError(
                    "INVALID_HOST_RESPONSE",
                    "Geometry or parameter IDs did not match the request.",
                    "Read the target's current geometry and section IDs again.",
                )
            return read

        payload = args.model_dump(
            exclude={"model_ref", "section", "geometry_id"}, exclude_none=True
        )
        topology = None
        if args.section is not None:
            topology = scoped_read({"include": ["sections"]})
            address = args.section
            surfaces = topology.sections or []
            if address.surface_index >= len(surfaces) or address.section_index >= len(
                surfaces[address.surface_index].xsecs
            ):
                raise ScopeError(
                    "CROSS_SECTION_NOT_FOUND",
                    "No station at those coordinates on the selected geometry.",
                    _ROUTE_ERRORS["CROSS_SECTION_NOT_FOUND"],
                )
            station = surfaces[address.surface_index].xsecs[address.section_index]
            payload["section_id"] = station if isinstance(station, str) else station.id
        if parameter_refs is not None:
            payload["parameter_refs"] = parameter_refs
        # The native guarded parameter list/get checks scope membership, including
        # nested containers; the direct container ID is not necessarily the scope owner.
        read = scoped_read(payload)
        if (
            topology is not None
            and topology.context.engineRevision != read.context.engineRevision
        ):
            raise ScopeError(
                "STALE_MODEL",
                "The model changed between station resolution and parameter readback.",
                _ROUTE_ERRORS["STALE_MODEL"],
            )
        return read, payload.get("section_id")

    def inspect_geometry(self, args: GeometryInspect) -> ToolResult:
        read, section_id = self.read_geometry(args)
        is_wing = read.geometry.type.casefold() == "wing"

        def pack_parameter(item: BrowserParameter) -> dict[str, Any]:
            entry = {**item.model_dump(), "parameter_ref": item.id}
            if is_wing and item.group == "XSec" and item.name in ("Sweep", "Sec_Sweep"):
                entry.update(
                    unit="deg",
                    chord_reference_parameter=(
                        "Sweep_Location"
                        if item.name == "Sweep"
                        else "Sec_Sweep_Location"
                    ),
                )
            if (
                is_wing
                and item.group == "XSec"
                and item.name in ("Sweep_Location", "Sec_Sweep_Location")
            ):
                entry.update(
                    unit="chord_fraction",
                    reference="0 = leading edge; 1 = trailing edge",
                )
            return entry

        def pack_surface(index: int, item: BrowserSurface) -> dict[str, Any]:
            entry = item.model_dump()
            stations = item.xsecs[:64]
            truncated = "section_results_truncated" in read.missing
            entry.update(surface_index=index, xsecs=entry["xsecs"][:64])
            if not truncated:
                entry["section_count"] = len(item.xsecs)
            # Keep the existing raw IDs, but distinguish the surface and outer station
            # without doubling the response for large models.
            if is_wing and stations:
                entry["root_station_index"] = 0
                if not truncated and 1 < len(item.xsecs) == len(stations):
                    outer = stations[-1]
                    entry["outer_section_id"] = (
                        outer if isinstance(outer, str) else outer.id
                    )
                    entry["outer_section_index"] = len(stations) - 1
            return entry

        missing = list(read.missing[:32])
        model_ref = args.model_ref or _bind_model(self.project_id, read.identity)
        data: dict[str, Any] = {
            "model_ref": model_ref,
            "geometry": read.geometry.model_dump(),
            "section_id": section_id,
            "engine_context": read.context.model_dump(),
            "consistency": (
                "revision-checked live geometry sample"
                if read.semantic_summary is not None
                else "single native job, live model sample (not a frozen snapshot)"
                if isinstance(read, BrowserBatchedGeometryRead)
                else "identity-guarded, not a revisioned snapshot"
            ),
            "unit": None,
            "unit_source": "unknown globally; use explicitly labeled native fields and do not infer length units",
        }
        if read.semantic_summary is not None:
            data["semantic_summary"] = read.semantic_summary.model_dump(exclude_none=True)
            data["next_action"] = (
                "For a requested edit, use the returned semantic_summary, freeze model_ref with vsp_base(action='live'), "
                "and batch changes with vsp_design(action='edit'). Include the target geometry_id on each operation."
            )
        if args.section is not None:
            data["section"] = args.section.model_dump()
        for name in ("parameters", "dimensions", "sections"):
            if name not in args.include:
                continue
            items = getattr(read, name)
            if items is None:
                missing.append(name)
                continue
            if name == "parameters":
                entry = [pack_parameter(item) for item in items[:64]]
            elif name == "sections":
                entry = [
                    pack_surface(index, item) for index, item in enumerate(items[:64])
                ]
            else:
                entry = [item.model_dump(exclude_none=False) for item in items[:64]]
            data[name] = entry
            data[f"{name}_count"] = len(items)
        if is_wing and read.sections:
            primary = read.sections[0]
            stations = [
                item if isinstance(item, str) else item.id for item in primary.xsecs
            ]
            data["section_semantics"] = {
                "root_station_index": 0,
                **(
                    {"physical_panel_count": max(len(stations) - 1, 0)}
                    if "section_results_truncated" not in read.missing
                    else {}
                ),
                "note": "Station 0 is the root airfoil, not a physical panel. Panel i runs from station i-1 to station i.",
                "panels": [
                    {
                        "panel_index": i,
                        "root_section_index": i - 1,
                        "tip_section_index": i,
                        "root_station_id": stations[i - 1],
                        "tip_station_id": stations[i],
                    }
                    for i in range(1, len(stations))
                ][:48],
            }
        if args.parameter_query:
            data["parameter_query"] = args.parameter_query
            # XForm, WingGeom and mass fields live on the geometry container, not
            # the selected station. A station-scoped query that finds nothing must
            # still return those matches instead of making the caller retry blindly.
            if args.section is not None and not data.get("parameters"):
                fallback_args = args.model_copy(update={"section": None, "section_id": None})
                fallback = self.read_geometry(fallback_args)[0]
                matches = [
                    pack_parameter(item)
                    for item in (fallback.parameters or [])
                    if args.parameter_query.casefold() in
                    f"{item.name} {item.group}".casefold()
                ][:64]
                if matches:
                    data["geometry_parameters"] = matches
                    data["geometry_parameters_note"] = (
                        "Container-level matches; do not pass a section for these fields."
                    )
        if args.parameter_names:
            found = {item.name.casefold() for item in (read.parameters or [])}
            data["requested_parameters"] = list(args.parameter_names)
            if read.ambiguous_parameter_names:
                data["ambiguous_parameter_names"] = list(read.ambiguous_parameter_names)
            if isinstance(read, BrowserBatchedGeometryRead):
                if read.unmatched_parameters is not None:
                    unmatched = {name.casefold() for name in read.unmatched_parameters}
                    data["unmatched_parameters"] = [
                        name
                        for name in args.parameter_names
                        if name.casefold() in unmatched
                    ]
            elif "parameter_scan_truncated" not in read.missing:
                data["unmatched_parameters"] = [
                    name
                    for name in args.parameter_names
                    if name.casefold() not in found
                ]
        if "constraints" in args.include:
            data["constraints"] = None
            missing.append(
                "driver constraints unavailable; active flags and numeric limits are not driver constraints"
            )
        data["missing"] = list(dict.fromkeys(missing))
        return _result(f"Read geometry {read.geometry.name}", data)
