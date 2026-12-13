"""Bound renderer-independent projections of native evidence (per-modality codecs)."""
from __future__ import annotations

import json
import math
from typing import Any

from app.agent3.convergence import (
    acceptable_convergence,
    convergence_summary,
    standard_convergence,
)


def _one(value):
    if isinstance(value, list) and len(value) == 1:
        return value[0]
    return value


def _compact_scalar(value):
    value = _one(value)
    if isinstance(value, float) and not math.isfinite(value):
        return None
    if isinstance(value, (int, float, str, bool)) or value is None:
        return value
    return None


def _convergence(rows):
    return convergence_summary(
        row.get("max_log10_residual") if isinstance(row, dict) else None
        for row in (rows or [])
    )


def _reference(data):
    sweep = data.get("sweep_inputs") or {}
    keys = ("AlphaStart", "AlphaEnd", "AlphaNpts", "BetaStart", "BetaEnd", "BetaNpts",
            "MachStart", "MachEnd", "MachNpts", "ReCref", "ReCrefEnd", "ReCrefNpts",
            "Sref", "bref", "cref", "Xcg", "Ycg", "Zcg", "Vinf", "Rho",
            "WakeNumIter", "RefFlag", "GeomSet", "ThinGeomSet")
    compact = {key: sweep[key] for key in keys if key in sweep}
    if compact:
        return compact
    return data.get("reference")


_THIN_SWEEP_REPAIR = (
    "For thin-only VLM, use GeomSet=-1, ThinGeomSet=<lifting-only set>, RefFlag=0 and positive Sref, bref and cref. "
    "Exclude thick fuselage/body, verify set membership and references, and do not repeat identical inputs."
)


def _convergence_hint(analysis: str, data: dict[str, Any], reference: dict[str, Any]) -> dict[str, Any] | None:
    """Turn failed native convergence into bounded, actionable diagnostics."""
    residuals: list[float | None] = []
    failed_cases = negative_drag_cases = nonfinite_cases = 0
    if analysis == "vspaero_stability":
        histories = data.get("convergence") or []
        residuals = [row.get("max_log10_residual") if isinstance(row, dict) else None
                     for row in histories]
        for case in data.get("stability") or []:
            fields = case.get("fields") if isinstance(case, dict) else None
            values = (fields or {}).get("CD_Total")
            if isinstance(values, list) and values and isinstance(values[0], (int, float)) and values[0] < 0:
                negative_drag_cases += 1
        failed_cases = max(
            sum(not standard_convergence(value) for value in residuals),
            negative_drag_cases,
        )
    elif analysis == "vspaero_sweep":
        if isinstance(data.get("trim"), dict):
            trim = data["trim"]
            cases = data.get("cases") or []
            neg_drag = sum(
                isinstance(row, dict) and isinstance(row.get("cd"), (int, float)) and row["cd"] < 0
                for row in cases
            )
            res_vals = [
                row.get("log10_max_residual")
                for row in cases
                if isinstance(row, dict) and isinstance(row.get("log10_max_residual"), (int, float))
                and math.isfinite(float(row["log10_max_residual"]))
            ]
            max_res = max(res_vals) if res_vals else None
            inner_ok = True if max_res is None else standard_convergence(max_res)
            if neg_drag:
                return {
                    "status": "invalid_nonphysical",
                    "max_log10_residual": max_res,
                    "failed_cases": 1,
                    "negative_drag_cases": neg_drag,
                    "nonfinite_cases": 0,
                    "actions": [
                        "Do not use negative-drag trimmed evidence; inspect geometry-set selection and intersections before rerunning."
                    ],
                    "evidence_scope": "Trimmed coefficients require non-negative drag and converged trim/wake residuals.",
                }
            if trim.get("converged") and inner_ok:
                return None
            actions = []
            if not trim.get("converged"):
                actions.append(
                    f"VSPAERO -trim ended with L2Res={trim.get('l2_residual')} above tolerance={trim.get('tolerance')} "
                    f"after {trim.get('iterations')} iterations (AoA={trim.get('alpha_deg')}, def={trim.get('deflection_deg')}). "
                    "Increase trim.max_iterations (up to 25), check CG/pitch-authority sign, or adjust starting AlphaStart closer to trim."
                )
            if not inner_ok:
                actions.append(
                    f"Trim converged in outer loop, but inner VLM wake residual log10_max_residual={max_res} exceeds -2.0; "
                    "increase WakeNumIter (e.g. 16-24) before relying on trimmed CD/L/D."
                )
            return {
                "status": "unconverged",
                "max_log10_residual": max_res,
                "failed_cases": 1,
                "negative_drag_cases": 0,
                "nonfinite_cases": 0,
                "actions": actions,
                "evidence_scope": "Trim convergence requires final L2Res <= requested TrimTolerance and inner VLM log10_max_residual <= -2.0 when reported.",
            }
        cases = data.get("cases") or []
        residuals = [row.get("log10_max_residual") if isinstance(row, dict) else None
                     for row in cases]
        negative_drag_cases = sum(
            isinstance(row, dict) and isinstance(row.get("cd"), (int, float)) and row["cd"] < 0
            for row in cases
        )
        nonfinite_cases = sum(
            isinstance(row, dict) and isinstance(row.get("invalid"), str)
            and "non-finite" in row["invalid"].lower()
            for row in cases
        )
        failed_cases = sum(
            not isinstance(row, dict)
            or bool(row.get("invalid"))
            or not standard_convergence(row.get("log10_max_residual"))
            or isinstance(row.get("cd"), (int, float)) and row["cd"] < 0
            for row in cases
        )
    else:
        return None

    numeric = [value for value in residuals if isinstance(value, (int, float)) and math.isfinite(value)]
    missing = len(numeric) != len(residuals)
    max_residual = max(numeric) if numeric else None
    unconverged = missing or not residuals or not standard_convergence(max_residual)
    if not unconverged and failed_cases == 0:
        return None

    sweep_inputs = data.get("sweep_inputs") or {}
    merged = {**reference, **sweep_inputs}
    geom_set = merged.get("GeomSet")
    ref_flag = merged.get("RefFlag", merged.get("ref_flag"))
    sref = merged.get("Sref", merged.get("sref"))
    wake = merged.get("WakeNumIter")
    actions = []
    if nonfinite_cases and (
        geom_set != -1 or ref_flag not in (None, 0) or not isinstance(sref, (int, float))
        or not math.isfinite(sref) or sref <= 0
    ):
        actions.append('VSPAERO returned non-finite coefficients. ' + _THIN_SWEEP_REPAIR)
    elif isinstance(geom_set, (int, float)) and geom_set >= 0:
        actions.append(
            "Use VLM for uncut lifting surfaces: configure_vspaero(mode='vlm') "
            "(separate wing-only thin set, thick bodies excluded), or explicitly set "
            "GeomSet=-1 and ThinGeomSet=<wing_set>, then freeze and rerun."
        )
    if isinstance(wake, (int, float)) and wake < 15:
        actions.append(
            "If wake settings may change, try WakeNumIter 20-32 and NumWakeNodes 16 with the same flow settings."
        )
    if negative_drag_cases:
        actions.append(
            "Do not use negative-drag evidence; inspect geometry-set selection and intersections before rerunning."
        )
    if not actions:
        if not negative_drag_cases and not nonfinite_cases and not missing and acceptable_convergence(max_residual):
            actions.append(
                "Residual grade is 'coarse' (<= -0.05): already accepted by al.buildup(...). "
                "Disclose the coarse residual grade candidly and proceed without re-running or increasing WakeNumIter."
            )
        else:
            actions.append(
                "Make at most ONE bounded diagnostic retry (e.g. narrow alpha range or WakeNumIter 24-32 without rebuilding geometry) "
                "if stronger convergence is needed; if finite physical coefficients remain at exploratory residual grade "
                "(common on high-sweep LERX/delta wake roll-up), disclose the residual grade candidly and proceed rather than looping."
            )
    hint_status = (
        "invalid_nonphysical"
        if (negative_drag_cases or nonfinite_cases)
        else ("coarse_acceptable" if (not missing and acceptable_convergence(max_residual)) else "unconverged")
    )
    return {
        "status": hint_status,
        "max_log10_residual": max_residual,
        "failed_cases": failed_cases,
        "negative_drag_cases": negative_drag_cases,
        "nonfinite_cases": nonfinite_cases,
        "actions": actions,
        "evidence_scope": "Standard convergence requires all native residuals at or below -2. Coarse residuals (<= -0.05) are accepted for preliminary buildup when disclosed.",
    }


