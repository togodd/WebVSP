"""Native VSPAERO ResultsMgr extraction (spanwise/rotor loads, stability, Cp slices, trim, disks)."""
from __future__ import annotations

from pathlib import Path
from typing import Any

import openvsp as vsp

from native_worker.common import finite, result_object

SPANWISE_FIELDS = (
    "FC_AoA_", "FC_Beta_", "FC_Mach_", "FC_Sref_", "FC_Bref_", "FC_Cref_",
    "VortexSheet", "TrailVort", "Xavg", "Yavg", "Zavg", "dSpan", "SoverB",
    "Chord", "dArea", "cl", "cd", "cs", "cli", "cdi", "V/Vref",
    "cx", "cy", "cz", "cmx", "cmy", "cmz",
    "cl*c/cref", "cd*c/cref", "cmy*c/cref", "StallFact",
    # Native OpenVSP VSPAERO_Load rotor/propeller columns
    "IsARotor", "Diameter", "roverR", "RPM",
    "Thrust", "Thrusto", "Thrusti",
    "Power", "Powero", "Poweri",
    "Moment", "Momento", "Momenti",
    "J", "CT", "CQ", "CP", "ETAP", "CT_h", "CQ_h", "CP_h", "FOM", "Angle",
)
_STANDARD_STAB_SUFFIXES = frozenset({"Alpha", "Beta", "Mach", "Total", "U", "p", "q", "r"})
_ROTOR_RESULT_NAMES = frozenset({"VSPAERO_Rotor", "VSPAERO_Blade_Avg", "VSPAERO_Blade_Last_Rev"})
_CUT_TYPE_LABELS = {0: "x", 1: "y", 2: "z"}


def summarize_spanwise_surfaces(fields: dict[str, Any], sref: float, bref: float) -> list[dict[str, Any]]:
    sheets = fields.get("VortexSheet") if isinstance(fields.get("VortexSheet"), list) else []
    yavg = fields.get("Yavg") if isinstance(fields.get("Yavg"), list) else []
    chord = fields.get("Chord") if isinstance(fields.get("Chord"), list) else []
    dspan = fields.get("dSpan") if isinstance(fields.get("dSpan"), list) else []
    soverb = fields.get("SoverB") if isinstance(fields.get("SoverB"), list) else []
    cl = fields.get("cl") if isinstance(fields.get("cl"), list) else []
    cd = fields.get("cd") if isinstance(fields.get("cd"), list) else []
    cmy = fields.get("cmy") if isinstance(fields.get("cmy"), list) else []
    clccref = fields.get("cl*c/cref") if isinstance(fields.get("cl*c/cref"), list) else []
    n = min(len(yavg), len(cl))
    if not n:
        return []
    groups: dict[int, list[int]] = {}
    for i in range(n):
        key = int(sheets[i]) if i < len(sheets) and isinstance(sheets[i], int) else 0
        groups.setdefault(key, []).append(i)
    denom = sref * bref if (finite(sref) and sref > 0 and finite(bref) and bref > 0) else 0.0
    half_span = bref / 2.0 if (finite(bref) and bref > 0) else 0.0
    out = []
    for vs in sorted(groups):
        idxs = groups[vs]
        ys = [yavg[i] for i in idxs if finite(yavg[i])]
        cls = [cl[i] for i in idxs if finite(cl[i])]
        cds = [cd[i] for i in idxs if i < len(cd) and finite(cd[i])]
        cmys = [cmy[i] for i in idxs if i < len(cmy) and finite(cmy[i])]
        etas = [
            soverb[i] if (i < len(soverb) and finite(soverb[i]))
            else (abs(yavg[i]) / half_span if (half_span > 0 and finite(yavg[i])) else 0.0)
            for i in idxs
        ]
        m_pos = m_neg = 0.0
        for i in idxs:
            if i < len(chord) and i < len(dspan) and all(finite(v) for v in (yavg[i], cl[i], chord[i], dspan[i])):
                contrib = abs(yavg[i]) * cl[i] * chord[i] * dspan[i]
                if yavg[i] >= 0:
                    m_pos += contrib
                else:
                    m_neg += contrib
        rbm = max(abs(m_pos), abs(m_neg)) / denom if denom > 0 else None
        clcc = [clccref[i] for i in idxs if i < len(clccref) and finite(clccref[i])]
        out.append({
            "vortex_sheet": vs, "points": len(idxs),
            "y_min": min(ys) if ys else None, "y_max": max(ys) if ys else None,
            "eta_min": min(etas) if etas else None, "eta_max": max(etas) if etas else None,
            "cl_min": min(cls) if cls else None, "cl_max": max(cls) if cls else None,
            "cd_min": min(cds) if cds else None, "cd_max": max(cds) if cds else None,
            "cmy_min": min(cmys) if cmys else None, "cmy_max": max(cmys) if cmys else None,
            "cl_c_cref_max": max(clcc) if clcc else None,
            "root_bending_moment_coeff": rbm if (rbm is not None and finite(rbm)) else None,
        })
    return out


