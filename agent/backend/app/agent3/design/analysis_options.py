"""Native analysis request, multi-analysis batch routing, and evidence contracts."""
from __future__ import annotations

import math
from typing import Any, Literal, get_args

from pydantic import Field, model_validator

from .analysis_normalize import normalize_blade_element, normalize_option_entry
from .common import AlphaSweep, Identifier, Strict
from .comp_mass import CompMassOptions

_PARASITE_ONLY_KEYS = {
    "LengthUnit", "VelocityUnit", "TempUnit", "AltLengthUnit", "PresUnit",
    "ExportSubCompFlag", "FreestreamPropChoice", "Altitude", "DeltaTemp",
    "Temperature", "Pressure", "Density", "DynaVisc", "SpecificHeatRatio",
    "KineVisc", "Mach", "Re_L", "LamCfEqnChoice", "TurbCfEqnChoice", "RecomputeGeom",
}
_PARASITE_KNOWN_KEYS = _PARASITE_ONLY_KEYS | {"GeomSet", "UseModeFlag", "Vinf", "RefFlag", "Sref"}
_VSPAERO_ANALYSES = {"vspaero_sweep", "vspaero_stability"}


class NativeInput(Strict):
    type: Literal["int", "double", "string"]
    values: list[int | float | str] = Field(min_length=1, max_length=1024)

    @model_validator(mode="after")
    def typed_values(self):
        for value in self.values:
            valid = (
                type(value) is str if self.type == "string"
                else type(value) is int if self.type == "int"
                else type(value) in {int, float}
            )
            if not valid or (isinstance(value, (int, float)) and not math.isfinite(value)):
                raise ValueError("Native input values must match the declared type and be finite")
        return self


class ControlGrid(Strict):
    group_index: int = Field(ge=0, le=99)
    deflection_deg: list[float] = Field(min_length=1, max_length=41)


class FlightGrid(Strict):
    beta_deg: list[float] | None = Field(default=None, min_length=1, max_length=41)
    mach: list[float] | None = Field(default=None, min_length=1, max_length=41)
    reynolds: list[float] | None = Field(default=None, min_length=1, max_length=41)
    control: ControlGrid | None = None


class NativeOptions(Strict):
    analysis: Literal[
        "vspaero_sweep", "vspaero_stability", "comp_mass", "parasite_drag", "wave_drag",
        "blade_element", "geometry_check", "surface_intersection", "fea_mesh", "export_cad",
        "planar_slice", "projection", "degen_geom", "surface_patches", "degen_geom_mesh",
    ]
    mode_id: Identifier | None = None
    conditions: AlphaSweep | None = None
    settings: dict[str, float] | None = Field(default=None, max_length=32)
    mass: CompMassOptions | None = None
    fea_structure_id: Identifier | None = None
    inputs: dict[str, NativeInput] = Field(default_factory=dict, max_length=64)
    export_format: Literal[
        "step", "step_stitch", "iges", "stl", "obj", "degen_geom", "svg", "dxf", "cart3d",
        "gmsh", "plot3d", "selig_airfoil", "iges_stitch", "bem",
    ] | None = None
    export_options: dict[str, Any] | None = Field(default=None, max_length=24)
    prop_id: Identifier | None = None
    set: int | None = Field(default=None, ge=0, le=999)
    flight_grid: FlightGrid | None = None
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
        if self.mode_id and self.analysis not in {"vspaero_sweep", "vspaero_stability", "comp_mass", "parasite_drag", "wave_drag", "planar_slice", "degen_geom"}:
            raise ValueError("This analysis does not expose native Mode selection")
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
            if ref_flag is None:
                self.settings["RefFlag"] = 0
            elif ref_flag != 0:
                raise ValueError("Explicit Sref/bref/cref require RefFlag=0")
        return self


