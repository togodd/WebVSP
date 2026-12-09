"""Native analysis request, multi-analysis batch routing, and evidence contracts."""
from __future__ import annotations

import math
from typing import Any, Literal, get_args

from pydantic import Field, model_validator

from app.primitives import CadExportFormat, NativeAnalysisName

from .analysis_normalize import (
    _PARASITE_ALIASES,
    normalize_blade_element,
    normalize_option_entry,
)
from .common import AlphaSweep, Identifier, Strict
from .comp_mass import CompMassOptions

_PARASITE_ONLY_KEYS = {
    "LengthUnit", "VelocityUnit", "TempUnit", "AltLengthUnit", "PresUnit",
    "ExportSubCompFlag", "FreestreamPropChoice", "Altitude", "DeltaTemp",
    "Temperature", "Pressure", "Density", "DynaVisc", "SpecificHeatRatio",
    "KineVisc", "Mach", "Re_L", "LamCfEqnChoice", "TurbCfEqnChoice", "RecomputeGeom",
}
_PARASITE_ONLY_ALIASES = {
    k: v
    for k, v in _PARASITE_ALIASES.items()
    if v in _PARASITE_ONLY_KEYS and k not in {"rho", "Rho", "mach", "MachStart"}
}
_PARASITE_KNOWN_KEYS = _PARASITE_ONLY_KEYS | {"GeomSet", "UseModeFlag", "Vinf", "RefFlag", "Sref"}
_VSPAERO_ANALYSES = {"vspaero_sweep", "vspaero_stability"}


class NativeInput(Strict):
    type: Literal["int", "double", "string", "vec3d"]
    values: list[int | float | str | list[float]] = Field(min_length=1, max_length=1024)

    @model_validator(mode="after")
    def typed_values(self):
        if self.type == "vec3d":
            # Accept either a single [x, y, z] triplet or a list of [x, y, z] triplets.
            if (
                len(self.values) == 3
                and all(type(v) in {int, float} and math.isfinite(float(v)) for v in self.values)
            ):
                self.values = [[float(self.values[0]), float(self.values[1]), float(self.values[2])]]
            normalized: list[list[float]] = []
            for item in self.values:
                if (
                    not isinstance(item, list)
                    or len(item) != 3
                    or any(type(c) not in {int, float} or not math.isfinite(float(c)) for c in item)
                ):
                    raise ValueError("Native vec3d input values must be finite [x, y, z] triplets")
                normalized.append([float(item[0]), float(item[1]), float(item[2])])
            self.values = normalized
            return self
        for value in self.values:
            valid = (
                type(value) is str if self.type == "string"
                else type(value) is int if self.type == "int"
                else type(value) in {int, float}
            )
            if not valid or (isinstance(value, (int, float)) and not math.isfinite(value)):
                raise ValueError("Native input values must match the declared type and be finite")
        return self


class CpSlicesInput(Strict):
    """Inline CpSlicer cut plane locations (executed automatically by vsploads -slice after VSPAEROSweep)."""

    x: list[float] | None = Field(default=None, min_length=1, max_length=16)
    y: list[float] | None = Field(default=None, min_length=1, max_length=16)
    z: list[float] | None = Field(default=None, min_length=1, max_length=16)

    @model_validator(mode="after")
    def bounded_planes(self):
        total = len(self.x or ()) + len(self.y or ()) + len(self.z or ())
        if total < 1 or total > 16:
            raise ValueError("cp_slices requires between 1 and 16 total cut locations across x/y/z")
        for axis in (self.x, self.y, self.z):
            if axis and any(not math.isfinite(v) for v in axis):
                raise ValueError("cp_slices coordinates must be finite numbers")
        return self


class VspaeroTrimInput(Strict):
    """Native OpenVSP `vspaero -trim` 2-DOF adjoint trim (requires 1 active control surface group & 1 flight case)."""

    cl_required: float = Field(ge=-5.0, le=10.0)
    tolerance: float = Field(default=0.01, gt=0.0, le=0.5)
    max_iterations: int = Field(default=10, ge=1, le=25)


FeaExportFormat = Literal["calculix", "nastran", "gmsh", "stl", "mass", "step", "iges"]


class ControlGrid(Strict):
    group_index: int = Field(ge=0, le=99)
    deflection_deg: list[float] = Field(min_length=1, max_length=41)