def extract_spanwise_loads(load_ids: list[str], sref: float, bref: float) -> list[dict[str, Any]]:
    out = []
    for lid in load_ids:
        avail = set(vsp.GetAllDataNames(lid))
        fields: dict[str, Any] = {}
        for key in SPANWISE_FIELDS:
            if key not in avail:
                continue
            dtype = vsp.GetResultsType(lid, key)
            if dtype == vsp.INT_DATA:
                vals: Any = list(vsp.GetIntResults(lid, key))
            elif dtype == vsp.DOUBLE_DATA:
                vals = [float(v) if finite(v) else None for v in vsp.GetDoubleResults(lid, key)]
            else:
                continue
            fields[key] = vals
        if "Yavg" not in fields or "cl" not in fields:
            raise ValueError("Missing sectional load coordinates or lift")

        def _sc(k: str, _fields: dict[str, Any] = fields) -> float | None:
            v = _fields.get(k)
            return float(v[0]) if isinstance(v, list) and v and finite(v[0]) else None

        out.append({
            "id": lid,
            "alpha_deg": _sc("FC_AoA_"), "beta_deg": _sc("FC_Beta_"), "mach": _sc("FC_Mach_"),
            "fields": fields,
            "surfaces": summarize_spanwise_surfaces(fields, _sc("FC_Sref_") or sref, _sc("FC_Bref_") or bref),
        })
    return out


def extract_stability_derivatives(fields: dict[str, Any], cs_groups: list[dict[str, Any]]) -> dict[str, Any]:
    def _opt(key: str) -> float | None:
        v = fields.get(key)
        return float(v[0]) if isinstance(v, list) and len(v) == 1 and finite(v[0]) else None

    static_d = {
        "CL_Total": _opt("CL_Total"), "CD_Total": _opt("CD_Total"), "CS_Total": _opt("CS_Total"),
        "CMl_Total": _opt("CMl_Total"),
        "CMm_Total": _opt("CMm_Total") if _opt("CMm_Total") is not None else _opt("CMy_Total"),
        "CMn_Total": _opt("CMn_Total"),
        "CL_alpha": _opt("CL_Alpha"), "CD_alpha": _opt("CD_Alpha"),
        "CMm_alpha": _opt("CMm_Alpha") if _opt("CMm_Alpha") is not None else _opt("CMy_Alpha"),
        "CMy_alpha": _opt("CMy_Alpha") if _opt("CMy_Alpha") is not None else _opt("CMm_Alpha"),
        "CS_beta": _opt("CS_Beta"), "Cl_beta": _opt("CMl_Beta"), "Cn_beta": _opt("CMn_Beta"),
        "CL_mach": _opt("CL_Mach"), "CD_mach": _opt("CD_Mach"),
        "CMm_mach": _opt("CMm_Mach") if _opt("CMm_Mach") is not None else _opt("CMy_Mach"),
        "CL_u": _opt("CL_U"), "CD_u": _opt("CD_U"), "CMm_u": _opt("CMm_U"),
        "X_np": _opt("X_np"), "SM": _opt("SM"),
    }
    damping_d = {
        "Cl_p": _opt("CMl_p"),
        "Cm_q": _opt("CMm_q") if _opt("CMm_q") is not None else _opt("CMy_q"),
        "Cn_r": _opt("CMn_r"), "Cl_r": _opt("CMl_r"), "Cn_p": _opt("CMn_p"),
        "CL_q": _opt("CL_q"), "CD_q": _opt("CD_q"), "CL_p": _opt("CL_p"), "CL_r": _opt("CL_r"),
        "CS_p": _opt("CS_p"), "CS_r": _opt("CS_r"),
        "Cm_p": _opt("CMm_p"), "Cm_r": _opt("CMm_r"), "Cl_q": _opt("CMl_q"), "Cn_q": _opt("CMn_q"),
    }
    groups = list(cs_groups)
    for key in sorted(fields):
        if key.startswith("CL_"):
            suffix = key[3:]
            if suffix and suffix not in _STANDARD_STAB_SUFFIXES and not any(g["name"] == suffix for g in groups):
                groups.append({"index": len(groups), "id": None, "name": suffix})
    controls = []
    seen: set[str] = set()
    for g in groups:
        name = g["name"]
        if name in seen:
            continue
        entry = {
            "index": g["index"], "id": g["id"], "name": name,
            "CL_d": _opt(f"CL_{name}"), "CD_d": _opt(f"CD_{name}"), "CS_d": _opt(f"CS_{name}"),
            "CMm_d": _opt(f"CMm_{name}") if _opt(f"CMm_{name}") is not None else _opt(f"CMy_{name}"),
            "CMl_d": _opt(f"CMl_{name}"), "CMn_d": _opt(f"CMn_{name}"),
            "CFx_d": _opt(f"CFx_{name}"), "CFy_d": _opt(f"CFy_{name}"), "CFz_d": _opt(f"CFz_{name}"),
            "CMx_d": _opt(f"CMx_{name}"), "CMy_d": _opt(f"CMy_{name}"), "CMz_d": _opt(f"CMz_{name}"),
        }
        if any(entry[k] is not None for k in ("CL_d", "CD_d", "CMm_d", "CMl_d", "CMn_d")):
            seen.add(name)
            controls.append(entry)
    return {"static": static_d, "damping": damping_d, "control_surfaces": controls}


