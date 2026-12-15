"""Isolated Python produces a candidate, never edits the bound page model."""
from __future__ import annotations

import json
import math
import re
from typing import Any, Literal

from pydantic import Field

from .common import Identifier, ScopeError, Strict, _descriptor, _result
from .limits import _BASE_TYPE, _CANDIDATE_TYPE
from .receipt_schemas import CatalogGeometry

_SCRIPT_DRAFT_TYPE = "python_script_draft"
_PYTHON_COMPACT_BUDGET_BYTES = 22_000


class PythonInput(Strict):
    snapshot_ref: Identifier = Field(
        default="blank",
        description="Frozen snapshot ref, 'blank' (auto-create blank base), or 'live' (freeze live browser tab).",
    )
    code: str = Field(min_length=1, max_length=64_000)
    render: Literal["ortho_4view", "detail_4view", "xray", "section_sheet", "blueprint_overlay"] | None = Field(
        default=None,
        description="Optional immediate post-build native render preset (saves a round-trip).",
    )
    render_options: dict[str, Any] | None = Field(
        default=None,
        description="Optional extra vsp_render options (style, exclude_geoms, highlight_geoms, area_ruling_ref, audit_level, tile).",
    )
    label: str | None = Field(default=None, min_length=1, max_length=120)
    decision_note: str | None = Field(default=None, max_length=400)
    max_solver_launches: int = Field(
        default=0,
        ge=0,
        le=40,
        description="Explicit upper bound for native solver launches. Reads/modeling need zero.",
    )


class ParameterChange(Strict):
    parm_id: Identifier
    geom_id: str = Field(max_length=160)
    geom_name: str = Field(max_length=256)
    group: str = Field(max_length=256)
    parm: str = Field(max_length=256)
    old: float = Field(allow_inf_nan=False)
    val: float = Field(allow_inf_nan=False)
    unit: Literal["native"]
    source: Literal["direct", "link_cascade", "unknown"]
    link: str | None = Field(default=None, max_length=256)


class ParameterReadback(Strict):
    status: Literal["complete", "partial"]
    adv_link_count: int | None = Field(ge=0)
    rows: list[ParameterChange] = Field(max_length=64)


class PythonReceipt(Strict):
    solver_launches: int | None = Field(default=None, ge=0, le=40)
    serialized_base_sha256: str | None = Field(default=None, pattern=r"^[a-f0-9]{64}$")
    snapshot_sha256: str

    def unchanged_from(self, source_hash: str) -> bool:
        return self.snapshot_sha256 in (source_hash, self.serialized_base_sha256)

    snapshot_base64: str | None = None
    snapshot_size: int | None = Field(default=None, ge=1)
    geometry_count: int = Field(ge=0, le=4096)
    geometry_types: list[str]
    geometries: list[CatalogGeometry] = Field(max_length=4096)
    stdout: str = Field(max_length=80_000)
    value: str = Field(max_length=80_000)
    profile: dict | None = None
    model_summary: dict[str, Any] | None = None
    summary_error: str | None = Field(default=None, max_length=4000)
    parameter_readback: ParameterReadback | None = None


def _extract_bbox(raw: Any) -> tuple[list[float], list[float]] | None:
    if not isinstance(raw, dict):
        return None
    lo, hi = raw.get("min"), raw.get("max")
    if (
        isinstance(lo, list)
        and isinstance(hi, list)
        and len(lo) == 3
        and len(hi) == 3
        and all(isinstance(v, (int, float)) and math.isfinite(float(v)) for v in lo + hi)
    ):
        return [float(v) for v in lo], [float(v) for v in hi]
    return None


def _bbox_distance(a: tuple[list[float], list[float]], b: tuple[list[float], list[float]]) -> float:
    alo, ahi = a
    blo, bhi = b
    d2 = 0.0
    for i in range(3):
        gap = max(0.0, blo[i] - ahi[i], alo[i] - bhi[i])
        d2 += gap * gap
    return math.sqrt(d2)


