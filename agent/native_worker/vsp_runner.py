"""Isolated per-job Linux native headless OpenVSP 3.55.0 + OpenMP VSPAERO runner.

Invoked as a fresh subprocess per request by server.py so OpenVSP's C++ global
singletons never leak state across jobs and concurrent requests run truly in parallel.
"""
from __future__ import annotations

import base64
import contextlib
import hashlib
import io
import json
import math
import os
import sys
import tempfile
import traceback
from pathlib import Path
from typing import Any

import openvsp as vsp

if not hasattr(vsp, "GetVSPAEROSettingsID"):
    vsp.GetVSPAEROSettingsID = lambda: vsp.FindContainer("VSPAEROSettings", 0)


MAX_PRODUCT_BYTES = 32 * 1024 * 1024
DEFAULT_NCPU = max(1, min(int(os.environ.get("WEBVSP_NATIVE_NCPU", "8")), os.cpu_count() or 4))


def _finite(val: Any) -> bool:
    return isinstance(val, (int, float)) and not isinstance(val, bool) and math.isfinite(val)


def _sanitize_json(obj: Any) -> Any:
    if isinstance(obj, float):
        return obj if math.isfinite(obj) else None
    if isinstance(obj, list):
        return [_sanitize_json(v) for v in obj]
    if isinstance(obj, dict):
        return {k: _sanitize_json(v) for k, v in obj.items()}
    return obj


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _encode_product(name: str, data: bytes) -> dict[str, Any]:
    return {
        "name": name,
        "snapshot_sha256": _sha256_bytes(data),
        "snapshot_size": len(data),
        "snapshot_base64": base64.b64encode(data).decode("ascii"),
    }


def _collect_analysis_inputs(analysis: str) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for name in vsp.GetAnalysisInputNames(analysis):
        t = vsp.GetAnalysisInputType(analysis, name)
        if t == vsp.INT_DATA:
            out[name] = list(vsp.GetIntAnalysisInput(analysis, name))
        elif t == vsp.DOUBLE_DATA:
            out[name] = list(vsp.GetDoubleAnalysisInput(analysis, name))
        elif t == vsp.STRING_DATA:
            out[name] = list(vsp.GetStringAnalysisInput(analysis, name))
    return out


def _set_analysis_input(analysis: str, name: str, value: Any, explicit_type: str | None = None) -> None:
    t = vsp.GetAnalysisInputType(analysis, name)
    if explicit_type == "int" or (explicit_type is None and t == vsp.INT_DATA):
        vals = [int(v) for v in (value if isinstance(value, list) else [value])]
        vsp.SetIntAnalysisInput(analysis, name, vals)
    elif explicit_type == "double" or (explicit_type is None and t == vsp.DOUBLE_DATA):
        vals = [float(v) for v in (value if isinstance(value, list) else [value])]
        vsp.SetDoubleAnalysisInput(analysis, name, vals)
    elif explicit_type == "string" or (explicit_type is None and t == vsp.STRING_DATA):
        vals = [str(v) for v in (value if isinstance(value, list) else [value])]
        vsp.SetStringAnalysisInput(analysis, name, vals)
    else:
        raise ValueError(f"Unsupported native input {analysis}.{name}")


def _result_object(res_id: str) -> dict[str, Any]:
    name = vsp.GetResultsName(res_id)
    fields = []
    for key in vsp.GetAllDataNames(res_id):
        dtype = vsp.GetResultsType(res_id, key)
        if dtype == vsp.INT_DATA:
            val = list(vsp.GetIntResults(res_id, key))
        elif dtype == vsp.DOUBLE_DATA:
            val = list(vsp.GetDoubleResults(res_id, key))
        elif dtype == vsp.STRING_DATA:
            val = list(vsp.GetStringResults(res_id, key))
        elif dtype == vsp.VEC3D_DATA:
            val = [[p.x(), p.y(), p.z()] for p in vsp.GetVec3dResults(res_id, key)]
        else:
            continue
        fields.append({"name": key, "value": val})
    return {"id": res_id, "name": name, "fields": fields}


def _collect_result_tree(root_id: str) -> list[dict[str, Any]]:
    objs = [_result_object(root_id)]
    if "ResultsVec" in vsp.GetAllDataNames(root_id):
        for child_id in vsp.GetStringResults(root_id, "ResultsVec"):
            objs.append(_result_object(child_id))
    return objs


