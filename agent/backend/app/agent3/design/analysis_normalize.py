"""Boundary normalizers for native analysis options (inputs, comp_mass, alpha conditions)."""
from __future__ import annotations

import math
from typing import Any

_MASS_KEYS = frozenset({
    "length_unit", "mass_mode", "stored_mass_unit", "densities_kg_m3",
    "num_slices", "slices", "geom_set", "set_index", "set_name", "use_mode_flag",
    "mass_unit",
})
_WAVE_DRAG_INPUTS = frozenset({
    "Mach", "NumSlices", "NumRotSects", "Set", "SymmFlag", "UseModeFlag", "ModeID",
    "SSFlow_vec", "Sref", "RefFlag",
})
_WAVE_DRAG_ALIASES = {
    "mach": "Mach",
    "MachStart": "Mach",
    "MachNumber": "Mach",
    "sref": "Sref",
    "ref_area": "Sref",
    "RefArea": "Sref",
    "S_ref": "Sref",
    "ref_flag": "RefFlag",
    "geom_set": "Set",
    "GeomSet": "Set",
    "set": "Set",
    "num_slices": "NumSlices",
    "num_rot_sects": "NumRotSects",
    "symm_flag": "SymmFlag",
    "use_mode_flag": "UseModeFlag",
    "mode_id": "ModeID",
}
_PARASITE_ALIASES = {
    "Alt": "Altitude",
    "alt": "Altitude",
    "altitude": "Altitude",
    "altitude_m": "Altitude",
    "alt_m": "Altitude",
    "Hinf": "Altitude",
    "sref": "Sref",
    "ref_area": "Sref",
    "RefArea": "Sref",
    "S_ref": "Sref",
    "vinf": "Vinf",
    "mach": "Mach",
    "MachStart": "Mach",
    "rho": "Density",
    "Rho": "Density",
    "density": "Density",
    "pressure": "Pressure",
    "temperature": "Temperature",
    "re_l": "Re_L",
    "delta_temp": "DeltaTemp",
    "freestream_prop_choice": "FreestreamPropChoice",
    "geom_set": "GeomSet",
    "ref_flag": "RefFlag",
    "length_unit": "LengthUnit",
    "velocity_unit": "VelocityUnit",
    "alt_length_unit": "AltLengthUnit",
}
_BLADE_ELEMENT_INPUTS = frozenset({"PropID", "BEMFileName", "ExportBEMFlag", "PropIndex"})
_COND_TO_SETTING = {
    "mach": "MachStart",
    "mach_start": "MachStart",
    "machstart": "MachStart",
    "vinf": "Vinf",
    "v_inf": "Vinf",
    "rho": "Rho",
    "reynolds": "ReCref",
    "recref": "ReCref",
    "re_cref": "ReCref",
    "beta_deg": "BetaStart",
    "beta": "BetaStart",
    "beta_start": "BetaStart",
    "betastart": "BetaStart",
}
_VSPAERO_SETTING_ALIASES = {
    "sref": "Sref",
    "ref_area": "Sref",
    "RefArea": "Sref",
    "S_ref": "Sref",
    "Bref": "bref",
    "RefSpan": "bref",
    "ref_span": "bref",
    "b_ref": "bref",
    "Cref": "cref",
    "RefChord": "cref",
    "ref_chord": "cref",
    "c_ref": "cref",
    "MAC": "cref",
    "Mach": "MachStart",
    "mach": "MachStart",
    "Beta": "BetaStart",
    "beta": "BetaStart",
    "Re": "ReCref",
    "reynolds": "ReCref",
    "vinf": "Vinf",
    "rho": "Rho",
    "xcg": "Xcg",
    "ycg": "Ycg",
    "zcg": "Zcg",
    "X_cg": "Xcg",
    "Y_cg": "Ycg",
    "Z_cg": "Zcg",
    "symmetry": "Symmetry",
    "ref_flag": "RefFlag",
    "geom_set": "GeomSet",
    "thin_geom_set": "ThinGeomSet",
    "wake_iter": "WakeNumIter",
    "wake_iters": "WakeNumIter",
    "WakeIters": "WakeNumIter",
}
_SYMMETRY_STR_MAP = {
    "none": 0, "off": 0, "no": 0, "false": 0, "0": 0,
    "xz": 1, "x": 1, "y": 1, "yes": 1, "true": 1, "1": 1, "half": 1,
}
_PARASITE_ALLOWED = frozenset({
    "LengthUnit", "VelocityUnit", "TempUnit", "AltLengthUnit", "PresUnit",
    "ExportSubCompFlag", "FreestreamPropChoice", "Altitude", "DeltaTemp",
    "Temperature", "Pressure", "Density", "DynaVisc", "SpecificHeatRatio",
    "KineVisc", "Mach", "Re_L", "LamCfEqnChoice", "TurbCfEqnChoice", "RecomputeGeom",
    "GeomSet", "UseModeFlag", "Vinf", "RefFlag", "Sref",
})
_TOP_LEVEL_SETTINGS = _PARASITE_ALLOWED | frozenset({
    "ThinGeomSet", "bref", "cref", "Xcg", "Ycg", "Zcg",
    "MachStart", "BetaStart", "ReCref", "Rho", "WakeNumIter", "NumWakeNodes", "Symmetry",
})


