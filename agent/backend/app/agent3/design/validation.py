"""Design readback validation, snapshot decoding, and candidate archiving."""

from __future__ import annotations

import base64
import binascii
import hashlib
import re
from typing import Any

from app.agent3.workspace_tools import write_workspace_bytes
from app.domain.schemas import Artifact

from .common import ScopeError
from .limits import _MAX_BYTES, _SHA256
from .operation_schemas import (
    AtomicOperation,
    ExistingTarget,
    ParameterId,
    ParameterName,
    RenameGeometry,
    Section,
    SetContainerParameter,
    SetParameter,
)
from .receipt_schemas import ReadOperation


def reference_check(item: Artifact, overrides: dict[str, Any]) -> dict[str, Any] | None:
    """Compare explicit VSPAERO references with the candidate's stored native totals."""
    requested = {
        key: overrides[key] for key in ("Sref", "bref", "cref") if key in overrides
    }
    if not requested:
        return None
    rows = []
    matched = None
    for entry in (item.metadata or {}).get("totals") or []:
        values = entry.get("totals") if isinstance(entry, dict) else None
        if not isinstance(values, dict):
            continue
        row = {
            "geometry_id": entry.get("id"),
            "name": entry.get("name"),
            "TotalArea": values.get("TotalArea"),
            "TotalSpan": values.get("TotalSpan"),
            "TotalChord": values.get("TotalChord"),
        }
        rows.append(row)
        if (
            (requested.get("Sref") is None or row["TotalArea"] == requested["Sref"])
            and (requested.get("bref") is None or row["TotalSpan"] == requested["bref"])
            and (requested.get("cref") is None or row["TotalChord"] == requested["cref"])
        ):
            matched = matched or row
    fields = {"Sref": "TotalArea", "bref": "TotalSpan", "cref": "TotalChord"}
    missing = [key for key in requested if not any(row[fields[key]] is not None for row in rows)]
    status = "insufficient" if missing else "matched" if matched is not None else "mismatched"
    return {
        "requested": requested,
        "candidate_totals": rows[:24],
        "matches": None if missing else matched is not None,
        "status": status,
        "missing_fields": missing,
        "matched_geometry": matched,
        "note": "Candidate totals are native stored values; a differing explicit reference is reported rather than silently normalized.",
    }


def _invalid_host(effect: str = "no_change", detail: str = "") -> ScopeError:
    message = "The browser did not provide a valid native design receipt."
    if detail:
        message = f"{message} ({detail})"
    return ScopeError(
        "INVALID_HOST_RESPONSE",
        message,
        "Inspect the originating browser and do not retry an uncertain write.",
        effect=effect,
    )