def _base_digest(evidence: dict[str, Any], products: list[dict[str, Any]]) -> tuple[dict[str, Any], dict[str, Any]]:
    data = evidence.get("data") or {}
    digest: dict[str, Any] = {
        "analysis": evidence.get("analysis"),
        "native_analysis": evidence.get("native_analysis"),
        "snapshot_sha256": evidence.get("snapshot_sha256"),
        "solver_launches": evidence.get("solver_launches"),
        "reference": _reference(data),
        "warnings": [str(item)[:240] for item in (evidence.get("warnings") or [])[:8]],
        "products": [
            {
                "name": str(item.get("name", ""))[:128],
                "artifact_ref": item.get("artifact_ref"),
                **({"size_bytes": item["size_bytes"]} if "size_bytes" in item else {}),
                **({"sha256": item["sha256"]} if "sha256" in item else {}),
                **({"verification": item["verification"]} if "verification" in item else {}),
            }
            for item in products[:6]
        ],
        "artifact_ref": (evidence.get("evidence") or {}).get("artifact_ref"),
    }
    return digest, data


def _bound_digest(digest: dict[str, Any]) -> dict[str, Any]:
    """Preserve the full receipt in its artifact while bounding every modality (<6 KiB).

    Trim bulky secondary payloads (duplicate product sha256, spanwise sections, mass component
    lists) BEFORE ever popping alpha sweep cases or stability rows so complete polars survive.
    """
    budget = 5600
    hard_budget = 6000

    def _size() -> int:
        return len(json.dumps(digest, ensure_ascii=False, default=str).encode())

    if _size() > budget and isinstance(digest.get("products"), list):
        digest["products"] = [
            {k: v for k, v in item.items() if k != "sha256"} if isinstance(item, dict) else item
            for item in digest["products"]
        ]
    if isinstance(digest.get("spanwise"), dict) and isinstance(digest["spanwise"].get("sections"), list):
        while _size() > budget and len(digest["spanwise"]["sections"]) > 1:
            digest["spanwise"]["sections"].pop()
        if _size() > budget:
            digest["spanwise"] = {"omitted": True, "reason": "Read full spanwise distribution from artifact_ref."}
    if isinstance(digest.get("mass_properties"), dict) and isinstance(digest["mass_properties"].get("components"), list):
        # For combined CompGeom/MassProp, don't let the separate wetted-area
        # preview squeeze the load manifest down to one or two components.
        mp = digest["mass_properties"]
        while _size() > budget and len(digest.get("components", [])) > 1:
            digest["components"].pop()
        while _size() > budget and len(mp["components"]) > 1:
            mp["components"].pop()
            mp["components_truncated"] = True
    if isinstance(digest.get("cp_slices"), dict) and isinstance(digest["cp_slices"].get("slices"), list):
        while _size() > budget and len(digest["cp_slices"]["slices"]) > 1:
            digest["cp_slices"]["slices"].pop()
    for key in ('products', 'warnings', 'rotors', 'groups', 'actuator_disks', 'geometry_cases', 'components', 'native_fields', 'rows', 'cases'):
        while _size() > budget and len(digest.get(key, [])) > 1:
            digest[key].pop()
    if _size() > hard_budget:
        digest = {key: digest[key] for key in ('analysis', 'snapshot_sha256', 'artifact_ref', 'reference', 'warnings')}
        digest['details'] = 'Read the artifact JSON path for this large analysis; no solver rerun is needed.'
    return digest


