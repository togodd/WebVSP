"""Native OpenMP VSPAERO sweep & stability execution with 100% browser parity."""
from __future__ import annotations

import subprocess
from pathlib import Path
from typing import Any

import openvsp as vsp

from native_worker.common import (
    DEFAULT_NCPU,
    MAX_PRODUCT_BYTES,
    RAW_NATIVE_WARNING,
    WorkerDiagnosticError,
    collect_analysis_inputs,
    encode_product,
    finite,
    near,
    resolve_mode,
    result_object,
    set_analysis_input,
    vspaero_settings_container,
)
from native_worker.config import VSPAERO_BIN_DIR
from native_worker.vspaero_results import (
    extract_actuator_disks,
    extract_cp_slices,
    extract_rotor_and_group_results,
    extract_spanwise_loads,
    extract_stability_derivatives,
    parse_history_last_row,
    parse_trim_file,
)

_STAB_CLI_FLAG = {
    "6dof": "-stab",
    "pitch": "-acstab",
    "adjoint": "-adjoint",
    "roll_rate": "-pstab",
    "pitch_rate": "-qstab",
    "yaw_rate": "-rstab",
}


def _vspaero_workdir_tail(workdir: Path) -> dict[str, Any]:
    files = sorted(p.name for p in workdir.iterdir() if p.is_file())
    snippets: dict[str, str] = {}
    for suffix in (".stab", ".history", ".polar", ".lod", ".log"):
        for path in sorted(workdir.glob(f"*{suffix}")):
            if len(snippets) >= 6:
                break
            try:
                size = path.stat().st_size
                with path.open("rb") as fh:
                    if size > 16384:
                        fh.seek(size - 16384)
                    raw = fh.read(16384)
                text = raw.decode("utf-8", errors="replace").strip()
            except OSError:
                continue
            if text:
                snippets[path.name] = "\n".join(text.splitlines()[-15:])[-600:]
    return {"files": files[:30], "tails": snippets}


def _check_uniform_grid(axis: str, vals: list[Any]) -> list[float]:
    nums = [float(v) for v in vals]
    if not nums or not all(finite(v) for v in nums):
        raise ValueError(f"flight_grid.{axis} requires finite numeric values")
    if len(nums) >= 3:
        step = (nums[-1] - nums[0]) / (len(nums) - 1)
        for i, v in enumerate(nums):
            expected = nums[0] + i * step
            if abs(v - expected) > max(1e-5 * max(abs(expected), 1.0), 1e-6):
                raise ValueError(
                    f"flight_grid.{axis} must be uniformly spaced for native VSPAERO sweep "
                    f"(got {nums}; expected step {step:.6g})"
                )
    return nums


def _nonempty_set_summary() -> str:
    parts: list[str] = []
    for idx in range(vsp.GetNumSets()):
        ids = list(vsp.GetGeomSetAtIndex(idx))
        if ids:
            sname = vsp.GetSetName(idx) or f"Set_{idx}"
            parts.append(f"{idx}:{sname}({len(ids)})")
    return ", ".join(parts[:10])


def _validate_geom_sets(thick_set: int | None, thin_set: int | None) -> None:
    num_sets = vsp.GetNumSets()
    for label, idx in (("GeomSet", thick_set), ("ThinGeomSet", thin_set)):
        if idx is None or int(idx) == -1:
            continue
        if not isinstance(idx, int) or idx < 0 or idx >= num_sets:
            raise ValueError(f"INVALID_GEOM_SET: {label}={idx} out of range (0..{num_sets - 1})")
    thick_ids = set(vsp.GetGeomSetAtIndex(int(thick_set))) if (thick_set is not None and int(thick_set) >= 0) else set()
    thin_ids = set(vsp.GetGeomSetAtIndex(int(thin_set))) if (thin_set is not None and int(thin_set) >= 0) else set()
    if thick_set is not None and thin_set is not None and not thick_ids and not thin_ids:
        raise ValueError(
            f"EMPTY_GEOM_SET: both GeomSet={thick_set} and ThinGeomSet={thin_set} are empty. "
            f"Nonempty sets: [{_nonempty_set_summary()}]."
        )
    overlap = thick_ids & thin_ids
    if overlap:
        raise ValueError(
            f"OVERLAPPING_GEOM_SETS: GeomSet={thick_set} and ThinGeomSet={thin_set} share {len(overlap)} geometry(s). "
            f"Nonempty sets: [{_nonempty_set_summary()}]. "
            "For fast thin VLM on lifting surfaces only (recommended for stability & drag polars), create a lifting-only "
            "user set (set_index >= 3, wings/tails only) and pass settings.GeomSet=-1, settings.ThinGeomSet=<index>. "
            "Only if you intentionally want thick Panel mode on all bodies, explicitly pass BOTH settings.GeomSet=0 and settings.ThinGeomSet=-1."
        )


def _collect_vspaero_products(workdir: Path) -> list[dict[str, Any]]:
    products = []
    total = 0
    suffixes = (
        ".lod", ".adb", ".adb.cases", ".polar", ".history", ".stab", ".aerocenter.stab",
        ".adjoint.stab", ".pstab", ".qstab", ".rstab", ".trim", ".slc",
    )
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
    # Also collect up to 8 unsteady/rotating-blade group or rotor history files when generated.
    extra_files = sorted(workdir.glob("*.rotor.*"))[:4] + sorted(workdir.glob("*.group.*"))[:4]
    for path in extra_files:
        raw = path.read_bytes()
        if not raw:
            continue
        total += len(raw)
        if total > MAX_PRODUCT_BYTES:
            break
        products.append(encode_product(path.name, raw))
    return products


def _product_byte_size(product: dict[str, Any]) -> int:
    size = product.get("snapshot_size")
    if isinstance(size, int) and not isinstance(size, bool) and size >= 0:
        return size
    b64 = product.get("snapshot_base64") or ""
    return (len(b64) * 3) // 4 if isinstance(b64, str) else 0