def _detect_anomalies(
    model_summary: dict[str, Any] | None,
    geometries: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """<1 ms structural anomaly detector on native model_summary readback."""
    summary_geoms = (model_summary or {}).get("geometries") if isinstance(model_summary, dict) else None
    rows = [row for row in (summary_geoms or []) if isinstance(row, dict)]
    if not rows:
        return []

    anomalies: list[dict[str, Any]] = []
    valid_boxes: list[tuple[dict[str, Any], tuple[list[float], list[float]]]] = []
    all_lo = [float("inf"), float("inf"), float("inf")]
    all_hi = [float("-inf"), float("-inf"), float("-inf")]

    for row in rows:
        gid = str(row.get("id") or "")
        name = str(row.get("name") or gid)
        gtype = str(row.get("type") or "").upper()
        sym = row.get("sym_planar")
        if gtype == "WING" and sym == 1:
            anomalies.append({
                "kind": "SYM_XY_ON_WING",
                "geom_id": gid,
                "name": name,
                "message": f"WING '{name}' has Sym_Planar_Flag=1 (SYM_XY vertical mirror across Z=0) instead of SYM_XZ (2).",
            })
        if gtype in {"BLANK", "POINT", "HUMAN", "CONFORMAL", "HINGE"}:
            continue
        bb = _extract_bbox(row.get("bbox"))
        if bb is None:
            continue
        lo, hi = bb
        spans = [hi[i] - lo[i] for i in range(3)]
        if max(spans) < 1e-4:
            anomalies.append({
                "kind": "ZERO_VOLUME_BBOX",
                "geom_id": gid,
                "name": name,
                "message": f"Geometry '{name}' ({gtype}) has a near-zero bounding box ({[round(s, 5) for s in spans]}).",
            })
            continue
        valid_boxes.append((row, bb))
        for i in range(3):
            all_lo[i] = min(all_lo[i], lo[i])
            all_hi[i] = max(all_hi[i], hi[i])

    if len(valid_boxes) >= 2 and all(math.isfinite(v) for v in all_lo + all_hi):
        overall_max_dim = max(all_hi[i] - all_lo[i] for i in range(3))
        gap_thresh = max(0.05, 0.04 * overall_max_dim)
        y_center_tol = max(0.02, 0.02 * overall_max_dim)

        for idx, (row, bb) in enumerate(valid_boxes):
            min_gap = min(
                _bbox_distance(bb, other_bb)
                for j, (_, other_bb) in enumerate(valid_boxes)
                if j != idx
            )
            if min_gap > gap_thresh:
                anomalies.append({
                    "kind": "DETACHED_PART",
                    "geom_id": str(row.get("id") or ""),
                    "name": str(row.get("name") or ""),
                    "gap": round(min_gap, 4),
                    "message": (
                        f"Geometry '{row.get('name')}' appears detached from all other parts "
                        f"(nearest bbox gap={min_gap:.3f} > {gap_thresh:.3f})."
                    ),
                })

            sym = row.get("sym_planar")
            copies = row.get("copies")
            lo, hi = bb
            one_sided = (lo[1] > y_center_tol) or (hi[1] < -y_center_tol)
            if one_sided and (sym in (0, None)) and (copies in (1, None)):
                y_mid = 0.5 * (lo[1] + hi[1])
                y_span = hi[1] - lo[1]
                gtype = str(row.get("type") or "").upper()
                # Odd-blade propellers (e.g. 3 blades at 0/120/240 deg) have asymmetric Y-bboxes relative to hub Y
                # by up to 0.25*D; allow 0.35*y_span when an opposite-side PROP twin of matching diameter exists.
                mirror_tol = max(0.2 * abs(y_mid), y_center_tol, 0.35 * y_span if gtype == "PROP" else 0.0)
                has_mirror_partner = any(
                    j != idx
                    and str(o_row.get("type") or "").upper() == gtype
                    and ((0.5 * (o_bb[0][1] + o_bb[1][1])) * y_mid < 0.0)
                    and abs((0.5 * (o_bb[0][1] + o_bb[1][1])) + y_mid) <= mirror_tol
                    and (gtype != "PROP" or abs((o_bb[1][1] - o_bb[0][1]) - y_span) <= max(0.15 * max(y_span, 1e-3), 0.05))
                    for j, (o_row, o_bb) in enumerate(valid_boxes)
                )
                if not has_mirror_partner:
                    anomalies.append({
                        "kind": "OFF_CENTER_UNMIRRORED",
                        "geom_id": str(row.get("id") or ""),
                        "name": str(row.get("name") or ""),
                        "y_range": [round(lo[1], 3), round(hi[1], 3)],
                        "message": (
                            f"Geometry '{row.get('name')}' is off-center (Y=[{lo[1]:.3f}, {hi[1]:.3f}]) "
                            "with no XZ symmetry or opposite-side twin."
                        ),
                    })

    return anomalies[:16]


def _build_model_receipt(
    model_summary: dict[str, Any] | None,
    geometries: list[dict[str, Any]],
) -> dict[str, Any]:
    summary = model_summary if isinstance(model_summary, dict) else {}
    summary_geoms = summary.get("geometries") if isinstance(summary.get("geometries"), list) else []
    by_id = {
        str(row.get("id")): row
        for row in summary_geoms
        if isinstance(row, dict) and row.get("id")
    }
    parts: list[dict[str, Any]] = []
    source_rows = summary_geoms if summary_geoms else geometries
    for row in source_rows[:48]:
        if not isinstance(row, dict):
            continue
        gid = str(row.get("id") or "")
        rich = by_id.get(gid, row)
        entry: dict[str, Any] = {
            k: str(rich[k])[:80]
            for k in ("id", "name", "type")
            if rich.get(k) not in (None, "")
        }
        parent = rich.get("parent_id") or rich.get("parent")
        if parent and parent != "NONE":
            entry["parent"] = str(parent)[:80]
        if rich.get("copies") is not None:
            entry["copies"] = rich["copies"]
        if rich.get("sym_planar") is not None:
            entry["sym_planar"] = rich["sym_planar"]
        bb = _extract_bbox(rich.get("bbox"))
        if bb is not None:
            lo, hi = bb
            entry["bbox"] = [round(v, 3) for v in (*lo, *hi)]
        parts.append(entry)

    receipt: dict[str, Any] = {
        "part_count": len(geometries) or len(parts),
        "parts": parts,
    }
    if len(source_rows) > 48:
        receipt["parts_omitted"] = len(source_rows) - 48
    wings: list[dict[str, Any]] = []
    for row in (summary.get("wings") or [])[:8]:
        if not isinstance(row, dict):
            continue
        w_entry: dict[str, Any] = {k: row[k] for k in ("id", "name", "span", "area", "ar", "mac") if k in row}
        wid = str(row.get("id") or "")
        rich_w = by_id.get(wid)
        copies = rich_w.get("copies") if isinstance(rich_w, dict) else None
        if isinstance(row.get("span"), (int, float)):
            w_entry["total_span"] = round(float(row["span"]), 4)
            if copies == 2:
                w_entry["semi_span"] = round(float(row["span"]) / 2.0, 4)
        if isinstance(row.get("area"), (int, float)):
            w_entry["total_area"] = round(float(row["area"]), 4)
            if copies == 2:
                w_entry["per_side_area"] = round(float(row["area"]) / 2.0, 4)
        wings.append(w_entry)
    if wings:
        receipt["wings"] = wings
    cgroups = [
        {
            **{k: row[k] for k in ("id", "name") if k in row},
            "parameters": dict(list((row.get("parameters") or {}).items())[:6]),
        }
        for row in (summary.get("control_groups") or [])[:8]
        if isinstance(row, dict)
    ]
    if cgroups:
        receipt["control_groups"] = cgroups
    adv_links = [
        {k: row[k] for k in ("id", "name") if k in row}
        for row in (summary.get("adv_links") or [])[:16]
        if isinstance(row, dict)
    ]
    if adv_links:
        receipt["adv_links"] = adv_links
    for key in ("vspaero", "units"):
        if key in summary:
            receipt[key] = summary[key]
    return receipt


def compact_python_data(data: dict[str, Any]) -> dict[str, Any]:
    """Bound the model-facing view to ~22 KB while protecting model_receipt, anomalies & script_ref."""
    result = dict(data)
    result["geometries"] = [
        {key: str(row[key])[:80] for key in ("id", "type", "name") if key in row}
        for row in data["geometries"][:48]
    ]
    summary = data.get("model_summary") or {}
    result["model_summary"] = {key: summary[key] for key in ("vspaero", "units") if key in summary}
    result["model_summary"]["wings"] = [
        {key: row[key] for key in ("id", "span", "area", "ar", "mac") if key in row}
        for row in summary.get("wings", [])[:8]
    ]
    result["model_summary"]["control_groups"] = [
        {
            **{key: row[key] for key in ("id", "name") if key in row},
            "parameters": dict(list((row.get("parameters") or {}).items())[:6]),
        }
        for row in summary.get("control_groups", [])[:8]
    ]
    stdout = data["stdout"].encode("utf-8")
    short_stdout = len(stdout) <= 6000
    result["stdout"] = stdout[:8000].decode("utf-8", errors="ignore")
    result["value"] = data["value"][:400]
    result["profile"] = None
    result["summary_error"] = (data.get("summary_error") or "")[:300] or None
    result["details_scope"] = (
        "Edit `/work/build.py` via fs_write(action='edit', old_text=..., text=...) and re-run run_python(runtime='vsp'); "
        "read saved evidence JSON inside run_python(runtime='engineering') via aerolib.artifacts.read_json(ref)."
    )
    result["stdout_chars"] = len(data["stdout"])
    result["stdout_truncated"] = len(result["stdout"]) < len(data["stdout"])

    def size() -> int:
        return len(json.dumps(result, ensure_ascii=False, separators=(",", ":")).encode())

    # Drop redundant mirrors first while preserving model_receipt, anomalies, script_ref & stdout.
    if size() > _PYTHON_COMPACT_BUDGET_BYTES:
        result["geometries"] = result["geometries"][:16]
        if not short_stdout:
            result["stdout"] = result["stdout"][:2000]
    if size() > _PYTHON_COMPACT_BUDGET_BYTES:
        result["geometries"] = []
        result["model_summary"] = {}
        result["value"] = result["value"][:120]
    if size() > _PYTHON_COMPACT_BUDGET_BYTES and isinstance(result.get("model_receipt"), dict):
        mr = dict(result["model_receipt"])
        parts = mr.get("parts")
        if isinstance(parts, list) and len(parts) > 24:
            dropped = len(parts) - 24
            mr["parts"] = parts[:24]
            mr["parts_omitted"] = int(mr.get("parts_omitted") or 0) + dropped
            result["model_receipt"] = mr
    while not short_stdout and size() > _PYTHON_COMPACT_BUDGET_BYTES and len(result["stdout"]) > 200:
        result["stdout"] = result["stdout"][: max(200, len(result["stdout"]) - 160)]
    if size() > _PYTHON_COMPACT_BUDGET_BYTES and isinstance(result.get("model_receipt"), dict):
        mr = dict(result["model_receipt"])
        parts = mr.get("parts")
        if isinstance(parts, list) and len(parts) > 12:
            dropped = len(parts) - 12
            mr["parts"] = parts[:12]
            mr["parts_omitted"] = int(mr.get("parts_omitted") or 0) + dropped
            result["model_receipt"] = mr
    if size() > _PYTHON_COMPACT_BUDGET_BYTES and isinstance(result.get("anomalies"), list) and len(result["anomalies"]) > 6:
        result["anomalies"] = result["anomalies"][:6]
    while size() > _PYTHON_COMPACT_BUDGET_BYTES and len(result["stdout"]) > 160:
        result["stdout"] = result["stdout"][: max(160, len(result["stdout"]) - 160)]
    diffs = result.get("parm_diff")
    if isinstance(diffs, list) and size() > _PYTHON_COMPACT_BUDGET_BYTES:
        shown = len(diffs)
        while shown > 0 and size() > _PYTHON_COMPACT_BUDGET_BYTES:
            shown -= 1
            result["parm_diff"] = diffs[:shown]
            result["parameter_diff_rows_omitted"] = len(diffs) - shown
    result["stdout_truncated"] = len(result["stdout"]) < len(data["stdout"])
    if result["stdout_truncated"]:
        result["next_action"] = (
            "stdout was truncated; do NOT re-run the same script to see more output. "
            "Read full saved stdout via aerolib.artifacts.read_json(python_evidence.artifact_ref) "
            "or inspect `/docs/api/vspkit` via fs_read."
        )
    return result


def _resolve_source_snapshot(tools, snapshot_ref: str):
    """Resolve explicit snapshot_ref, or auto-create 'blank' / freeze 'live' base."""
    ref = str(snapshot_ref or "blank").strip()
    if ref == "blank":
        from .request_schemas import NewBase

        res = tools.new_base(NewBase())
        base_id = (res.data or {}).get("base_ref") if getattr(res, "data", None) else None
        if not base_id:
            raise ScopeError("BASE_CREATE_FAILED", "Could not create blank base snapshot.", "Retry run_python(snapshot_ref='blank', ...).")
        return tools.project_snapshot(str(base_id)), str(base_id)
    if ref == "live":
        from .operation_schemas import Snapshot

        runtime = getattr(tools, "runtime", None)
        has_live = (
            runtime is None
            or (
                runtime.has_live_browser()
                if hasattr(runtime, "has_live_browser")
                else bool(getattr(runtime, "_browser_session", None))
            )
        )
        if not has_live:
            raise ScopeError(
                "BROWSER_UNAVAILABLE",
                "No live WebVSP browser tab is bound for snapshot_ref='live'.",
                "Use snapshot_ref='blank' (default) or pass an existing candidate_ref when running headless.",
            )
        res = tools.snapshot(Snapshot())
        base_id = (res.data or {}).get("base_ref") if getattr(res, "data", None) else None
        if not base_id:
            raise ScopeError(
                "BROWSER_UNAVAILABLE",
                "Could not freeze live browser tab for snapshot_ref='live'.",
                "Use snapshot_ref='blank' or an existing candidate_ref when running headless.",
            )
        return tools.project_snapshot(str(base_id)), str(base_id)
    return tools.project_snapshot(ref), None


def execute(tools, args: PythonInput, *, api: str = "python"):
    effective_code = args.code
    source, auto_base_ref = _resolve_source_snapshot(tools, args.snapshot_ref)

    draft = tools.save(
        _SCRIPT_DRAFT_TYPE,
        effective_code.encode("utf-8"),
        {
            "source_ref": source.id,
            "label": args.label or "Python script draft",
        },
        source.id,
    )

    # Fast syntax check only — real OpenVSP / vspkit runtime diagnostics replace brittle static AST guesses.
    import ast

    try:
        ast.parse(effective_code, filename="<vsp_python>")
    except SyntaxError as syn_err:
        line_no = int(syn_err.lineno or 1)
        raise ScopeError(
            "PYTHON_SYNTAX_ERROR",
            f"Python SyntaxError at line {line_no}: {syn_err.msg}",
            "Fix the syntax error and retry.",
            stage="preflight",
            script_ref=draft.id,
            **({"base_ref": auto_base_ref} if auto_base_ref else {}),
            errors=[{"line": line_no, "message": str(syn_err.msg)}],
            error_count=1,
            python_executions=0,
            python_usage_verified=True,
        ) from syn_err

    try:
        from app.agent3.component_library import (
            ComponentLibraryError,
            saved_component_payload,
        )

        try:
            components = saved_component_payload(tools.state, tools.project_id, effective_code)
        except ComponentLibraryError as error:
            raise ScopeError(
                error.code,
                str(error),
                "Reduce the saved component library to at most 20 files and 50 MB, or remove invalid component files before retrying.",
                python_executions=0,
                python_usage_verified=True,
            ) from error
        receipt = tools.browser(
            api,
            {
                **tools.payload(source),
                "code": effective_code,
                "model_name": tools.snapshot_label(source),
                "max_solver_launches": args.max_solver_launches,
                **({"components": components} if components else {}),
            },
            PythonReceipt,
        )
    except ScopeError as error:
        error.details.setdefault("script_ref", draft.id)
        if auto_base_ref:
            error.details.setdefault("base_ref", auto_base_ref)
        if error.code in {"PYTHON_EXEC_ERROR", "ISOLATED_OPERATION_FAILED"}:
            message = str(error)
            location = re.search(r"<(?:exec|string)>:(\d+)", message)
            lines = effective_code.splitlines()
            line = int(location[1]) if location else 0
            patch_hint = " Fix the failing statement before retrying; adding diagnostics after it cannot run."
            if 0 < line <= len(lines):
                patch_hint += f" Line {line}: {lines[line - 1].strip()[:220]}"

            if "Parameter ID is required" in message:
                error.next_action = (
                    "Check the lookup result before calling GetParmVal or SetParmValUpdate. "
                    "Use vsp.FindParm(geom_id, name, group), not (geom_id, group, name); "
                    "if the ID is empty, use vk.find_parms(geom_id, name) to confirm the exact group. "
                    "Retry on the same snapshot_ref with the corrected lookup."
                )
            elif "SetBasisUnits" in message and "AttributeError" in message:
                error.next_action = (
                    "Remove SetBasisUnits and retry on the same snapshot_ref. "
                    "Enter geometry and mass in the declared units." + patch_hint
                )
            elif "SetVSPAERODefaults" in message and "AttributeError" in message:
                error.next_action = (
                    "Remove SetVSPAERODefaults and use vk.configure_vspaero with the required settings."
                    + patch_hint
                )
            elif "Can't Find Control Surface Group" in message:
                error.next_action = (
                    "For a new control surface group, call vk.add_control_surface with mode and omit cs_group."
                    + patch_hint
                )
            elif "GetTotalNumSurfs expects a string argument" in message:
                error.next_action = (
                    'vk.add_* returns a dict. Extract result["geom_id"] before passing it to controls, mass or sets.'
                    + patch_hint
                )
            elif "AttributeError" in message and "module 'openvsp'" in message and "Geom" in message:
                error.next_action = (
                    "Use vsp.FindGeoms() for all geometry IDs, len(vsp.FindGeoms()) for the count, "
                    "and vsp.GetGeomName(gid) for names. Check the documented API for other operations."
                    + patch_hint
                )
            elif "AttributeError" in message and (
                "module 'openvsp'" in message or "'str' object has no attribute" in message
            ):
                error.next_action = (
                    "Use documented vk build helpers or valid OpenVSP 3.55.0 symbols; "
                    "check diagnostic.api_hint / context_lines above." + patch_hint
                )
            elif location:
                error.next_action = "The Python script failed, not the browser connection." + patch_hint
            elif "fs_write(" not in (error.next_action or ""):
                error.next_action = (error.next_action or "Fix the failing line in the script.") + patch_hint
        raise

    if receipt.geometry_count != len(receipt.geometries):
        from .validation import _invalid_host

        raise _invalid_host()
    data = tools._snapshot_bytes(receipt)
    geom_dicts = [item.model_dump() for item in receipt.geometries]
    metadata = {
        "base_ref": source.metadata.get("base_ref", source.id),
        **tools.apply_binding(
            tools.project_artifact(source.metadata.get("base_ref", source.id), _BASE_TYPE),
            "full_model",
        ),
        "model_ref": source.metadata.get("model_ref", "blank"),
        "derived_from": source.id,
        "parent_candidate_id": source.id,
        **({"decision_note": args.decision_note} if args.decision_note else {}),
        "label": args.label or "Python candidate",
        "geometry_count": receipt.geometry_count,
        "geometries": geom_dicts,
        "source": "isolated_python",
        "code": effective_code,
        "script_ref": draft.id,
    }
    if isinstance(receipt.model_summary, dict):
        if receipt.model_summary.get("modes"):
            metadata["configuration"] = {"modes": receipt.model_summary["modes"]}
        if receipt.model_summary.get("adv_links"):
            metadata["has_adv_links"] = True
    if receipt.parameter_readback is not None:
        readback = receipt.parameter_readback
        metadata["parameter_readback_status"] = readback.status
        metadata["parm_diff"] = [row.model_dump(exclude_none=True) for row in readback.rows]
        if readback.adv_link_count is not None:
            metadata["configuration_counts"] = {"adv_links": readback.adv_link_count}
            metadata["has_adv_links"] = readback.adv_link_count > 0
        metadata["parameter_diff_base"] = {"ref": source.id, "sha256": source.content_hash}
    model_receipt = _build_model_receipt(receipt.model_summary, geom_dicts)
    anomalies = _detect_anomalies(receipt.model_summary, geom_dicts)
    unchanged = receipt.unchanged_from(source.content_hash)
    if unchanged:
        # Read-only script: do NOT mint a duplicate candidate artifact or hijack latest_script_ref.
        candidate = source
        draft.metadata["read_only"] = True
        try:
            tools.state.database.save_artifact(draft)
        except Exception:
            pass
    else:
        if anomalies:
            metadata["anomaly_count"] = len(anomalies)
            metadata["anomalies"] = anomalies[:8]
        candidate = tools.save(_CANDIDATE_TYPE, data, metadata, source.id)
    effective_label = (args.label or tools.snapshot_label(source)) if unchanged else metadata["label"]
    result_data: dict[str, Any] = {
        "candidate_ref": candidate.id,
        **({"base_ref": auto_base_ref} if auto_base_ref else {}),
        "script_ref": draft.id,
        "script_base_ref": source.id,
        **(
            {
                "patch_tip": (
                    "For subsequent parameter/geometry tweaks, edit `/work/build.py` via "
                    "fs_write(action='edit', path='/work/build.py', old_text='...', text='...') "
                    "and re-run run_python(runtime='vsp', script_path='/work/build.py', snapshot_ref='blank')."
                )
            }
            if (not unchanged and args.code is not None and len(effective_code) >= 2500)
            else {}
        ),
        "source_sha256": source.content_hash,
        "serialized_base_sha256": receipt.serialized_base_sha256,
        "serialized_result_sha256": receipt.snapshot_sha256,
        "snapshot_sha256": candidate.content_hash,
        "label": effective_label,
        "geometry_count": receipt.geometry_count,
        "geometries": geom_dicts,
        "model_receipt": model_receipt,
        **({"anomalies": anomalies} if anomalies else {}),
        "apply_mode": "full_model",
        **(
            {key: metadata[key] for key in (
                "has_adv_links", "configuration_counts", "parameter_readback_status",
                "parm_diff", "parameter_diff_base",
            ) if key in metadata}
            if not unchanged else {}
        ),
        "stdout": receipt.stdout,
        "value": receipt.value,
        "profile": receipt.profile,
        "solver_launches": receipt.solver_launches,
        **(
            {"python_executions": 0, "python_usage_verified": True}
            if unchanged and (receipt.solver_launches or 0) == 0
            else {}
        ),
        "snapshot_unchanged": unchanged,
        **(
            {
                "effect_note": (
                    "Model bytes are identical to snapshot_ref (NO geometry or parameter edits were applied). "
                    "Do NOT treat this read-only run as a modified candidate if a geometry change was requested."
                )
            }
            if unchanged
            else {}
        ),
        "model_summary": receipt.model_summary,
        "summary_error": receipt.summary_error,
        "artifact": _descriptor(candidate),
        "analysis_status": "not_run",
        "runtime_scope": "Fresh native snapshot and Python globals; imported modules persist within this Agent run.",
    }
    if api == "python" and args.render is not None and receipt.geometry_count > 0:
        from .render_tool import RenderInput
        from .render_tool import execute as run_render

        ann_payload: dict[str, Any] = {"length_unit": "m"}
        if args.render == "xray":
            ann_payload["view_preset"] = "detail_4view"
            ann_payload["style"] = "xray"
        else:
            ann_payload["view_preset"] = args.render
            if args.render == "section_sheet":
                ann_payload["area_ruling_ref"] = "sears_haack"
        if isinstance(args.render_options, dict):
            for rk, rv in args.render_options.items():
                if rv is not None:
                    ann_payload[rk] = rv
        try:
            render_res = run_render(
                tools,
                RenderInput.model_validate({"snapshot_ref": candidate.id, "annotations": ann_payload}),
            )
            rdata = render_res.data or {}
            if rdata.get("view_image"):
                result_data["view_image"] = rdata["view_image"]
                result_data["model_identity"] = rdata.get("model_identity")
                result_data["render_summary"] = render_res.summary
            for audit_key in ("visual_check", "geometry_audit", "seam_audit", "mesh_quality", "slice_audit", "blueprint_diff"):
                if rdata.get(audit_key) is not None:
                    result_data[audit_key] = rdata[audit_key]
        except (ScopeError, ValueError) as render_err:
            result_data["render_error"] = str(render_err)[:400]
    if api == "python":
        evidence = tools.save(
            "native_python_json",
            json.dumps(
                {
                    **receipt.model_dump(exclude={"snapshot_base64"}),
                    "candidate_ref": candidate.id,
                    "script_ref": draft.id,
                    "code": effective_code,
                    "anomalies": anomalies,
                },
                ensure_ascii=False,
                allow_nan=False,
            ).encode(),
            {
                "source_ref": source.id,
                "candidate_ref": candidate.id,
                "script_ref": draft.id,
                "snapshot_sha256": candidate.content_hash,
                "label": metadata["label"],
                **({"read_only": True} if unchanged else {}),
            },
            source.id,
        )
        result_data["python_evidence"] = _descriptor(evidence)
        result_data = compact_python_data(result_data)
    summary_text = (
        "Executed read-only Python on an isolated native model (NO geometry changes; snapshot unchanged)"
        if unchanged
        else "Executed Python on an isolated native model and saved its candidate"
    )
    if anomalies:
        summary_text += f" [WARNING: {len(anomalies)} structural anomaly(s) detected]"
    check = result_data.get('visual_check') or {}
    if check.get('status') == 'flagged':
        summary_text += f" [Review before delivery: {check['issues']}]"
    return _result(summary_text, result_data, effect="no_change" if unchanged else "committed")