def _attach_vspaero_setup(digest: dict[str, Any], evidence: dict[str, Any], data: dict[str, Any], analysis: str) -> dict[str, Any]:
    digest["configuration"] = data.get("configuration")
    sweep = (evidence.get("effective_inputs") or {}).get("sweep") or {}
    digest["effective_setup"] = {key: sweep[key] for key in (
        "GeomSet", "ThinGeomSet", "RefFlag", "Sref", "bref", "cref", "Xcg", "Ycg", "Zcg",
        "AlphaStart", "AlphaEnd", "AlphaNpts", "MachStart", "BetaStart", "ReCref", "Vinf", "Rho",
    ) if key in sweep}
    reference = digest["reference"]
    hint = _convergence_hint(analysis, data, reference if isinstance(reference, dict) else {})
    if hint:
        digest["convergence_hint"] = hint
    return sweep


def summarize_stability(evidence: dict[str, Any], products: list[dict[str, Any]]) -> dict[str, Any]:
    digest, data = _base_digest(evidence, products)
    sweep = _attach_vspaero_setup(digest, evidence, data, "vspaero_stability")
    rows = []
    for item in (data.get("stability") or [])[:12]:
        fields = item.get("fields") or {}
        derivs = item.get("derivatives") if isinstance(item.get("derivatives"), dict) else None

        def value(key: str, _fields: dict[str, Any] = fields) -> Any:
            return _compact_scalar(_fields.get(key))

        cs_list = []
        if derivs and isinstance(derivs.get("control_surfaces"), list):
            for cs in derivs["control_surfaces"][:6]:
                cs_list.append({
                    k: cs.get(k) for k in ("name", "index", "CL_d", "CD_d", "CMm_d", "CMl_d", "CMn_d")
                    if cs.get(k) is not None
                })
        else:
            std = {"Alpha", "Beta", "Mach", "Total", "U", "p", "q", "r"}
            for k in sorted(fields):
                if k.startswith("CL_") and k[3:] not in std:
                    g = k[3:]
                    cs_list.append({
                        "name": g,
                        "CL_d": value(f"CL_{g}"), "CD_d": value(f"CD_{g}"),
                        "CMm_d": value(f"CMm_{g}") if value(f"CMm_{g}") is not None else value(f"CMy_{g}"),
                        "CMl_d": value(f"CMl_{g}"), "CMn_d": value(f"CMn_{g}"),
                    })
        ac = fields.get("AerodynamicCenter")
        x_np = value("X_np")
        if x_np is None and isinstance(ac, list) and len(ac) >= 1 and isinstance(ac[0], (int, float)) and math.isfinite(ac[0]):
            x_np = round(float(ac[0]), 7)
        sm_val = value("SM")
        if sm_val is None and x_np is not None:
            xcg_ref = sweep.get("Xcg")
            cref_ref = sweep.get("cref")
            if (
                isinstance(xcg_ref, (int, float))
                and isinstance(cref_ref, (int, float))
                and math.isfinite(xcg_ref)
                and math.isfinite(cref_ref)
                and cref_ref > 1e-6
            ):
                sm_val = round((x_np - float(xcg_ref)) / float(cref_ref), 7)
        req_alpha = fields.get("requested_alpha_deg")
        alpha_deg = (
            round(float(req_alpha), 5)
            if isinstance(req_alpha, (int, float)) and math.isfinite(req_alpha)
            else value("FC_AoA_")
        )
        row = {
            "alpha_deg": alpha_deg, "beta_deg": value("FC_Beta_"),
            "CL": value("CL_Total"), "CD": value("CD_Total"), "CMy": value("CMy_Total"),
            "CL_alpha": value("CL_Alpha"), "CMy_alpha": value("CMy_Alpha"), "CMm_alpha": value("CMm_Alpha"),
            "X_np": x_np, "SM": sm_val,
            "CS_beta": value("CS_Beta"), "Cl_beta": value("CMl_Beta"), "Cn_beta": value("CMn_Beta"),
            "Cl_p": value("CMl_p"), "Cm_q": value("CMm_q"), "Cn_r": value("CMn_r"),
            "Cl_r": value("CMl_r"), "Cn_p": value("CMn_p"), "CL_q": value("CL_q"),
            "Cmq": value("CMm_q"), "Cnr": value("CMn_r"),
        }
        if isinstance(ac, list) and len(ac) == 3 and all(isinstance(v, (int, float)) and math.isfinite(v) for v in ac):
            row["aerodynamic_center"] = [round(float(v), 5) for v in ac]
        if isinstance(fields.get("mode"), str):
            row["mode"] = fields["mode"]
        if cs_list:
            row["control_surfaces"] = cs_list[:6]
        rows.append(row)
    digest["rows"] = rows
    digest["row_count"] = len(data.get("stability") or [])
    mach_eff = (digest.get("effective_setup") or {}).get("MachStart")
    if isinstance(mach_eff, (int, float)) and mach_eff >= 1.0 and any(
        isinstance(r.get("CL_alpha"), (int, float)) and r["CL_alpha"] <= 0.1 for r in rows
    ):
        digest.setdefault("warnings", []).append(
            f"WARNING: Supersonic Mach={mach_eff:.2f} VSPAERO VLM returned non-physical CL_alpha <= 0.1 /rad "
            "(X_np/SM invalid). Use native wave_drag for Ma > 1.0 zero-lift wave drag, and run vspaero_sweep/"
            "vspaero_stability at subsonic/transonic Mach <= 0.90."
        )
    digest["convergence"] = _convergence(data.get("convergence"))
    if isinstance(data.get("actuator_disks"), list) and data["actuator_disks"]:
        digest["actuator_disks"] = data["actuator_disks"][:8]
    digest["solver"] = {key: data["solver"].get(key) for key in ("exitCode", "version", "args") if isinstance(data.get("solver"), dict) and key in data["solver"]}
    return _bound_digest(digest)