def _bind_vspaero_sets(
    analysis: str, mode_id: str | None, thick_set: Any, thin_set: Any
) -> None:
    if mode_id:
        vsp.SetIntAnalysisInput(analysis, "UseModeFlag", [1])
        vsp.SetStringAnalysisInput(analysis, "ModeID", [mode_id])
        vsp.SetIntAnalysisInput(analysis, "GeomSet", [thick_set])
        vsp.SetIntAnalysisInput(analysis, "ThinGeomSet", [thin_set])
        return
    if thick_set is not None or thin_set is not None:
        vsp.SetIntAnalysisInput(analysis, "UseModeFlag", [0])
    if thick_set is not None:
        vsp.SetIntAnalysisInput(analysis, "GeomSet", [int(thick_set)])
    if thin_set is not None:
        vsp.SetIntAnalysisInput(analysis, "ThinGeomSet", [int(thin_set)])


def _thin_set_non_lifting_members(thin_set: Any) -> list[str]:
    if thin_set is None or int(thin_set) < 0:
        return []
    out: list[str] = []
    for gid in vsp.GetGeomSetAtIndex(int(thin_set)):
        gtype = str(vsp.GetGeomTypeName(gid) or "")
        if gtype.upper() not in {"WING", "PROP", "PROPELLER"}:
            out.append(f"{vsp.GetGeomName(gid)} ({gtype})")
    return out


def _read_setup_text(workdir: Path) -> str:
    matches = sorted(workdir.glob("*.vspaero"))
    return matches[0].read_text(encoding="utf-8", errors="replace") if matches else ""