_DOUBLE_NATIVE_INPUTS: dict[str, frozenset[str]] = {
    "wave_drag": frozenset({"Mach", "Sref"}),
    "eminton_lord": frozenset({"X_vec", "Area_vec"}),
    "planar_slice": frozenset({"StartVal", "EndVal"}),
    "parasite_drag": frozenset({
        "Altitude", "DeltaTemp", "Temperature", "Pressure", "Density",
        "DynaVisc", "SpecificHeatRatio", "KineVisc", "Mach", "Re_L", "Vinf", "Sref",
    }),
}
_INT_NATIVE_INPUTS: dict[str, frozenset[str]] = {
    "wave_drag": frozenset({"NumSlices", "NumRotSects", "Set", "SymmFlag", "UseModeFlag", "RefFlag"}),
    "planar_slice": frozenset({"Set", "NumSlices", "UseModeFlag", "AutoBoundFlag", "MeasureDuct"}),
    "parasite_drag": frozenset({
        "LengthUnit", "VelocityUnit", "TempUnit", "AltLengthUnit", "PresUnit",
        "ExportSubCompFlag", "FreestreamPropChoice", "LamCfEqnChoice",
        "TurbCfEqnChoice", "RecomputeGeom", "GeomSet", "UseModeFlag", "RefFlag",
    }),
}
_VEC3D_NATIVE_INPUTS: dict[str, frozenset[str]] = {
    "planar_slice": frozenset({"Norm"}),
    "projection": frozenset({"Direction"}),
}


def _expected_input_type(kind: str | None, key: str) -> str | None:
    if not kind:
        return None
    if key in _DOUBLE_NATIVE_INPUTS.get(kind, ()):
        return "double"
    if key in _INT_NATIVE_INPUTS.get(kind, ()):
        return "int"
    if key in _VEC3D_NATIVE_INPUTS.get(kind, ()):
        return "vec3d"
    return None


def _is_finite_triplet(row: Any) -> bool:
    return (
        isinstance(row, (list, tuple))
        and len(row) == 3
        and all(isinstance(c, (int, float)) and not isinstance(c, bool) and math.isfinite(float(c)) for c in row)
    )