class FlightGrid(Strict):
    beta_deg: list[float] | None = Field(default=None, min_length=1, max_length=41)
    mach: list[float] | None = Field(default=None, min_length=1, max_length=41)
    reynolds: list[float] | None = Field(default=None, min_length=1, max_length=41)
    control: ControlGrid | None = None


class NativeOptions(Strict):
    analysis: NativeAnalysisName
    mode_id: Identifier | None = None
    conditions: AlphaSweep | None = None
    settings: dict[str, float] | None = Field(default=None, max_length=32)
    mass: CompMassOptions | None = None
    fea_structure_id: Identifier | None = None
    fea_export_formats: list[FeaExportFormat] | None = Field(default=None, min_length=1, max_length=7)
    inputs: dict[str, NativeInput] = Field(default_factory=dict, max_length=64)
    export_format: CadExportFormat | None = None
    export_options: dict[str, Any] | None = Field(default=None, max_length=24)
    prop_id: Identifier | None = None
    set: int | None = Field(default=None, ge=0, le=999)
    flight_grid: FlightGrid | None = None
    cp_slices: CpSlicesInput | None = None
    trim: VspaeroTrimInput | None = None
    stability_mode: Literal["6dof", "pitch", "adjoint", "roll_rate", "pitch_rate", "yaw_rate"] = "6dof"

    @model_validator(mode="after")
    def manual_reference_dimensions(self):
        if self.inputs and self.analysis in _VSPAERO_ANALYSES:
            merged, leftover, alpha_vals = dict(self.settings or {}), {}, {}
            for key, spec in self.inputs.items():
                if spec.type in ("int", "double") and len(spec.values) == 1:
                    val = float(spec.values[0])
                    if key in ("AlphaStart", "AlphaEnd", "AlphaNpts"):
                        alpha_vals[key] = val
                    elif key in ("MachEnd", "MachNpts", "ReCrefEnd", "ReCrefNpts", "BetaEnd", "BetaNpts"):
                        if key.endswith("Npts") and int(val) != 1:
                            leftover[key] = spec
                    elif key not in merged:
                        merged[key] = val
                else:
                    leftover[key] = spec
            if alpha_vals and self.conditions is None and "AlphaStart" in alpha_vals:
                a0 = alpha_vals["AlphaStart"]
                self.conditions = AlphaSweep(alpha_start_deg=a0, alpha_end_deg=alpha_vals.get("AlphaEnd", a0), alpha_points=int(alpha_vals.get("AlphaNpts", 1)))
            if leftover:
                raise ValueError("VSPAERO uses options.settings/conditions/flight_grid instead of inputs: " + ", ".join(sorted(leftover)))
            self.settings, self.inputs = merged or self.settings, {}
        if self.mode_id and self.analysis not in {"vspaero_sweep", "vspaero_stability", "comp_mass", "parasite_drag", "wave_drag", "planar_slice", "projection", "degen_geom"}:
            raise ValueError("This analysis does not expose native Mode selection")
        if self.cp_slices is not None and self.analysis != "vspaero_sweep":
            raise ValueError("cp_slices is only supported on vspaero_sweep")
        if self.trim is not None:
            if self.analysis != "vspaero_sweep":
                raise ValueError("Native -trim is only supported on vspaero_sweep")
            if self.cp_slices is not None:
                raise ValueError("Do not combine trim with cp_slices in one call; run cp_slices on the trimmed AoA/deflection.")
            if self.conditions is not None and self.conditions.alpha_points != 1:
                raise ValueError("Native -trim requires conditions.alpha_points=1 (single flight condition)")
            if self.flight_grid is not None and (
                self.flight_grid.control is not None
                or any(axis and len(axis) > 1 for axis in (self.flight_grid.beta_deg, self.flight_grid.mach, self.flight_grid.reynolds))
            ):
                raise ValueError("Native -trim requires a single flight case without multi-point flight_grid")
        if self.fea_export_formats is not None and self.analysis != "fea_mesh":
            raise ValueError("fea_export_formats is only supported on fea_mesh")
        if self.settings and self.analysis in _VSPAERO_ANALYSES:
            limits = {
                "WakeNumIter": (3, 255), "NumWakeNodes": (1, 1_000_000), "MachStart": (0, 5), "BetaStart": (-180, 180),
                "ReCref": (1, 1e12), "Vinf": (0, 1e6), "Rho": (1e-12, 1e3), "RefFlag": (0, 1),
                "GeomSet": (-1, 999), "ThinGeomSet": (-1, 999), "Sref": (1e-12, 1e12), "bref": (1e-12, 1e6), "cref": (1e-12, 1e6),
            }
            integers = {"WakeNumIter", "NumWakeNodes", "RefFlag", "GeomSet", "ThinGeomSet"}
            for key, value in self.settings.items():
                if not math.isfinite(value) or key == "Stability":
                    raise ValueError("Use finite native settings and select stability_mode explicitly")
                if key == "WakeNumIter" and value > 64:
                    raise ValueError("WakeNumIter above 64 is not permitted; use 16..32 (24 for trim).")
                if key == "NumWakeNodes" and value > 64:
                    raise ValueError("NumWakeNodes above 64 is not permitted; use 16..32 (WASM) or up to 64 (Native).")
                if key in limits and (not limits[key][0] <= value <= limits[key][1] or (key in integers and not value.is_integer())):
                    raise ValueError(f"Outside native VSPAERO limits: {key}")
        if self.settings and self.analysis not in (_VSPAERO_ANALYSES | {"parasite_drag"}):
            raise ValueError(f"{self.analysis} does not accept options.settings; use typed options.inputs")
        if self.analysis == "export_cad" and self.export_format == "bem" and not self.prop_id:
            raise ValueError("BEM export requires options.prop_id")
        if self.settings and self.analysis == "parasite_drag":
            if unknown := set(self.settings) - _PARASITE_KNOWN_KEYS:
                raise ValueError(
                    "Unknown ParasiteDrag settings: " + ", ".join(sorted(unknown))
                    + ". Allowed keys include LengthUnit (2=m), VelocityUnit (1=m/s), AltLengthUnit (1=m), FreestreamPropChoice (0=ISA), Vinf, Altitude, Sref, RefFlag, GeomSet."
                )
        if self.settings and any(key in self.settings for key in ("Sref", "bref", "cref")):
            ref_flag = self.settings.get("RefFlag")
            if ref_flag is None and self.analysis == "parasite_drag" and self.inputs and "RefFlag" in self.inputs:
                rf_vals = self.inputs["RefFlag"].values
                ref_flag = rf_vals[0] if len(rf_vals) == 1 else None
            elif ref_flag is None:
                self.settings["RefFlag"] = 0
                ref_flag = 0
            if ref_flag is not None and ref_flag != 0:
                raise ValueError("Explicit Sref/bref/cref require RefFlag=0")
        if self.analysis == "parasite_drag" and self.inputs and "Sref" in self.inputs:
            rf_s = self.settings.get("RefFlag") if self.settings else None
            rf_in_obj = self.inputs.get("RefFlag")
            rf_in = rf_in_obj.values[0] if (rf_in_obj and len(rf_in_obj.values) == 1) else None
            if rf_s is None and rf_in_obj is None:
                self.inputs["RefFlag"] = NativeInput(type="int", values=[0])
            elif (rf_s is not None and rf_s != 0) or (rf_in is not None and rf_in != 0):
                raise ValueError("Explicit Sref/bref/cref require RefFlag=0")
        return self