def _geom_tree() -> list[dict[str, Any]]:
    geoms = []
    for gid in vsp.FindGeoms():
        name = vsp.GetGeomName(gid)
        gtype = vsp.GetGeomTypeName(gid)
        parent = vsp.GetGeomParent(gid) or None
        origin = []
        for axis in ("X_Rel_Location", "Y_Rel_Location", "Z_Rel_Location"):
            pid = vsp.FindParm(gid, axis, "XForm")
            origin.append(float(vsp.GetParmVal(pid)) if pid else 0.0)
        geoms.append({"id": gid, "type": gtype, "name": name, "parent": parent, "origin": origin})
    return geoms


def _resolve_mode(mode_id: str | None) -> tuple[int | None, int | None]:
    if not mode_id:
        return None, None
    modes = list(vsp.GetAllModes())
    if mode_id not in modes:
        raise ValueError(f"Unknown native Mode: {mode_id}")
    normal_pid = vsp.FindParm(mode_id, "NormalSet", "Sets")
    degen_pid = vsp.FindParm(mode_id, "DegenSet", "Sets")
    normal_set = int(round(vsp.GetParmVal(normal_pid))) if normal_pid else -1
    degen_set = int(round(vsp.GetParmVal(degen_pid))) if degen_pid else -1
    return normal_set, degen_set


