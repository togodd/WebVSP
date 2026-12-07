"""Native OpenMP VSPAERO sweep & stability execution with 100% browser parity."""
from __future__ import annotations

import re
from pathlib import Path
from typing import Any

import openvsp as vsp

from native_worker.common import (
    DEFAULT_NCPU,
    MAX_PRODUCT_BYTES,
    RAW_NATIVE_WARNING,
    collect_analysis_inputs,
    encode_product,
    finite,
    near,
    resolve_mode,
    result_object,
    set_analysis_input,
    vspaero_settings_container,
)
from native_worker.vspaero_results import (
    extract_spanwise_loads,
    extract_stability_derivatives,
)


def _collect_vspaero_products(workdir: Path) -> list[dict[str, Any]]:
    products = []
    total = 0
    suffixes = (".lod", ".adb", ".adb.cases", ".polar", ".history", ".stab", ".aerocenter.stab",
                ".adjoint.stab", ".pstab", ".qstab", ".rstab", ".trim")
    for suffix in suffixes:
        matches = sorted(workdir.glob(f"*{suffix}"))
        if not matches:
            continue
        raw = matches[0].read_bytes()
        if not raw:
            continue
        total += len(raw)
        if total > MAX_PRODUCT_BYTES:
            raise ValueError("Solver viewer products exceed 32 MiB")
        products.append(encode_product(f"case{suffix}", raw))
    return products


def _read_setup_text(workdir: Path) -> str:
    matches = sorted(workdir.glob("*.vspaero"))
    return matches[0].read_text(encoding="utf-8", errors="replace") if matches else ""