ANALYSES = tuple(get_args(NativeOptions.model_fields["analysis"].annotation))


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
        options = normalize_option_entry(options, options.get("analysis"))

        # Separate parasite-drag-only settings cleanly when batched with other analyses.
        if (
            options.get("analysis") != "parasite_drag"
            and "parasite_drag" in analyses
            and isinstance(options.get("settings"), dict)
        ):
            shared = dict(options["settings"])
            pd_only = {k: shared.pop(k) for k in list(shared) if k in _PARASITE_ONLY_KEYS}
            if pd_only:
                pd_entry = dict(batch_opts.get("parasite_drag") or {})
                pd_settings = dict(pd_entry.get("settings") or {})
                for k, v in pd_only.items():
                    pd_settings.setdefault(k, v)
                for k in ("Sref", "Vinf", "RefFlag"):
                    if k in shared and k not in pd_settings:
                        pd_settings[k] = shared[k]
                pd_entry["settings"] = pd_settings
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
        mode_capable = {"vspaero_sweep", "vspaero_stability", "comp_mass", "parasite_drag", "wave_drag", "planar_slice", "degen_geom"}
        for name in self.analyses:
            override = dict((self.batch_options or {}).get(name) or {})
            base: dict[str, Any] = {"analysis": name}
            if self.options.mode_id and name in mode_capable:
                base["mode_id"] = self.options.mode_id
            if name == "comp_mass":
                if self.options.mass is not None:
                    base["mass"] = self.options.mass.model_dump()
            elif name == "parasite_drag":
                has_explicit_inputs = isinstance(override.get("inputs"), dict) and bool(override["inputs"])
                shared_pd = {k: v for k, v in shared.items() if k in _PARASITE_KNOWN_KEYS}
                if override.get("settings"):
                    pd = {
                        **({k: shared_pd[k] for k in ("Sref", "Vinf", "RefFlag", "Altitude", "LengthUnit", "VelocityUnit", "AltLengthUnit", "FreestreamPropChoice") if k in shared_pd}),
                        **override["settings"],
                    }
                    if "Mach" in override["settings"] and "Vinf" in pd and "Vinf" not in override["settings"]:
                        pd.pop("Vinf", None)
                elif self.options.analysis == "parasite_drag" and shared_pd:
                    pd = dict(shared_pd)
                elif has_explicit_inputs:
                    pd = {}
                else:
                    pd = {
                        "LengthUnit": 2, "VelocityUnit": 1, "AltLengthUnit": 1,
                        "FreestreamPropChoice": 0, "Altitude": 0.0,
                        **{k: shared_pd[k] for k in ("Vinf", "Sref", "Altitude", "Mach") if k in shared_pd},
                    }
                    if "Mach" in pd and "Vinf" in pd:
                        pd.pop("Mach", None)
                if pd:
                    if "Sref" in pd and "RefFlag" not in pd:
                        pd["RefFlag"] = 0
                    base["settings"] = pd
            elif name == "wave_drag":
                wd = dict(override.get("inputs") or {})
                if not wd and self.options.analysis == "wave_drag" and self.options.inputs:
                    wd = {k: v.model_dump() for k, v in self.options.inputs.items()}
                shared_mach = shared.get("MachStart") if "MachStart" in shared else shared.get("Mach")
                if "Mach" not in wd and isinstance(shared_mach, (int, float)) and shared_mach > 1.0:
                    wd["Mach"] = {"type": "double", "values": [float(shared_mach)]}
                pd_override_sref = ((self.batch_options or {}).get("parasite_drag") or {}).get("settings", {}).get("Sref")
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
                if name == "vspaero_sweep" and self.options.flight_grid is not None:
                    base["flight_grid"] = self.options.flight_grid.model_dump(exclude_none=True)
                if name == "vspaero_stability":
                    base["stability_mode"] = self.options.stability_mode
            else:
                if self.options.inputs and self.options.analysis == name:
                    base["inputs"] = {k: v.model_dump() for k, v in self.options.inputs.items()}
                if self.options.export_format and name == "export_cad":
                    base["export_format"] = self.options.export_format
                if self.options.export_options and name == "export_cad":
                    base["export_options"] = self.options.export_options
                if self.options.prop_id and name in {"export_cad", "blade_element"}:
                    base["prop_id"] = self.options.prop_id
                if self.options.set is not None:
                    base["set"] = self.options.set
            for key, val in override.items():
                if key in {"settings", "inputs", "mass"} and isinstance(val, dict) and isinstance(base.get(key), dict):
                    base[key] = {**base[key], **val}
                elif key != "analysis":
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