def _wrap_native_input(val: Any, *, expected_type: str | None = None) -> Any:
    if isinstance(val, dict) and "type" in val and "values" in val:
        if expected_type == "vec3d" and val.get("type") in ("double", "int", "vec3d"):
            raw_v = val.get("values")
            if _is_finite_triplet(raw_v):
                return {"type": "vec3d", "values": [[float(raw_v[0]), float(raw_v[1]), float(raw_v[2])]]}
            if isinstance(raw_v, list) and raw_v and all(_is_finite_triplet(row) for row in raw_v):
                return {"type": "vec3d", "values": [[float(c) for c in row] for row in raw_v]}
        if (
            expected_type == "double"
            and val.get("type") == "int"
            and isinstance(val.get("values"), list)
            and all(isinstance(v, (int, float)) and not isinstance(v, bool) for v in val["values"])
        ):
            return {"type": "double", "values": [float(v) for v in val["values"]]}
        if (
            expected_type == "int"
            and val.get("type") == "double"
            and isinstance(val.get("values"), list)
            and all(
                isinstance(v, (int, float))
                and not isinstance(v, bool)
                and math.isfinite(float(v))
                and float(v).is_integer()
                for v in val["values"]
            )
        ):
            return {"type": "int", "values": [int(v) for v in val["values"]]}
        return val
    if expected_type == "vec3d":
        if _is_finite_triplet(val):
            return {"type": "vec3d", "values": [[float(val[0]), float(val[1]), float(val[2])]]}
        if isinstance(val, (list, tuple)) and val and all(_is_finite_triplet(row) for row in val):
            return {"type": "vec3d", "values": [[float(c) for c in row] for row in val]}
    items = val if isinstance(val, list) else [val]
    if not items:
        return val
    if expected_type == "double" and all(isinstance(v, (int, float)) and not isinstance(v, bool) for v in items):
        return {"type": "double", "values": [float(v) for v in items]}
    if expected_type == "int" and all(
        (isinstance(v, int) and not isinstance(v, bool)) or (isinstance(v, float) and v.is_integer())
        for v in items
    ):
        return {"type": "int", "values": [int(v) for v in items]}
    if all(isinstance(v, bool) for v in items):
        return {"type": "int", "values": [int(v) for v in items]}
    if all(isinstance(v, int) and not isinstance(v, bool) for v in items):
        return {"type": "int", "values": list(items)}
    if all(isinstance(v, (int, float)) and not isinstance(v, bool) for v in items):
        return {"type": "double", "values": [float(v) for v in items]}
    if all(isinstance(v, str) for v in items):
        return {"type": "string", "values": list(items)}
    return val


