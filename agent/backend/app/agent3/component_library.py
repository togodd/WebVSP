"""Agent-facing adapter over the shared component-library storage and Python SSOT.

The HTTP router and Agent use ``app.api.component_library`` so path validation,
metadata, and catalog query semantics have one implementation.  This module adds
only Agent-specific bounding and saved-file staging.
"""
from __future__ import annotations

import base64
import hashlib
from typing import Any

from app.agent3.tools import ToolError
from app.api.component_library import (
    filter_components,
    get_component,
    list_airfoils,
    list_user_components,
    read_user_component,
)

MAX_COMPONENT_FILES = 20
MAX_COMPONENT_BYTES = 50 * 1024 * 1024


class ComponentLibraryError(ToolError):
    """A bounded, user-actionable component library failure."""

    def __init__(self, message: str, *, code: str = "COMPONENT_LIBRARY_INVALID"):
        super().__init__(message, code=code)


def _home(state: Any) -> Any:
    settings = getattr(state, "settings", None)
    home = getattr(settings, "home", None)
    if home is None:
        raise ComponentLibraryError("Component storage is unavailable in this runtime.", code="COMPONENT_STORAGE_UNAVAILABLE")
    return home


def _saved_rows(state: Any, project_id: str) -> list[dict[str, Any]]:
    try:
        rows = list_user_components(_home(state), project_id)
    except (OSError, ValueError) as error:
        raise ComponentLibraryError(str(error), code="COMPONENT_STORAGE_UNAVAILABLE") from error
    return [dict(row) for row in rows if isinstance(row, dict) and row.get("component_id")]


def _compact_saved(row: dict[str, Any]) -> dict[str, Any]:
    result = {
        key: row[key]
        for key in ("component_id", "scope", "name", "domain", "geom_count", "size_bytes")
        if row.get(key) is not None
    }
    summary = str(row.get("summary") or row.get("description") or row.get("name") or row["component_id"])[:100]
    if summary:
        result["summary"] = summary
    return result


def list_saved_components(state: Any, project_id: str, *, limit: int = MAX_COMPONENT_FILES) -> list[dict[str, Any]]:
    """List compact project/global metadata without reading model bytes."""
    limit = max(0, min(int(limit), MAX_COMPONENT_FILES))
    if limit == 0:
        return []
    return [_compact_saved(row) for row in _saved_rows(state, project_id)[:limit]]


def load_saved_components(state: Any, project_id: str) -> list[dict[str, Any]]:
    """Load saved components for one isolated run, enforcing count and byte limits."""
    rows = _saved_rows(state, project_id)
    if len(rows) > MAX_COMPONENT_FILES:
        raise ComponentLibraryError(
            f"Saved component staging exceeds the {MAX_COMPONENT_FILES}-file limit.",
            code="COMPONENT_STAGING_LIMIT",
        )
    home = _home(state)
    total = 0
    payload: list[dict[str, Any]] = []
    for row in rows:
        try:
            path = read_user_component(home, row["scope"], row["component_id"], project_id)
            size = path.stat().st_size
            if size <= 0:
                raise ComponentLibraryError("Saved components must be non-empty .vsp3 files.", code="INVALID_COMPONENT_FILE")
            total += size
            if total > MAX_COMPONENT_BYTES:
                raise ComponentLibraryError(
                    f"Saved component staging exceeds the {MAX_COMPONENT_BYTES // (1024 * 1024)} MB limit.",
                    code="COMPONENT_STAGING_LIMIT",
                )
            raw = path.read_bytes()
        except OSError as error:
            raise ComponentLibraryError("A saved component could not be read.", code="COMPONENT_STORAGE_UNAVAILABLE") from error
        if len(raw) != size or len(raw) > MAX_COMPONENT_BYTES:
            raise ComponentLibraryError("A saved component changed or exceeded the staging limit.", code="COMPONENT_STAGING_LIMIT")
        digest = hashlib.sha256(raw).hexdigest()
        if row.get("sha256") and row["sha256"] != digest:
            raise ComponentLibraryError("A saved component failed its SHA-256 check.", code="COMPONENT_INTEGRITY_MISMATCH")
        payload.append({
            "scope": row["scope"],
            "component_id": row["component_id"],
            "size_bytes": len(raw),
            "sha256": digest,
            "content_base64": base64.b64encode(raw).decode("ascii"),
        })
    return payload


