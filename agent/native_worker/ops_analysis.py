"""Non-VSPAERO native OpenVSP analyses and CAD exports with 100% browser parity."""
from __future__ import annotations

import math
import re
from pathlib import Path
from typing import Any

import openvsp as vsp

from native_worker.common import (
    MAX_PRODUCT_BYTES,
    RAW_NATIVE_WARNING,
    collect_analysis_inputs,
    collect_result_tree,
    encode_product,
    finite,
    geom_tree,
    near,
    resolve_mode,
    set_analysis_input,
)

GENERIC_ANALYSES: dict[str, str] = {
    "parasite_drag": "ParasiteDrag",
    "wave_drag": "WaveDrag",
    "blade_element": "BladeElement",
    "geometry_check": "GeometryAnalysis",
    "surface_intersection": "SurfaceIntersection",
    "fea_mesh": "FeaMeshAnalysis",
    "export_cad": "DegenGeom",
    "planar_slice": "PlanarSlice",
    "projection": "Projection",
    "degen_geom": "DegenGeom",
    "surface_patches": "SurfacePatches",
    "degen_geom_mesh": "DegenGeomMesh",
    "eminton_lord": "EmintonLord",
}

_FEA_EXPORT_SPECS: dict[str, tuple[str, str, str]] = {
    "calculix": ("CALCULIXFileFlag", "CALCULIXFileName", "fea_mesh.inp"),
    "nastran": ("NASTRANFileFlag", "NASTRANFileName", "fea_mesh.bdf"),
    "gmsh": ("GMSHFileFlag", "GMSHFileName", "fea_mesh.msh"),
    "stl": ("STLFileFlag", "STLFileName", "fea_mesh.stl"),
    "mass": ("MASSFileFlag", "MASSFileName", "fea_mesh_mass.txt"),
    "step": ("STEPFileFlag", "STEPFileName", "fea_mesh.stp"),
    "iges": ("IGESFileFlag", "IGESFileName", "fea_mesh.igs"),
}

EXPORT_TYPES: dict[str, int] = {
    "iges": getattr(vsp, "EXPORT_IGES", 14),
    "stl": getattr(vsp, "EXPORT_STL", 2),
    "obj": getattr(vsp, "EXPORT_OBJ", 20),
    "svg": getattr(vsp, "EXPORT_SVG", 18),
    "dxf": getattr(vsp, "EXPORT_DXF", 16),
    "cart3d": getattr(vsp, "EXPORT_CART3D", 6),
    "gmsh": getattr(vsp, "EXPORT_GMSH", 10),
    "plot3d": getattr(vsp, "EXPORT_PLOT3D", 13),
    "selig_airfoil": getattr(vsp, "EXPORT_SELIG_AIRFOIL", 21),
    "iges_stitch": getattr(vsp, "EXPORT_IGES_STITCH", 26),
    "bem": getattr(vsp, "EXPORT_BEM", 15),
    "step": getattr(vsp, "EXPORT_STEP", 12),
    "step_stitch": getattr(vsp, "EXPORT_STEP_STITCH", 25),
}

_EXPORT_EXT: dict[str, str] = {
    "step": "stp",
    "step_stitch": "stp",
    "iges": "igs",
    "iges_stitch": "igs",
    "stl": "stl",
    "obj": "obj",
    "svg": "svg",
    "dxf": "dxf",
    "cart3d": "tri",
    "gmsh": "msh",
    "plot3d": "p3d",
    "selig_airfoil": "dat",
    "bem": "bem",
}

_LEN_UNITS: dict[str, int] = {
    "mm": getattr(vsp, "LEN_MM", 0),
    "cm": getattr(vsp, "LEN_CM", 1),
    "m": getattr(vsp, "LEN_M", 2),
    "in": getattr(vsp, "LEN_IN", 3),
    "ft": getattr(vsp, "LEN_FT", 4),
    "yd": getattr(vsp, "LEN_YD", 5),
}

_LABEL_DELIMS: dict[str, int] = {
    "comma": getattr(vsp, "DELIM_COMMA", 0),
    "underscore": getattr(vsp, "DELIM_USCORE", 1),
    "space": getattr(vsp, "DELIM_SPACE", 2),
    "none": getattr(vsp, "DELIM_NONE", 3),
}

_STEP_REPS: dict[str, int] = {
    "shell": getattr(vsp, "STEP_SHELL", 0),
    "brep": getattr(vsp, "STEP_BREP", 1),
}


def _set_container_parm(container_id: str, group: str, name: str, value: float) -> bool:
    if not container_id:
        return False
    pid = vsp.FindParm(container_id, name, group)
    if not pid:
        return False
    vsp.SetParmVal(pid, float(value))
    return True


def _resolve_enum(raw: Any, mapping: dict[str, int], field_name: str) -> int:
    if isinstance(raw, bool):
        raise ValueError(f"Invalid enum value for {field_name}")
    if isinstance(raw, int):
        return raw
    if isinstance(raw, str):
        key = raw.strip().lower()
        if key in mapping:
            return mapping[key]
    raise ValueError(f"Unsupported {field_name}: {raw}")