def summarize_sweep(evidence: dict[str, Any], products: list[dict[str, Any]]) -> dict[str, Any]:
    digest, data = _base_digest(evidence, products)
    _attach_vspaero_setup(digest, evidence, data, "vspaero_sweep")
    cases = []
    for item in (data.get("cases") or [])[:16]:
        cases.append({key: item.get(key) for key in (
            "alpha_deg", "beta_deg", "mach", "reynolds", "cl", "cd", "cdi", "cdi_wake",
            "cmy", "cmz", "ld", "deflection_deg", "log10_max_residual", "converged") if key in item})
    digest["cases"] = cases
    digest["case_count"] = len(data.get("cases") or [])
    if isinstance(data.get("trim"), dict):
        trim = data["trim"]
        digest["trim"] = {
            k: trim.get(k)
            for k in ("converged", "tolerance", "iterations", "alpha_deg", "deflection_deg", "cl", "cm", "l2_residual")
            if k in trim
        }
    conv = _convergence(
        [{"max_log10_residual": row.get("log10_max_residual")}
         for row in (data.get("cases") or [])]
    )
    if isinstance(data.get("trim"), dict):
        trim = data["trim"]
        neg_drag = any(isinstance(row.get("cd"), (int, float)) and row["cd"] < 0 for row in cases)
        inner_ok = True if conv.get("max_log10_residual") is None else bool(conv.get("standard_converged"))
        conv = {
            **conv,
            "trim_converged": bool(trim.get("converged")),
            "trim_l2_residual": trim.get("l2_residual"),
            "standard_converged": bool(trim.get("converged")) and inner_ok and not neg_drag,
        }
    digest["convergence"] = conv
    eligible = [r for r in cases
                if not r.get("invalid") and standard_convergence(r.get("log10_max_residual"))
                and isinstance(r.get("ld"), (int, float))]
    digest["max_ld_case"] = max(eligible, key=lambda r: r['ld']) if eligible else None
    sections = []
    for item in (data.get("spanwise_loads") or [])[:6]:
        fields = item.get("fields") or {}
        cl = [v for v in (fields.get("cl") or []) if isinstance(v, (int, float)) and math.isfinite(v)]
        cd = [v for v in (fields.get("cd") or []) if isinstance(v, (int, float)) and math.isfinite(v)]
        cmy = [v for v in (fields.get("cmy") or []) if isinstance(v, (int, float)) and math.isfinite(v)]
        entry: dict[str, Any] = {
            "id": item.get("id"),
            "alpha_deg": item.get("alpha_deg") if item.get("alpha_deg") is not None else _compact_scalar(fields.get("FC_AoA_")),
            "points": len(fields.get("cl") or []),
            "cl_min": round(min(cl), 5) if cl else None, "cl_max": round(max(cl), 5) if cl else None,
            "cd_min": round(min(cd), 5) if cd else None, "cd_max": round(max(cd), 5) if cd else None,
            "cmy_min": round(min(cmy), 5) if cmy else None, "cmy_max": round(max(cmy), 5) if cmy else None,
        }
        if isinstance(item.get("surfaces"), list) and item["surfaces"]:
            entry["surfaces"] = [
                {
                    k: (round(s[k], 5) if isinstance(s.get(k), float) else s.get(k))
                    for k in ("vortex_sheet", "points", "y_min", "y_max", "cl_max", "root_bending_moment_coeff")
                    if k in s
                }
                for s in item["surfaces"][:4]
            ]
        sections.append(entry)
    digest["spanwise"] = {"section_count": len(data.get("spanwise_loads") or []), "sections": sections}
    if isinstance(data.get("cp_slices"), list) and data["cp_slices"]:
        digest["cp_slices"] = {
            "slice_count": len(data["cp_slices"]),
            "slices": [
                {
                    k: (round(s[k], 5) if isinstance(s.get(k), float) else s.get(k))
                    for k in ("axis", "location", "case", "alpha_deg", "mach", "point_count", "cp_min", "cp_max")
                    if k in s
                }
                for s in data["cp_slices"][:16]
            ],
        }
    if isinstance(data.get("rotors"), list) and data["rotors"]:
        digest["rotors"] = data["rotors"][:8]
    if isinstance(data.get("groups"), list) and data["groups"]:
        digest["groups"] = data["groups"][:8]
    if isinstance(data.get("actuator_disks"), list) and data["actuator_disks"]:
        digest["actuator_disks"] = data["actuator_disks"][:8]
    digest["solver"] = {key: data["solver"].get(key) for key in ("exitCode", "version", "args") if isinstance(data.get("solver"), dict) and key in data["solver"]}
    return _bound_digest(digest)