def _decode(encoded: str, digest: str) -> bytes:
    if not _SHA256.fullmatch(digest) or not encoded or len(encoded) > 4 * ((_MAX_BYTES + 2) // 3):
        raise _invalid_host()
    try:
        data = base64.b64decode(encoded, validate=True)
    except (ValueError, binascii.Error) as error:
        raise _invalid_host() from error
    if not data or len(data) > _MAX_BYTES or hashlib.sha256(data).hexdigest() != digest:
        raise _invalid_host()
    return data


_WING_PANEL_NAMES = {
    "Taper", "Sweep", "Sweep_Location", "Sec_Sweep", "Sec_Sweep_Location",
    "Dihedral", "Root_Chord", "Tip_Chord", "Avg_Chord", "Span", "Area",
    "Aspect", "Twist", "Twist_Location",
}


def _verify_readback(operations: list[AtomicOperation], items: list[ReadOperation]) -> None:
    if len(operations) != len(items):
        raise _invalid_host()
    for op, item in zip(operations, items):
        if op.kind != item.kind:
            raise _invalid_host(detail=f"operation {op.kind} reported as {item.kind}")
        if op.kind == "add_parm_link":
            details = item.details or {}
            if (
                details.get("source") != op.source
                or details.get("target") != op.destination
                or details.get("scale") != op.scale
                or details.get("offset") != op.offset
                or {p.parameter_ref for p in item.parameters or []} != {op.source, op.destination}
            ):
                raise _invalid_host(detail="Native link endpoints or coefficients differ")
            continue
        if isinstance(op, SetContainerParameter):
            actual = item.parameters or []
            if (
                len(actual) != 1
                or not item.container_id
                or (op.container_id and item.container_id != op.container_id)
                or (op.container_name and item.container_name != op.container_name)
                or actual[0].container != item.container_id
                or not abs(actual[0].actual - op.value) <= 1e-9 * max(1, abs(op.value))
                or (isinstance(op.parameter, ParameterId) and actual[0].parameter_ref != op.parameter.parameter_ref)
                or (isinstance(op.parameter, ParameterName) and actual[0].name != op.parameter.name)
            ):
                raise _invalid_host(detail="container parameter readback does not match the requested scope/value")
            continue

        target = getattr(op, "target", None)
        expected_id = target.geometry_id if isinstance(target, ExistingTarget) else None
        if isinstance(op, SetParameter) and target is None and not item.geometry_id:
            raise _invalid_host(detail="targetless parameter edit returned no owning geometry")
        if isinstance(op, RenameGeometry):
            if not item.geometry_id or item.name != op.name or item.parameters:
                raise _invalid_host()
            continue

        group = getattr(getattr(op, "parameter", None), "group", None) or ""
        by_group = bool(re.match(r"^(?:XSec|XSecCurve|WingSect|Section)_\d+$", str(group)))
        inferred = item.section_resolution == "single_wing_panel"
        if inferred and (
            not isinstance(op, SetParameter)
            or not isinstance(op.parameter, ParameterName)
            or op.parameter.name not in _WING_PANEL_NAMES
            or op.section is not None
            or group not in ("", "XSec")
            or item.resolved_section != Section(surface_index=0, section_index=1)
        ):
            raise _invalid_host(detail="invalid implicit wing-panel resolution")
        if item.section_resolution == "explicit" and item.resolved_section != getattr(op, "section", None):
            raise _invalid_host(detail="explicit section changed during resolution")
        if item.section_resolution == "ghost_panel_redirect":
            if (
                not isinstance(op, SetParameter)
                or not isinstance(op.parameter, ParameterName)
                or op.section != Section(surface_index=0, section_index=0)
                or item.resolved_section != Section(surface_index=0, section_index=1)
            ):
                raise _invalid_host(detail="ghost-panel redirect must resolve 0 to 1")

        wants_section = (getattr(op, "section", None) is not None) or by_group or inferred
        if (expected_id is not None and item.geometry_id != expected_id) or wants_section != bool(item.section_id):
            raise _invalid_host()

        actual = item.parameters or []
        if op.kind == "set_driver_group":
            details = item.details or {}
            if not item.geometry_id or actual or details.get("section_index") != op.section_index or details.get("drivers") != op.drivers:
                raise _invalid_host(detail="Native set_driver_group readback differs")
            continue
        if op.kind == "set_geom_set":
            details = item.details or {}
            index = details.get("set_index")
            if (
                type(index) is not int
                or index < 3
                or (op.set_index is not None and index != op.set_index)
                or details.get("enabled") is not op.enabled
                or (op.name is not None and details.get("name") != op.name)
            ):
                raise _invalid_host(detail="Native geometry set differs")
            continue
        if op.kind in {"batch_set_parameters", "set_mass_props"}:
            if not actual:
                raise _invalid_host(detail="Native property write has no readback")
            expected = (
                {v.parameter_ref: v.value for v in op.values}
                if op.kind == "batch_set_parameters"
                else dict(op.properties)
            )
            observed = {v.parameter_ref if op.kind == "batch_set_parameters" else v.name: v for v in actual}
            if expected.keys() != observed.keys() or any(
                abs(observed[k].actual - val) > 1e-9 * max(1, abs(val)) and not observed[k].recomputed
                for k, val in expected.items()
            ):
                raise _invalid_host(detail="Native batch property readback differs")
            continue
        if isinstance(op, SetParameter):
            partners = {"Sweep_Location": "Sec_Sweep_Location", "Sec_Sweep_Location": "Sweep_Location"}
            expected_name = getattr(getattr(op, "parameter", None), "name", None)
            allowed = 2 if expected_name in partners else 1
            if not 1 <= len(actual) <= allowed:
                raise _invalid_host()
            if (
                (isinstance(op.parameter, ParameterId) and actual[0].parameter_ref != op.parameter.parameter_ref)
                or (isinstance(op.parameter, ParameterName) and actual[0].name != op.parameter.name)
            ):
                raise _invalid_host()
            if len(actual) == 2 and actual[1].name != partners[expected_name]:
                raise _invalid_host(detail=f"unexpected co-adjusted parameter {actual[1].name}")
            if op.value is not None:
                tolerance = 1e-9 * max(1.0, abs(op.value))
                if abs(op.value - actual[0].actual) > tolerance and not actual[0].recomputed:
                    raise _invalid_host(detail=f"{actual[0].name} read back {actual[0].actual}, asked {op.value}")


def _archive_candidate(runtime: Any, item: Any, data: bytes, label: str | None) -> dict[str, Any]:
    if not getattr(runtime, "_browser_session", None) or not getattr(runtime, "_browser_run", None):
        return {}
    safe = re.sub(r"[^A-Za-z0-9._-]+", "_", label or "candidate").strip("._")[:60] or "candidate"
    path = f"candidates/{safe}-{item.id[:8]}.vsp3"
    try:
        result = write_workspace_bytes(
            runtime.browser_call, path=path, data=data, sha256=item.content_hash, overwrite=False,
        )
    except Exception as error:  # noqa: BLE001
        return {
            "archive_error": str(error)[:300],
            "archive_hint": "Reload the project tab and check the workspace before saving with workspace(action='save_candidate').",
        }
    if result.ok:
        return {
            "archived_path": path,
            "archive_note": "Archived in the workspace; mention this path in the final answer.",
        }
    if result.data.get("code") == "FILE_EXISTS":
        hint = "This path is occupied; choose a different path with workspace(action='save_candidate')."
    elif result.data.get("effect_state") == "no_change":
        hint = "Save it with workspace(action='save_candidate')."
    else:
        hint = "Reload the project tab and check the workspace before saving with workspace(action='save_candidate')."
    return {"archive_error": str(result.error)[:300], "archive_hint": hint, "archive_failure": result.data}