def _apply_export_options(fmt: str, opts: dict[str, Any]) -> dict[str, Any]:
    if not opts:
        return {}
    applied: dict[str, Any] = {}
    veh_id = vsp.FindContainer("Vehicle", 0)

    def _bool_val(v: Any) -> float:
        return 1.0 if bool(v) else 0.0

    if fmt in ("step", "iges"):
        group = "STEPSettings" if fmt == "step" else "IGESSettings"
        if "len_unit" in opts and opts["len_unit"] is not None:
            unit_code = _resolve_enum(opts["len_unit"], _LEN_UNITS, "len_unit")
            if _set_container_parm(veh_id, group, "LenUnit", unit_code):
                applied["len_unit"] = opts["len_unit"]
        if fmt == "step" and "tolerance" in opts and opts["tolerance"] is not None:
            tol = float(opts["tolerance"])
            if not finite(tol) or tol <= 0 or tol > 1e6:
                raise ValueError("Invalid STEP tolerance")
            if _set_container_parm(veh_id, group, "Tolerance", tol):
                applied["tolerance"] = tol
        if "to_cubic_tol" in opts and opts["to_cubic_tol"] is not None:
            tol = float(opts["to_cubic_tol"])
            if not finite(tol) or tol <= 0 or tol > 1e6:
                raise ValueError("Invalid to_cubic_tol")
            if _set_container_parm(veh_id, group, "ToCubicTol", tol):
                applied["to_cubic_tol"] = tol
        if "label_delim" in opts and opts["label_delim"] is not None:
            delim = _resolve_enum(opts["label_delim"], _LABEL_DELIMS, "label_delim")
            if _set_container_parm(veh_id, group, "LabelDelim", delim):
                applied["label_delim"] = opts["label_delim"]
        bool_map = {
            "split_surfs": "SplitSurfs",
            "split_subsurfs": "SplitSubSurfs",
            "to_cubic": "ToCubic",
            "trim_te": "TrimTE",
            "merge_le_te": "MergeLETE",
            "export_prop_main_surf": "ExportPropMainSurf",
            "label_id": "LabelID",
            "label_name": "LabelName",
            "label_surf_no": "LabelSurfNo",
            "label_split_no": "LabelSplitNo",
            "label_airfoil_part": "LabelAirfoilPart",
        }
        if fmt == "step":
            bool_map["merge_points"] = "MergePoints"
        for opt_key, parm_name in bool_map.items():
            if opt_key in opts and opts[opt_key] is not None:
                if _set_container_parm(veh_id, group, parm_name, _bool_val(opts[opt_key])):
                    applied[opt_key] = bool(opts[opt_key])
    elif fmt in ("step_stitch", "iges_stitch"):
        isect_id = vsp.FindContainer("IntersectSettings", 0)
        group = "ExportIntersect"
        if "len_unit" in opts and opts["len_unit"] is not None:
            unit_code = _resolve_enum(opts["len_unit"], _LEN_UNITS, "len_unit")
            if _set_container_parm(isect_id, group, "CADLenUnit", unit_code):
                applied["len_unit"] = opts["len_unit"]
        if fmt == "step_stitch" and "tolerance" in opts and opts["tolerance"] is not None:
            tol = float(opts["tolerance"])
            if not finite(tol) or tol <= 0 or tol > 1e6:
                raise ValueError("Invalid STEP tolerance")
            if _set_container_parm(isect_id, group, "STEPTol", tol):
                applied["tolerance"] = tol
        if fmt == "step_stitch" and "step_representation" in opts and opts["step_representation"] is not None:
            rep = _resolve_enum(opts["step_representation"], _STEP_REPS, "step_representation")
            if _set_container_parm(isect_id, group, "STEPRepresentation", rep):
                applied["step_representation"] = opts["step_representation"]
        if "to_cubic" in opts and opts["to_cubic"] is not None:
            if _set_container_parm(isect_id, group, "DemoteSurfsCubicFlag", _bool_val(opts["to_cubic"])):
                applied["to_cubic"] = bool(opts["to_cubic"])
        if "to_cubic_tol" in opts and opts["to_cubic_tol"] is not None:
            tol = float(opts["to_cubic_tol"])
            if not finite(tol) or tol <= 0 or tol > 1e6:
                raise ValueError("Invalid to_cubic_tol")
            if _set_container_parm(isect_id, group, "CubicSurfTolerance", tol):
                applied["to_cubic_tol"] = tol
        if "label_delim" in opts and opts["label_delim"] is not None:
            delim = _resolve_enum(opts["label_delim"], _LABEL_DELIMS, "label_delim")
            if _set_container_parm(isect_id, group, "CADLabelDelim", delim):
                applied["label_delim"] = opts["label_delim"]
        for opt_key, parm_name in (
            ("label_id", "CADLabelID"),
            ("label_name", "CADLabelName"),
            ("label_surf_no", "CADLabelSurfNo"),
            ("label_split_no", "CADLabelSplitNo"),
        ):
            if opt_key in opts and opts[opt_key] is not None:
                if _set_container_parm(isect_id, group, parm_name, _bool_val(opts[opt_key])):
                    applied[opt_key] = bool(opts[opt_key])
    elif fmt == "stl":
        group = "STLSettings"
        for opt_key, parm_name in (
            ("multi_solid", "MultiSolid"),
            ("export_prop_main_surf", "ExportPropMainSurf"),
        ):
            if opt_key in opts and opts[opt_key] is not None:
                if _set_container_parm(veh_id, group, parm_name, _bool_val(opts[opt_key])):
                    applied[opt_key] = bool(opts[opt_key])

    if applied:
        vsp.Update()
    return applied

_INERTIA_KEYS = ("Ixx", "Iyy", "Izz", "Ixy", "Ixz", "Iyz")


def _safe_workdir_path(raw_path: str, workdir: Path) -> str:
    if raw_path == "":
        return ""
    if raw_path.startswith("/work/"):
        leaf = raw_path[6:]
    else:
        leaf = raw_path
    if not re.fullmatch(r"[\w.-]+", leaf) or leaf in {".", ".."} or ".." in leaf:
        raise ValueError("Analysis output paths must be files in the isolated workspace")
    return str(workdir / leaf)