def _valid_station(cg: Any) -> bool:
    return isinstance(cg, (list, tuple)) and len(cg) == 3 and all(
        type(value) in (int, float) and math.isfinite(value) for value in cg
    )


def _coincident_point_masses(components: list[dict[str, Any]], cg_m: Any) -> list[dict[str, Any]]:
    """Flag shared stations, not duplicate weight. Only compare copies of the same geom."""
    stations: dict[tuple[str, float, float, float], dict[str, Any]] = {}
    for comp in components:
        gid, cg = comp.get('geom_id'), comp.get('cg')
        if not isinstance(gid, str) or not gid or not str(comp.get('name')).endswith('_pm'):
            continue
        if not _valid_station(cg):
            continue
        key = (gid, cg[0], cg[1], cg[2])
        group = stations.setdefault(key, {
            'geom_id': gid, 'name': comp['name'], 'cg': cg, 'copy_count': 0, 'subtotal_mass_kg': 0.0,
        })
        group['copy_count'] += 1
        group['subtotal_mass_kg'] += float(comp['mass_kg'])
    groups = [group for group in stations.values() if group['copy_count'] > 1][:12]
    if _valid_station(cg_m):
        for group in groups:
            # The copies coincide with each other, not necessarily with the vehicle's roll axis.
            _, y, z = group['cg']
            dy, dz = y - cg_m[1], z - cg_m[2]
            offset_ixx = group['subtotal_mass_kg'] * (dy * dy + dz * dz)
            if math.isfinite(offset_ixx):
                group['dy_from_vehicle_cg_m'] = dy
                group['dz_from_vehicle_cg_m'] = dz
                group['ixx_offset_about_vehicle_cg_kg_m2'] = offset_ixx
    return groups


def summarize_comp_mass(evidence: dict[str, Any], products: list[dict[str, Any]]) -> dict[str, Any]:
    digest, data = _base_digest(evidence, products)
    digest["totals"] = data.get("totals")
    mp = data.get("mass_properties")
    if isinstance(mp, dict):
        compact_mp = {k: mp[k] for k in ("mass_kg", "cg", "total_volume", "length_unit", "inertia_unit",
                                         "inertia_kg_length2", "component_masses_kg", "mass_set",
                                         "excluded_point_mass_geoms", "approximation") if k in mp}
        if isinstance(mp.get("components"), list):
            def _mass_val(comp: dict[str, Any]) -> float:
                raw_m = comp.get("mass_kg")
                try:
                    val = float(raw_m) if raw_m is not None else 0.0
                except (TypeError, ValueError):
                    return 0.0
                return val if math.isfinite(val) else 0.0

            raw_comps = [c for c in mp["components"] if isinstance(c, dict)]
            nonzero = sorted(
                (c for c in raw_comps if abs(_mass_val(c)) > 1e-9),
                key=lambda c: abs(_mass_val(c)),
                reverse=True,
            )
            zero_count = len(raw_comps) - len(nonzero)
            kept = nonzero[:24] if nonzero else raw_comps[:12]
            compact_mp["components"] = [
                {k: c[k] for k in ("name", "geom_id", "mass_kg", "cg", "volume") if k in c}
                for c in kept
            ]
            if len(nonzero) > len(kept):
                compact_mp["components_truncated"] = True
            if zero_count > 0:
                compact_mp["zero_mass_shell_count"] = zero_count
            coincident = _coincident_point_masses(nonzero, mp.get('cg') if mp.get('length_unit') == 'm' else None)
            if coincident:
                compact_mp['coincident_point_masses'] = coincident
                digest['warnings'].append(
                    'Shared stations do not imply double counting or zero Ixx. Use reported offsets from vehicle CG: '
                    'subtotal mass * (dy² + dz²), excluding intrinsic inertia. Actual inertia and direction of error are unknown.'
                )
            by_name: dict[str, list[float]] = {}
            for c in nonzero:
                nm = str(c.get("name") or "")
                if nm.endswith("_pm"):
                    by_name.setdefault(nm, []).append(_mass_val(c))
            sym_dups = [
                {"name": nm, "copy_count": len(vals), "each_mass_kg": round(vals[0], 3), "subtotal_mass_kg": round(sum(vals), 3)}
                for nm, vals in by_name.items()
                if len(vals) >= 2
            ][:12]
            if sym_dups:
                compact_mp["symmetric_point_mass_copies"] = sym_dups
                sample = ", ".join(f"{d['name']} x{d['copy_count']}={d['subtotal_mass_kg']:g} kg" for d in sym_dups[:4])
                digest["warnings"].append(
                    f"Mass-copy note: OpenVSP applies PointMass per surface copy (XZ mirrors and multi-blade props: {sample}). "
                    "Use vk.set_mass_props(gid, mass_kg=...) which auto-divides by GetTotalNumSurfs, or divide manual PointMass by total copies."
                )
        digest["mass_properties"] = compact_mp
    else:
        digest["mass_properties"] = mp
    digest["wetted_reference_ratio"] = data.get("wetted_reference_ratio")
    digest["components"] = [
        {key: item.get(key) for key in ("name", "type", "wet_area", "theoretical_area", "wet_volume", "theoretical_volume", "volume", "mass") if key in item}
        for item in (data.get("components") or [])[:12]
    ]
    digest["component_count"] = len(data.get("components") or [])
    return _bound_digest(digest)