def extract_rotor_and_group_results(child_ids: list[str]) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Extract VSPAERO rotating-blade (`VSPAERO_Rotor`/`Blade_*`) and unsteady group (`VSPAERO_Group`) results."""
    rotors: list[dict[str, Any]] = []
    groups: list[dict[str, Any]] = []
    for cid in child_ids:
        cname = vsp.GetResultsName(cid)
        if cname not in _ROTOR_RESULT_NAMES and cname != "VSPAERO_Group":
            continue
        obj = result_object(cid)
        fields = {f["name"]: f["value"] for f in obj["fields"] if f["index"] == 0}
        summary: dict[str, Any] = {"id": cid, "type": cname}
        for id_key in ("Group_Name", "Group_Num", "Rotor_Num", "Blade_Num"):
            vals = fields.get(id_key)
            if isinstance(vals, list) and vals:
                v0 = vals[0]
                if isinstance(v0, (str, int)):
                    summary[id_key] = v0
        for key in (
            "Diameter", "RPM", "Thrust", "Thrusto", "Thrusti",
            "Power", "Powero", "Poweri", "Moment", "Momento", "Momenti",
            "J", "CT", "CQ", "CP", "EtaP", "ETAP", "CT_H", "CQ_H", "CP_H", "FOM",
            "CL", "CD", "CS", "Cx", "Cy", "Cz", "Cmx", "Cmy", "Cmz",
            "CFx", "CFy", "CFz", "CMx", "CMy", "CMz",
        ):
            vals = fields.get(key)
            if isinstance(vals, list) and vals:
                last = vals[-1]
                if finite(last):
                    summary[key] = float(last)
        if cname == "VSPAERO_Group":
            groups.append(summary)
        else:
            rotors.append(summary)
    return rotors, groups


def extract_actuator_disks() -> list[dict[str, Any]]:
    """Read native OpenVSP RotorDisk actuator disk parameters when present on the frozen model."""
    if not hasattr(vsp, "GetActuatorDiskIDVec"):
        return []
    disks: list[dict[str, Any]] = []
    for did in list(vsp.GetActuatorDiskIDVec()):
        entry: dict[str, Any] = {"disk_id": did}
        if hasattr(vsp, "GetActuatorDiskGeomID"):
            gid = vsp.GetActuatorDiskGeomID(did)
            if gid:
                entry["geom_id"] = gid
                entry["geom_name"] = vsp.GetGeomName(gid)
        for parm in (
            "RotorDiameter", "RotorHubDiameter", "RotorRPM", "RotorCT", "RotorCP",
            "RotorCQ", "RotorThrust", "RotorPower", "RotorTorque", "RotorJ", "RotorEta",
        ):
            pid = vsp.FindParm(did, parm, "Rotor")
            if pid:
                val = vsp.GetParmVal(pid)
                if finite(val):
                    entry[parm] = float(val)
        disks.append(entry)
    return disks


def extract_cp_slices(child_ids: list[str]) -> list[dict[str, Any]]:
    """Extract CpSlicer_Case distributions produced by inline VSPAERO CpSliceFlag + vsploads -slice."""
    slice_case_ids: list[str] = []
    for cid in child_ids:
        cname = vsp.GetResultsName(cid)
        if cname == "CpSlice_Wrapper" and "CpSlice_Case_ID_Vec" in set(vsp.GetAllDataNames(cid)):
            slice_case_ids.extend(list(vsp.GetStringResults(cid, "CpSlice_Case_ID_Vec")))
        elif cname == "CpSlicer_Case":
            slice_case_ids.append(cid)
    slices: list[dict[str, Any]] = []
    for scid in slice_case_ids[:48]:
        names = set(vsp.GetAllDataNames(scid))
        def _dbl(k: str, _id: str = scid, _names: set[str] = names) -> list[float]:
            return [float(x) for x in vsp.GetDoubleResults(_id, k) if finite(x)] if k in _names else []
        def _int(k: str, _id: str = scid, _names: set[str] = names) -> int | None:
            if k not in _names:
                return None
            v = list(vsp.GetIntResults(_id, k))
            return int(v[0]) if v else None
        cut_type_i = _int("Cut_Type")
        cut_loc = _dbl("Cut_Loc")
        cp_vals = _dbl("Cp")
        mach_v = _dbl("Mach")
        alpha_v = _dbl("Alpha")
        beta_v = _dbl("Beta")
        slices.append({
            "id": scid,
            "axis": _CUT_TYPE_LABELS.get(cut_type_i if cut_type_i is not None else -1, str(cut_type_i)),
            "location": cut_loc[0] if cut_loc else None,
            "case": _int("Case"),
            "alpha_deg": alpha_v[0] if alpha_v else None,
            "beta_deg": beta_v[0] if beta_v else None,
            "mach": mach_v[0] if mach_v else None,
            "point_count": len(cp_vals),
            "cp_min": min(cp_vals) if cp_vals else None,
            "cp_max": max(cp_vals) if cp_vals else None,
            "x_loc": _dbl("X_Loc"),
            "y_loc": _dbl("Y_Loc"),
            "z_loc": _dbl("Z_Loc"),
            "cp": cp_vals,
        })
    return slices


def parse_history_last_row(workdir: Path) -> dict[str, float | None] | None:
    """Parse the final numeric row of a VSPAERO `.history` file (enriches `-trim` with CDtot/CDi/L/D/residuals)."""
    matches = sorted(workdir.glob("*.history"))
    if not matches:
        return None
    header: list[str] | None = None
    last_row: list[str] | None = None
    for raw in matches[0].read_text(encoding="utf-8", errors="replace").splitlines():
        line = raw.strip()
        if not line:
            continue
        if line.startswith("Iter") and "CDtot" in line:
            norm = line.replace("L2 Residual", "L2_Residual").replace("Max Residual", "Max_Residual")
            header = norm.split()
            continue
        if header is not None:
            parts = line.split()
            if len(parts) == len(header):
                try:
                    int(parts[0])
                except ValueError:
                    continue
                last_row = parts
    if not header or not last_row:
        return None
    col_idx = {name: i for i, name in enumerate(header)}

    def _val(name: str) -> float | None:
        idx = col_idx.get(name)
        if idx is None or idx >= len(last_row):
            return None
        try:
            v = float(last_row[idx])
        except ValueError:
            return None
        return v if finite(v) else None

    cl = _val("CLtot")
    cd = _val("CDtot")
    cdi = _val("CDi")
    ld = _val("L/D")
    return {
        "cl": cl,
        "cd": cd,
        "cdi": cdi,
        "ld": ld if ld is not None else ((cl / cd) if (cl is not None and cd) else None),
        "log10_l2_residual": _val("L2_Residual"),
        "log10_max_residual": _val("Max_Residual"),
    }


def parse_trim_file(workdir: Path, tolerance: float = 0.01) -> dict[str, Any] | None:
    """Parse native `vspaero -trim` output (`*.trim`: Iter, AoA, Def, CL, CM, L2Res)."""
    matches = sorted(workdir.glob("*.trim"))
    if not matches:
        return None
    text = matches[0].read_text(encoding="utf-8", errors="replace")
    rows: list[dict[str, Any]] = []
    for raw_line in text.splitlines():
        parts = raw_line.split()
        if len(parts) < 6:
            continue
        try:
            it = int(parts[0])
            aoa, defl, cl, cm, l2 = (float(parts[i]) for i in range(1, 6))
        except ValueError:
            continue
        if all(finite(v) for v in (aoa, defl, cl, cm, l2)):
            rows.append({
                "iteration": it,
                "alpha_deg": aoa,
                "deflection_deg": defl,
                "cl": cl,
                "cm": cm,
                "l2_residual": l2,
            })
    if not rows:
        return None
    final = rows[-1]
    return {
        "converged": final["l2_residual"] <= float(tolerance),
        "tolerance": float(tolerance),
        "iterations": len(rows),
        "alpha_deg": final["alpha_deg"],
        "deflection_deg": final["deflection_deg"],
        "cl": final["cl"],
        "cm": final["cm"],
        "l2_residual": final["l2_residual"],
        "history": rows,
    }
