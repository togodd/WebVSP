"""Design validation."""

from __future__ import annotations
import base64
import binascii
import hashlib
import re
import math
from typing import Any
from app.agent3.engineering_tools import (
    ScopeError,
)
from app.agent3.workspace_tools import write_workspace_bytes
from app.domain.schemas import Artifact

from .limits import _MAX_BYTES, _SHA256
from .operation_schemas import (
    AddGeometry,
    AddSection,
    DeleteGeometry,
    DeleteSectionOp,
    ExistingTarget,
    NewTarget,
    Operation,
    ParameterId,
    ParameterName,
    RenameGeometry,
    ReparentGeometry,
    Section,
    SetParameter,
    SetContainerParameter,
    SetSectionShape,
    VspaeroAddAll,
    VspaeroAutoGroup,
    VspaeroGroupName,
    VspaeroRefWing,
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
            and (
                requested.get("cref") is None or row["TotalChord"] == requested["cref"]
            )
        ):
            matched = matched or row
    fields = {"Sref": "TotalArea", "bref": "TotalSpan", "cref": "TotalChord"}
    missing = [
        key
        for key in requested
        if not any(row[fields[key]] is not None for row in rows)
    ]
    status = (
        "insufficient"
        if missing
        else "matched"
        if matched is not None
        else "mismatched"
    )
    return {
        "requested": requested,
        "candidate_totals": rows[:24],
        "matches": None if missing else matched is not None,
        "status": status,
        "missing_fields": missing,
        "matched_geometry": matched,
        "note": "Candidate totals are native stored values; a missing field makes the check insufficient, and a differing explicit reference is reported rather than silently normalized.",
    }