def summarize_parasite_drag(evidence: dict[str, Any], products: list[dict[str, Any]]) -> dict[str, Any]:
    digest, _ = _base_digest(evidence, products)
    objects = (evidence.get("results") or {}).get("objects") or []
    pd_obj = next((obj for obj in objects if obj.get("name") == "Parasite_Drag"), None)
    pd_fields = (
        {
            field["name"]: _compact_scalar(field.get("value"))
            for field in pd_obj.get("fields", [])
            if _compact_scalar(field.get("value")) is not None
        }
        if pd_obj
        else {}
    )
    eff = evidence.get("effective_inputs") or {}
    digest["freestream"] = {
        "sref": pd_fields.get("FC_Sref"),
        "mach": pd_fields.get("FC_Mach"),
        "vinf": pd_fields.get("FC_Vinf"),
        "rho": pd_fields.get("FC_Rho"),
        "re_per_length": pd_fields.get("Re_L"),
        "altitude": pd_fields.get("FC_Alt"),
    }
    digest["drag"] = {
        "total_cd0": pd_fields.get("Total_CD_Total"),
        "equivalent_flat_plate_area": pd_fields.get("Total_f_Total"),
        "equivalent_flat_plate_area_unit": pd_fields.get("f_Label"),
        "excres_cd": pd_fields.get("Excres_CD_Total"),
    }
    # Manual Re/L mode need not specify a physical density or airspeed.
    # Use native result labels as the unit authority, not requested settings.
    if (
        pd_fields.get("FreestreamPropChoice") in (0, 1, 2, 3, 4)
        and pd_fields.get("Sref_Label") == "S_ref (m^2)"
        and pd_fields.get("Vinf_Label") == "Vinf (m/s)"
        and pd_fields.get("Rho_Label") == "Density (kg/m^3)"
    ):
        sref, vinf, rho, cd0 = (pd_fields.get(key) for key in ("FC_Sref", "FC_Vinf", "FC_Rho", "Total_CD_Total"))
        if all(type(value) in (int, float) for value in (sref, vinf, rho, cd0)) and sref > 0 and vinf >= 0 and rho > 0 and cd0 >= 0:
            dynamic_pressure_pa = 0.5 * rho * vinf * vinf
            force_n = dynamic_pressure_pa * (cd0 * sref)
            if math.isfinite(force_n):
                digest["freestream"]["dynamic_pressure_pa"] = dynamic_pressure_pa
                digest["drag"]["parasite_force_n"] = force_n
    if pd_obj:
        raw_map = {f.get("name"): f.get("value") for f in pd_obj.get("fields", []) if isinstance(f, dict)}
        labels = raw_map.get("Comp_Label") if isinstance(raw_map.get("Comp_Label"), list) else []
        cds = raw_map.get("Comp_CD") if isinstance(raw_map.get("Comp_CD"), list) else []
        ffs = raw_map.get("Comp_FFOut") if isinstance(raw_map.get("Comp_FFOut"), list) else []
        swets = raw_map.get("Comp_Swet") if isinstance(raw_map.get("Comp_Swet"), list) else []
        if labels and cds:
            def _finite_float(raw: Any) -> float | None:
                val = _compact_scalar(raw)
                if isinstance(val, (int, float)) and not isinstance(val, bool) and math.isfinite(float(val)):
                    return float(val)
                return None

            comp_rows = []
            for idx, lab in enumerate(labels):
                cd_v = _finite_float(cds[idx]) if idx < len(cds) else None
                if cd_v is None:
                    continue
                row: dict[str, Any] = {"name": str(lab)[:64], "cd0": round(cd_v, 6)}
                ff_v = _finite_float(ffs[idx]) if idx < len(ffs) else None
                if ff_v is not None:
                    row["ff"] = round(ff_v, 3)
                sw_v = _finite_float(swets[idx]) if idx < len(swets) else None
                if sw_v is not None:
                    row["swet"] = round(sw_v, 4)
                comp_rows.append(row)
            comp_rows.sort(key=lambda r: float(r.get("cd0") or 0.0), reverse=True)
            if comp_rows:
                digest["components"] = comp_rows[:12]
                # Flag a dominant term with an unusually high form factor for
                # review. This is a screening heuristic, not a solver rejection.
                leading = comp_rows[0]
                total = digest.get("drag", {}).get("total_cd0")
                if (isinstance(total, (int, float)) and total > 0 and len(comp_rows) > 1
                        and leading.get("ff", 0) >= 10 and leading["cd0"] >= 0.5 * total):
                    digest["drag"]["review_required"] = {
                        "component": leading["name"], "form_factor": leading["ff"],
                        "fraction_of_total_cd0": round(leading["cd0"] / total, 4),
                        "reason": "One high-form-factor component dominates modeled drag. Check its geometry, "
                                  "reference length, drag correlation and flight configuration before sizing. "
                                  "Report sensitivity, not a general feasibility verdict; do not silently drop it.",
                    }
    digest["units"] = {
        "LengthUnit": _compact_scalar(eff.get("LengthUnit")),
        "VelocityUnit": _compact_scalar(eff.get("VelocityUnit")),
        "AltLengthUnit": _compact_scalar(eff.get("AltLengthUnit")),
        "FreestreamPropChoice": _compact_scalar(eff.get("FreestreamPropChoice")),
        "Vinf_Label": pd_fields.get("Vinf_Label"),
        "Sref_Label": pd_fields.get("Sref_Label"),
        "Rho_Label": pd_fields.get("Rho_Label"),
        "Alt_Label": pd_fields.get("Alt_Label"),
    }
    digest["effective_inputs"] = {
        key: _compact_scalar(eff.get(key))
        for key in ("LengthUnit", "VelocityUnit", "AltLengthUnit", "FreestreamPropChoice",
                    "Altitude", "Vinf", "Sref", "ModeID", "UseModeFlag", "GeomSet")
        if key in eff
    }
    return _bound_digest(digest)