ANALYSES = tuple(get_args(NativeOptions.model_fields["analysis"].annotation))


_PARASITE_INACTIVE_BY_MODE: dict[int, frozenset[str]] = {
    0: frozenset({"Re_L", "Density", "Temperature", "Pressure", "DynaVisc", "DeltaTemp"}),
    1: frozenset({"Re_L", "Density", "Temperature", "Pressure", "DynaVisc"}),
    2: frozenset({"Altitude", "AltLengthUnit", "Re_L", "Temperature", "DeltaTemp"}),
    3: frozenset({"Altitude", "AltLengthUnit", "Re_L", "Density", "DeltaTemp"}),
    4: frozenset({"Altitude", "AltLengthUnit", "Re_L", "Pressure", "DeltaTemp"}),
    5: frozenset({"Vinf", "VelocityUnit", "Altitude", "AltLengthUnit", "Density", "Temperature", "Pressure", "DynaVisc", "DeltaTemp"}),
}


def _infer_parasite_mode(settings: dict[str, Any], *, shared_mode: int | None = None) -> int | None:
    raw_mode = settings.get("FreestreamPropChoice")
    if isinstance(raw_mode, (int, float)) and not isinstance(raw_mode, bool) and float(raw_mode).is_integer():
        val = int(raw_mode)
        if 0 <= val <= 5:
            return val
    if "Re_L" in settings:
        return 5
    if "Pressure" in settings and "Density" in settings:
        return 2
    if "Pressure" in settings and "Temperature" in settings:
        return 3
    if "Density" in settings and "Temperature" in settings:
        return 4
    if ("Altitude" in settings or "AltLengthUnit" in settings) and shared_mode not in (0, 1):
        return 0
    if "Vinf" in settings and shared_mode == 5:
        return 0
    return None