def _collect_new_products(workdir: Path, before: set[str]) -> list[dict[str, Any]]:
    products: list[dict[str, Any]] = []
    total = 0
    for entry in sorted(workdir.iterdir()):
        if entry.name in before or not entry.is_file():
            continue
        raw = entry.read_bytes()
        if not raw:
            continue
        total += len(raw)
        if total > MAX_PRODUCT_BYTES:
            raise ValueError("Native products exceed the 32 MiB transport bound")
        products.append(encode_product(entry.name, raw))
    return products


def run_comp_mass(snapshot_sha: str, options: dict[str, Any], workdir: Path) -> dict[str, Any]:
    mass_opts = options.get("mass") or {}
    mode_id = options.get("mode_id")
    length_unit = mass_opts.get("length_unit", "native")
    geom_set = mass_opts.get("geom_set")
    densities = mass_opts.get("densities_kg_m3")
    if mode_id:
        if geom_set is not None or densities:
            raise ValueError("Native Mode supplies the geometry set and stored material presets")
        normal_set, _ = resolve_mode(mode_id)
        geom_set = normal_set
    if geom_set is None:
        geom_set = 0
    if not isinstance(geom_set, int) or geom_set < 0 or geom_set >= vsp.GetNumSets():
        raise ValueError("Unknown native geometry set")
    if mass_opts.get("half_mesh") and (mass_opts.get("mass_mode") or densities):
        raise ValueError("Run half-mesh CompGeom separately from full-set MassProps")

    geoms = [g for g in geom_tree() if vsp.GetSetFlag(g["id"], geom_set)]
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
        {"name": names[i], "wet_area": float(wet_a[i]), "theoretical_area": float(theo_a[i]),
         "wet_volume": float(wet_v[i]), "theoretical_volume": float(theo_v[i])}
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
    warnings_out: list[str] = [RAW_NATIVE_WARNING]
    if mass_mode == "stored":
        if densities:
            raise ValueError("Do not supply densities_kg_m3 together with mass_mode='stored'")
        if length_unit == "native" or stored_unit not in ("kg", "lbm", "slug"):
            raise ValueError("mass_mode='stored' requires explicit length_unit (m/ft) and stored_mass_unit (kg/lbm/slug)")
    if densities or mass_mode == "stored":
        if densities:
            source = [g for g in geoms if g["type"].lower() != "blank"]
            resolved_dens = {}
            for g in source:
                val = densities.get(g["id"], densities.get(g["name"], densities.get("*")))
                if val is not None:
                    resolved_dens[g["id"]] = float(val)
            if length_unit == "native" or len(resolved_dens) != len(source):
                raise ValueError("Mass requires explicit m/ft units and a density for every nonblank source geometry")
            scale = 0.3048 if length_unit == "ft" else 1.0
            prior_pm = []
            for g in geoms:
                pid = vsp.FindParm(g["id"], "PointMass", "Mass_Props")
                if pid:
                    old_pm = float(vsp.GetParmVal(pid))
                    if old_pm > 0.0:
                        prior_pm.append(f"{g['name']}={old_pm:.4g}")
                    vsp.SetParmVal(pid, 0.0)
            if prior_pm:
                warnings_out.append(
                    "WARNING: This model ALREADY stores PointMass > 0 ("
                    + ", ".join(prior_pm[:6])
                    + "), which was zeroed by explicit densities_kg_m3 (effective_solid mode). "
                    "Use mass_mode='stored' to preserve stored PointMass."
                )
            for g in source:
                d = resolved_dens[g["id"]]
                if not finite(d) or d <= 0 or d > 1e7:
                    raise ValueError("Invalid effective solid density")
                shell_pid = vsp.FindParm(g["id"], "Shell_Flag", "Mass_Props")
                dens_pid = vsp.FindParm(g["id"], "Density", "Mass_Props")
                if not shell_pid or not dens_pid:
                    raise ValueError(
                        f"Geometry {g['name']} ({g['id']}) missing Mass_Props Shell_Flag/Density parameters"
                    )
                target_density = d * (scale ** 3)
                vsp.SetParmVal(shell_pid, 0.0)
                vsp.SetParmVal(dens_pid, target_density)
                if not near(float(vsp.GetParmVal(shell_pid)), 0.0, 1e-6):
                    raise ValueError(f"Shell_Flag readback mismatch on {g['name']} ({g['id']})")
                if not near(float(vsp.GetParmVal(dens_pid)), target_density, 1e-6):
                    raise ValueError(f"Density readback mismatch on {g['name']} ({g['id']})")
        vsp.Update()
        all_model_geoms = geom_tree()
        mass_set_opt = mass_opts.get("mass_set")
        mass_set = geom_set if mass_set_opt is None else int(mass_set_opt)
        if not isinstance(mass_set, int) or mass_set < 0 or mass_set >= vsp.GetNumSets():
            raise ValueError("Unknown native mass geometry set")
        excluded_pm: list[dict[str, Any]] = []
        if mass_mode == "stored" and not mode_id and mass_set != 0:
            for g in all_model_geoms:
                if vsp.GetSetFlag(g["id"], mass_set):
                    continue
                pid = vsp.FindParm(g["id"], "PointMass", "Mass_Props")
                if pid:
                    pm_each = float(vsp.GetParmVal(pid))
                    if pm_each > 0.0:
                        nsurfs = vsp.GetTotalNumSurfs(g["id"])
                        copies_n = int(nsurfs) if isinstance(nsurfs, int) and nsurfs >= 1 else 1
                        excluded_pm.append({
                            "name": g["name"],
                            "geom_id": g["id"],
                            "point_mass_each": round(pm_each, 4),
                            "copies": copies_n,
                            "total_mass_stored": round(pm_each * copies_n, 4),
                        })
            if excluded_pm:
                excl_total = round(sum(item["total_mass_stored"] for item in excluded_pm), 3)
                excl_desc = ", ".join(f"{item['name']}={item['total_mass_stored']:g}" for item in excluded_pm[:6])
                warnings_out.append(
                    f"WARNING: {len(excluded_pm)} geometry/geometries with stored PointMass > 0 are OUTSIDE "
                    f"mass geom_set={mass_set} ({excl_desc}; total excluded={excl_total:g} {stored_unit}). "
                    "They were NOT included in MassProp total mass or CG! Pass reference.mass_set=0 (SET_ALL) "
                    "or a combined OML+Packaging set so internal battery/payload/fuel masses are included."
                )
        vsp.SetAnalysisInputDefaults("MassProp")
        vsp.SetIntAnalysisInput("MassProp", "Set", [mass_set])
        vsp.SetIntAnalysisInput("MassProp", "NumMassSlices", [int(mass_opts.get("slices") or 40)])
        vsp.SetIntAnalysisInput("MassProp", "MassSliceDir", [int(mass_opts.get("slice_dir") or 0)])
        vsp.SetIntAnalysisInput("MassProp", "UseModeFlag", [1 if mode_id else 0])
        if mode_id:
            vsp.SetStringAnalysisInput("MassProp", "ModeID", [mode_id])
        mp_res = vsp.ExecAnalysis("MassProp")
        mass_unit_scales = {"kg": 1.0, "lbm": 0.45359237, "slug": 14.5939029372}
        if mass_mode == "stored":
            if stored_unit not in mass_unit_scales:
                raise ValueError(f"Unsupported stored_mass_unit: {stored_unit!r}")
            m_scale = mass_unit_scales[stored_unit]
        else:
            m_scale = 1.0
        total_mass = float(vsp.GetDoubleResults(mp_res, "Total_Mass")[0]) * m_scale
        cg_vec = vsp.GetVec3dResults(mp_res, "Total_CG")[0]
        cg = [float(cg_vec.x()), float(cg_vec.y()), float(cg_vec.z())]
        total_vol = float(vsp.GetDoubleResults(mp_res, "Total_Volume")[0])
        if not finite(total_mass) or total_mass <= 0 or not all(finite(v) for v in cg) or not finite(total_vol) or total_vol < 0:
            raise ValueError("Invalid native mass/CG")
        inertia = {
            k: float(vsp.GetDoubleResults(mp_res, f"Total_{k}")[0]) * m_scale for k in _INERTIA_KEYS
        }
        if not all(finite(v) for v in inertia.values()):
            raise ValueError("Nonfinite native inertia tensor")
        comp_names = list(vsp.GetStringResults(mp_res, "Comp_Name"))
        comp_ids = list(vsp.GetStringResults(mp_res, "Comp_ID"))
        comp_masses = [float(x) * m_scale for x in vsp.GetDoubleResults(mp_res, "Comp_Mass")]
        comp_cgs = [[float(p.x()), float(p.y()), float(p.z())] for p in vsp.GetVec3dResults(mp_res, "Comp_CG")]
        comp_vols = [float(x) for x in vsp.GetDoubleResults(mp_res, "Comp_Vol")]
        comp_inertia = {
            k: [float(x) * m_scale for x in vsp.GetDoubleResults(mp_res, f"Comp_{k}")]
            for k in _INERTIA_KEYS
        }
        mass_components = [
            {
                "name": comp_names[i],
                "geom_id": comp_ids[i],
                "mass_kg": comp_masses[i],
                "cg": comp_cgs[i],
                "volume": comp_vols[i],
                "inertia_kg_length2": {k: comp_inertia[k][i] for k in _INERTIA_KEYS},
            }
            for i in range(len(comp_masses))
        ]
        inertia_unit = "kg*ft^2" if length_unit == "ft" else ("kg*m^2" if length_unit == "m" else "kg*native^2")
        mass_props = {
            "mass_kg": total_mass,
            "cg": cg,
            "total_volume": total_vol,
            "length_unit": length_unit,
            "inertia_unit": inertia_unit,
            "inertia_kg_length2": inertia,
            "component_masses_kg": comp_masses,
            "components": mass_components,
            "mass_set": mass_set,
            **({"excluded_point_mass_geoms": excluded_pm} if excluded_pm else {}),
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
            *[w for w in warnings_out if w != RAW_NATIVE_WARNING],
        ],
    }
    return {
        "solver_launches": None,
        "snapshot_sha256": snapshot_sha,
        "analysis": "comp_mass",
        "native_analysis": "CompGeom+MassProp",
        "effective_inputs": {**mass_opts, "mode_id": mode_id or None},
        "results": None,
        "products": [],
        "warnings": warnings_out,
        "data": data,
    }