def summarize_generic(evidence: dict[str, Any], products: list[dict[str, Any]]) -> dict[str, Any]:
    digest, _ = _base_digest(evidence, products)
    objects = (evidence.get('results') or {}).get('objects') or []
    digest['native_fields'] = []
    for obj in objects[:4]:
        fields = {field['name']: _compact_scalar(field.get('value')) for field in obj.get('fields', [])
                  if _compact_scalar(field.get('value')) is not None}
        digest['native_fields'].append({'name': obj.get('name'), 'fields': dict(list(fields.items())[:20])})
    digest['effective_inputs'] = evidence.get('effective_inputs')
    return _bound_digest(digest)


def _finite_nums(raw: Any) -> list[float]:
    if not isinstance(raw, list):
        return []
    return [float(v) for v in raw if isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(float(v))]


def _compact_scalar_or_vec(value: Any, max_len: int = 3) -> Any:
    sc = _compact_scalar(value)
    if sc is not None:
        return sc
    if isinstance(value, list) and 2 <= len(value) <= max_len:
        nums = _finite_nums(value)
        if len(nums) == len(value):
            return [round(v, 6) for v in nums]
    return None


def summarize_wave_drag(evidence: dict[str, Any], products: list[dict[str, Any]]) -> dict[str, Any]:
    digest = summarize_generic(evidence, products)
    raw_objects = (evidence.get('results') or {}).get('objects') or []
    raw_wd = next((o for o in raw_objects if o.get('name') == 'WaveDrag'), None)
    raw_map = {f['name']: f.get('value') for f in ((raw_wd or {}).get('fields') or []) if f.get('index', 0) == 0}
    wd_obj = next((o for o in digest.get('native_fields') or [] if o.get('name') == 'WaveDrag'), None)
    wd_f = (wd_obj or {}).get('fields') or {}
    eff = evidence.get('effective_inputs') or {}
    sref = _compact_scalar(eff.get('NativeReferenceArea'))
    ref_overridden = bool(_compact_scalar(eff.get('SrefOverridden')))

    def _mean_or_scalar(key: str) -> float | None:
        nums = _finite_nums(raw_map.get(key))
        if not nums:
            v = wd_f.get(key)
            return float(v) if isinstance(v, (int, float)) else None
        return round(nums[0], 6) if len(nums) == 1 else round(sum(nums) / len(nums), 6)

    length_v = _mean_or_scalar('Length')
    volume_v = _mean_or_scalar('Volume')
    max_area_nums = _finite_nums(raw_map.get('MaxArea'))
    max_area_v = _mean_or_scalar('MaxArea')
    wd_summary: dict[str, Any] = {
        'cd_wave': wd_f.get('CDWave') if wd_f.get('CDWave') is not None else _compact_scalar(raw_map.get('CDWave')),
        'mach': wd_f.get('Mach') if wd_f.get('Mach') is not None else _compact_scalar(raw_map.get('Mach')),
        'sref': sref,
        **({'length': length_v} if length_v is not None else {}),
        **({'volume': volume_v} if volume_v is not None else {}),
        **({'max_area': max_area_v} if max_area_v is not None else {}),
        **({'max_area_peak': round(max(max_area_nums), 6)} if len(max_area_nums) > 1 else {}),
        **({'inlet_area': _compact_scalar(raw_map.get('Inlet_Area'))} if _compact_scalar(raw_map.get('Inlet_Area')) is not None else {}),
        **({'exit_area': _compact_scalar(raw_map.get('Exit_Area'))} if _compact_scalar(raw_map.get('Exit_Area')) is not None else {}),
        **({'num_slices': _compact_scalar(raw_map.get('Num_Slices'))} if _compact_scalar(raw_map.get('Num_Slices')) is not None else {}),
        **({'num_cone_sections': _compact_scalar(raw_map.get('Num_Cone_Sections'))} if _compact_scalar(raw_map.get('Num_Cone_Sections')) is not None else {}),
        'note': 'OpenVSP WaveDrag is supersonic Eminton-Lord area-rule (Mach > 1.0); for transonic/subsonic Mach < 1.0, disclose this applicability limit and do NOT retry WaveDrag.',
    }
    if not ref_overridden and isinstance(sref, (int, float)) and abs(float(sref) - 100.0) < 1e-6:
        wd_summary['sref_warning'] = (
            'WaveDrag normalized CDWave by OpenVSP default Sref=100.0. Pass Sref in wave_drag inputs '
            '(or shared batch settings) to normalize CDWave by your aircraft reference wing area.'
        )
    digest['wave_drag'] = wd_summary
    return _bound_digest(digest)