def _run_comp_mass(snapshot_sha: str, options: dict[str, Any], workdir: Path) -> dict[str, Any]:
    mass_opts = options.get("mass") or {}
    mode_id = options.get("mode_id")
    length_unit = mass_opts.get("length_unit", "native")
    geom_set = mass_opts.get("geom_set")
    densities = mass_opts.get("densities_kg_m3")
    if mode_id:
        if geom_set is not None or densities:
            raise ValueError("Native Mode supplies the geometry set and stored material presets")
        normal_set, _ = _resolve_mode(mode_id)
        geom_set = normal_set
    if geom_set is None:
        geom_set = 0
    num_sets = vsp.GetNumSets()
    if not isinstance(geom_set, int) or geom_set < 0 or geom_set >= num_sets:
        raise ValueError("Unknown native geometry set")

    geoms = [g for g in _geom_tree() if vsp.GetSetFlag(g["id"], geom_set)]
    if not geoms or len(geoms) > 64:
        raise ValueError("CompGeom requires 1–64 source geometries")

    vsp.SetAnalysisInputDefaults("CompGeom")
    vsp.SetIntAnalysisInput("CompGeom", "Set", [geom_set])
    vsp.SetIntAnalysisInput("CompGeom", "HalfMeshFlag", [1 if mass_opts.get("half_mesh") else 0])
    vsp.SetIntAnalysisInput("CompGeom", "UseModeFlag", [1 if mode_id else 0])
    if mode_id:
        vsp.SetStringAnalysisInput("CompGeom", "ModeID", [mode_id])
    cg_res = vsp.ExecAnalysis("CompGeom")
    mesh_ids = list(vsp.GetStringResults(cg_res, "Mesh_GeomID"))
    names = list(vsp.GetStringResults(cg_res, "Comp_Name"))
    wet_a = list(vsp.GetDoubleResults(cg_res, "Wet_Area"))
    theo_a = list(vsp.GetDoubleResults(cg_res, "Theo_Area"))
    wet_v = list(vsp.GetDoubleResults(cg_res, "Wet_Vol"))
    theo_v = list(vsp.GetDoubleResults(cg_res, "Theo_Vol"))
    components = [
        {"name": names[i], "wet_area": wet_a[i], "theoretical_area": theo_a[i],
         "wet_volume": wet_v[i], "theoretical_volume": theo_v[i]}
        for i in range(len(names))
    ]
    totals = {
        "wet_area": float(vsp.GetDoubleResults(cg_res, "Total_Wet_Area")[0]),
        "theoretical_area": float(vsp.GetDoubleResults(cg_res, "Total_Theo_Area")[0]),
        "wet_volume": float(vsp.GetDoubleResults(cg_res, "Total_Wet_Vol")[0]),
        "theoretical_volume": float(vsp.GetDoubleResults(cg_res, "Total_Theo_Vol")[0]),
    }
    if mesh_ids:
        vsp.DeleteGeom(mesh_ids[0])

    mass_props = None
    mass_mode = mass_opts.get("mass_mode")
    stored_unit = mass_opts.get("stored_mass_unit")
    if densities or mass_mode == "stored":
        if densities:
            source = [g for g in geoms if g["type"].lower() != "blank"]
            if length_unit == "native" or set(densities.keys()) != {g["id"] for g in source}:
                raise ValueError("Mass requires explicit m/ft units and a density for every nonblank source geometry")
            scale = 0.3048 if length_unit == "ft" else 1.0
            for g in geoms:
                pid = vsp.FindParm(g["id"], "PointMass", "Mass_Props")
                if pid:
                    vsp.SetParmVal(pid, 0.0)
            for g in source:
                d = float(densities[g["id"]])
                if not _finite(d) or d <= 0 or d > 1e7:
                    raise ValueError("Invalid effective solid density")
                vsp.SetParmVal(vsp.FindParm(g["id"], "Shell_Flag", "Mass_Props"), 0.0)
                vsp.SetParmVal(vsp.FindParm(g["id"], "Density", "Mass_Props"), d * (scale ** 3))
        vsp.Update()
        vsp.SetAnalysisInputDefaults("MassProp")
        vsp.SetIntAnalysisInput("MassProp", "Set", [geom_set])
        vsp.SetIntAnalysisInput("MassProp", "NumMassSlices", [int(mass_opts.get("slices") or 40)])
        vsp.SetIntAnalysisInput("MassProp", "MassSliceDir", [int(mass_opts.get("slice_dir") or 0)])
        vsp.SetIntAnalysisInput("MassProp", "UseModeFlag", [1 if mode_id else 0])
        if mode_id:
            vsp.SetStringAnalysisInput("MassProp", "ModeID", [mode_id])
        mp_res = vsp.ExecAnalysis("MassProp")
        m_scale = 0.45359237 if (mass_mode == "stored" and stored_unit == "lbm") else 1.0
        total_mass = float(vsp.GetDoubleResults(mp_res, "Total_Mass")[0]) * m_scale
        cg_vec = vsp.GetVec3dResults(mp_res, "Total_CG")[0]
        cg = [float(cg_vec.x()), float(cg_vec.y()), float(cg_vec.z())]
        inertia = {
            k: float(vsp.GetDoubleResults(mp_res, f"Total_{k}")[0]) * m_scale
            for k in ("Ixx", "Iyy", "Izz", "Ixy", "Ixz", "Iyz")
        }
        comp_masses = [float(x) * m_scale for x in vsp.GetDoubleResults(mp_res, "Comp_Mass")]
        mass_props = {
            "mass_kg": total_mass,
            "cg": cg,
            "inertia_kg_length2": inertia,
            "component_masses_kg": comp_masses,
            "approximation": (
                f"Native stored solid/shell and point mass properties, interpreting model mass units as {stored_unit}. No equipment, fuel or payload budget is inferred."
                if mass_mode == "stored"
                else "Effective homogeneous solid densities override stored shell/material settings in this Worker only. Stored point masses are excluded. No equipment, fuel or payload budget is inferred."
            ),
        }

    ref_area = mass_opts.get("reference_area")
    data = {
        "snapshot_sha256": snapshot_sha,
        "length_unit": length_unit,
        "components": components,
        "totals": totals,
        "mass_properties": mass_props,
        "density_assumptions": densities or {},
        "wetted_reference_ratio": (totals["wet_area"] / ref_area) if ref_area else None,
        "warnings": [
            "Native tessellation/CSG approximation; intersections, open surfaces and slice resolution can affect results. Theoretical surface area is not projected wing planform area.",
            "Density and units are user assumptions. Geometry volume alone is not physical aircraft mass.",
        ],
    }
    return {
        "solver_launches": None,
        "snapshot_sha256": snapshot_sha,
        "analysis": "comp_mass",
        "native_analysis": "CompGeom+MassProp",
        "effective_inputs": {"Set": [geom_set], "UseModeFlag": [1 if mode_id else 0], **({"ModeID": [mode_id]} if mode_id else {})},
        "results": None,
        "products": [],
        "warnings": [
            "Raw native results in the configured model and analysis units. This receipt does not certify mesh quality, convergence, aircraft performance or structural strength."
        ],
        "data": data,
    }