def run_vspaero(snapshot_sha: str, options: dict[str, Any], workdir: Path, *, stability: bool) -> dict[str, Any]:
    vsp.SetVSPAEROPath(VSPAERO_BIN_DIR)
    flight_grid = options.get("flight_grid") or {}
    if flight_grid.get("control"):
        ctrl = flight_grid["control"]
        deltas = [float(d) for d in (ctrl.get("deflection_deg") or [])]
        if not deltas or len(deltas) > 11:
            raise ValueError("flight_grid.control.deflection_deg requires 1 to 11 angles")
        if any(not finite(d) or abs(d) > 90.0 for d in deltas):
            raise ValueError("flight_grid.control.deflection_deg angles must be finite and within [-90, 90] deg")
        cond0 = options.get("conditions") or {}
        alpha_n0 = int(cond0.get("alpha_points", 1)) if cond0 else 1
        grid_cases = alpha_n0 * len(deltas)
        for ax in ("beta_deg", "mach", "reynolds"):
            if flight_grid.get(ax):
                grid_cases *= len(flight_grid[ax])
        if not stability and grid_cases > 41:
            raise ValueError(f"VSPAERO control flight grid exceeds 41-case cap (requested {grid_cases})")
        grp_idx = int(ctrl["group_index"])
        case_bytes = (workdir / "case.vsp3").read_bytes()
        runs, products, launches, total_prod_bytes = [], [], 0, 0
        for idx, delta in enumerate(deltas, start=1):
            vsp.ClearVSPModel()
            sub_dir = workdir / f"ctrl_{idx}"
            sub_dir.mkdir(exist_ok=True)
            sub_case = sub_dir / "case.vsp3"
            sub_case.write_bytes(case_bytes)
            vsp.ReadVSPFile(str(sub_case))
            vsp.SetVSP3FileName(str(sub_case))
            groups = list(vsp.GetControlSurfaceGroupIDVec())
            if grp_idx < 0 or grp_idx >= len(groups):
                raise ValueError(f"Control surface group_index={grp_idx} out of range (0..{len(groups) - 1})")
            gid = groups[grp_idx]
            active_pid = vsp.FindParm(gid, "ActiveFlag", "ControlSurfaceGroup")
            if active_pid and int(round(vsp.GetParmVal(active_pid))) != 1:
                raise ValueError(f"Control surface group {grp_idx} is inactive (ActiveFlag != 1)")
            pid = vsp.FindParm(gid, "DeflectionAngle", "ControlSurfaceGroup")
            if not pid:
                raise ValueError(f"Control surface group {grp_idx} missing DeflectionAngle parameter")
            vsp.SetParmValUpdate(pid, float(delta))
            vsp.Update()
            single_opts = {**options, "flight_grid": {k: v for k, v in flight_grid.items() if k != "control"}}
            res = run_vspaero(snapshot_sha, single_opts, sub_dir, stability=stability)
            launches += res.get("solver_launches") or 0
            runs.append({"control": {"group_index": grp_idx, "deflection_deg": delta},
                         "data": res["data"], "effective_inputs": res["effective_inputs"], "warnings": res["warnings"]})
            for p in res["products"]:
                total_prod_bytes += _product_byte_size(p)
                if total_prod_bytes > MAX_PRODUCT_BYTES:
                    raise ValueError("Combined control-sweep viewer products exceed 32 MiB")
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
            if pid and int(round(vsp.GetParmVal(pid))) == 1:
                raise ValueError(
                    "Frozen model already enables UseMode=1; omit GeomSet/ThinGeomSet or pass mode_id explicitly."
                )
    _validate_geom_sets(
        int(thick_set) if thick_set is not None else None,
        int(thin_set) if thin_set is not None else None,
    )
    valid_sweep = set(vsp.GetAnalysisInputNames("VSPAEROSweep"))
    valid_geom = set(vsp.GetAnalysisInputNames("VSPAEROComputeGeometry"))
    for k, v in normalized.items():
        if k in ("AlphaStart", "AlphaEnd", "AlphaNpts"):
            raise ValueError(f"Set {k} through options.conditions.")
        if k == "WakeNumIter" and int(v) > 64:
            raise ValueError("WakeNumIter must be <= 64")
        if k == "NCPU":
            continue
        pid = (vsp.FindParm(vsp_container, k, "VSPAERO") or vsp.FindParm(vsp_container, f"m_{k}", "VSPAERO")) if (vsp_container and k != "NumWakeNodes") else ""
        if pid:
            vsp.SetParmVal(pid, float(v))
        elif k not in valid_sweep and k not in valid_geom:
            raise ValueError(f"Unknown VSPAERO setting: {k}")
    vsp.Update()

    vsp.SetAnalysisInputDefaults("VSPAEROComputeGeometry")
    _bind_vspaero_sets("VSPAEROComputeGeometry", mode_id, thick_set, thin_set)
    if "Symmetry" in normalized and "Symmetry" in valid_geom:
        set_analysis_input("VSPAEROComputeGeometry", "Symmetry", normalized["Symmetry"])
    geom_inputs = {k: (v[0] if isinstance(v, list) and len(v) == 1 else v)
                   for k, v in collect_analysis_inputs("VSPAEROComputeGeometry").items()}
    use_mode_active = bool(geom_inputs.get("UseModeFlag") == 1 and geom_inputs.get("ModeID"))
    if use_mode_active:
        eff_thick, eff_thin = resolve_mode(str(geom_inputs["ModeID"]))
    else:
        eff_thick = int(geom_inputs["GeomSet"]) if isinstance(geom_inputs.get("GeomSet"), (int, float)) else None
        eff_thin = int(geom_inputs["ThinGeomSet"]) if isinstance(geom_inputs.get("ThinGeomSet"), (int, float)) else None
        # If caller explicitly targeted a user-defined thin VLM set (>= 3) without specifying GeomSet,
        # auto-disable a default/overlapping built-in thick set (0/1 or overlapping) while preserving
        # any intentional disjoint hybrid thick user set (e.g. m_GeomSet=4 fuselage-only).
        if not mode_id and thin_set is not None and int(thin_set) >= 3 and thick_set is None and eff_thick is not None and eff_thick >= 0:
            eff_thick_ids = set(vsp.GetGeomSetAtIndex(eff_thick)) if eff_thick < vsp.GetNumSets() else set()
            eff_thin_ids = set(vsp.GetGeomSetAtIndex(int(thin_set))) if int(thin_set) < vsp.GetNumSets() else set()
            if eff_thick in (0, 1) or bool(eff_thick_ids & eff_thin_ids):
                thick_set = -1
                eff_thick = -1
                vsp.SetIntAnalysisInput("VSPAEROComputeGeometry", "GeomSet", [-1])
                geom_inputs["GeomSet"] = -1
    _validate_geom_sets(eff_thick, eff_thin)
    vsp.ExecAnalysis("VSPAEROComputeGeometry")

    vsp.SetAnalysisInputDefaults("VSPAEROSweep")
    _bind_vspaero_sets("VSPAEROSweep", mode_id, thick_set, thin_set)

    ncpu = max(1, min(int(normalized.pop("NCPU", DEFAULT_NCPU)), DEFAULT_NCPU))
    vsp.SetIntAnalysisInput("VSPAEROSweep", "NCPU", [ncpu])

    # CpSliceFlag lives on the VSPAEROSettings container (NOT VSPAEROSweep analysis inputs).
    cp_slices_req = options.get("cp_slices") if not stability else None
    cp_flag_pid = vsp.FindParm(vsp_container, "CpSliceFlag", "VSPAERO") if vsp_container else ""
    if cp_slices_req and isinstance(cp_slices_req, dict):
        if hasattr(vsp, "DeleteAllCpSlices"):
            vsp.DeleteAllCpSlices()
        slice_total = 0
        for axis_key, axis_enum in (("x", 0), ("y", 1), ("z", 2)):
            locs = cp_slices_req.get(axis_key) or []
            for loc in locs:
                if not finite(loc):
                    raise ValueError(f"cp_slices.{axis_key} coordinates must be finite numbers")
                slice_total += 1
                if slice_total > 16:
                    raise ValueError("cp_slices supports at most 16 total slice planes per run")
                vsp.AddCpSlice(axis_enum, float(loc))
        if slice_total > 0 and cp_flag_pid:
            vsp.SetParmVal(cp_flag_pid, 1.0)
        elif cp_flag_pid:
            vsp.SetParmVal(cp_flag_pid, 0.0)
    elif cp_flag_pid:
        vsp.SetParmVal(cp_flag_pid, 0.0)
    cond = options.get("conditions") or {}
    alpha_n = int(cond.get("alpha_points", 1)) if cond else 1
    if stability and alpha_n > 5:
        raise ValueError("vspaero_stability allows at most 5 alpha points per run")
    if cond:
        vsp.SetDoubleAnalysisInput("VSPAEROSweep", "AlphaStart", [float(cond["alpha_start_deg"])])
        vsp.SetDoubleAnalysisInput("VSPAEROSweep", "AlphaEnd", [float(cond["alpha_end_deg"])])
        vsp.SetIntAnalysisInput("VSPAEROSweep", "AlphaNpts", [alpha_n])
    total_cases = alpha_n
    for axis, start_k, end_k, n_k in (
        ("beta_deg", "BetaStart", "BetaEnd", "BetaNpts"),
        ("mach", "MachStart", "MachEnd", "MachNpts"),
        ("reynolds", "ReCref", "ReCrefEnd", "ReCrefNpts"),
    ):
        vals = flight_grid.get(axis)
        if vals:
            nums = _check_uniform_grid(axis, vals)
            if stability and len(nums) > 1:
                raise ValueError(f"vspaero_stability requires scalar {axis} (got {len(nums)} values)")
            total_cases *= len(nums)
            vsp.SetDoubleAnalysisInput("VSPAEROSweep", start_k, [nums[0]])
            vsp.SetDoubleAnalysisInput("VSPAEROSweep", end_k, [nums[-1]])
            vsp.SetIntAnalysisInput("VSPAEROSweep", n_k, [len(nums)])
    if not stability and total_cases > 41:
        raise ValueError(f"VSPAERO flight grid exceeds 41-case cap (requested {total_cases})")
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

    trim_req = options.get("trim") if not stability else None
    if trim_req and isinstance(trim_req, dict):
        if total_cases != 1:
            raise ValueError("VSPAERO -trim requires exactly 1 flight case (alpha_points=1 and scalar beta/mach/reynolds)")
        cl_req_chk = float(trim_req["cl_required"])
        trim_tol_chk = float(trim_req.get("tolerance", 0.01))
        if not finite(cl_req_chk) or not finite(trim_tol_chk) or trim_tol_chk <= 0:
            raise ValueError("VSPAERO -trim requires finite cl_required and positive finite tolerance")
        # Force single-point sweep dimensions so a frozen .vsp3 with stored AlphaNpts/MachNpts/etc. > 1
        # never writes multi-point lists that cause `vspaero -trim` to abort.
        cur_sweep = collect_analysis_inputs("VSPAEROSweep")
        for s_k, e_k, n_k in (
            ("AlphaStart", "AlphaEnd", "AlphaNpts"),
            ("BetaStart", "BetaEnd", "BetaNpts"),
            ("MachStart", "MachEnd", "MachNpts"),
            ("ReCref", "ReCrefEnd", "ReCrefNpts"),
        ):
            vsp.SetIntAnalysisInput("VSPAEROSweep", n_k, [1])
            s_vals = cur_sweep.get(s_k)
            if isinstance(s_vals, list) and s_vals and finite(s_vals[0]):
                vsp.SetDoubleAnalysisInput("VSPAEROSweep", e_k, [float(s_vals[0])])
        all_groups = list(vsp.GetControlSurfaceGroupIDVec())
        group_names = [
            str(vsp.GetVSPAEROControlGroupNameByID(gid) or f"group_{idx}")
            for idx, gid in enumerate(all_groups)
        ]
        active_groups = []
        for gid in all_groups:
            act_pid = vsp.FindParm(gid, "ActiveFlag", "ControlSurfaceGroup")
            if not act_pid or int(round(vsp.GetParmVal(act_pid))) == 1:
                active_groups.append(gid)
        requested_group = trim_req.get("control_group")
        chosen_gid: str | None = None
        if requested_group is not None:
            if isinstance(requested_group, int) and 0 <= requested_group < len(all_groups):
                chosen_gid = all_groups[requested_group]
            elif isinstance(requested_group, str):
                want = requested_group.strip().lower()
                matches = [
                    gid for gid, nm in zip(all_groups, group_names, strict=False)
                    if nm.strip().lower() == want or gid.lower() == want
                ]
                if len(matches) == 1:
                    chosen_gid = matches[0]
            if chosen_gid is None:
                raise ValueError(
                    f"Unknown trim control_group {requested_group!r}; available groups: {group_names}."
                )
        elif len(active_groups) > 1:
            # Auto-isolate a unique pitch/elevon control group on multi-control-surface aircraft
            # (e.g. Aileron + Flap + Elevator + Rudder, or Elevon + Elevon_Roll) inside this isolated snapshot.
            non_pitch_tokens = ("roll", "aileron", "yaw", "rudder", "flap", "spoiler", "brake")
            pitch_exact = ("elevator", "elevon_pitch", "elevon", "pitch", "canard", "ruddervator_pitch")
            active_named = [
                (gid, nm.strip().lower())
                for gid, nm in zip(all_groups, group_names, strict=False)
                if gid in active_groups
            ]
            # 1) Exact name match first (handles ["Elevon", "Elevon_Roll"] deterministically).
            for tok in pitch_exact:
                exact_matches = [gid for gid, low in active_named if low == tok]
                if len(exact_matches) == 1:
                    chosen_gid = exact_matches[0]
                    break
            # 2) Substring match excluding roll/yaw/flap groups (handles e.g. "Tail_Elevator" or "Main_Elevon_Pitch").
            if chosen_gid is None:
                for tok in pitch_exact:
                    sub_matches = [
                        gid for gid, low in active_named
                        if tok in low and not any(nt in low for nt in non_pitch_tokens if nt != tok and not (tok == "ruddervator_pitch" and nt == "rudder"))
                    ]
                    if len(sub_matches) == 1:
                        chosen_gid = sub_matches[0]
                        break
        if chosen_gid is not None:
            for gid in all_groups:
                act_pid = vsp.FindParm(gid, "ActiveFlag", "ControlSurfaceGroup")
                if act_pid:
                    vsp.SetParmVal(act_pid, 1.0 if gid == chosen_gid else 0.0)
            vsp.Update()
            active_groups = [chosen_gid]
        if len(active_groups) != 1:
            raise ValueError(
                f"VSPAERO native -trim requires exactly 1 active control surface group (found {len(active_groups)}: {group_names}). "
                "Specify trim.control_group='<pitch_group_name>' or keep only the pitch/elevon control group active."
            )
        vsp.SetIntAnalysisInput("VSPAEROSweep", "StopBeforeRun", [1])

    stab_mode = options.get("stability_mode") or "6dof"
    unsteady_map = {"6dof": 1, "roll_rate": 2, "pitch_rate": 3, "yaw_rate": 4, "pitch": 5, "adjoint": 6}
    vsp.SetIntAnalysisInput("VSPAEROSweep", "UnsteadyType", [unsteady_map.get(stab_mode, 1) if stability else 0])

    sweep_inputs = {k: (v[0] if isinstance(v, list) and len(v) == 1 else v)
                    for k, v in collect_analysis_inputs("VSPAEROSweep").items()}
    err_mgr = vsp.ErrorMgrSingleton.getInstance()
    while err_mgr.GetNumTotalErrors() > 0:
        err_mgr.PopLastError()
    root_id = vsp.ExecAnalysis("VSPAEROSweep")
    vsp_errs: list[str] = []
    while err_mgr.GetNumTotalErrors() > 0:
        e = err_mgr.PopLastError()
        msg = e.GetErrorString() if hasattr(e, "GetErrorString") else str(e)
        if msg:
            vsp_errs.append(msg)
    if vsp_errs and not root_id:
        raise RuntimeError(f"VSPAEROSweep failed: {'; '.join(vsp_errs)}")

    # Native vspaero -trim execution: VSPAEROMgr doesn't expose -trim directly, so StopBeforeRun=1
    # generated the authoritative mesh + .vspaero setup, and we now patch Trim* lines and invoke vspaero -trim.
    if trim_req and isinstance(trim_req, dict):
        setup_matches = sorted(workdir.glob("*.vspaero"))
        if not setup_matches:
            raise WorkerDiagnosticError(
                "VSPAERO StopBeforeRun did not generate a .vspaero setup file for -trim",
                code="VSPAERO_TRIM_SETUP_MISSING",
            )
        setup_path = setup_matches[0]
        cl_req = float(trim_req["cl_required"])
        trim_tol = float(trim_req.get("tolerance", 0.01))
        trim_iters = max(1, min(int(trim_req.get("max_iterations", 10)), 25))
        orig_txt = setup_path.read_text(encoding="utf-8", errors="replace")
        # Strip any pre-existing Trim* directives (vspaero.C stops at the first match).
        cleaned_lines = [
            ln for ln in orig_txt.splitlines()
            if not ln.lstrip().startswith(("TrimNumberOfIterations", "TrimCLRequired", "TrimTolerance"))
        ]
        patched = (
            "\n".join(cleaned_lines).rstrip()
            + f"\nTrimNumberOfIterations = {trim_iters}\n"
            + f"TrimCLRequired = {cl_req:.6f}\n"
            + f"TrimTolerance = {trim_tol:.6f}\n"
        )
        setup_path.write_text(patched, encoding="utf-8")
        case_stem = setup_path.stem
        vspaero_exe = str(Path(VSPAERO_BIN_DIR) / "vspaero")
        cli_args = ["-omp", str(ncpu), "-trim"]
        if vsp_container:
            ge_tog = vsp.FindParm(vsp_container, "GroundEffectToggle", "VSPAERO")
            ge_val = vsp.FindParm(vsp_container, "GroundEffect", "VSPAERO")
            if ge_tog and int(round(vsp.GetParmVal(ge_tog))) == 1 and ge_val:
                h_ge = float(vsp.GetParmVal(ge_val))
                if finite(h_ge) and h_ge >= 0.0:
                    cli_args.extend(["-groundheight", f"{h_ge:.6f}"])
        cli_args.append(case_stem)
        try:
            proc = subprocess.run(
                [vspaero_exe, *cli_args],
                cwd=str(workdir),
                capture_output=True,
                text=True,
                timeout=240,
                check=False,
            )
        except subprocess.TimeoutExpired as exc:
            raise WorkerDiagnosticError(
                "VSPAERO -trim timed out after 240s",
                code="VSPAERO_TRIM_TIMEOUT",
                diagnostic={"args": cli_args, "timeout_s": 240},
                next_action="Reduce WakeNumIter (e.g. 8-16), coarsen wing tessellation, or lower trim.max_iterations.",
            ) from exc
        trim_data = parse_trim_file(workdir, tolerance=trim_tol)
        if proc.returncode != 0 or trim_data is None:
            tail = ((proc.stderr or "") + "\n" + (proc.stdout or "")).strip()[-1200:]
            raise WorkerDiagnosticError(
                f"VSPAERO -trim exited with code {proc.returncode} (trim_found={trim_data is not None})",
                code="VSPAERO_TRIM_FAILED",
                diagnostic={"returncode": proc.returncode, "solver_log_tail": tail, "setup_excerpt": patched[:500]},
                next_action="Verify exactly 1 active pitch/elevon control surface group exists with non-zero pitch authority (CMm_delta != 0) and a reasonable TrimCLRequired.",
            )
        products = _collect_vspaero_products(workdir)
        hist_row = parse_history_last_row(workdir) or {}
        actuator_disks = extract_actuator_disks()
        ref = {k: float(sweep_inputs[vk]) for k, vk in (("sref", "Sref"), ("bref", "bref"), ("cref", "cref"), ("xcg", "Xcg"), ("ycg", "Ycg"), ("zcg", "Zcg"))}
        trimmed_cd = hist_row.get("cd")
        trimmed_cdi = hist_row.get("cdi")
        trimmed_ld = (
            (trim_data["cl"] / trimmed_cd)
            if (trimmed_cd is not None and abs(trimmed_cd) > 1e-12)
            else hist_row.get("ld")
        )
        trimmed_case = {
            "alpha_deg": trim_data["alpha_deg"],
            "beta_deg": float(sweep_inputs.get("BetaStart", 0.0)),
            "mach": float(sweep_inputs.get("MachStart", 0.0)),
            "reynolds": float(sweep_inputs.get("ReCref", 0.0)),
            "cl": trim_data["cl"],
            "cd": trimmed_cd,
            **({"cdi": trimmed_cdi} if trimmed_cdi is not None else {}),
            **({"ld": trimmed_ld} if trimmed_ld is not None else {}),
            "cmy": trim_data["cm"],
            "deflection_deg": trim_data["deflection_deg"],
            **({"log10_l2_residual": hist_row["log10_l2_residual"]} if hist_row.get("log10_l2_residual") is not None else {}),
            **({"log10_max_residual": hist_row["log10_max_residual"]} if hist_row.get("log10_max_residual") is not None else {}),
            "converged": trim_data["converged"],
        }
        return {
            "solver_launches": 1, "snapshot_sha256": snapshot_sha, "analysis": "vspaero_sweep",
            "native_analysis": "VSPAEROSweep", "effective_inputs": {"geometry": geom_inputs, "sweep": sweep_inputs, "trim": trim_req},
            "results": None, "products": products, "warnings": [RAW_NATIVE_WARNING],
            "data": {
                "snapshotSha256": snapshot_sha, "snapshot_sha256": snapshot_sha, "rootId": root_id,
                "reference": ref, "cases": [trimmed_case], "trim": trim_data,
                **({"actuator_disks": actuator_disks} if actuator_disks else {}),
                "sweepInputs": sweep_inputs, "geometryInputs": geom_inputs,
                "solver": {"exitCode": 0, "args": cli_args, "setup": patched,
                           "version": f"OpenVSP {vsp.GetVSPVersion()} Native OpenMP -trim (NCPU={ncpu})"},
            },
        }
    child_ids = list(vsp.GetStringResults(root_id, "ResultsVec")) if (root_id and "ResultsVec" in vsp.GetAllDataNames(root_id)) else []
    products = _collect_vspaero_products(workdir)
    setup_text = _read_setup_text(workdir)
    ref = {k: float(sweep_inputs[vk]) for k, vk in (("sref", "Sref"), ("bref", "bref"), ("cref", "cref"), ("xcg", "Xcg"), ("ycg", "Ycg"), ("zcg", "Zcg"))}

    # Detect early VSPAERO solver abort (missing .polar/.stab or stub empty VSPAERO_History) BEFORE
    # parsing sectional loads so supersonic Mach>=1.0 aborts never masquerade as missing wing sections.
    mach_start = float(sweep_inputs.get("MachStart", 0.0) or 0.0)
    workdir_suffixes = {p.suffix.lower() for p in workdir.iterdir() if p.is_file()}
    expected_stab_suffix = {
        "roll_rate": ".pstab",
        "pitch_rate": ".qstab",
        "yaw_rate": ".rstab",
    }.get(stab_mode, ".stab")
    missing_primary_output = (
        (expected_stab_suffix not in workdir_suffixes) if stability else (".polar" not in workdir_suffixes)
    ) or any("Could not open Polar file" in e or "Could not open Stab file" in e for e in vsp_errs)
    empty_hist_stub = any(
        vsp.GetResultsName(cid) == "VSPAERO_History"
        and not list(vsp.GetDoubleResults(cid, "log10( MaxResidual )"))
        for cid in child_ids
    )
    if missing_primary_output or empty_hist_stub:
        wd_info = _vspaero_workdir_tail(workdir)
        err_note = f" (vsp_errors: {'; '.join(vsp_errs[:4])})" if vsp_errs else ""
        if mach_start >= 1.0:
            raise WorkerDiagnosticError(
                f"VSPAERO VLM solver aborted without writing {'stability (.stab)' if stability else 'polar (.polar)'} "
                f"output at supersonic Mach={mach_start:.2f}{err_note}.",
                code="VSPAERO_SUPERSONIC_ABORT",
                diagnostic={
                    "stage": "vspaero_stability" if stability else "vspaero_sweep",
                    "mach": mach_start,
                    "vsp_errors": vsp_errs[:6],
                    "workdir_files": wd_info["files"],
                    "file_tails": wd_info["tails"],
                },
                next_action=(
                    f"OpenVSP VSPAERO VLM aborted at supersonic Mach={mach_start:.2f}. "
                    f"Use native `wave_drag` (Eminton-Lord) for Ma={mach_start:.2f} supersonic zero-lift wave drag, "
                    "and run `vspaero_sweep` / `vspaero_stability` at subsonic Mach conditions."
                ),
            )
        raise WorkerDiagnosticError(
            f"VSPAERO solver aborted before writing {'stability (.stab)' if stability else 'polar (.polar)'} "
            f"output at Mach={mach_start:.2f}{err_note}.",
            code="VSPAERO_SOLVER_ABORTED",
            diagnostic={
                "stage": "vspaero_stability" if stability else "vspaero_sweep",
                "mach": mach_start,
                "vsp_errors": vsp_errs[:6],
                "workdir_files": wd_info["files"],
                "file_tails": wd_info["tails"],
            },
            next_action=(
                "Check ThinGeomSet/GeomSet membership, reduce wake_iter (e.g. 16-24), or inspect "
                "diagnostic.file_tails and diagnostic.vsp_errors before retrying."
            ),
        )

    if stability:
        cs_groups = [{"index": i, "id": gid, "name": vsp.GetVSPAEROControlGroupNameByID(gid)}
                     for i, gid in enumerate(vsp.GetControlSurfaceGroupIDVec())]
        stab_rows, conv_rows = [], []
        for cid in child_ids:
            cname = vsp.GetResultsName(cid)
            if cname == "VSPAERO_History":
                res_hist = list(vsp.GetDoubleResults(cid, "log10( MaxResidual )"))
                if not res_hist:
                    raise ValueError(f"VSPAERO_History {cid} returned empty log10( MaxResidual )")
                conv_rows.append({"history_id": cid, "max_log10_residual": float(res_hist[-1])})
            elif cname == "VSPAERO_Stab":
                all_entries = result_object(cid)["fields"]
                fields = {f["name"]: f["value"] for f in all_entries if f["index"] == 0}
                if stab_mode == "pitch":
                    # Consume OpenVSP ResultsMgr directly (ReadStabFile stores AerodynamicCenterisat[0..2]).
                    ac_vals = [
                        float(v)
                        for f in all_entries
                        if (f["name"] == "AerodynamicCenterisat" or f["name"].lower().startswith("aerodynamiccenter"))
                        for v in (f["value"] if isinstance(f["value"], list) else [])
                        if finite(v)
                    ][:3]
                    if len(ac_vals) != 3:
                        raise ValueError(
                            f"Native VSPAERO_Stab ResultsMgr missing 3 aerodynamic center coordinates (got {ac_vals!r})"
                        )
                    alpha_val = float(fields["FC_AoA_"][0])
                    fields["AerodynamicCenter"] = ac_vals
                    fields["requested_alpha_deg"] = alpha_val - 1.0
                    fields["alpha_perturbation_deg"] = 1.0
                fields["mode"] = stab_mode
                stab_rows.append({"id": cid, "fields": fields, "derivatives": extract_stability_derivatives(fields, cs_groups)})
        stab_rows.sort(key=lambda r: float(r["fields"]["FC_AoA_"][0]))
        if cond and len(stab_rows) != alpha_n:
            n_thick = len(vsp.GetGeomSetAtIndex(int(thick_set))) if (thick_set is not None and int(thick_set) >= 0) else 0
            n_thin = len(vsp.GetGeomSetAtIndex(int(thin_set))) if (thin_set is not None and int(thin_set) >= 0) else 0
            child_names = [vsp.GetResultsName(cid) for cid in child_ids]
            wd_info = _vspaero_workdir_tail(workdir)
            non_lifting = _thin_set_non_lifting_members(thin_set)
            err_note = f"; vsp_errors={'; '.join(vsp_errs[:4])}" if vsp_errs else ""
            nl_note = f"; non_lifting_in_thin_set={non_lifting}" if non_lifting else ""
            nl_fix = (
                f"ThinGeomSet={thin_set} contains thick/non-lifting bodies {non_lifting} — create a dedicated "
                "lifting-only set containing ONLY Wing/Tail/Prop geoms and pass it as reference.lifting_set! "
                if non_lifting
                else ""
            )
            raise WorkerDiagnosticError(
                f"Stability result does not cover every requested alpha ({len(stab_rows)} vs {alpha_n}) "
                f"[mode={stab_mode}, GeomSet={thick_set} ({n_thick} geoms), ThinGeomSet={thin_set} ({n_thin} geoms), "
                f"results={child_names[:8]}{nl_note}{err_note}]",
                code="VSPAERO_STABILITY_EMPTY",
                diagnostic={
                    "stage": "vspaero_stability",
                    "stability_mode": stab_mode,
                    "stab_rows": len(stab_rows),
                    "requested_alphas": alpha_n,
                    "geom_set": thick_set,
                    "geom_set_count": n_thick,
                    "thin_geom_set": thin_set,
                    "thin_geom_set_count": n_thin,
                    **({"non_lifting_in_thin_set": non_lifting} if non_lifting else {}),
                    "child_results": child_names[:12],
                    "vsp_errors": vsp_errs[:6],
                    "workdir_files": wd_info["files"],
                    "file_tails": wd_info["tails"],
                    "setup_excerpt": setup_text[:500],
                },
                next_action=(
                    f"{nl_fix}Do NOT repeat the identical vspaero_stability call. Check diagnostic.solver_log_tail, "
                    "ThinGeomSet/GeomSet membership, degenerate/zero-chord wing sections, or overlapping surfaces; "
                    "try a single alpha point (e.g. alpha_deg=[2.0]) or lower wake_iterations to isolate solver convergence."
                ),
            )
        cli_flag = _STAB_CLI_FLAG.get(stab_mode, "-stab")
        actuator_disks = extract_actuator_disks()
        return {
            "solver_launches": 1, "snapshot_sha256": snapshot_sha, "analysis": "vspaero_stability",
            "native_analysis": "VSPAEROSweep", "effective_inputs": {"geometry": geom_inputs, "sweep": sweep_inputs},
            "results": None, "products": products, "warnings": [RAW_NATIVE_WARNING],
            "data": {
                "snapshot_sha256": snapshot_sha, "native_analysis": "VSPAEROSweep",
                "stability": stab_rows, "convergence": conv_rows, "geometry_inputs": geom_inputs, "sweep_inputs": sweep_inputs,
                **({"actuator_disks": actuator_disks} if actuator_disks else {}),
                "solver": {"exitCode": 0, "args": ["-omp", str(ncpu), cli_flag], "setup": setup_text,
                           "version": f"OpenVSP {vsp.GetVSPVersion()} Native OpenMP (NCPU={ncpu})"},
            },
        }

    polar_ids = [cid for cid in child_ids if vsp.GetResultsName(cid) == "VSPAERO_Polar"]
    hist_ids = [cid for cid in child_ids if vsp.GetResultsName(cid) == "VSPAERO_History"]
    load_ids = [cid for cid in child_ids if vsp.GetResultsName(cid) == "VSPAERO_Load"]
    if not hist_ids and not polar_ids:
        n_thick = len(vsp.GetGeomSetAtIndex(int(thick_set))) if (thick_set is not None and int(thick_set) >= 0) else 0
        n_thin = len(vsp.GetGeomSetAtIndex(int(thin_set))) if (thin_set is not None and int(thin_set) >= 0) else 0
        child_names = [vsp.GetResultsName(cid) for cid in child_ids]
        wd_info = _vspaero_workdir_tail(workdir)
        non_lifting = _thin_set_non_lifting_members(thin_set)
        err_note = f"; vsp_errors={'; '.join(vsp_errs[:4])}" if vsp_errs else ""
        nl_note = f"; non_lifting_in_thin_set={non_lifting}" if non_lifting else ""
        nl_fix = (
            f"ThinGeomSet={thin_set} contains thick/non-lifting bodies {non_lifting} — create a dedicated "
            "lifting-only set containing ONLY Wing/Tail/Prop geoms and pass it as reference.lifting_set! "
            if non_lifting
            else ""
        )
        raise WorkerDiagnosticError(
            f"VSPAERO did not produce any VSPAERO_Polar/VSPAERO_History results "
            f"(GeomSet={thick_set} [{n_thick} geoms], ThinGeomSet={thin_set} [{n_thin} geoms]{nl_note}{err_note})",
            code="VSPAERO_EMPTY_RESULT",
            diagnostic={
                "stage": "vspaero_sweep",
                "geom_set": thick_set,
                "geom_set_count": n_thick,
                "thin_geom_set": thin_set,
                "thin_geom_set_count": n_thin,
                **({"non_lifting_in_thin_set": non_lifting} if non_lifting else {}),
                "child_results": child_names[:12],
                "vsp_errors": vsp_errs[:6],
                "workdir_files": wd_info["files"],
                "file_tails": wd_info["tails"],
                "setup_excerpt": setup_text[:500],
            },
            next_action=(
                f"{nl_fix}Verify lifting surfaces are assigned to ThinGeomSet with GeomSet=-1 (or thick GeomSet for panel mode), "
                "inspect diagnostic.solver_log_tail, and check for degenerate panels before re-running."
            ),
        )

    # Index convergence residuals from VSPAERO_History by (alpha, beta, mach, re) AND base (alpha, beta, mach).
    hist_by_key: list[dict[str, Any]] = []
    for hid in hist_ids:
        hnames = set(vsp.GetAllDataNames(hid))
        def _hlast(col: str, _hid: str = hid, _hnames: set[str] = hnames) -> float | None:
            if col not in _hnames:
                return None
            vals = list(vsp.GetDoubleResults(_hid, col))
            return float(vals[-1]) if vals and finite(vals[-1]) else None
        wake_iters = list(vsp.GetIntResults(hid, "WakeIter")) if "WakeIter" in hnames else []
        hist_by_key.append({
            "history_id": hid,
            "alpha_deg": float(vsp.GetDoubleResults(hid, "FC_AoA_")[0]),
            "beta_deg": float(vsp.GetDoubleResults(hid, "FC_Beta_")[0]),
            "mach": float(vsp.GetDoubleResults(hid, "FC_Mach_")[0]),
            "reynolds": float(vsp.GetDoubleResults(hid, "FC_ReCref_")[0]),
            "log10_l2_residual": _hlast("log10( L2Residual )"),
            "log10_max_residual": _hlast("log10( MaxResidual )"),
            "wake_iteration": int(wake_iters[-1]) if wake_iters else 0,
            "cl": _hlast("CLtot"), "cd": _hlast("CDtot"), "cdi": _hlast("CDi"), "cdi_wake": _hlast("CDiw"),
            "cmy": _hlast("CMytot"), "cmx": _hlast("CMxtot"), "cmz": _hlast("CMztot"),
            "cfx": _hlast("CFxtot"), "cfy": _hlast("CFytot"), "cfz": _hlast("CFztot"),
            "ld": _hlast("L/D"),
        })

    # Authoritative forces/moments come from VSPAERO_Polar (OpenVSP recalculates multi-Re polars there,
    # whereas VSPAERO_History copies first-Re CL/CF/CM verbatim).
    # Exact column names written by VSPAEROMgr::ReadPolarFile (VSPAEROMgr.cpp:2810-2851):
    # Alpha, Beta, Mach, Re_1e6, CLtot, CDtot, CDi, CDiw, CMxtot, CMytot, CMztot, CFxtot, CFytot, CFztot, L_D
    cases: list[dict[str, Any]] = []
    if polar_ids:
        for pid in polar_ids:
            pnames = set(vsp.GetAllDataNames(pid))
            def _pvec(col: str, _pid: str = pid, _pnames: set[str] = pnames) -> list[float]:
                return [float(x) for x in vsp.GetDoubleResults(_pid, col)] if col in _pnames else []
            required_cols = ("Alpha", "CLtot", "CDtot")
            missing_cols = [c for c in required_cols if c not in pnames]
            if missing_cols:
                raise RuntimeError(
                    f"VSPAERO_Polar result {pid} missing required native columns: {', '.join(missing_cols)}"
                )
            aoas = _pvec("Alpha")
            betas = _pvec("Beta")
            machs = _pvec("Mach")
            res_re_1e6 = _pvec("Re_1e6")
            cls, cds, cdis, cdiws = _pvec("CLtot"), _pvec("CDtot"), _pvec("CDi"), _pvec("CDiw")
            cmxs, cmys, cmzs = _pvec("CMxtot"), _pvec("CMytot"), _pvec("CMztot")
            cfxs, cfys, cfzs = _pvec("CFxtot"), _pvec("CFytot"), _pvec("CFztot")
            lds = _pvec("L_D")
            for i in range(len(aoas)):
                a = aoas[i]
                b = betas[i] if i < len(betas) else float(sweep_inputs.get("BetaStart", 0.0))
                m = machs[i] if i < len(machs) else float(sweep_inputs.get("MachStart", 0.0))
                re_v = (res_re_1e6[i] * 1e6) if i < len(res_re_1e6) else float(sweep_inputs.get("ReCref", 0.0))
                hmatch = next(
                    (
                        h for h in hist_by_key
                        if near(h["alpha_deg"], a, 1e-4) and near(h["beta_deg"], b, 1e-4)
                        and (near(h["mach"], m, 1e-4) or (m == 0.0 and near(h["mach"], 0.001, 1e-4)))
                        and near(h["reynolds"], re_v, 1e-3)
                    ),
                    None,
                ) or next(
                    (
                        h for h in hist_by_key
                        if near(h["alpha_deg"], a, 1e-4) and near(h["beta_deg"], b, 1e-4)
                        and (near(h["mach"], m, 1e-4) or (m == 0.0 and near(h["mach"], 0.001, 1e-4)))
                    ),
                    None,
                )
                cl = cls[i] if i < len(cls) and finite(cls[i]) else None
                cd = cds[i] if i < len(cds) and finite(cds[i]) else None
                cdi = cdis[i] if i < len(cdis) and finite(cdis[i]) else None
                cdiw = cdiws[i] if i < len(cdiws) and finite(cdiws[i]) else None
                ld = lds[i] if i < len(lds) and finite(lds[i]) else ((cl / cd) if (cl is not None and cd) else None)
                max_res = hmatch["log10_max_residual"] if hmatch else None
                cases.append({
                    "alpha_deg": a, "beta_deg": b, "mach": m, "reynolds": re_v,
                    "cl": cl, "cd": cd, "cdi": cdi, **({"cdi_wake": cdiw} if cdiw is not None else {}),
                    "cmy": cmys[i] if i < len(cmys) and finite(cmys[i]) else None,
                    "cmx": cmxs[i] if i < len(cmxs) and finite(cmxs[i]) else None,
                    "cmz": cmzs[i] if i < len(cmzs) and finite(cmzs[i]) else None,
                    "cfx": cfxs[i] if i < len(cfxs) and finite(cfxs[i]) else None,
                    "cfy": cfys[i] if i < len(cfys) and finite(cfys[i]) else None,
                    "cfz": cfzs[i] if i < len(cfzs) and finite(cfzs[i]) else None,
                    **({"ld": ld} if ld is not None else {}),
                    "log10_l2_residual": hmatch["log10_l2_residual"] if hmatch else None,
                    "log10_max_residual": max_res,
                    "wake_iteration": hmatch["wake_iteration"] if hmatch else 0,
                    "history_id": hmatch["history_id"] if hmatch else None,
                    "converged": bool(max_res is not None and max_res <= -2.0),
                })
    else:
        for h in hist_by_key:
            cl, cd, ld_raw = h["cl"], h["cd"], h["ld"]
            ld = ld_raw if ld_raw is not None else ((cl / cd) if (cl is not None and cd) else None)
            max_res = h["log10_max_residual"]
            cases.append({
                "alpha_deg": h["alpha_deg"], "beta_deg": h["beta_deg"], "mach": h["mach"], "reynolds": h["reynolds"],
                "cl": cl, "cd": cd, "cdi": h["cdi"], **({"cdi_wake": h["cdi_wake"]} if h["cdi_wake"] is not None else {}),
                "cmy": h["cmy"], "cmx": h["cmx"], "cmz": h["cmz"],
                "cfx": h["cfx"], "cfy": h["cfy"], "cfz": h["cfz"],
                **({"ld": ld} if ld is not None else {}),
                "log10_l2_residual": h["log10_l2_residual"], "log10_max_residual": max_res,
                "wake_iteration": h["wake_iteration"], "history_id": h["history_id"],
                "converged": bool(max_res is not None and max_res <= -2.0),
            })
    cases.sort(key=lambda c: (c["alpha_deg"], c["beta_deg"], c["mach"], c["reynolds"]))
    spanwise = extract_spanwise_loads(load_ids, ref["sref"], ref["bref"])
    rotors, groups = extract_rotor_and_group_results(child_ids)
    actuator_disks = extract_actuator_disks()
    cp_slices = extract_cp_slices(child_ids)
    return {
        "solver_launches": 1, "snapshot_sha256": snapshot_sha, "analysis": "vspaero_sweep",
        "native_analysis": "VSPAEROSweep",
        "effective_inputs": {
            "geometry": geom_inputs, "sweep": sweep_inputs,
            **({"cp_slices": cp_slices_req} if cp_slices_req else {}),
        },
        "results": None, "products": products, "warnings": [RAW_NATIVE_WARNING],
        "data": {
            "snapshotSha256": snapshot_sha, "snapshot_sha256": snapshot_sha, "rootId": root_id,
            "reference": ref, "cases": cases,
            "sweepInputs": sweep_inputs, "geometryInputs": geom_inputs, "spanwise_loads": spanwise,
            **({"rotors": rotors} if rotors else {}),
            **({"groups": groups} if groups else {}),
            **({"actuator_disks": actuator_disks} if actuator_disks else {}),
            **({"cp_slices": cp_slices} if cp_slices else {}),
            "solver": {"exitCode": 0, "args": ["-omp", str(ncpu)], "setup": setup_text,
                       "version": f"OpenVSP {vsp.GetVSPVersion()} Native OpenMP (NCPU={ncpu})"},
        },
    }
