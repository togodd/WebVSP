"""Non-VSPAERO native OpenVSP analyses and CAD exports with 100% browser parity."""
from __future__ import annotations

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
}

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
            for g in geoms:
                pid = vsp.FindParm(g["id"], "PointMass", "Mass_Props")
                if pid:
                    vsp.SetParmVal(pid, 0.0)
            for g in source:
                d = resolved_dens[g["id"]]
                if not finite(d) or d <= 0 or d > 1e7:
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
        "effective_inputs": {**mass_opts, "mode_id": mode_id or None},
        "results": None,
        "products": [],
        "warnings": [RAW_NATIVE_WARNING],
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
        fmt = str(options.get("export_format") or "stl")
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
        out_file = workdir / f"model.{fmt}"
        vsp.ExportFile(str(out_file), export_set, export_type)
        eff_inputs["Set"] = export_set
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
        if mode_id:
            resolve_mode(mode_id)
            vsp.SetIntAnalysisInput(native_name, "UseModeFlag", [1])
            vsp.SetStringAnalysisInput(native_name, "ModeID", [mode_id])

        raw_inputs = dict(options.get("inputs") or {})
        raw_settings = dict(options.get("settings") or {})
        if kind == "parasite_drag" and "Vinf" in raw_settings and "Mach" in raw_settings:
            raw_settings.pop("Mach", None)
        if kind == "blade_element":
            prop_spec = raw_inputs.get("PropID")
            if not isinstance(prop_spec, dict) or prop_spec.get("type") != "string" or len(prop_spec.get("values") or []) != 1:
                raise ValueError("BladeElement requires PropID as one native geometry ID string")
            raw_inputs["ExportBEMFlag"] = {"type": "int", "values": [1]}
            raw_inputs.setdefault("BEMFileName", {"type": "string", "values": ["/work/blade_element.bem"]})
        if kind == "export_cad":
            raw_inputs["WriteCSVFlag"] = {"type": "int", "values": [1]}
            raw_inputs["WriteMFileFlag"] = {"type": "int", "values": [0]}
            if options.get("set") is not None:
                raw_inputs["Set"] = {"type": "int", "values": [int(options["set"])]}

        valid_names = set(vsp.GetAnalysisInputNames(native_name))
        for name, spec in raw_inputs.items():
            if name not in valid_names:
                raise ValueError(f"Unknown native input {native_name}.{name}")
            vals = list(spec["values"])
            if spec.get("type") == "string" and re.search(r"(?:FileName|File|Path)$", name, re.I):
                vals = [_safe_workdir_path(str(v), workdir) for v in vals]
            set_analysis_input(native_name, name, vals, spec.get("type"))
        for name, val in raw_settings.items():
            if name not in valid_names:
                raise ValueError(f"Unknown native setting {native_name}.{name}")
            set_analysis_input(native_name, name, val)

        res_id = vsp.ExecAnalysis(native_name)
        if not res_id:
            raise ValueError("Native analysis returned no result")
        eff_inputs = collect_analysis_inputs(native_name)
        if kind == "wave_drag":
            wd_cont = vsp.FindContainer("WaveDragSettings", 0)
            sref_pid = vsp.FindParm(wd_cont, "Sref", "WaveDrag") if wd_cont else ""
            if sref_pid:
                eff_inputs["NativeReferenceArea"] = [float(vsp.GetParmVal(sref_pid))]
        results = collect_result_tree(res_id)
        if not results["objects"] or all(not obj["fields"] for obj in results["objects"]):
            raise ValueError("Native analysis returned no inspectable fields")
        if kind == "geometry_check":
            for obj in results["objects"]:
                for fld in obj["fields"]:
                    if fld["name"] == "ResultsVec" and isinstance(fld["value"], list) and not fld["value"]:
                        raise ValueError("GeometryAnalysis has no configured interference cases; no geometry checks were performed.")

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