def _run_parasite_drag(snapshot_sha: str, options: dict[str, Any], workdir: Path) -> dict[str, Any]:
    mode_id = options.get("mode_id")
    vsp.SetAnalysisInputDefaults("ParasiteDrag")
    if mode_id:
        _resolve_mode(mode_id)
        vsp.SetIntAnalysisInput("ParasiteDrag", "UseModeFlag", [1])
        vsp.SetStringAnalysisInput("ParasiteDrag", "ModeID", [mode_id])
    inputs = options.get("inputs") or {}
    settings = options.get("settings") or {}
    if "Vinf" in settings and "Mach" in settings:
        raise ValueError("Specify Vinf with VelocityUnit, or Mach alone; Mach is derived from Vinf in atmospheric modes")
    for name, spec in inputs.items():
        _set_analysis_input("ParasiteDrag", name, spec["values"], spec.get("type"))
    for name, val in settings.items():
        _set_analysis_input("ParasiteDrag", name, val)
    eff = _collect_analysis_inputs("ParasiteDrag")
    res_id = vsp.ExecAnalysis("ParasiteDrag")
    objs = _collect_result_tree(res_id)
    products = []
    for fname in sorted(workdir.iterdir()):
        if fname.is_file() and fname.suffix in {".csv", ".txt"} and fname.name != "case.vsp3":
            products.append(_encode_product(fname.name, fname.read_bytes()))
    return {
        "solver_launches": None,
        "snapshot_sha256": snapshot_sha,
        "analysis": "parasite_drag",
        "native_analysis": "ParasiteDrag",
        "effective_inputs": eff,
        "results": {"objects": objs},
        "products": products,
        "warnings": [
            "Raw native results in the configured model and analysis units. This receipt does not certify mesh quality, convergence, aircraft performance or structural strength."
        ],
        "data": None,
    }


def _run_wave_drag(snapshot_sha: str, options: dict[str, Any], workdir: Path) -> dict[str, Any]:
    vsp.SetAnalysisInputDefaults("WaveDrag")
    for name, spec in (options.get("inputs") or {}).items():
        _set_analysis_input("WaveDrag", name, spec["values"], spec.get("type"))
    for name, val in (options.get("settings") or {}).items():
        _set_analysis_input("WaveDrag", name, val)
    eff = _collect_analysis_inputs("WaveDrag")
    res_id = vsp.ExecAnalysis("WaveDrag")
    return {
        "solver_launches": None,
        "snapshot_sha256": snapshot_sha,
        "analysis": "wave_drag",
        "native_analysis": "WaveDrag",
        "effective_inputs": eff,
        "results": {"objects": _collect_result_tree(res_id)},
        "products": [],
        "warnings": [
            "Raw native results in the configured model and analysis units. This receipt does not certify mesh quality, convergence, aircraft performance or structural strength."
        ],
        "data": None,
    }


