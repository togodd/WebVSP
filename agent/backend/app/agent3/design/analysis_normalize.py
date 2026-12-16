"""Boundary normalizers for native analysis options (typed NativeInput wrapping and blade_element)."""
from __future__ import annotations

import math
from typing import Any

_PARASITE_ALIASES = {
    "altitude": "Altitude",
    "altitude_m": "Altitude",
    "sref": "Sref",
    "vinf": "Vinf",
    "mach": "Mach",
    "density": "Density",
    "pressure": "Pressure",
    "temperature": "Temperature",
    "re_l": "Re_L",
    "geom_set": "GeomSet",
    "ref_flag": "RefFlag",
    "length_unit": "LengthUnit",
    "velocity_unit": "VelocityUnit",
    "alt_length_unit": "AltLengthUnit",
}
_BLADE_ELEMENT_INPUTS = frozenset({"PropID", "BEMFileName", "ExportBEMFlag", "PropIndex"})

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

    if isinstance(out.get("inputs"), dict):
        out["inputs"] = {
            k: _wrap_native_input(v, expected_type=_expected_input_type(kind, k))
            for k, v in out["inputs"].items()
        }

    if kind == "parasite_drag" and isinstance(out.get("settings"), dict):
        len_unit_str = {"mm": 0, "cm": 1, "m": 2, "in": 3, "ft": 4}
        alt_unit_str = {"ft": 0, "m": 1}
        pd_norm: dict[str, Any] = {}
        for k, v in out["settings"].items():
            canonical = _PARASITE_ALIASES.get(k, k)
            if canonical == "LengthUnit" and isinstance(v, str):
                v = len_unit_str.get(v.strip().lower(), v)
            elif canonical == "AltLengthUnit" and isinstance(v, str):
                v = alt_unit_str.get(v.strip().lower(), v)
            pd_norm[canonical] = v
            if k == "altitude_m":
                pd_norm.setdefault("AltLengthUnit", 1)
        out["settings"] = pd_norm

    if kind == "blade_element":
        out.pop("settings", None)
        out.pop("export_format", None)
        if isinstance(out.get("inputs"), dict):
            out["inputs"] = {k: v for k, v in out["inputs"].items() if k in _BLADE_ELEMENT_INPUTS}

    if kind in ("vspaero_sweep", "vspaero_stability") and isinstance(out.get("settings"), dict):
        s = dict(out["settings"])
        if isinstance(s.get("Symmetry"), bool):
            s["Symmetry"] = 1 if s["Symmetry"] else 0
        out["settings"] = s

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
