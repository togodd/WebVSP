"""Response formatting helpers for live browser geometry inspection."""

from __future__ import annotations

from typing import Any

from .common import _bind_model
from .live_contracts import (
    BrowserBatchedGeometryRead,
    BrowserGeometryRead,
    BrowserParameter,
    BrowserSurface,
    GeometryInspect,
)


def pack_parameter(item: BrowserParameter, *, is_wing: bool) -> dict[str, Any]:
    entry = {**item.model_dump(), "parameter_ref": item.id}
    if is_wing and item.group == "XSec" and item.name in ("Sweep", "Sec_Sweep"):
        entry.update(
            unit="deg",
            chord_reference_parameter=(
                "Sweep_Location" if item.name == "Sweep" else "Sec_Sweep_Location"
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


def pack_surface(
    index: int, item: BrowserSurface, *, is_wing: bool, missing: list[str]
) -> dict[str, Any]:
    entry = item.model_dump()
    stations = item.xsecs[:64]
    truncated = "section_results_truncated" in missing
    entry.update(surface_index=index, xsecs=entry["xsecs"][:64])
    if not truncated:
        entry["section_count"] = len(item.xsecs)
    if is_wing and stations:
        entry["root_station_index"] = 0
        if not truncated and 1 < len(item.xsecs) == len(stations):
            outer = stations[-1]
            entry["outer_section_id"] = outer if isinstance(outer, str) else outer.id
            entry["outer_section_index"] = len(stations) - 1
    return entry


def format_geometry_inspection(
    project_id: str,
    args: GeometryInspect,
    read: BrowserGeometryRead,
    section_id: str | None,
    fallback_reader: Any,
) -> dict[str, Any]:
    is_wing = read.geometry.type.casefold() == "wing"
    missing = list(read.missing[:32])
    model_ref = args.model_ref or _bind_model(project_id, read.identity)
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
            "For a requested edit, use the returned semantic_summary, freeze model_ref with workspace(action='freeze_live'), "
            "and batch changes with vsp_edit. Include the target geometry_id on each operation."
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
            entry = [pack_parameter(item, is_wing=is_wing) for item in items[:64]]
        elif name == "sections":
            entry = [
                pack_surface(index, item, is_wing=is_wing, missing=read.missing)
                for index, item in enumerate(items[:64])
            ]
        else:
            entry = [item.model_dump(exclude_none=False) for item in items[:64]]
        data[name] = entry
        data[f"{name}_count"] = len(items)
    if is_wing and read.sections:
        primary = read.sections[0]
        stations = [item if isinstance(item, str) else item.id for item in primary.xsecs]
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
        if args.section is not None and not data.get("parameters"):
            fallback_args = args.model_copy(update={"section": None, "section_id": None})
            fallback = fallback_reader(fallback_args)[0]
            matches = [
                pack_parameter(item, is_wing=is_wing)
                for item in (fallback.parameters or [])
                if args.parameter_query.casefold() in f"{item.name} {item.group}".casefold()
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
                    name for name in args.parameter_names if name.casefold() in unmatched
                ]
        elif "parameter_scan_truncated" not in read.missing:
            data["unmatched_parameters"] = [
                name for name in args.parameter_names if name.casefold() not in found
            ]
    if "constraints" in args.include:
        data["constraints"] = None
        missing.append(
            "driver constraints unavailable; active flags and numeric limits are not driver constraints"
        )
    data["missing"] = list(dict.fromkeys(missing))
    return data