_GEOM_CHECK_PRIORITY_KEYS = (
    "Name", "Interference", "Intersection", "InterferenceVol", "Result",
    "Min_Dist", "Max_Dist", "Tip", "TipBogie", "TipWheel", "NominalTip", "MinTip", "MaxTip",
    "RollAngle", "Total_Proj_Area", "Total_Wet_Area", "Total_Wet_Vol", "StartEnd", "Xac", "Yac", "Zac",
)


def summarize_geometry_check(evidence: dict[str, Any], products: list[dict[str, Any]]) -> dict[str, Any]:
    digest, _ = _base_digest(evidence, products)
    objects = (evidence.get("results") or {}).get("objects") or []
    cases: list[dict[str, Any]] = []
    for obj in objects:
        if obj.get("name") == "GeometryAnalysisAll":
            continue
        raw_map = {f["name"]: f.get("value") for f in (obj.get("fields") or []) if f.get("index", 0) == 0}
        compact: dict[str, Any] = {}
        for key in _GEOM_CHECK_PRIORITY_KEYS:
            if key in raw_map:
                sc = _compact_scalar_or_vec(raw_map[key])
                if sc is not None:
                    compact[key] = sc
        for key, val in raw_map.items():
            if len(compact) >= 14:
                break
            if key in compact:
                continue
            sc = _compact_scalar_or_vec(val)
            if sc is not None:
                compact[key] = sc
        cases.append({"name": obj.get("name"), "fields": compact})
        if len(cases) >= 16:
            break
    digest["geometry_cases"] = cases
    digest["case_count"] = max(0, len([o for o in objects if o.get("name") != "GeometryAnalysisAll"]))
    digest["effective_inputs"] = evidence.get("effective_inputs")
    return _bound_digest(digest)


def summarize_eminton_lord(evidence: dict[str, Any], products: list[dict[str, Any]]) -> dict[str, Any]:
    digest, _ = _base_digest(evidence, products)
    objects = (evidence.get("results") or {}).get("objects") or []
    el_obj = next((o for o in objects if o.get("name") == "EmintonLord"), objects[0] if objects else None)
    fields = {f["name"]: f.get("value") for f in ((el_obj or {}).get("fields") or []) if f.get("index", 0) == 0}
    eff = evidence.get("effective_inputs") or {}
    x_vec = _finite_nums(eff.get("X_vec"))
    area_vec = _finite_nums(eff.get("Area_vec"))
    coeffs = _finite_nums(fields.get("Coeff"))
    digest["eminton_lord"] = {
        "donq": _compact_scalar(fields.get("Donq")),
        "coeff_count": len(coeffs),
        "station_count": len(x_vec),
        "x_min": min(x_vec) if x_vec else None,
        "x_max": max(x_vec) if x_vec else None,
        "max_area": max(area_vec) if area_vec else None,
    }
    return _bound_digest(digest)


def summarize_planar_slice(evidence: dict[str, Any], products: list[dict[str, Any]]) -> dict[str, Any]:
    digest, _ = _base_digest(evidence, products)
    objects = (evidence.get("results") or {}).get("objects") or []
    sl_obj = objects[0] if objects else None
    fields = {f["name"]: f.get("value") for f in ((sl_obj or {}).get("fields") or []) if f.get("index", 0) == 0}
    locs = _finite_nums(fields.get("Slice_Loc"))
    areas = _finite_nums(fields.get("Slice_Area"))
    eff = evidence.get("effective_inputs") or {}
    max_area = max(areas) if areas else None
    max_loc = locs[areas.index(max_area)] if (max_area is not None and len(locs) == len(areas)) else None
    digest["planar_slice"] = {
        "num_slices": _compact_scalar(fields.get("Num_Slices")) or len(areas),
        "max_area": round(max_area, 6) if max_area is not None else None,
        "max_area_loc": round(max_loc, 6) if max_loc is not None else None,
        "x_min": round(min(locs), 6) if locs else None,
        "x_max": round(max(locs), 6) if locs else None,
        "measure_duct": bool(_compact_scalar(eff.get("MeasureDuct"))),
        "axis_vector": fields.get("Axis_Vector"),
    }
    digest["effective_inputs"] = {
        k: eff[k] for k in ("Set", "NumSlices", "Norm", "AutoBoundFlag", "StartVal", "EndVal", "MeasureDuct", "UseModeFlag", "ModeID")
        if k in eff
    }
    return _bound_digest(digest)


def summarize_fea_mesh(evidence: dict[str, Any], products: list[dict[str, Any]]) -> dict[str, Any]:
    digest, _ = _base_digest(evidence, products)
    objects = (evidence.get("results") or {}).get("objects") or []
    fea_obj = next((o for o in objects if o.get("name") == "FEAMesh"), objects[0] if objects else None)
    fields = {f["name"]: _compact_scalar(f.get("value")) for f in ((fea_obj or {}).get("fields") or []) if f.get("index", 0) == 0}
    digest["fea_mesh"] = {
        "num_nodes": fields.get("Num_Nodes"),
        "num_els": fields.get("Num_Els"),
        "num_tris": fields.get("Num_Tris"),
        "num_quads": fields.get("Num_Quads"),
        "num_beams": fields.get("Num_Beams"),
        "num_free_edges": fields.get("Num_Free_Edges"),
        "exported_files": [str(p.get("name", "")) for p in products[:10]],
    }
    digest["effective_inputs"] = evidence.get("effective_inputs")
    return _bound_digest(digest)