def run_vspaero(snapshot_sha: str, options: dict[str, Any], workdir: Path, *, stability: bool) -> dict[str, Any]:
    vsp.SetVSPAEROPath("/usr/local/bin")
    flight_grid = options.get("flight_grid") or {}
    if flight_grid.get("control"):
        ctrl = flight_grid["control"]
        deltas = ctrl.get("deflection_deg") or []
        case_bytes = (workdir / "case.vsp3").read_bytes()
        runs, products, launches = [], [], 0
        for idx, delta in enumerate(deltas, start=1):
            vsp.ClearVSPModel()
            sub_dir = workdir / f"ctrl_{idx}"
            sub_dir.mkdir(exist_ok=True)
            sub_case = sub_dir / "case.vsp3"
            sub_case.write_bytes(case_bytes)
            vsp.ReadVSPFile(str(sub_case))
            vsp.SetVSP3FileName(str(sub_case))
            groups = list(vsp.GetControlSurfaceGroupIDVec())
            gid = groups[int(ctrl["group_index"])]
            pid = vsp.FindParm(gid, "DeflectionAngle", "ControlSurfaceGroup")
            vsp.SetParmValUpdate(pid, float(delta))
            vsp.Update()
            single_opts = {**options, "flight_grid": {k: v for k, v in flight_grid.items() if k != "control"}}
            res = run_vspaero(snapshot_sha, single_opts, sub_dir, stability=stability)
            launches += res.get("solver_launches") or 0
            runs.append({"control": {"group_index": ctrl["group_index"], "deflection_deg": delta},
                         "data": res["data"], "effective_inputs": res["effective_inputs"], "warnings": res["warnings"]})
            for p in res["products"]:
                products.append({**p, "name": f"c{idx}-{p['name']}"})
        return {
            "solver_launches": launches, "snapshot_sha256": snapshot_sha,
            "analysis": "vspaero_stability" if stability else "vspaero_sweep",
            "native_analysis": "VSPAEROSweep", "effective_inputs": {"flight_grid": flight_grid},
            "results": None, "products": products,
            "warnings": ["Each control setting reopens the frozen model; Alpha/Beta/Mach/Reynolds use one native multidimensional sweep."],
            "data": {"runs": runs},
        }

    mode_id = options.get("mode_id")
    settings = dict(options.get("settings") or {})
    aliases = {"WakeIters": "WakeNumIter", "RootWakeNodes": "NumWakeNodes", "WakeNodes": "NumWakeNodes"}
    normalized = {aliases.get(k, k): v for k, v in settings.items()}
    geom_set_ov = normalized.pop("GeomSet", None)
    thin_set_ov = normalized.pop("ThinGeomSet", None)
    if mode_id:
        if geom_set_ov is not None or thin_set_ov is not None:
            raise ValueError("Geometry Mode supplies both sets. Remove GeomSet and ThinGeomSet overrides.")
        thick_set, thin_set = resolve_mode(mode_id)
    else:
        thick_set, thin_set = geom_set_ov, thin_set_ov

    vsp_container = vspaero_settings_container()
    if vsp_container:
        pid = vsp.FindParm(vsp_container, "UseMode", "VSPAERO") or vsp.FindParm(vsp_container, "UseModeFlag", "VSPAERO")
        if mode_id:
            if pid:
                vsp.SetParmVal(pid, 1.0)
            vsp.SetVSPAEROModeID(mode_id)
        elif thick_set is not None or thin_set is not None:
            if pid:
                vsp.SetParmVal(pid, 0.0)
    for k, v in normalized.items():
        if k in ("AlphaStart", "AlphaEnd", "AlphaNpts"):
            raise ValueError(f"Set {k} through options.conditions.")
        if vsp_container and k not in ("NumWakeNodes",):
            pid = vsp.FindParm(vsp_container, k, "VSPAERO") or vsp.FindParm(vsp_container, f"m_{k}", "VSPAERO")
            if pid:
                vsp.SetParmVal(pid, float(v))
    vsp.Update()

    vsp.SetAnalysisInputDefaults("VSPAEROComputeGeometry")
    if mode_id:
        vsp.SetIntAnalysisInput("VSPAEROComputeGeometry", "UseModeFlag", [1])
        vsp.SetStringAnalysisInput("VSPAEROComputeGeometry", "ModeID", [mode_id])
        vsp.SetIntAnalysisInput("VSPAEROComputeGeometry", "GeomSet", [thick_set])
        vsp.SetIntAnalysisInput("VSPAEROComputeGeometry", "ThinGeomSet", [thin_set])
    else:
        if thick_set is not None or thin_set is not None:
            vsp.SetIntAnalysisInput("VSPAEROComputeGeometry", "UseModeFlag", [0])
        if thick_set is not None:
            vsp.SetIntAnalysisInput("VSPAEROComputeGeometry", "GeomSet", [int(thick_set)])
        if thin_set is not None:
            vsp.SetIntAnalysisInput("VSPAEROComputeGeometry", "ThinGeomSet", [int(thin_set)])
    geom_inputs = {k: (v[0] if isinstance(v, list) and len(v) == 1 else v)
                   for k, v in collect_analysis_inputs("VSPAEROComputeGeometry").items()}
    vsp.ExecAnalysis("VSPAEROComputeGeometry")

    vsp.SetAnalysisInputDefaults("VSPAEROSweep")
    if mode_id:
        vsp.SetIntAnalysisInput("VSPAEROSweep", "UseModeFlag", [1])
        vsp.SetStringAnalysisInput("VSPAEROSweep", "ModeID", [mode_id])
        vsp.SetIntAnalysisInput("VSPAEROSweep", "GeomSet", [thick_set])
        vsp.SetIntAnalysisInput("VSPAEROSweep", "ThinGeomSet", [thin_set])
    else:
        if thick_set is not None or thin_set is not None:
            vsp.SetIntAnalysisInput("VSPAEROSweep", "UseModeFlag", [0])
        if thick_set is not None:
            vsp.SetIntAnalysisInput("VSPAEROSweep", "GeomSet", [int(thick_set)])
        if thin_set is not None:
            vsp.SetIntAnalysisInput("VSPAEROSweep", "ThinGeomSet", [int(thin_set)])

    ncpu = int(normalized.pop("NCPU", DEFAULT_NCPU))
    vsp.SetIntAnalysisInput("VSPAEROSweep", "NCPU", [max(1, min(ncpu, DEFAULT_NCPU))])
    cond = options.get("conditions") or {}
    if cond:
        vsp.SetDoubleAnalysisInput("VSPAEROSweep", "AlphaStart", [float(cond["alpha_start_deg"])])
        vsp.SetDoubleAnalysisInput("VSPAEROSweep", "AlphaEnd", [float(cond["alpha_end_deg"])])
        vsp.SetIntAnalysisInput("VSPAEROSweep", "AlphaNpts", [int(cond["alpha_points"])])
    for axis, start_k, end_k, n_k in (
        ("beta_deg", "BetaStart", "BetaEnd", "BetaNpts"),
        ("mach", "MachStart", "MachEnd", "MachNpts"),
        ("reynolds", "ReCref", "ReCrefEnd", "ReCrefNpts"),
    ):
        vals = flight_grid.get(axis)
        if vals:
            vsp.SetDoubleAnalysisInput("VSPAEROSweep", start_k, [float(vals[0])])
            vsp.SetDoubleAnalysisInput("VSPAEROSweep", end_k, [float(vals[-1])])
            vsp.SetIntAnalysisInput("VSPAEROSweep", n_k, [len(vals)])
    valid_sweep = set(vsp.GetAnalysisInputNames("VSPAEROSweep"))
    for k, spec in (options.get("inputs") or {}).items():
        if k in valid_sweep and isinstance(spec, dict) and "values" in spec:
            set_analysis_input("VSPAEROSweep", k, spec["values"], spec.get("type"))
    for k, v in normalized.items():
        if k in valid_sweep:
            set_analysis_input("VSPAEROSweep", k, v)
            for s_k, e_k, n_k, axis in (("MachStart", "MachEnd", "MachNpts", "mach"), ("ReCref", "ReCrefEnd", "ReCrefNpts", "reynolds"), ("BetaStart", "BetaEnd", "BetaNpts", "beta_deg")):
                if k == s_k and e_k not in normalized:
                    set_analysis_input("VSPAEROSweep", e_k, v)
                    if n_k not in normalized and not flight_grid.get(axis):
                        set_analysis_input("VSPAEROSweep", n_k, 1)

    stab_mode = options.get("stability_mode") or "6dof"
    unsteady_map = {"6dof": 1, "roll_rate": 2, "pitch_rate": 3, "yaw_rate": 4, "pitch": 5, "adjoint": 6}
    vsp.SetIntAnalysisInput("VSPAEROSweep", "UnsteadyType", [unsteady_map.get(stab_mode, 1) if stability else 0])

    sweep_inputs = {k: (v[0] if isinstance(v, list) and len(v) == 1 else v)
                    for k, v in collect_analysis_inputs("VSPAEROSweep").items()}
    root_id = vsp.ExecAnalysis("VSPAEROSweep")
    child_ids = list(vsp.GetStringResults(root_id, "ResultsVec")) if "ResultsVec" in vsp.GetAllDataNames(root_id) else []
    products = _collect_vspaero_products(workdir)
    setup_text = _read_setup_text(workdir)
    ref = {k: float(sweep_inputs[vk]) for k, vk in (("sref", "Sref"), ("bref", "bref"), ("cref", "cref"), ("xcg", "Xcg"), ("ycg", "Ycg"), ("zcg", "Zcg"))}

    if stability:
        cs_groups = [{"index": i, "id": gid, "name": vsp.GetVSPAEROControlGroupNameByID(gid)}
                     for i, gid in enumerate(vsp.GetControlSurfaceGroupIDVec())]
        centers = []
        if stab_mode == "pitch":
            ac_files = sorted(workdir.glob("*.aerocenter.stab"))
            if ac_files:
                for blk in ac_files[0].read_text(encoding="utf-8", errors="replace").split("*" * 20):
                    m_c = re.search(r"Aerodynamic Center is at:\s*\(\s*([^,]+),\s*([^,]+),\s*([^)]+)\)", blk)
                    m_a = re.search(r"AoA_\s+(-?\d+(?:\.\d+)?)\s+deg", blk)
                    if m_c and m_a:
                        centers.append({"alpha": float(m_a.group(1)), "center": [float(m_c.group(1)), float(m_c.group(2)), float(m_c.group(3))]})
        stab_rows, conv_rows = [], []
        for cid in child_ids:
            cname = vsp.GetResultsName(cid)
            if cname == "VSPAERO_History":
                res_hist = list(vsp.GetDoubleResults(cid, "log10( MaxResidual )"))
                conv_rows.append({"history_id": cid, "max_log10_residual": float(res_hist[-1])})
            elif cname == "VSPAERO_Stab":
                fields = {f["name"]: f["value"] for f in result_object(cid)["fields"]}
                if stab_mode == "pitch":
                    alpha_val = float(fields["FC_AoA_"][0])
                    matched = [c for c in centers if near(c["alpha"], alpha_val, 2e-5)]
                    if len(matched) == 1:
                        fields["AerodynamicCenter"] = matched[0]["center"]
                        fields["requested_alpha_deg"] = alpha_val - 1.0
                        fields["alpha_perturbation_deg"] = 1.0
                fields["mode"] = stab_mode
                stab_rows.append({"id": cid, "fields": fields, "derivatives": extract_stability_derivatives(fields, cs_groups)})
        stab_rows.sort(key=lambda r: float(r["fields"]["FC_AoA_"][0]))
        return {
            "solver_launches": 1, "snapshot_sha256": snapshot_sha, "analysis": "vspaero_stability",
            "native_analysis": "VSPAEROSweep", "effective_inputs": {"geometry": geom_inputs, "sweep": sweep_inputs},
            "results": None, "products": products, "warnings": [RAW_NATIVE_WARNING],
            "data": {
                "snapshot_sha256": snapshot_sha, "native_analysis": "VSPAEROSweep", "reference": sweep_inputs,
                "stability": stab_rows, "convergence": conv_rows, "geometry_inputs": geom_inputs, "sweep_inputs": sweep_inputs,
                "solver": {"exitCode": 0, "args": ["-omp", str(ncpu), "-stab"], "setup": setup_text,
                           "version": f"OpenVSP {vsp.GetVSPVersion()} Native OpenMP (NCPU={ncpu})"},
            },
        }

    hist_ids = [cid for cid in child_ids if vsp.GetResultsName(cid) == "VSPAERO_History"]
    load_ids = [cid for cid in child_ids if vsp.GetResultsName(cid) == "VSPAERO_Load"]
    if not hist_ids:
        n_thick = len(vsp.GetGeomSetAtIndex(int(thick_set))) if (thick_set is not None and int(thick_set) >= 0) else 0
        n_thin = len(vsp.GetGeomSetAtIndex(int(thin_set))) if (thin_set is not None and int(thin_set) >= 0) else 0
        raise ValueError(
            f"VSPAERO did not produce any VSPAERO_History results "
            f"(GeomSet={thick_set} [{n_thick} geoms], ThinGeomSet={thin_set} [{n_thin} geoms]; "
            "verify your lifting set index and ensure ThinGeomSet contains lifting surfaces with GeomSet=-1)"
        )
    cases = []
    for hid in hist_ids:
        names = set(vsp.GetAllDataNames(hid))
        def _last(col: str) -> float | None:
            if col not in names:
                return None
            vals = list(vsp.GetDoubleResults(hid, col))
            return float(vals[-1]) if vals and finite(vals[-1]) else None
        cl, cd, cdi, cdiw = _last("CLtot"), _last("CDtot"), _last("CDi"), _last("CDiw")
        ld_raw = _last("L/D")
        ld = ld_raw if ld_raw is not None else ((cl / cd) if (cl is not None and cd is not None and cd != 0) else None)
        max_res = _last("log10( MaxResidual )")
        wake_iters = list(vsp.GetIntResults(hid, "WakeIter")) if "WakeIter" in names else []
        cases.append({
            "alpha_deg": float(vsp.GetDoubleResults(hid, "FC_AoA_")[0]),
            "beta_deg": float(vsp.GetDoubleResults(hid, "FC_Beta_")[0]),
            "mach": float(vsp.GetDoubleResults(hid, "FC_Mach_")[0]),
            "reynolds": float(vsp.GetDoubleResults(hid, "FC_ReCref_")[0]),
            "cl": cl, "cd": cd, "cdi": cdi, **({"cdi_wake": cdiw} if cdiw is not None else {}),
            "cmy": _last("CMytot"), "cmx": _last("CMxtot"), "cmz": _last("CMztot"),
            "cfx": _last("CFxtot"), "cfy": _last("CFytot"), "cfz": _last("CFztot"),
            **({"ld": ld} if ld is not None else {}),
            "log10_l2_residual": _last("log10( L2Residual )"), "log10_max_residual": max_res,
            "wake_iteration": int(wake_iters[-1]) if wake_iters else 0, "history_id": hid,
            "converged": bool(max_res is not None and max_res <= -2.0),
        })
    cases.sort(key=lambda c: (c["alpha_deg"], c["beta_deg"], c["mach"], c["reynolds"]))
    spanwise = extract_spanwise_loads(load_ids, ref["sref"], ref["bref"])
    return {
        "solver_launches": 1, "snapshot_sha256": snapshot_sha, "analysis": "vspaero_sweep",
        "native_analysis": "VSPAEROSweep", "effective_inputs": {"geometry": geom_inputs, "sweep": sweep_inputs},
        "results": None, "products": products, "warnings": [RAW_NATIVE_WARNING],
        "data": {
            "snapshotSha256": snapshot_sha, "snapshot_sha256": snapshot_sha, "rootId": root_id,
            "reference": ref, "cases": cases,
            "sweepInputs": sweep_inputs, "geometryInputs": geom_inputs, "spanwise_loads": spanwise,
            "solver": {"exitCode": 0, "args": ["-omp", str(ncpu)], "setup": setup_text,
                       "version": f"OpenVSP {vsp.GetVSPVersion()} Native OpenMP (NCPU={ncpu})"},
        },
    }
