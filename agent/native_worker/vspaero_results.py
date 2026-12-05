"""Native VSPAERO ResultsMgr extraction (spanwise loads and stability derivatives)."""
from __future__ import annotations

from typing import Any

import openvsp as vsp

from native_worker.common import finite

SPANWISE_FIELDS = (
    "FC_AoA_", "FC_Beta_", "FC_Mach_", "FC_Sref_", "FC_Bref_", "FC_Cref_",
    "VortexSheet", "TrailVort", "Xavg", "Yavg", "Zavg", "dSpan", "SoverB",
    "Chord", "dArea", "cl", "cd", "cs", "cli", "cdi",
    "cx", "cy", "cz", "cmx", "cmy", "cmz",
    "cl*c/cref", "cd*c/cref", "cmy*c/cref", "StallFact",
)
_STANDARD_STAB_SUFFIXES = frozenset({"Alpha", "Beta", "Mach", "Total", "U", "p", "q", "r"})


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
                vals = list(vsp.GetDoubleResults(lid, key))
            else:
                continue
            if any(isinstance(v, float) and not finite(v) for v in vals):
                raise ValueError(f"Invalid spanwise load {key}")
            fields[key] = vals
        if "Yavg" not in fields or "cl" not in fields:
            raise ValueError("Missing sectional load coordinates or lift")

        def _sc(k: str) -> float | None:
            v = fields.get(k)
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