def run_generic_analysis(snapshot_sha: str, options: dict[str, Any], workdir: Path) -> dict[str, Any]:
    kind = str(options.get("analysis") or "")
    native_name = GENERIC_ANALYSES.get(kind)
    if not native_name:
        raise ValueError(f"Unsupported native analysis: {kind}")
    inventory = set(vsp.ListAnalysis())
    if native_name not in inventory:
        raise ValueError(f"This native build does not register {native_name}")

    before = {p.name for p in workdir.iterdir()}
    eff_inputs: dict[str, Any] = {}
    results: dict[str, Any] | None = None

    if kind == "export_cad" and options.get("export_format") != "degen_geom":
        fmt = str(options.get("export_format") or "stl").lower()
        export_type = EXPORT_TYPES.get(fmt)
        export_set = int(options.get("set") if options.get("set") is not None else 0)
        if export_type is None or export_set < 0:
            raise ValueError("Invalid export format or set")
        if fmt == "bem":
            prop_id = options.get("prop_id")
            if not isinstance(prop_id, str) or not prop_id:
                raise ValueError("BEM export requires an explicit native propeller geometry ID in prop_id")
            vsp.SetBEMPropID(prop_id)
            if vsp.GetBEMPropID() != prop_id:
                raise ValueError("Native BEM propeller binding did not read back")
            eff_inputs["PropID"] = prop_id
        export_opts = options.get("export_options") or {}
        if not isinstance(export_opts, dict):
            raise ValueError("export_options must be an object")
        applied_opts = _apply_export_options(fmt, export_opts)
        stem = re.sub(r"[^A-Za-z0-9._-]+", "_", str(options.get("file_stem") or "model")).strip("._-") or "model"
        ext = _EXPORT_EXT.get(fmt, fmt)
        out_file = workdir / f"{stem}.{ext}"
        vsp.ExportFile(str(out_file), export_set, export_type)
        if fmt in ("step", "step_stitch"):
            if not out_file.is_file() or out_file.stat().st_size == 0:
                raise ValueError(
                    "Native STEP export produced no output (verify STEPCode is compiled into vsp-worker and the selected set contains exportable geometry)."
                )
            head = out_file.read_bytes()[:4096].decode("utf-8", errors="replace")
            tail = out_file.read_bytes()[-512:].decode("utf-8", errors="replace")
            if not head.lstrip().startswith("ISO-10303-21;") or "END-ISO-10303-21;" not in tail:
                raise ValueError("Native STEP output failed ISO-10303-21 structural verification")
        eff_inputs["Set"] = export_set
        eff_inputs["Format"] = fmt
        if applied_opts:
            eff_inputs["ExportOptions"] = applied_opts
    else:
        if kind == "fea_mesh":
            struct_id = options.get("fea_structure_id")
            if not isinstance(struct_id, str) or not struct_id:
                raise ValueError("FEA meshing requires an explicit native structure ID from the frozen snapshot")
            vsp.SetFeaMeshStructID(struct_id)
            if vsp.GetFeaMeshStructID() != struct_id:
                raise ValueError("FEA structure binding failed")
        vsp.SetAnalysisInputDefaults(native_name)
        mode_id = options.get("mode_id")
        raw_inputs = dict(options.get("inputs") or {})
        raw_settings = dict(options.get("settings") or {})
        applied_overrides: dict[str, list[Any]] = {}
        if mode_id:
            if kind == "projection":
                if "TargetModeID" in raw_inputs or "TargetType" in raw_inputs:
                    raise ValueError("Provide native Mode through mode_id or typed inputs, not both")
                resolve_mode(mode_id)
                mode_target = int(getattr(vsp, "MODE_TARGET", 2))
                vsp.SetIntAnalysisInput(native_name, "TargetType", [mode_target])
                vsp.SetStringAnalysisInput(native_name, "TargetModeID", [mode_id])
                applied_overrides["TargetType"] = [mode_target]
                applied_overrides["TargetModeID"] = [mode_id]
            else:
                if (
                    "ModeID" in raw_inputs
                    or "UseModeFlag" in raw_inputs
                    or "ModeID" in raw_settings
                    or "UseModeFlag" in raw_settings
                ):
                    raise ValueError("Provide native Mode through mode_id or typed inputs, not both")
                resolve_mode(mode_id)
                vsp.SetIntAnalysisInput(native_name, "UseModeFlag", [1])
                vsp.SetStringAnalysisInput(native_name, "ModeID", [mode_id])
                applied_overrides["UseModeFlag"] = [1]
                applied_overrides["ModeID"] = [mode_id]

        if raw_settings and kind != "parasite_drag":
            raise ValueError(f"options.settings is only supported for parasite_drag (use options.inputs for {kind})")
        expected_parasite_flow: dict[str, float] = {}
        wave_sref_override: float | None = None
        if kind == "wave_drag" and raw_inputs:
            sref_spec = raw_inputs.pop("Sref", None)
            ref_flag_spec = raw_inputs.pop("RefFlag", None)
            if sref_spec is not None:
                vals = sref_spec.get("values") if isinstance(sref_spec, dict) else None
                if not isinstance(vals, list) or len(vals) != 1 or not isinstance(vals[0], (int, float)) or isinstance(vals[0], bool):
                    raise ValueError("WaveDrag Sref must be a single positive finite number")
                sref_v = float(vals[0])
                if not math.isfinite(sref_v) or not (0.001 <= sref_v <= 1e12):
                    raise ValueError(f"WaveDrag Sref out of native bounds [0.001, 1e12]: {sref_v}")
                wd_cont = vsp.FindContainer("WaveDragSettings", 0)
                if not wd_cont:
                    raise ValueError("WaveDragSettings container not found in native OpenVSP model")
                ref_flag_val = 0
                if ref_flag_spec is not None:
                    rf_vals = ref_flag_spec.get("values") if isinstance(ref_flag_spec, dict) else None
                    if (
                        not isinstance(rf_vals, list)
                        or len(rf_vals) != 1
                        or isinstance(rf_vals[0], bool)
                        or rf_vals[0] != 0
                    ):
                        raise ValueError("Explicit WaveDrag Sref requires RefFlag=0 (MANUAL_REF)")
                rf_pid = vsp.FindParm(wd_cont, "RefFlag", "WaveDrag")
                if rf_pid:
                    vsp.SetParmVal(rf_pid, float(ref_flag_val))
                    vsp.Update()
                sref_pid = vsp.FindParm(wd_cont, "Sref", "WaveDrag")
                if not sref_pid:
                    raise ValueError("WaveDragSettings.WaveDrag.Sref parameter not found")
                vsp.SetParmVal(sref_pid, sref_v)
                vsp.Update()
                obs_sref = float(vsp.GetParmVal(sref_pid))
                if not math.isclose(obs_sref, sref_v, rel_tol=1e-6, abs_tol=1e-6):
                    raise ValueError(f"WaveDrag Sref readback mismatch: requested {sref_v}, got {obs_sref}")
                wave_sref_override = sref_v
            elif ref_flag_spec is not None:
                rf_vals = ref_flag_spec.get("values") if isinstance(ref_flag_spec, dict) else None
                if (
                    not isinstance(rf_vals, list)
                    or len(rf_vals) != 1
                    or isinstance(rf_vals[0], bool)
                    or rf_vals[0] not in (0, 1)
                ):
                    raise ValueError("WaveDrag RefFlag must be a single integer 0 or 1")
                wd_cont = vsp.FindContainer("WaveDragSettings", 0)
                rf_pid = vsp.FindParm(wd_cont, "RefFlag", "WaveDrag") if wd_cont else ""
                if rf_pid:
                    vsp.SetParmVal(rf_pid, float(int(rf_vals[0])))
                    vsp.Update()
        if kind == "parasite_drag" and (raw_settings or raw_inputs):
            # Merge options.inputs scalars into validation view so neither inputs nor settings bypasses mode/Mach checks.
            scalar_pd_keys = {
                "FreestreamPropChoice", "Vinf", "VelocityUnit", "Mach", "Altitude", "AltLengthUnit",
                "Re_L", "Density", "Temperature", "Pressure", "DynaVisc", "KineVisc", "DeltaTemp",
                "Sref", "RefFlag", "LengthUnit",
            }
            merged_pd: dict[str, Any] = {}
            for k, spec in raw_inputs.items():
                vals = spec.get("values") if isinstance(spec, dict) else None
                if k in scalar_pd_keys and (not isinstance(vals, list) or len(vals) != 1):
                    raise ValueError(f"ParasiteDrag.{k} must be a single scalar value")
                if isinstance(vals, list) and len(vals) == 1:
                    merged_pd[k] = vals[0]
            for k, val in raw_settings.items():
                if k in raw_inputs:
                    in_vals = raw_inputs[k].get("values") if isinstance(raw_inputs[k], dict) else None
                    if not (isinstance(in_vals, list) and len(in_vals) == 1 and in_vals[0] == val):
                        raise ValueError(f"Conflicting settings/inputs for {k}")
                merged_pd[k] = val
            if "Vinf" in merged_pd and "Mach" in merged_pd:
                raise ValueError("Provide either Vinf or Mach in parasite_drag settings/inputs, not both")
            mode_val = merged_pd.get("FreestreamPropChoice")
            if mode_val is None:
                if any(k in merged_pd for k in ("Vinf", "Altitude", "Mach", "Re_L", "Density", "Temperature", "Pressure", "AltLengthUnit")):
                    # OpenVSP APIDefines.h: MANUAL_P_R = 2 (Pressure + Density), MANUAL_P_T = 3, MANUAL_R_T = 4 (Density + Temp), RE_L = 5
                    if "Re_L" in merged_pd:
                        mode_val = 5
                    elif "Pressure" in merged_pd and "Density" in merged_pd:
                        mode_val = 2
                    elif "Pressure" in merged_pd and "Temperature" in merged_pd:
                        mode_val = 3
                    elif "Density" in merged_pd and "Temperature" in merged_pd:
                        mode_val = 4
                    else:
                        mode_val = 0
                    raw_settings["FreestreamPropChoice"] = int(mode_val)
                elif any(k in merged_pd for k in ("DynaVisc", "KineVisc", "DeltaTemp")):
                    raise ValueError("Specify FreestreamPropChoice for viscosity or temperature deviation settings")
            if mode_val is not None:
                if isinstance(mode_val, bool) or not isinstance(mode_val, (int, float)) or not float(mode_val).is_integer():
                    raise ValueError("Invalid FreestreamPropChoice (0..5)")
                mode_val = int(mode_val)
                if mode_val < 0 or mode_val > 5:
                    raise ValueError("Invalid FreestreamPropChoice (0..5)")
                required_by_mode = {
                    2: ("Pressure", "Density"),
                    3: ("Pressure", "Temperature"),
                    4: ("Density", "Temperature"),
                    5: ("Re_L", "Mach"),
                }
                for req_key in required_by_mode.get(mode_val, ()):
                    if req_key not in merged_pd:
                        raise ValueError(f"FreestreamPropChoice={mode_val} requires explicit {req_key}")
                if mode_val == 5:
                    inactive = ("Vinf", "Altitude", "Density", "Temperature", "Pressure", "DynaVisc")
                elif mode_val < 2:
                    inactive = ("Re_L", "Density", "Temperature", "Pressure", "DynaVisc")
                else:
                    inactive = ("Altitude", "Re_L", *(k for k in ("Density", "Temperature", "Pressure") if k not in required_by_mode[mode_val]))
                for inact in inactive:
                    if inact in merged_pd:
                        raise ValueError(f"{inact} is inactive in FreestreamPropChoice={mode_val}; select a matching freestream mode")
                if mode_val in (0, 1) and merged_pd.get("AltLengthUnit") == 1 and "Altitude" not in merged_pd:
                    raise ValueError("Explicit AltLengthUnit=1 in ISA mode requires Altitude (in meters) to avoid OpenVSP's 20,000 default")
                if mode_val != 5 and "Mach" in merged_pd:
                    vu_existing = merged_pd.get("VelocityUnit")
                    if vu_existing is not None and vu_existing != 6:
                        raise ValueError(
                            "Specify Vinf with VelocityUnit, or Mach alone; Mach is derived from Vinf in atmospheric modes"
                        )
                    mach_v = float(merged_pd["Mach"])
                    raw_settings.pop("Mach", None)
                    raw_inputs.pop("Mach", None)
                    raw_inputs.pop("Vinf", None)
                    raw_inputs.pop("VelocityUnit", None)
                    raw_settings["Vinf"] = mach_v
                    raw_settings["VelocityUnit"] = 6  # vsp::V_UNIT_MACH
                    expected_parasite_flow["FC_Mach"] = mach_v
                elif mode_val == 5 and "Mach" in merged_pd:
                    expected_parasite_flow["FC_Mach"] = float(merged_pd["Mach"])
                elif "Vinf" in merged_pd:
                    expected_parasite_flow["FC_Vinf"] = float(merged_pd["Vinf"])
                if "Altitude" in merged_pd and mode_val in (0, 1):
                    expected_parasite_flow["FC_Alt"] = float(merged_pd["Altitude"])
                if "Re_L" in merged_pd and mode_val == 5:
                    expected_parasite_flow["Re_L"] = float(merged_pd["Re_L"])
            if "Sref" in merged_pd:
                expected_parasite_flow["FC_Sref"] = float(merged_pd["Sref"])
            if "Density" in merged_pd:
                expected_parasite_flow["FC_Rho"] = float(merged_pd["Density"])
        if kind == "eminton_lord":
            x_spec = raw_inputs.get("X_vec")
            a_spec = raw_inputs.get("Area_vec")
            x_vals = x_spec.get("values") if isinstance(x_spec, dict) else None
            a_vals = a_spec.get("values") if isinstance(a_spec, dict) else None
            if not isinstance(x_vals, list) or not isinstance(a_vals, list) or len(x_vals) < 3 or len(x_vals) != len(a_vals):
                raise ValueError(
                    "EmintonLord requires X_vec and Area_vec double arrays of equal length >= 3."
                )
            xf = [float(v) for v in x_vals]
            af = [float(v) for v in a_vals]
            if not all(finite(v) for v in xf) or not all(finite(v) for v in af):
                raise ValueError("EmintonLord X_vec and Area_vec values must be finite numbers.")
            if any(xf[i + 1] <= xf[i] for i in range(len(xf) - 1)):
                raise ValueError("EmintonLord X_vec must be strictly increasing.")
        if kind == "blade_element":
            prop_spec = raw_inputs.get("PropID")
            if not isinstance(prop_spec, dict) or prop_spec.get("type") != "string" or len(prop_spec.get("values") or []) != 1:
                raise ValueError("BladeElement requires PropID as one native geometry ID string")
            raw_inputs["ExportBEMFlag"] = {"type": "int", "values": [1]}
            raw_inputs.setdefault("BEMFileName", {"type": "string", "values": ["/work/blade_element.bem"]})
        if kind == "export_cad":
            export_opts = options.get("export_options") or {}
            write_csv = 1 if export_opts.get("write_csv", True) else 0
            write_m = 1 if export_opts.get("write_m", False) else 0
            if not write_csv and not write_m:
                write_csv = 1
            raw_inputs["WriteCSVFlag"] = {"type": "int", "values": [write_csv]}
            raw_inputs["WriteMFileFlag"] = {"type": "int", "values": [write_m]}
            if options.get("set") is not None:
                raw_inputs["Set"] = {"type": "int", "values": [int(options["set"])]}

        valid_names = set(vsp.GetAnalysisInputNames(native_name))
        for name, spec in raw_inputs.items():
            if name not in valid_names:
                raise ValueError(f"Unknown native input {native_name}.{name}")
            vals = list(spec["values"])
            if spec.get("type") == "vec3d" and len(vals) == 3 and all(isinstance(c, (int, float)) and not isinstance(c, bool) for c in vals):
                vals = [[float(vals[0]), float(vals[1]), float(vals[2])]]
            if spec.get("type") == "string" and re.search(r"(?:FileName|File|Path)$", name, re.I):
                vals = [_safe_workdir_path(str(v), workdir) for v in vals]
            set_analysis_input(native_name, name, vals, spec.get("type"))
            applied_overrides[name] = vals
        for name, val in raw_settings.items():
            if name not in valid_names:
                raise ValueError(f"Unknown native setting {native_name}.{name}")
            set_analysis_input(native_name, name, val)
            applied_overrides[name] = [val]

        if kind == "parasite_drag":
            if vsp.GetIntAnalysisInput(native_name, "UseModeFlag")[0]:
                mode_id = vsp.GetStringAnalysisInput(native_name, "ModeID")[0]
                geom_set, _ = resolve_mode(mode_id)
            else:
                geom_set = vsp.GetIntAnalysisInput(native_name, "GeomSet")[0]
            if geom_set is None or not 0 <= geom_set < vsp.GetNumSets():
                raise ValueError(f"Parasite drag geometry set {geom_set} does not exist on this snapshot")
            if not any(vsp.GetSetFlag(geom, geom_set) for geom in vsp.FindGeoms()):
                raise ValueError(f"Parasite drag geometry set {geom_set} has no members on this snapshot")
        res_id = vsp.ExecAnalysis(native_name)
        if not res_id:
            raise ValueError("Native analysis returned no result")
        eff_inputs = collect_analysis_inputs(native_name)
        for name, expected_vals in applied_overrides.items():
            actual_vals = eff_inputs.get(name)
            if not isinstance(actual_vals, list) or len(actual_vals) != len(expected_vals):
                raise ValueError(f"Native input did not read back: {native_name}.{name}")
            for ev, av in zip(expected_vals, actual_vals, strict=False):
                if isinstance(ev, (list, tuple)) and isinstance(av, (list, tuple)) and len(ev) == len(av):
                    for ec, ac in zip(ev, av, strict=False):
                        if not math.isfinite(float(ac)) or abs(float(ac) - float(ec)) > 1e-6 * max(1.0, abs(float(ac))):
                            raise ValueError(f"Native input did not read back: {native_name}.{name} ({ev} vs {av})")
                elif isinstance(ev, (int, float)) and not isinstance(ev, bool) and isinstance(av, (int, float)):
                    if not math.isfinite(float(av)) or abs(float(av) - float(ev)) > 1e-8 * max(1.0, abs(float(av))):
                        raise ValueError(f"Native input did not read back: {native_name}.{name} ({ev} vs {av})")
                elif av != ev:
                    raise ValueError(f"Native input did not read back: {native_name}.{name} ({ev!r} vs {av!r})")
        if kind == "fea_mesh":
            fea_fmts = options.get("fea_export_formats") or []
            if fea_fmts:
                vsp.SetAnalysisInputDefaults("FeaMeshExport")
                valid_exp = set(vsp.GetAnalysisInputNames("FeaMeshExport"))
                for flag_name, _, _ in _FEA_EXPORT_SPECS.values():
                    if flag_name in valid_exp:
                        vsp.SetIntAnalysisInput("FeaMeshExport", flag_name, [0])
                if "NKEYFileFlag" in valid_exp:
                    vsp.SetIntAnalysisInput("FeaMeshExport", "NKEYFileFlag", [0])
                expected_files: list[tuple[str, Path]] = []
                for fmt_raw in fea_fmts:
                    fmt = str(fmt_raw).strip().lower()
                    spec_tup = _FEA_EXPORT_SPECS.get(fmt)
                    if spec_tup is None:
                        raise ValueError(f"Unsupported fea_export_formats entry: {fmt_raw!r}")
                    flag_name, path_name, default_fname = spec_tup
                    if flag_name not in valid_exp or path_name not in valid_exp:
                        raise ValueError(f"FeaMeshExport format {fmt!r} is not registered in this OpenVSP build")
                    out_p = workdir / default_fname
                    vsp.SetIntAnalysisInput("FeaMeshExport", flag_name, [1])
                    vsp.SetStringAnalysisInput("FeaMeshExport", path_name, [str(out_p)])
                    expected_files.append((fmt, out_p))
                err_mgr = vsp.ErrorMgrSingleton.getInstance()
                while err_mgr.GetNumTotalErrors() > 0:
                    err_mgr.PopLastError()
                vsp.ExecAnalysis("FeaMeshExport")
                export_errs: list[str] = []
                while err_mgr.GetNumTotalErrors() > 0:
                    e = err_mgr.PopLastError()
                    msg = e.GetErrorString() if hasattr(e, "GetErrorString") else str(e)
                    if msg:
                        export_errs.append(msg)
                missing = [f"{fmt} ({p.name})" for fmt, p in expected_files if not p.is_file() or p.stat().st_size == 0]
                if missing:
                    err_suffix = f": {'; '.join(export_errs[:4])}" if export_errs else ""
                    raise ValueError(f"FeaMeshExport did not produce non-empty output for {', '.join(missing)}{err_suffix}")
        if kind == "wave_drag":
            wd_cont = vsp.FindContainer("WaveDragSettings", 0)
            sref_pid = vsp.FindParm(wd_cont, "Sref", "WaveDrag") if wd_cont else ""
            if sref_pid:
                obs_sref = float(vsp.GetParmVal(sref_pid))
                eff_inputs["NativeReferenceArea"] = [obs_sref]
                if wave_sref_override is not None:
                    eff_inputs["SrefOverridden"] = [1]
                    if not math.isclose(obs_sref, wave_sref_override, rel_tol=1e-6, abs_tol=1e-6):
                        raise ValueError(
                            f"WaveDrag Sref post-run mismatch: requested {wave_sref_override}, OpenVSP used {obs_sref}"
                        )
        results = collect_result_tree(res_id)
        if not results["objects"] or all(not obj["fields"] for obj in results["objects"]):
            raise ValueError("Native analysis returned no inspectable fields")
        if kind == "parasite_drag" and expected_parasite_flow:
            pd_fields = {}
            for obj in results["objects"]:
                if obj["name"] == "Parasite_Drag":
                    for fld in obj["fields"]:
                        if fld["index"] == 0 and isinstance(fld["value"], list) and fld["value"]:
                            pd_fields[fld["name"]] = fld["value"][0]
            for fk, exp_v in expected_parasite_flow.items():
                obs_v = pd_fields.get(fk)
                if not (isinstance(obs_v, (int, float)) and abs(float(obs_v) - exp_v) <= max(2e-2 * max(abs(exp_v), 1.0), 1e-4)):
                    raise ValueError(
                        f"ParasiteDrag flow readback mismatch for {fk}: requested {exp_v}, OpenVSP used {obs_v!r}"
                    )
        if kind == "geometry_check":
            for obj in results["objects"]:
                for fld in obj["fields"]:
                    if fld["name"] == "ResultsVec" and isinstance(fld["value"], list) and not fld["value"]:
                        raise ValueError(
                            "GeometryAnalysis has no pre-configured interference cases in this .vsp3; "
                            "use vsp_render (automatic mesh seam_audit & geometry_audit) or surface_intersection instead."
                        )

    products = _collect_new_products(workdir, before)
    if kind == "export_cad" and not products:
        raise ValueError("Native export did not produce a nonempty file")
    return {
        "solver_launches": None,
        "snapshot_sha256": snapshot_sha,
        "analysis": kind,
        "native_analysis": native_name,
        "effective_inputs": eff_inputs,
        "results": results,
        "products": products,
        "warnings": [RAW_NATIVE_WARNING],
        "data": None,
    }