def _extract_scalar_inputs(raw_inputs: Any) -> dict[str, Any]:
    out: dict[str, Any] = {}
    if not isinstance(raw_inputs, dict):
        return out
    for k, spec in raw_inputs.items():
        if isinstance(spec, dict) and isinstance(spec.get("values"), list) and len(spec["values"]) == 1:
            out[k] = spec["values"][0]
        elif hasattr(spec, "values") and isinstance(spec.values, list) and len(spec.values) == 1:
            out[k] = spec.values[0]
        elif isinstance(spec, (int, float)) and not isinstance(spec, bool):
            out[k] = spec
    return out


def _merge_parasite_layer(
    base_settings: dict[str, Any],
    base_inputs: dict[str, Any],
    ov_settings: dict[str, Any],
    ov_inputs: dict[str, Any],
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Symmetric mode-aware merge of base (settings + inputs) with override (settings + inputs)."""
    base_in_scalars = _extract_scalar_inputs(base_inputs)
    ov_in_scalars = _extract_scalar_inputs(ov_inputs)
    base_all = {**base_in_scalars, **base_settings}
    ov_all = {**ov_in_scalars, **ov_settings}

    shared_mode = _infer_parasite_mode(base_all)
    ov_mode = _infer_parasite_mode(ov_all, shared_mode=shared_mode)
    effective_mode = ov_mode if ov_mode is not None else shared_mode
    inactive = _PARASITE_INACTIVE_BY_MODE.get(effective_mode, frozenset()) if effective_mode is not None else frozenset()
    drop_mode_choice = (
        ov_mode is not None
        and "FreestreamPropChoice" not in ov_all
        and shared_mode is not None
        and ov_mode != shared_mode
    )

    def _keep_base_key(k: str, v_scalar: Any, *, other_ov_keys: set[str]) -> bool:
        if k in inactive or k in other_ov_keys:
            return False
        if drop_mode_choice and k == "FreestreamPropChoice":
            return False
        if "Mach" in ov_all and (k == "Vinf" or (k == "VelocityUnit" and v_scalar != 6)):
            return False
        if "Vinf" in ov_all and (k == "Mach" or (k == "VelocityUnit" and v_scalar == 6)):
            return False
        if "Sref" in ov_all and "RefFlag" not in ov_all and k == "RefFlag" and v_scalar != 0:
            return False
        return True

    kept_settings = {
        k: v
        for k, v in base_settings.items()
        if k in _PARASITE_KNOWN_KEYS and _keep_base_key(k, v, other_ov_keys=set(ov_inputs))
    }
    kept_inputs = {
        k: v
        for k, v in base_inputs.items()
        if _keep_base_key(k, base_in_scalars.get(k), other_ov_keys=set(ov_settings))
    }
    return {**kept_settings, **ov_settings}, {**kept_inputs, **ov_inputs}


class AnalyzeInput(Strict):
    snapshot_ref: Identifier
    options: NativeOptions | None = None
    polar_path: str | None = Field(default=None, max_length=1024)
    analyses: list[str] | None = Field(default=None, min_length=1, max_length=6)
    batch_options: dict[str, dict[str, Any]] | None = Field(default=None, max_length=6)

    @model_validator(mode="before")
    @classmethod
    def route_shared_batch_settings(cls, value):
        if not isinstance(value, dict):
            return value
        out = dict(value)
        analyses = out.get("analyses")
        options = dict(out["options"]) if isinstance(out.get("options"), dict) else None
        batch_opts = (
            {k: normalize_option_entry(v, k) for k, v in out["batch_options"].items() if isinstance(v, dict)}
            if isinstance(out.get("batch_options"), dict) else {}
        )
        if not isinstance(analyses, list) or not analyses or not all(isinstance(n, str) for n in analyses):
            if options is not None:
                out["options"] = normalize_option_entry(options)
            if batch_opts:
                out["batch_options"] = batch_opts
            return out
        options = dict(options or {})

        if not options.get("analysis"):
            preferred = next(
                (n for n in analyses if n in _VSPAERO_ANALYSES),
                next((n for n in ("parasite_drag", "wave_drag") if n in analyses), analyses[0]),
            )
            options["analysis"] = preferred
        if options.get("analysis") == "comp_mass" and options.get("settings"):
            preferred = next(
                (n for n in analyses if n in _VSPAERO_ANALYSES),
                next((n for n in ("parasite_drag", "wave_drag") if n in analyses), None),
            )
            if preferred:
                options["analysis"] = preferred
        raw_shared_settings = options.get("settings") if isinstance(options.get("settings"), dict) else {}
        if (
            options.get("analysis") != "vspaero_stability"
            and "vspaero_stability" in analyses
            and "stability_mode" in raw_shared_settings
            and isinstance(raw_shared_settings["stability_mode"], str)
        ):
            shared_settings_copy = dict(raw_shared_settings)
            routed_sm = shared_settings_copy.pop("stability_mode").strip().lower()
            if options.get("stability_mode") is not None and str(options["stability_mode"]).strip().lower() != routed_sm:
                raise ValueError("Conflicting settings aliases for stability_mode")
            options["settings"] = shared_settings_copy
            raw_shared_settings = shared_settings_copy
            stab_entry = dict(batch_opts.get("vspaero_stability") or {})
            if stab_entry.get("stability_mode") is None:
                stab_entry["stability_mode"] = routed_sm
                batch_opts["vspaero_stability"] = stab_entry
        raw_shared_mach = (
            raw_shared_settings.get("Mach")
            if "Mach" in raw_shared_settings
            else raw_shared_settings.get("mach")
        )
        options = normalize_option_entry(options, options.get("analysis"))

        # Separate parasite-drag-only settings cleanly when batched with other analyses.
        if (
            options.get("analysis") != "parasite_drag"
            and "parasite_drag" in analyses
            and isinstance(options.get("settings"), dict)
        ):
            shared = dict(options["settings"])
            pd_only: dict[str, Any] = {}
            used_metric_alt_shared = False
            for k in list(shared):
                target_k = k if k in _PARASITE_ONLY_KEYS else _PARASITE_ONLY_ALIASES.get(k)
                if target_k is not None:
                    val = shared.pop(k)
                    if k in ("altitude_m", "alt_m"):
                        used_metric_alt_shared = True
                    if target_k in pd_only and pd_only[target_k] != val:
                        raise ValueError(f"Conflicting settings aliases for {target_k}")
                    pd_only[target_k] = val
            if used_metric_alt_shared:
                raw_alt_u = pd_only.get("AltLengthUnit")
                if raw_alt_u is not None and (
                    (isinstance(raw_alt_u, str) and raw_alt_u.strip().lower() != "m")
                    or (not isinstance(raw_alt_u, str) and raw_alt_u != 1)
                ):
                    raise ValueError("Conflicting altitude unit: altitude_m/alt_m requires AltLengthUnit=1 (m)")
                pd_only["AltLengthUnit"] = 1
            if pd_only:
                pd_entry = dict(batch_opts.get("parasite_drag") or {})
                ov_inputs_raw = dict(pd_entry["inputs"]) if isinstance(pd_entry.get("inputs"), dict) else {}
                ov_inputs_scalars = _extract_scalar_inputs(ov_inputs_raw)
                raw_ov_settings = pd_entry.get("settings")
                ov_s = dict(raw_ov_settings) if isinstance(raw_ov_settings, dict) else {}
                pd_mode = _infer_parasite_mode(pd_only)
                eff_mode = _infer_parasite_mode({**ov_inputs_scalars, **ov_s}, shared_mode=pd_mode)
                if eff_mode is None:
                    eff_mode = pd_mode
                shared_mach_cand = (
                    raw_shared_mach
                    if isinstance(raw_shared_mach, (int, float)) and not isinstance(raw_shared_mach, bool)
                    else shared.get("MachStart")
                )
                use_shared_mach = (
                    isinstance(shared_mach_cand, (int, float))
                    and not isinstance(shared_mach_cand, bool)
                    and (eff_mode == 5 or "Vinf" not in shared)
                )
                shared_pd = {
                    **pd_only,
                    **{
                        k: shared[k]
                        for k in ("Sref", "Vinf", "RefFlag", "LengthUnit")
                        if k in shared
                        and not (k == "Vinf" and (use_shared_mach or "Mach" in pd_only))
                        and not (k == "RefFlag" and "Sref" not in shared)
                    },
                }
                if use_shared_mach and "Mach" not in shared_pd:
                    shared_pd["Mach"] = float(shared_mach_cand)
                merged_s, _ = _merge_parasite_layer(shared_pd, {}, ov_s, ov_inputs_raw)
                if merged_s:
                    pd_entry["settings"] = merged_s
                batch_opts["parasite_drag"] = normalize_option_entry(pd_entry, "parasite_drag")
                options["settings"] = shared or None

        out["options"] = options
        if batch_opts:
            out["batch_options"] = batch_opts
        return out

    @model_validator(mode="after")
    def known_analyses(self):
        if self.polar_path is not None:
            if self.options is not None or self.analyses is not None or not self.polar_path.endswith(".polar"):
                raise ValueError("Provide polar_path alone with a frozen snapshot_ref for FLTK import")
            return self
        if self.options is None:
            raise ValueError("Provide native options or a workspace polar_path")
        grid = self.options.flight_grid
        if self.options.analysis == "vspaero_stability" and grid and any(len(axis or [0]) > 1 for axis in (grid.beta_deg, grid.mach, grid.reynolds)):
            raise ValueError("Stability modes require scalar Beta/Mach/Reynolds; use vspaero_sweep for native Cartesian flow grids")
        if grid:
            for name, values, minimum, maximum in [
                ("beta_deg", grid.beta_deg, -90, 90),
                ("mach", grid.mach, 0, 5),
                ("reynolds", grid.reynolds, 1, 1e12),
            ]:
                if not values:
                    continue
                step = (values[-1] - values[0]) / (len(values) - 1) if len(values) > 1 else 0
                if any(not math.isfinite(v) or v < minimum or v > maximum for v in values) or (
                    len(values) > 1 and (step <= 0 or any(abs(v - values[0] - i * step) > 1e-9 for i, v in enumerate(values)))
                ):
                    raise ValueError(f"{name} must be finite, bounded and uniformly increasing")
            count = (
                math.prod(len(v or [0]) for v in [grid.beta_deg, grid.mach, grid.reynolds])
                * (len(grid.control.deflection_deg) if grid.control else 1)
                * (self.options.conditions.alpha_points if self.options.conditions else 1)
            )
            if count > 41:
                raise ValueError("Flight grid exceeds 41 cases")
        if self.options.stability_mode not in {"6dof", "pitch"}:
            if (
                self.options.analysis != "vspaero_stability"
                or (self.options.conditions and self.options.conditions.alpha_points != 1)
                or (grid and any(len(v or [0]) > 1 for v in [grid.beta_deg, grid.mach, grid.reynolds]))
            ):
                raise ValueError("Specialized stability modes require one native flight case")
        if self.options.stability_mode == "pitch" and self.options.analysis != "vspaero_stability":
            raise ValueError("Pitch aerodynamic-center mode requires vspaero_stability")

        requested = self.analyses or [self.options.analysis]
        if self.analyses is not None:
            if len(set(self.analyses)) != len(self.analyses):
                raise ValueError("analyses must not repeat an analysis")
            unknown = [name for name in self.analyses if name not in ANALYSES]
            if unknown:
                raise ValueError("Unknown analyses: " + ", ".join(unknown))
            if self.batch_options:
                extra = set(self.batch_options) - set(self.analyses)
                if extra:
                    raise ValueError("batch_options keys must appear in analyses: " + ", ".join(sorted(extra)))
        if (
            "vspaero_stability" in requested
            and "vspaero_sweep" not in requested
            and self.options.conditions is not None
            and self.options.conditions.alpha_points > 5
        ):
            raise ValueError("vspaero_stability accepts at most 5 alpha points in one call.")
        if "comp_mass" in requested and self.options.mass is None and not ((self.batch_options or {}).get("comp_mass") or {}).get("mass"):
            raise ValueError(
                "comp_mass requires options.mass with length_unit='m' and mass_mode='stored', stored_mass_unit='kg' "
                "(preferred whenever the model stores PointMass/Mass_Area/Density), or mass_mode='effective_solid' "
                "with densities_kg_m3 keyed by every geometry ID when no stored masses exist"
            )
        # Validate every resolved batch entry eagerly at preflight.
        self.resolved()
        return self

    def resolved(self) -> list[NativeOptions]:
        if self.analyses is None:
            return [self.options]
        resolved: list[NativeOptions] = []
        shared = dict(self.options.settings or {})
        mode_capable = {"vspaero_sweep", "vspaero_stability", "comp_mass", "parasite_drag", "wave_drag", "planar_slice", "projection", "degen_geom"}
        for name in self.analyses:
            override = dict((self.batch_options or {}).get(name) or {})
            base: dict[str, Any] = {"analysis": name}
            if self.options.mode_id and name in mode_capable:
                base["mode_id"] = self.options.mode_id
            if name == "comp_mass":
                if self.options.mass is not None:
                    base["mass"] = self.options.mass.model_dump()
            elif name == "parasite_drag":
                ov_settings = dict(override["settings"]) if isinstance(override.get("settings"), dict) else {}
                ov_inputs = dict(override["inputs"]) if isinstance(override.get("inputs"), dict) else {}
                pd_base_inputs = (
                    {k: v.model_dump() for k, v in self.options.inputs.items()}
                    if self.options.analysis == "parasite_drag" and self.options.inputs
                    else {}
                )
                shared_keys = (
                    _PARASITE_KNOWN_KEYS
                    if self.options.analysis == "parasite_drag"
                    else (_PARASITE_KNOWN_KEYS - {"GeomSet", "UseModeFlag"})
                )
                shared_pd = {
                    k: v
                    for k, v in shared.items()
                    if k in shared_keys
                    and not (
                        self.options.analysis != "parasite_drag"
                        and k == "RefFlag"
                        and "Sref" not in shared
                    )
                }
                shared_mach = shared.get("MachStart")
                if (
                    "Mach" not in shared_pd
                    and isinstance(shared_mach, (int, float))
                    and not isinstance(shared_mach, bool)
                ):
                    base_mode_cand = _infer_parasite_mode({**_extract_scalar_inputs(pd_base_inputs), **shared_pd})
                    ov_mode_cand = _infer_parasite_mode(
                        {**_extract_scalar_inputs(ov_inputs), **ov_settings},
                        shared_mode=base_mode_cand,
                    )
                    if ov_mode_cand == 5 or "Vinf" not in shared_pd:
                        shared_pd["Mach"] = float(shared_mach)
                has_explicit_pd = bool(
                    ov_settings
                    or ov_inputs
                    or pd_base_inputs
                    or (self.options.analysis == "parasite_drag" and shared_pd)
                )
                if has_explicit_pd:
                    pd, pd_inputs = _merge_parasite_layer(shared_pd, pd_base_inputs, ov_settings, ov_inputs)
                else:
                    pd_inputs = {}
                    pd = {
                        "LengthUnit": 2, "VelocityUnit": 1, "AltLengthUnit": 1,
                        "FreestreamPropChoice": 0, "Altitude": 0.0,
                        **{k: shared_pd[k] for k in ("Vinf", "Sref", "Altitude", "Mach") if k in shared_pd},
                    }
                    if "Mach" in pd and "Vinf" in pd:
                        pd.pop("Mach", None)
                    if "Mach" in pd and "Vinf" not in pd:
                        pd.pop("VelocityUnit", None)
                if pd:
                    if "Sref" in pd and "RefFlag" not in pd and "RefFlag" not in pd_inputs:
                        pd["RefFlag"] = 0
                    base["settings"] = pd
                if pd_inputs:
                    base["inputs"] = pd_inputs
            elif name == "wave_drag":
                wd = dict(override.get("inputs") or {})
                if not wd and self.options.analysis == "wave_drag" and self.options.inputs:
                    wd = {k: v.model_dump() for k, v in self.options.inputs.items()}
                shared_mach = shared.get("MachStart") if "MachStart" in shared else shared.get("Mach")
                if "Mach" not in wd and isinstance(shared_mach, (int, float)) and shared_mach > 1.0:
                    wd["Mach"] = {"type": "double", "values": [float(shared_mach)]}
                pd_override_sref = (((self.batch_options or {}).get("parasite_drag") or {}).get("settings") or {}).get("Sref")
                shared_sref = shared.get("Sref") if "Sref" in shared else pd_override_sref
                if "Sref" not in wd and isinstance(shared_sref, (int, float)) and shared_sref > 0:
                    wd["Sref"] = {"type": "double", "values": [float(shared_sref)]}
                if wd:
                    base["inputs"] = wd
            elif name in _VSPAERO_ANALYSES:
                vs = {k: v for k, v in shared.items() if k not in _PARASITE_ONLY_KEYS}
                if vs:
                    base["settings"] = vs
                if self.options.conditions is not None:
                    if name == "vspaero_stability" and "vspaero_sweep" in self.analyses and "conditions" not in override:
                        c = self.options.conditions
                        # Pick an exact alpha point inside the sweep grid (prefer 0.0 if on grid, else midpoint grid sample)
                        # so batch vspaero_stability always matches vspaero_sweep for buildup().
                        n_pts = max(1, int(c.alpha_points))
                        grid = (
                            [c.alpha_start_deg]
                            if n_pts == 1
                            else [c.alpha_start_deg + i * (c.alpha_end_deg - c.alpha_start_deg) / (n_pts - 1) for i in range(n_pts)]
                        )
                        stab_alpha = next((a for a in grid if abs(a) < 1e-6), grid[len(grid) // 2])
                        base["conditions"] = {"alpha_start_deg": stab_alpha, "alpha_end_deg": stab_alpha, "alpha_points": 1}
                    else:
                        base["conditions"] = self.options.conditions.model_dump()
                if name == "vspaero_sweep":
                    if self.options.flight_grid is not None:
                        base["flight_grid"] = self.options.flight_grid.model_dump(exclude_none=True)
                    if self.options.cp_slices is not None and "trim" not in override:
                        base["cp_slices"] = self.options.cp_slices.model_dump(exclude_none=True)
                    if self.options.trim is not None and "cp_slices" not in override:
                        base["trim"] = self.options.trim.model_dump(exclude_none=True)
                if name == "vspaero_stability":
                    base["stability_mode"] = self.options.stability_mode
            else:
                if self.options.inputs and self.options.analysis == name:
                    base["inputs"] = {k: v.model_dump() for k, v in self.options.inputs.items()}
                if name == "fea_mesh":
                    if self.options.fea_structure_id is not None:
                        base["fea_structure_id"] = self.options.fea_structure_id
                    if self.options.fea_export_formats is not None:
                        base["fea_export_formats"] = list(self.options.fea_export_formats)
                if self.options.export_format and name == "export_cad":
                    base["export_format"] = self.options.export_format
                if self.options.export_options and name == "export_cad":
                    base["export_options"] = self.options.export_options
                if self.options.prop_id and name in {"export_cad", "blade_element"}:
                    base["prop_id"] = self.options.prop_id
                if self.options.set is not None:
                    base["set"] = self.options.set
            for key, val in override.items():
                if key == "analysis":
                    continue
                if key in {"settings", "inputs", "mass"}:
                    if val is None:
                        continue
                    if isinstance(val, dict) and isinstance(base.get(key), dict):
                        base[key] = {**base[key], **val}
                        continue
                base[key] = val
            resolved.append(NativeOptions.model_validate(base))
        return resolved


class NativeProduct(Strict):
    name: str = Field(pattern=r"^[\w.-]{1,128}$")
    snapshot_sha256: str
    snapshot_base64: str | None = None
    snapshot_size: int = Field(ge=1, le=32 * 1024 * 1024)


class NativeReceipt(Strict):
    solver_launches: int | None = Field(default=None, ge=0, le=40)
    snapshot_sha256: str
    analysis: str
    native_analysis: str
    effective_inputs: dict[str, Any]
    results: dict[str, Any] | None
    products: list[NativeProduct] = Field(max_length=64)
    warnings: list[str] = Field(max_length=32)
    data: dict[str, Any] | None = None


def _normalize_native_options(options: NativeOptions) -> NativeOptions:
    return normalize_blade_element(options, NativeInput)