def normalize_option_entry(entry: dict[str, Any], analysis_name: str | None = None) -> dict[str, Any]:
    out = dict(entry)
    kind = analysis_name or out.get("analysis")

    if isinstance(out.get("inputs"), dict) and kind not in (None, "parasite_drag", "wave_drag"):
        out["inputs"] = {k: _wrap_native_input(v, expected_type=_expected_input_type(kind, k)) for k, v in out["inputs"].items()}

    if kind in ("parasite_drag", "vspaero_sweep", "vspaero_stability"):
        hoist_keys = _TOP_LEVEL_SETTINGS | (set(_PARASITE_ALIASES) if kind == "parasite_drag" else set())
        hoisted = {k: out.pop(k) for k in list(out) if k in hoist_keys}
        if hoisted:
            merged = dict(out.get("settings") or {}) if isinstance(out.get("settings"), dict) else {}
            for k, v in hoisted.items():
                merged.setdefault(k, v)
            out["settings"] = merged
    if kind == "parasite_drag" and isinstance(out.get("settings"), dict):
        len_unit_str = {"mm": 0, "cm": 1, "m": 2, "in": 3, "ft": 4}
        alt_unit_str = {"ft": 0, "m": 1}
        raw_pd = dict(out["settings"])
        pd_norm: dict[str, Any] = {}
        used_metric_alt = False
        for k, v in raw_pd.items():
            if k in ("altitude_m", "alt_m"):
                used_metric_alt = True
            canonical = _PARASITE_ALIASES.get(k, k)
            if canonical == "LengthUnit" and isinstance(v, str):
                mapped = len_unit_str.get(v.strip().lower())
                if mapped is not None:
                    v = mapped
            elif canonical == "AltLengthUnit" and isinstance(v, str):
                mapped = alt_unit_str.get(v.strip().lower())
                if mapped is not None:
                    v = mapped
            if canonical in pd_norm and pd_norm[canonical] != v:
                raise ValueError(f"Conflicting settings aliases for {canonical}")
            pd_norm[canonical] = v
        if used_metric_alt:
            if "AltLengthUnit" in pd_norm and pd_norm["AltLengthUnit"] != 1:
                raise ValueError("Conflicting altitude unit: altitude_m/alt_m requires AltLengthUnit=1 (m)")
            pd_norm["AltLengthUnit"] = 1
        out["settings"] = pd_norm
    if kind == "parasite_drag" and isinstance(out.get("inputs"), dict):
        raw_pd_in = dict(out["inputs"])
        pd_in_norm: dict[str, Any] = {}
        used_metric_alt_in = False
        for k, v in raw_pd_in.items():
            if k in ("altitude_m", "alt_m"):
                used_metric_alt_in = True
            canonical = _PARASITE_ALIASES.get(k, k)
            wrapped = _wrap_native_input(v, expected_type=_expected_input_type("parasite_drag", canonical))
            if canonical in pd_in_norm and pd_in_norm[canonical] != wrapped:
                raise ValueError(f"Conflicting input aliases for {canonical}")
            pd_in_norm[canonical] = wrapped
        if used_metric_alt_in:
            existing_alt_unit = pd_in_norm.get("AltLengthUnit")
            if existing_alt_unit is not None and (
                not isinstance(existing_alt_unit, dict) or existing_alt_unit.get("values") != [1]
            ):
                raise ValueError("Conflicting altitude unit: altitude_m/alt_m requires AltLengthUnit=1 (m)")
            pd_in_norm["AltLengthUnit"] = _wrap_native_input(1, expected_type="int")
        out["inputs"] = pd_in_norm

    if kind == "blade_element":
        out.pop("settings", None)
        out.pop("export_format", None)
        if isinstance(out.get("inputs"), dict):
            out["inputs"] = {k: v for k, v in out["inputs"].items() if k in _BLADE_ELEMENT_INPUTS}

    if kind in ("vspaero_sweep", "vspaero_stability") and isinstance(out.get("settings"), dict):
        raw_s = dict(out["settings"])
        if kind == "vspaero_stability" and "stability_mode" in raw_s and isinstance(raw_s["stability_mode"], str):
            sm_val = raw_s.pop("stability_mode").strip().lower()
            existing_sm = out.get("stability_mode")
            if existing_sm is not None:
                if str(existing_sm).strip().lower() != sm_val:
                    raise ValueError("Conflicting settings aliases for stability_mode")
            else:
                out["stability_mode"] = sm_val
        s: dict[str, Any] = {}
        for k, v in raw_s.items():
            canonical = _VSPAERO_SETTING_ALIASES.get(k, k)
            if canonical == "Symmetry" and isinstance(v, str):
                mapped = _SYMMETRY_STR_MAP.get(v.strip().lower())
                if mapped is not None:
                    v = mapped
            elif canonical == "Symmetry" and isinstance(v, bool):
                v = 1 if v else 0
            if canonical in s and s[canonical] != v:
                raise ValueError(f"Conflicting settings aliases for {canonical}")
            s[canonical] = v
        if any(k in s for k in ("AlphaStart", "AlphaEnd", "AlphaNpts")):
            a0 = s.pop("AlphaStart", None)
            a1 = s.pop("AlphaEnd", a0)
            an = s.pop("AlphaNpts", 1)
            if a0 is not None and not out.get("conditions"):
                out["conditions"] = {"alpha_start_deg": float(a0), "alpha_end_deg": float(a1), "alpha_points": int(an)}
        out["settings"] = s

    if kind == "wave_drag":
        raw_wd_inputs = dict(out.get("inputs") or {})
        wd_inputs: dict[str, Any] = {}
        for k, v in raw_wd_inputs.items():
            key = _WAVE_DRAG_ALIASES.get(k, k)
            wrapped = _wrap_native_input(v, expected_type=_expected_input_type("wave_drag", key))
            if key in wd_inputs and wd_inputs[key] != wrapped:
                raise ValueError(f"Conflicting input aliases for {key}")
            wd_inputs[key] = wrapped
        raw_sources: list[dict[str, Any]] = []
        if isinstance(out.get("settings"), dict):
            raw_sources.append(out.pop("settings"))
        wd_top_extra_keys = (_WAVE_DRAG_INPUTS | set(_WAVE_DRAG_ALIASES)) - {"mode_id", "set", "ModeID", "Set"}
        top_extra = {
            k: out.pop(k)
            for k in list(out)
            if k in wd_top_extra_keys and out[k] is not None
        }
        if top_extra:
            raw_sources.append(top_extra)
        for src in raw_sources:
            for k, v in src.items():
                key = _WAVE_DRAG_ALIASES.get(k, k)
                wrapped = _wrap_native_input(v, expected_type=_expected_input_type("wave_drag", key))
                if key in wd_inputs and wd_inputs[key] != wrapped:
                    raise ValueError(f"Conflicting wave_drag aliases for {key}")
                wd_inputs[key] = wrapped
        if wd_inputs:
            out["inputs"] = wd_inputs

    if kind == "comp_mass":
        mass = dict(out.get("mass") or {}) if isinstance(out.get("mass"), dict) else {}
        moved = False
        for key in list(out):
            if key in _MASS_KEYS and out[key] is not None:
                val = out.pop(key)
                if key == "mass_unit":
                    mass.setdefault("stored_mass_unit", val)
                    mass.setdefault("mass_mode", "stored")
                elif key == "num_slices":
                    mass.setdefault("slices", val)
                else:
                    mass.setdefault(key, val)
                moved = True
        if isinstance(mass, dict):
            if "num_slices" in mass:
                s_val = mass.pop("num_slices")
                mass.setdefault("slices", s_val)
                moved = True
            if "mass_unit" in mass:
                unit = mass.pop("mass_unit")
                mass.setdefault("stored_mass_unit", unit)
                mass.setdefault("mass_mode", "stored")
                moved = True
            if mass.get("mass_mode") == "stored_point_mass":
                mass["mass_mode"] = "stored"
                moved = True
            if "LengthUnit" in mass and "length_unit" not in mass:
                lu = mass.pop("LengthUnit")
                mass["length_unit"] = "m" if lu == 2 else ("ft" if lu == 1 else "native")
                moved = True
            mass.pop("DensityUnit", None)
        if moved or out.get("mass"):
            out["mass"] = mass

    if isinstance(out.get("conditions"), dict):
        cond = dict(out["conditions"])
        for alias_k, target_k in (
            ("alpha_start", "alpha_start_deg"),
            ("alpha_end", "alpha_end_deg"),
            ("alpha_npts", "alpha_points"),
            ("n_alpha", "alpha_points"),
        ):
            if alias_k in cond and target_k not in cond:
                cond[target_k] = cond.pop(alias_k)
        settings = dict(out.get("settings") or {}) if isinstance(out.get("settings"), dict) else {}
        moved_setting = False
        if kind in (None, "vspaero_sweep", "vspaero_stability"):
            for ck in list(cond):
                sk = _COND_TO_SETTING.get(ck.lower())
                if sk and isinstance(cond[ck], (int, float)) and not isinstance(cond[ck], bool):
                    settings.setdefault(sk, float(cond.pop(ck)))
                    moved_setting = True
        if "alpha_deg" in cond and "alpha_start_deg" not in cond:
            a = cond.pop("alpha_deg")
            if isinstance(a, (int, float)) and not isinstance(a, bool):
                cond["alpha_start_deg"] = float(a)
                cond["alpha_end_deg"] = float(a)
                cond["alpha_points"] = 1
        out["conditions"] = cond or None
        if moved_setting:
            out["settings"] = settings

    return out


def normalize_blade_element(options: Any, native_input_cls: Any) -> Any:
    if options.analysis != "blade_element":
        return options
    inputs = dict(options.inputs)
    prop = inputs.get("PropID") or (native_input_cls(type="string", values=[options.prop_id]) if options.prop_id else None)
    if prop is None or prop.type != "string" or len(prop.values) != 1 or not isinstance(prop.values[0], str) or not prop.values[0]:
        raise ValueError("blade_element requires inputs.PropID={type:'string',values:[native geometry ID]}.")
    inputs["PropID"] = prop
    if options.prop_id and prop.values[0] != options.prop_id:
        raise ValueError("prop_id and inputs.PropID must identify the same native propeller")
    file_input = inputs.get("BEMFileName") or native_input_cls(type="string", values=["/work/blade_element.bem"])
    if file_input.type != "string" or len(file_input.values) != 1:
        raise ValueError("blade_element BEMFileName must contain one string path")
    inputs.update({"BEMFileName": file_input, "ExportBEMFlag": native_input_cls(type="int", values=[1])})
    return options.model_copy(update={"inputs": inputs})