def _collect_vspaero_products(workdir: Path) -> list[dict[str, Any]]:
    products = []
    total = 0
    suffixes = (".lod", ".adb", ".adb.cases", ".polar", ".stab", ".aerocenter.stab",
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
        products.append(_encode_product(f"case{suffix}", raw))
    return products


def _run_vspaero(snapshot_sha: str, options: dict[str, Any], workdir: Path, stability: bool) -> dict[str, Any]:
    vsp.SetVSPAEROPath("/usr/local/bin")
    mode_id = options.get("mode_id")
    settings = dict(options.get("settings") or {})
    aliases = {"WakeIters": "WakeNumIter", "RootWakeNodes": "NumWakeNodes", "WakeNodes": "NumWakeNodes"}
    normalized: dict[str, Any] = {}
    for k, v in settings.items():
        key = aliases.get(k, k)
        normalized[key] = v

    geom_set_ov = normalized.pop("GeomSet", None)
    thin_set_ov = normalized.pop("ThinGeomSet", None)
    if mode_id:
        if geom_set_ov is not None or thin_set_ov is not None:
            raise ValueError("Geometry Mode supplies both sets. Remove GeomSet and ThinGeomSet overrides.")
        thick_set, thin_set = _resolve_mode(mode_id)
    else:
        thick_set, thin_set = geom_set_ov, thin_set_ov

    # Bind container parms for VSPAERO settings
    vsp_container = vsp.FindContainer("VSPAEROSettings", 0)
    if vsp_container and mode_id:
        pid = vsp.FindParm(vsp_container, "UseModeFlag", "VSPAERO")
        if pid:
            vsp.SetParmVal(pid, 1.0)
        vsp.SetVSPAEROModeID(mode_id)
    for k, v in normalized.items():
        if k in ("AlphaStart", "AlphaEnd", "AlphaNpts"):
            raise ValueError(f"Set {k} through options.conditions.")
        if vsp_container and k not in ("NumWakeNodes",):
            pid = vsp.FindParm(vsp_container, k, "VSPAERO")
            if not pid:
                pid = vsp.FindParm(vsp_container, f"m_{k}", "VSPAERO")
            if pid:
                vsp.SetParmVal(pid, float(v))
    vsp.Update()

    # 1. VSPAEROComputeGeometry
    vsp.SetAnalysisInputDefaults("VSPAEROComputeGeometry")
    if mode_id:
        vsp.SetIntAnalysisInput("VSPAEROComputeGeometry", "UseModeFlag", [1])
        vsp.SetStringAnalysisInput("VSPAEROComputeGeometry", "ModeID", [mode_id])
        vsp.SetIntAnalysisInput("VSPAEROComputeGeometry", "GeomSet", [thick_set])
        vsp.SetIntAnalysisInput("VSPAEROComputeGeometry", "ThinGeomSet", [thin_set])
    else:
        if thick_set is not None:
            vsp.SetIntAnalysisInput("VSPAEROComputeGeometry", "GeomSet", [int(thick_set)])
        if thin_set is not None:
            vsp.SetIntAnalysisInput("VSPAEROComputeGeometry", "ThinGeomSet", [int(thin_set)])
    geom_inputs = {k: (v[0] if isinstance(v, list) and len(v) == 1 else v)
                   for k, v in _collect_analysis_inputs("VSPAEROComputeGeometry").items()}
    vsp.ExecAnalysis("VSPAEROComputeGeometry")

    # 2. VSPAEROSweep (steady or stability) with OpenMP multi-core NCPU
    vsp.SetAnalysisInputDefaults("VSPAEROSweep")
    if mode_id:
        vsp.SetIntAnalysisInput("VSPAEROSweep", "UseModeFlag", [1])
        vsp.SetStringAnalysisInput("VSPAEROSweep", "ModeID", [mode_id])
        vsp.SetIntAnalysisInput("VSPAEROSweep", "GeomSet", [thick_set])
        vsp.SetIntAnalysisInput("VSPAEROSweep", "ThinGeomSet", [thin_set])
    else:
        if thick_set is not None:
            vsp.SetIntAnalysisInput("VSPAEROSweep", "GeomSet", [int(thick_set)])
        if thin_set is not None:
            vsp.SetIntAnalysisInput("VSPAEROSweep", "ThinGeomSet", [int(thin_set)])

    ncpu = int(normalized.pop("NCPU", DEFAULT_NCPU))
    vsp.SetIntAnalysisInput("VSPAEROSweep", "NCPU", [max(1, ncpu)])

    cond = options.get("conditions") or {}
    if cond:
        vsp.SetDoubleAnalysisInput("VSPAEROSweep", "AlphaStart", [float(cond["alpha_start_deg"])])
        vsp.SetDoubleAnalysisInput("VSPAEROSweep", "AlphaEnd", [float(cond["alpha_end_deg"])])
        vsp.SetIntAnalysisInput("VSPAEROSweep", "AlphaNpts", [int(cond["alpha_points"])])

    flight_grid = options.get("flight_grid") or {}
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

    valid_sweep_inputs = set(vsp.GetAnalysisInputNames("VSPAEROSweep"))
    for k, spec in (options.get("inputs") or {}).items():
        if k in valid_sweep_inputs and isinstance(spec, dict) and "values" in spec:
            _set_analysis_input("VSPAEROSweep", k, spec["values"], spec.get("type"))
    for k, v in normalized.items():
        if k in valid_sweep_inputs:
            _set_analysis_input("VSPAEROSweep", k, v)
            if k == "MachStart" and "MachEnd" not in normalized:
                _set_analysis_input("VSPAEROSweep", "MachEnd", v)
                if "MachNpts" not in normalized and not flight_grid.get("mach"):
                    _set_analysis_input("VSPAEROSweep", "MachNpts", 1)
            if k == "ReCref" and "ReCrefEnd" not in normalized:
                _set_analysis_input("VSPAEROSweep", "ReCrefEnd", v)
                if "ReCrefNpts" not in normalized and not flight_grid.get("reynolds"):
                    _set_analysis_input("VSPAEROSweep", "ReCrefNpts", 1)
            if k == "BetaStart" and "BetaEnd" not in normalized:
                _set_analysis_input("VSPAEROSweep", "BetaEnd", v)
                if "BetaNpts" not in normalized and not flight_grid.get("beta_deg"):
                    _set_analysis_input("VSPAEROSweep", "BetaNpts", 1)

    stab_mode = options.get("stability_mode") or "6dof"
    if stability:
        unsteady_map = {"6dof": 1, "roll_rate": 2, "pitch_rate": 3, "yaw_rate": 4, "pitch": 5, "adjoint": 6}
        vsp.SetIntAnalysisInput("VSPAEROSweep", "UnsteadyType", [unsteady_map.get(stab_mode, 1)])
    else:
        vsp.SetIntAnalysisInput("VSPAEROSweep", "UnsteadyType", [0])

    sweep_inputs = {k: (v[0] if isinstance(v, list) and len(v) == 1 else v)
                    for k, v in _collect_analysis_inputs("VSPAEROSweep").items()}
    root_id = vsp.ExecAnalysis("VSPAEROSweep")
    child_ids = list(vsp.GetStringResults(root_id, "ResultsVec")) if "ResultsVec" in vsp.GetAllDataNames(root_id) else []

    products = _collect_vspaero_products(workdir)
    ref = {
        "sref": float(sweep_inputs["Sref"]),
        "bref": float(sweep_inputs["bref"]),
        "cref": float(sweep_inputs["cref"]),
        "xcg": float(sweep_inputs["Xcg"]),
        "ycg": float(sweep_inputs["Ycg"]),
        "zcg": float(sweep_inputs["Zcg"]),
    }

    if stability:
        stab_rows = []
        conv_rows = []
        for cid in child_ids:
            cname = vsp.GetResultsName(cid)
            if cname == "VSPAERO_History":
                res_hist = list(vsp.GetDoubleResults(cid, "log10( MaxResidual )"))
                conv_rows.append({"history_id": cid, "max_log10_residual": float(res_hist[-1])})
            elif cname == "VSPAERO_Stab":
                obj = _result_object(cid)
                fields = {f["name"]: f["value"] for f in obj["fields"]}
                fields["mode"] = stab_mode
                stab_rows.append({"id": cid, "fields": fields})
        stab_rows.sort(key=lambda r: float(r["fields"]["FC_AoA_"][0]))
        data = {
            "snapshot_sha256": snapshot_sha,
            "native_analysis": "VSPAEROSweep",
            "reference": sweep_inputs,
            "stability": stab_rows,
            "convergence": conv_rows,
            "geometry_inputs": geom_inputs,
            "sweep_inputs": sweep_inputs,
            "solver": {"exitCode": 0, "args": ["-omp", str(ncpu), "-stab"], "version": f"OpenVSP {vsp.GetVSPVersion()} Native OpenMP (NCPU={ncpu})"},
        }
        return {
            "solver_launches": 1,
            "snapshot_sha256": snapshot_sha,
            "analysis": "vspaero_stability",
            "native_analysis": "VSPAEROSweep",
            "effective_inputs": {"geometry": geom_inputs, "sweep": sweep_inputs},
            "results": None,
            "products": products,
            "warnings": [
                "Raw native results in the configured model and analysis units. This receipt does not certify mesh quality, convergence, aircraft performance or structural strength."
            ],
            "data": data,
        }

    # Steady sweep: read every flight case directly from VSPAERO_History (matching solverResults.ts)
    hist_ids = [cid for cid in child_ids if vsp.GetResultsName(cid) == "VSPAERO_History"]
    load_ids = [cid for cid in child_ids if vsp.GetResultsName(cid) == "VSPAERO_Load"]
    if not hist_ids:
        raise ValueError("VSPAERO did not produce any VSPAERO_History results")

    cases = []
    for hid in hist_ids:
        names = set(vsp.GetAllDataNames(hid))
        def _last(col: str) -> float | None:
            if col not in names:
                return None
            vals = list(vsp.GetDoubleResults(hid, col))
            return float(vals[-1]) if vals and _finite(vals[-1]) else None
        aoa = float(vsp.GetDoubleResults(hid, "FC_AoA_")[0])
        beta = float(vsp.GetDoubleResults(hid, "FC_Beta_")[0])
        mach = float(vsp.GetDoubleResults(hid, "FC_Mach_")[0])
        reynolds = float(vsp.GetDoubleResults(hid, "FC_ReCref_")[0])
        cl = _last("CLtot")
        cd = _last("CDtot")
        cdi = _last("CDi")
        cdiw = _last("CDiw")
        cmy = _last("CMytot")
        cmx = _last("CMxtot")
        cmz = _last("CMztot")
        cfx = _last("CFxtot")
        cfy = _last("CFytot")
        cfz = _last("CFztot")
        ld_raw = _last("L/D")
        ld = ld_raw if ld_raw is not None else ((cl / cd) if (cl is not None and cd is not None and cd != 0) else None)
        l2_res = _last("log10( L2Residual )")
        max_res = _last("log10( MaxResidual )")
        wake_iters = list(vsp.GetIntResults(hid, "WakeIter")) if "WakeIter" in names else []
        cases.append({
            "alpha_deg": aoa,
            "beta_deg": beta,
            "mach": mach,
            "reynolds": reynolds,
            "cl": cl,
            "cd": cd,
            "cdi": cdi,
            **({"cdi_wake": cdiw} if cdiw is not None else {}),
            "cmy": cmy,
            **({"cmx": cmx} if cmx is not None else {}),
            **({"cmz": cmz} if cmz is not None else {}),
            **({"cfx": cfx} if cfx is not None else {}),
            **({"cfy": cfy} if cfy is not None else {}),
            **({"cfz": cfz} if cfz is not None else {}),
            **({"ld": ld} if ld is not None else {}),
            **({"log10_l2_residual": l2_res} if l2_res is not None else {}),
            "log10_max_residual": max_res,
            "wake_iteration": int(wake_iters[-1]) if wake_iters else 0,
            "history_id": hid,
            "converged": bool(max_res is not None and max_res <= -2.0),
        })
    cases.sort(key=lambda c: (c["mach"], c["beta_deg"], c["alpha_deg"], c["reynolds"]))

    spanwise = []
    for lid in load_ids[:8]:
        obj = _result_object(lid)
        spanwise.append({"id": lid, "fields": {f["name"]: f["value"] for f in obj["fields"]}})

    data = {
        "snapshot_sha256": snapshot_sha,
        "reference": ref,
        "cases": cases,
        "sweepInputs": sweep_inputs,
        "geometryInputs": geom_inputs,
        "spanwise_loads": spanwise,
        "solver": {"exitCode": 0, "args": ["-omp", str(ncpu)], "version": f"OpenVSP {vsp.GetVSPVersion()} Native OpenMP (NCPU={ncpu})"},
    }
    return {
        "solver_launches": 1,
        "snapshot_sha256": snapshot_sha,
        "analysis": "vspaero_sweep",
        "native_analysis": "VSPAEROSweep",
        "effective_inputs": {"geometry": geom_inputs, "sweep": sweep_inputs},
        "results": None,
        "products": products,
        "warnings": [
            "Raw native results in the configured model and analysis units. This receipt does not certify mesh quality, convergence, aircraft performance or structural strength."
        ],
        "data": data,
    }


def _run_python(snapshot_path: Path, args: dict[str, Any], workdir: Path) -> dict[str, Any]:
    vsp.SetVSPAEROPath("/usr/local/bin")
    vsp.ClearVSPModel()
    vsp.ReadVSPFile(str(snapshot_path))
    vsp.Update()
    stdout_buf = io.StringIO()
    code = str(args.get("code") or "")
    ns: dict[str, Any] = {"__name__": "__main__"}
    with contextlib.redirect_stdout(stdout_buf):
        exec(compile(code, "<vsp_python>", "exec"), ns, ns)
    vsp.Update()
    out_path = workdir / "python-candidate.vsp3"
    vsp.WriteVSPFile(str(out_path), vsp.SET_ALL)
    out_bytes = out_path.read_bytes()
    out_sha = _sha256_bytes(out_bytes)
    geoms = _geom_tree()
    geom_types = list(vsp.GetGeomTypes())
    model_summary = None
    summary_error = None
    try:
        import vspkit
        model_summary = vspkit.model_summary()
    except Exception as exc:
        summary_error = str(exc)
    return {
        "snapshot_sha256": out_sha,
        "snapshot_size": len(out_bytes),
        "snapshot_base64": base64.b64encode(out_bytes).decode("ascii"),
        "geometry_count": len(geoms),
        "geometry_types": geom_types,
        "geometries": geoms,
        "stdout": stdout_buf.getvalue()[:32000],
        "value": "",
        "profile": None,
        "model_summary": model_summary,
        "summary_error": summary_error,
        "solver_launches": 0,
    }


def _run_blank(workdir: Path) -> dict[str, Any]:
    vsp.ClearVSPModel()
    vsp.Update()
    out_path = workdir / "blank.vsp3"
    vsp.WriteVSPFile(str(out_path), vsp.SET_ALL)
    out_bytes = out_path.read_bytes()
    return {
        "geometry_count": len(vsp.FindGeoms()),
        "geometry_types": list(vsp.GetGeomTypes()),
        "snapshot_sha256": _sha256_bytes(out_bytes),
        "snapshot_size": len(out_bytes),
        "snapshot_base64": base64.b64encode(out_bytes).decode("ascii"),
    }


def _run_inspect(snapshot_sha: str, args: dict[str, Any]) -> dict[str, Any]:
    query = args.get("query") or {}
    geoms = _geom_tree()
    offset = int(query.get("offset") or 0)
    limit = int(query.get("limit") or 20)
    page = geoms[offset: offset + limit]
    next_offset = (offset + limit) if (offset + limit) < len(geoms) else None
    sets = [
        {"index": i, "name": vsp.GetSetName(i), "geometry_ids": list(vsp.GetGeomSet(i))}
        for i in range(vsp.GetNumSets())
    ]
    return {
        "snapshot_sha256": snapshot_sha,
        "geometries": page,
        "sets": sets,
        "total": len(geoms),
        "next_offset": next_offset,
    }


def main() -> int:
    req = json.loads(sys.stdin.read())
    op = req["operation"]
    args = req.get("args") or {}
    snapshot_file = req.get("snapshot_file")
    snapshot_sha = req.get("snapshot_sha256") or ""
    output_file = req.get("output_file")

    def _emit(payload: dict[str, Any]) -> None:
        encoded = json.dumps(_sanitize_json(payload), allow_nan=False)
        if output_file:
            Path(output_file).write_text(encoded, encoding="utf-8")
        else:
            sys.stdout.write(encoded)

    with tempfile.TemporaryDirectory(prefix="vsp-job-") as tmp:
        workdir = Path(tmp)
        os.chdir(workdir)
        try:
            if op == "blank_base":
                out = _run_blank(workdir)
            else:
                if not snapshot_file or not Path(snapshot_file).is_file():
                    raise ValueError("Missing frozen .vsp3 snapshot file")
                case_path = workdir / "case.vsp3"
                case_path.write_bytes(Path(snapshot_file).read_bytes())
                if op == "python":
                    out = _run_python(case_path, args, workdir)
                else:
                    vsp.ClearVSPModel()
                    vsp.ReadVSPFile(str(case_path))
                    vsp.SetVSP3FileName(str(case_path))
                    vsp.Update()
                    if op == "candidate_inspect":
                        out = _run_inspect(snapshot_sha, args)
                    elif op == "native_analysis":
                        options = args.get("options") or {}
                        analysis = options.get("analysis")
                        if analysis == "comp_mass":
                            out = _run_comp_mass(snapshot_sha, options, workdir)
                        elif analysis == "parasite_drag":
                            out = _run_parasite_drag(snapshot_sha, options, workdir)
                        elif analysis == "wave_drag":
                            out = _run_wave_drag(snapshot_sha, options, workdir)
                        elif analysis == "vspaero_sweep":
                            out = _run_vspaero(snapshot_sha, options, workdir, stability=False)
                        elif analysis == "vspaero_stability":
                            out = _run_vspaero(snapshot_sha, options, workdir, stability=True)
                        else:
                            raise ValueError(f"Unsupported native_worker analysis: {analysis}")
                    else:
                        raise ValueError(f"Unsupported native_worker operation: {op}")
            _emit(out)
            return 0
        except Exception as exc:
            _emit({
                "ok": False,
                "code": "NATIVE_WORKER_FAILED",
                "message": str(exc),
                "effect_state": "no_change",
                "trace": traceback.format_exc()[-800:],
            })
            return 0


if __name__ == "__main__":
    raise SystemExit(main())