def _invalid_host(effect: str = "no_change", detail: str = "") -> ScopeError:
    """A receipt the page produced that does not describe what we asked for.

    `detail` names the check that failed: without it the model (and we) can only guess.
    """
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
    if (
        not _SHA256.fullmatch(digest)
        or not encoded
        or len(encoded) > 4 * ((_MAX_BYTES + 2) // 3)
    ):
        raise _invalid_host()
    try:
        data = base64.b64decode(encoded, validate=True)
    except (ValueError, binascii.Error) as error:
        raise _invalid_host() from error
    if not data or len(data) > _MAX_BYTES or hashlib.sha256(data).hexdigest() != digest:
        raise _invalid_host()
    return data


def _verify_readback(operations: list[Operation], items: list[ReadOperation]) -> None:
    if len(operations) != len(items):
        raise _invalid_host()
    refs = {}
    for op, item in zip(operations, items):
        if op.kind != item.kind:
            raise _invalid_host(detail=f"operation {op.kind} reported as {item.kind}")
        if op.kind == "add_parm_link":
            details = item.details or {}
            if (details.get("source") != op.source or details.get("target") != op.destination
                    or details.get("scale") != op.scale or details.get("offset") != op.offset
                    or {parameter.parameter_ref for parameter in item.parameters or []} != {op.source, op.destination}):
                raise _invalid_host(detail="Native link endpoints or coefficients differ")
            continue
        if isinstance(op, AddGeometry):
            if (
                item.ref != op.ref
                or not item.type
                or item.type.casefold() != op.type.casefold()
                or (op.name is not None and item.name != op.name)
            ):
                raise _invalid_host(
                    detail=f"geometry {op.ref} came back as {item.type}/{item.name}"
                )
            refs[op.ref] = item.geometry_id
            continue
        target = getattr(op, "target", None)
        if op.kind == "add_geometry_analysis":
            details = item.details or {}
            for field in ("primary", "secondary"):
                selected = getattr(op, field)
                expected = selected.geometry_id if isinstance(selected, ExistingTarget) else refs.get(selected.ref) if isinstance(selected, NewTarget) else None
                if not details.get(field) or expected is not None and details[field] != expected:
                    raise _invalid_host(detail="Native geometry analysis scope differs")
            if not details.get("analysis_id") or details["primary"] == details["secondary"] or item.parameters:
                raise _invalid_host(detail="Invalid native geometry analysis identity")
            continue
        if isinstance(op, SetContainerParameter):
            actual = item.parameters or []
            if (len(actual) != 1 or not item.container_id
                    or (op.container_id and item.container_id != op.container_id)
                    or (op.container_name and item.container_name != op.container_name)
                    or actual[0].container != item.container_id
                    or not abs(actual[0].actual - op.value) <= 1e-9 * max(1, abs(op.value))
                    or (isinstance(op.parameter, ParameterId) and actual[0].parameter_ref != op.parameter.parameter_ref)
                    or (isinstance(op.parameter, ParameterName) and actual[0].name != op.parameter.name)):
                raise _invalid_host(detail="container parameter readback does not match the requested scope/value")
            continue
        if isinstance(op, (VspaeroAutoGroup, VspaeroGroupName, VspaeroAddAll)):
            if item.parameters or item.geometry_id:
                raise _invalid_host()
            continue
        expected_id = (
            target.geometry_id
            if isinstance(target, ExistingTarget)
            else refs[target.ref]
            if isinstance(target, NewTarget)
            else None
        )
        if isinstance(op, SetParameter) and target is None and not item.geometry_id:
            raise _invalid_host(detail="targetless parameter edit returned no owning geometry")
        # add_section reports the NEW section id even though the operation names none.
        if isinstance(op, RenameGeometry) and item.name != op.name:
            raise _invalid_host()
        if (
            isinstance(
                op, (DeleteGeometry, ReparentGeometry, RenameGeometry, VspaeroRefWing)
            )
            and not item.geometry_id
        ):
            raise _invalid_host()
        # A section parameter can also be named by its group (XSec, XSec_1, WingSect_2):
        # the page resolves the station from that spelling, so expect a section back.
        group = getattr(getattr(op, "parameter", None), "group", None) or ""
        by_group = bool(
            re.match(r"^(?:XSec|XSecCurve|WingSect|Section)_\d+$", str(group))
        )
        inferred = item.section_resolution == "single_wing_panel"
        if inferred:
            panel_names = {
                "Taper",
                "Sweep",
                "Sweep_Location",
                "Sec_Sweep",
                "Sec_Sweep_Location",
                "Dihedral",
                "Root_Chord",
                "Tip_Chord",
                "Avg_Chord",
                "Span",
                "Area",
                "Aspect",
                "Twist",
                "Twist_Location",
            }
            if (
                not isinstance(op, SetParameter)
                or not isinstance(op.parameter, ParameterName)
                or op.parameter.name not in panel_names
                or op.section is not None
                or group not in ("", "XSec")
                or item.resolved_section != Section(surface_index=0, section_index=1)
            ):
                raise _invalid_host(detail="invalid implicit wing-panel resolution")
        if item.section_resolution == "explicit" and item.resolved_section != getattr(
            op, "section", None
        ):
            raise _invalid_host(detail="explicit section changed during resolution")
        if item.section_resolution == "ghost_panel_redirect":
            if (
                not isinstance(op, SetParameter)
                or not isinstance(op.parameter, ParameterName)
                or op.section is None
            ):
                raise _invalid_host(detail="invalid ghost-panel redirect")
            if op.section != Section(
                surface_index=0, section_index=0
            ) or item.resolved_section != Section(surface_index=0, section_index=1):
                raise _invalid_host(detail="ghost-panel redirect must resolve 0 to 1")
        wants_section = (
            (getattr(op, "section", None) is not None)
            or isinstance(op, AddSection)
            or by_group
            or inferred
        )
        if (
            expected_id is not None and item.geometry_id != expected_id
        ) or wants_section != bool(item.section_id):
            raise _invalid_host()
        actual = item.parameters or []
        if op.kind in {"set_driver_group", "rescale_wing", "add_fea_struct", "add_fea_part", "configure_actuator_disk"}:
            details = item.details or {}
            if not item.geometry_id or actual:
                raise _invalid_host(detail="Missing advanced native operation scope")
            if op.kind == "set_driver_group":
                valid = details.get("section_index") == op.section_index and details.get("drivers") == op.drivers
            elif op.kind == "rescale_wing":
                wanted_area = op.area if op.area is not None else details.get("previous_area")
                def positive(value):
                    return type(value) in (int, float) and math.isfinite(value) and value > 0
                valid = all(positive(details.get(key)) for key in ("projected_span", "area", "total_chord", "previous_area", "previous_projected_span"))
                valid = valid and positive(wanted_area) and math.isclose(details["projected_span"], op.projected_span, rel_tol=1e-8) and math.isclose(details["area"], wanted_area, rel_tol=1e-8)
            elif op.kind == "add_fea_struct":
                valid = bool(details.get("structure_id")) and type(details.get("structure_index")) is int and details["structure_index"] >= 0 and details.get("requested_surface_index") == op.surface_index and details.get("skin") is op.skin
            elif op.kind == "add_fea_part":
                valid = bool(details.get("structure_id")) and bool(details.get("part_id")) and details.get("structure_index") == op.structure_index and details.get("part_type") == op.part_type
            else:
                valid = bool(details.get("disk_id")) and all(type(details.get(key)) in (int, float) and math.isfinite(details[key]) and math.isclose(details[key], value, rel_tol=1e-9, abs_tol=1e-9) for key, value in {"RotorDiameter": op.diameter, "RotorRPM": op.rpm, "RotorCT": op.ct, "RotorCP": op.cp}.items())
            if not valid:
                raise _invalid_host(detail=f"Native {op.kind} readback differs")
            continue
        if op.kind == "set_airfoil" and op.profile is not None:
            details = item.details or {}
            shapes = {"naca4": 7, "naca5": 16, "six_series": 8, "cst": 13, "biconvex": 9, "wedge": 10, "coordinates": 12, "naca4_modified": 15, "naca5_modified": 17, "one_six_series": 18, "vkt": 14}
            if details.get("family") != op.profile.family or details.get("shape") != shapes[op.profile.family]:
                raise _invalid_host(detail="Native airfoil family/shape differs")
            if op.profile.family == "cst" and (details.get("upper") != op.profile.upper or details.get("lower") != op.profile.lower):
                raise _invalid_host(detail="Native CST coefficients differ")
            if op.profile.family == 'coordinates' and (
                any(type(details.get(key)) is not int or details[key] < 3 for key in ('upper_count','lower_count'))
                or type(details.get('max_thickness')) not in (int,float) or not math.isfinite(details['max_thickness']) or details['max_thickness'] <= 0
            ):
                raise _invalid_host(detail='Native file airfoil has no finite coordinate/thickness evidence')
            expected = {}
            if op.profile.family == "naca4":
                expected = {"CamberInputFlag":0,"Camber":int(op.profile.code[0])/100,"CamberLoc":int(op.profile.code[1])/10 or .2,"ThickChord":int(op.profile.code[2:])/100}
            elif op.profile.family == "naca5":
                expected = {"IdealCl": int(op.profile.code[0]) * .15, "CamberLoc": int(op.profile.code[1]) * .05, "ThickChord": int(op.profile.code[3:]) / 100}
            elif op.profile.family == "six_series":
                series = ["63", "64", "65", "66", "67", "63A", "64A", "65A"].index(op.profile.series)
                expected = {"Series": series, "IdealCl": op.profile.ideal_cl, "ThickChord": op.profile.thickness_ratio, **({"A": op.profile.a} if series < 5 else {})}
                if details.get("effective_a") != (op.profile.a if series < 5 else .8):
                    raise _invalid_host(detail="Native six-series A differs")
            elif op.profile.family in {'naca4_modified', 'naca5_modified'}:
                expected = {'ThickChord': op.profile.thickness_ratio, 'CamberLoc': op.profile.camber_location,
                    'ThickLoc': op.profile.thickness_location, 'LERadIndx': op.profile.leading_edge_radius_index}
                expected.update({'CamberInputFlag': 0, 'Camber': op.profile.camber} if op.profile.family == 'naca4_modified' else {'IdealCl': op.profile.ideal_cl})
            elif op.profile.family == 'one_six_series':
                expected = {'ThickChord': op.profile.thickness_ratio, 'IdealCl': op.profile.ideal_cl}
            elif op.profile.family == 'vkt':
                expected = {'Epsilon': op.profile.epsilon, 'Kappa': op.profile.kappa, 'Tau': op.profile.tau_deg}
            elif op.profile.family in {"wedge", "biconvex"}:
                expected = {"ThickChord": op.profile.thickness_ratio}
            observed = {value.name: value.actual for value in actual}
            if any(key not in observed or abs(observed[key] - value) > 1e-9 * max(1, abs(value)) for key, value in expected.items()):
                raise _invalid_host(detail="Native airfoil numeric parameters differ")
            continue
        if op.kind in {"batch_set_parameters", "set_geom_set", "set_mass_props", "transform_geometry", "add_control_surface"}:
            details = item.details or {}
            if op.kind == "set_geom_set":
                index = details.get("set_index")
                if (type(index) is not int or index < 3 or op.set_index is not None and index != op.set_index
                        or details.get("enabled") is not op.enabled or op.name is not None and details.get("name") != op.name):
                    raise _invalid_host(detail="Native geometry set differs")
            elif op.kind == "add_control_surface":
                if not details.get("subsurface_id") or details.get("name") != op.name or not details.get("groups"):
                    raise _invalid_host(detail="Native control surface has no verified solver groups")
                expected = {"UStart": op.u_start, "UEnd": op.u_end, "Length_C_Start": op.chord_fraction}
                observed = {value.name: value.actual for value in actual}
                if any(key not in observed or abs(observed[key] - value) > 1e-9 for key, value in expected.items()):
                    raise _invalid_host(detail="Native control surface bounds differ")
            else:
                if not actual:
                    raise _invalid_host(detail="Native property write has no readback")
                expected = ({value.parameter_ref: value.value for value in op.values} if op.kind == "batch_set_parameters"
                    else dict(op.properties) if op.kind == "set_mass_props" else {
                        **({f"{axis}_Rel_Location": value for axis, value in zip("XYZ", op.translation)} if op.translation is not None else {}),
                        **({f"{axis}_Rel_Rotation": value for axis, value in zip("XYZ", op.rotation_deg)} if op.rotation_deg is not None else {}),
                    })
                observed = {value.parameter_ref if op.kind == "batch_set_parameters" else value.name: value for value in actual}
                if expected.keys() != observed.keys() or any(
                    abs(observed[key].actual - value) > 1e-9 * max(1, abs(value)) and not observed[key].recomputed
                    for key, value in expected.items()
                ):
                    raise _invalid_host(detail="Native batch property readback differs")
            continue
        if isinstance(op, SetParameter):
            # A sweep-reference write may also move its partner, because OpenVSP requires
            # Sweep_Location != Sec_Sweep_Location. That is one operation, two values.
            partners = {
                "Sweep_Location": "Sec_Sweep_Location",
                "Sec_Sweep_Location": "Sweep_Location",
            }
            expected_name = getattr(getattr(op, "parameter", None), "name", None)
            allowed = 2 if expected_name in partners else 1
            if not 1 <= len(actual) <= allowed:
                raise _invalid_host()
            if (
                isinstance(op.parameter, ParameterId)
                and actual[0].parameter_ref != op.parameter.parameter_ref
                or isinstance(op.parameter, ParameterName)
                and actual[0].name != op.parameter.name
            ):
                raise _invalid_host()
            if len(actual) == 2 and actual[1].name != partners[expected_name]:
                raise _invalid_host(
                    detail=f"unexpected co-adjusted parameter {actual[1].name}"
                )
            # Equal values are the normal case. A different value is accepted only when
            # the host says VSP recomputed it, and it is surfaced to the caller below.
            # Same tolerance as the page: a round-trip through VSP can turn 1.6 into
            # 1.5999999999999994, which is not a different value.
            # A delta was resolved against a value the backend has not seen, so only
            # an absolute request can be checked exactly; both are reported back.
            if op.value is not None:
                tolerance = 1e-9 * max(1.0, abs(op.value))
                if (
                    abs(op.value - actual[0].actual) > tolerance
                    and not actual[0].recomputed
                ):
                    raise _invalid_host(
                        detail=f"{actual[0].name} read back {actual[0].actual}, asked {op.value}"
                    )
        elif isinstance(op, SetSectionShape):
            if not item.section_id or item.parameters:
                raise _invalid_host(detail="set_section_shape reported no station")
        elif isinstance(
            op,
            (
                AddSection,
                DeleteSectionOp,
                RenameGeometry,
                ReparentGeometry,
                DeleteGeometry,
                VspaeroAutoGroup,
                VspaeroGroupName,
                VspaeroAddAll,
                VspaeroRefWing,
            ),
        ):
            if item.parameters:
                raise _invalid_host()
        elif isinstance(op, VspaeroRefWing):
            if item.geometry_id != expected_id or item.parameters:
                raise _invalid_host()
            if item.parameters:
                raise _invalid_host()
        else:
            observed = {p.name: p.actual for p in actual}
            expected = {
                "CamberInputFlag": 0,
                "Camber": int(op.naca4[0]) / 100,
                "CamberLoc": int(op.naca4[1]) / 10 or 0.2,
                "ThickChord": int(op.naca4[2:]) / 100,
            }
            if item.naca4 != op.naca4 or observed != expected:
                raise _invalid_host()


def _archive_candidate(
    runtime: Any, item: Any, data: bytes, label: str | None
) -> dict[str, Any]:
    """Write every candidate into the workspace.

    Keeping intermediate designs is the default. Report the archived path only if the
    browser verifies it; an unconfirmed archive does not fail the build.
    """
    if not getattr(runtime, "_browser_session", None) or not getattr(
        runtime, "_browser_run", None
    ):
        return {}
    safe = (
        re.sub(r"[^A-Za-z0-9._-]+", "_", label or "candidate").strip("._")[:60]
        or "candidate"
    )
    path = f"candidates/{safe}-{item.id[:8]}.vsp3"
    try:
        result = write_workspace_bytes(
            runtime.browser_call,
            path=path,
            data=data,
            sha256=item.content_hash,
            overwrite=False,
        )
    except Exception as error:  # noqa: BLE001 - archiving must not lose the build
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
    return {
        "archive_error": str(result.error)[:300],
        "archive_hint": hint,
        "archive_failure": result.data,
    }