def saved_component_payload(state: Any, project_id: str, code: str) -> list[dict[str, Any]]:
    """Attach saved components ONLY when the script references reusable .vsp3 components."""
    needs_components = any(
        token in code for token in ("insert_vsp3_component", "project://", "global://", "/components/")
    )
    if not needs_components:
        return []
    return load_saved_components(state, project_id)


def _example(component_id: str, params: Any) -> str:
    overrides = []
    if isinstance(params, list):
        for row in params:
            if isinstance(row, dict) and "key" in row and "default" in row:
                overrides.append(f"{row['key']}={row['default']!r}")
    elif isinstance(params, dict):
        for key, value in params.items():
            default = value.get("default") if isinstance(value, dict) else value
            if default is not None:
                overrides.append(f"{key}={default!r}")
    return f"vk.insert_component({component_id!r}" + (", " + ", ".join(overrides) if overrides else "") + ")"


def _full_component(row: dict[str, Any]) -> dict[str, Any]:
    component_id = str(row.get("component_id") or row.get("id") or "")
    params = row.get("params", row.get("parameters", {}))
    mount = row.get("mount", row.get("mount_interface", {}))
    example = row.get("example")
    if not isinstance(example, str):
        example = _example(component_id, params)
    return {**row, "component_id": component_id, "params": params, "mount": mount, "example": example}


def _compact_builtin(row: dict[str, Any]) -> dict[str, Any]:
    name = row.get("name")
    mount = row.get("mount_interface") or {}
    return {
        "id": row.get("id"),
        "domain": row.get("domain"),
        "name": name.get("en") if isinstance(name, dict) else str(name or ""),
        "name_zh": name.get("zh") if isinstance(name, dict) else "",
        "regime": row.get("regime") or [],
        "default_mount": mount.get("default_mode", "free"),
    }


def inspect_component_catalog(args: dict[str, Any], state: Any, project_id: str) -> dict[str, Any]:
    """Return compact reusable-component cards (well under 12 KB) or one exact insertion contract."""
    domain = str(args.get("domain") or "").strip().lower() or None
    regime = str(args.get("regime") or "").strip().lower() or None
    query = str(args.get("query") or "").strip()[:160]
    airfoil_query = str(args.get("airfoil_query") or "").strip()[:160]
    include_user = args.get("include_user", True) is not False
    component_id = str(args.get("component_id") or "").strip()

    if component_id:
        try:
            return {"component": _full_component(get_component(component_id))}
        except KeyError as error:
            if not include_user:
                raise ComponentLibraryError(f"Unknown component_id {component_id!r}.", code="COMPONENT_NOT_FOUND") from error
        all_saved = _saved_rows(state, project_id)
        saved = [row for row in all_saved if row.get("component_id") == component_id]
        if not saved:
            raise ComponentLibraryError(f"Unknown component_id {component_id!r}.", code="COMPONENT_NOT_FOUND")
        row = _full_component(saved[0])
        row["example"] = f"vk.insert_vsp3_component({row['scope'] + '://' + component_id!r})"
        return {"component": row}

    cards = [_compact_builtin(item) for item in filter_components(domain, regime, query)]
    airfoil_needle = airfoil_query or (query if not domain and not regime else "")
    airfoils = (
        [
            {"id": a.get("id") or a.get("name"), "name": a.get("name"), "category": a.get("category"), "source": a.get("source")}
            for a in list_airfoils(airfoil_needle, None, 24)
        ]
        if airfoil_needle
        else []
    )
    saved = []
    if include_user:
        for row in _saved_rows(state, project_id):
            if domain and str(row.get("domain") or "").strip().lower() != domain:
                continue
            if query and query.casefold() not in " ".join(
                str(row.get(key) or "") for key in ("component_id", "name", "description", "domain")
            ).casefold():
                continue
            saved.append(_compact_saved(row))
            if len(saved) >= MAX_COMPONENT_FILES:
                break
    out: dict[str, Any] = {"components": cards, "saved_components": saved}
    if airfoils:
        out["airfoils"] = airfoils
    else:
        out["airfoils"] = []
        out["airfoil_hint"] = "Pass airfoil_query (e.g. 'sc2', 'nlf', 'naca', 's1223') to search 38 builtin + 2,174 UIUC airfoils."
    return out
