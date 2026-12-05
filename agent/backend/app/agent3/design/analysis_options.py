"""Native analysis request and evidence contracts."""
from __future__ import annotations
import math
from typing import Any, Literal, get_args
from pydantic import Field, model_validator
from app.agent3.engineering.contracts import Identifier, Strict
from app.agent3.engineering.contracts import AlphaSweep
from .comp_mass import CompMassOptions


class NativeInput(Strict):
    type: Literal["int", "double", "string"]
    values: list[int | float | str] = Field(min_length=1, max_length=1024)

    @model_validator(mode="after")
    def typed_values(self):
        import math
        for value in self.values:
            valid = (type(value) is str if self.type == "string" else
                     type(value) is int if self.type == "int" else type(value) in {int, float})
            if not valid or isinstance(value, (int, float)) and not math.isfinite(value):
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
    analysis: Literal["vspaero_sweep", "vspaero_stability", "comp_mass", "parasite_drag", "wave_drag", "blade_element", "geometry_check", "surface_intersection", "fea_mesh", "export_cad", "planar_slice", "projection", "degen_geom", "surface_patches", "degen_geom_mesh"]
    mode_id: Identifier | None = None
    conditions: AlphaSweep | None = Field(default=None, description="Omit to use the frozen model’s native alpha grid.")
    settings: dict[str, float] | None = Field(default=None, max_length=32)
    mass: CompMassOptions | None = None
    fea_structure_id: Identifier | None = None
    inputs: dict[str, NativeInput] = Field(default_factory=dict, max_length=64)
    export_format: Literal["iges", "stl", "obj", "degen_geom", "svg", "dxf", "cart3d", "gmsh", "plot3d", "selig_airfoil", "iges_stitch", "bem"] | None = None
    prop_id: Identifier | None = Field(
        default=None,
        description="Native PROP geometry ID written by export_cad with export_format='bem'.",
    )
    set: int | None = Field(default=None, ge=0, le=999)
    flight_grid: FlightGrid | None = None
    stability_mode: Literal["6dof", "pitch", "adjoint", "roll_rate", "pitch_rate", "yaw_rate"] = "6dof"

    @model_validator(mode="after")
    def manual_reference_dimensions(self):
        if self.inputs and self.analysis in {'vspaero_sweep', 'vspaero_stability'}:
            merged = dict(self.settings or {})
            leftover = {}
            alpha_vals: dict[str, float] = {}
            for key, spec in self.inputs.items():
                if spec.type in ('int', 'double') and len(spec.values) == 1:
                    val = float(spec.values[0])
                    if key in ('AlphaStart', 'AlphaEnd', 'AlphaNpts'):
                        alpha_vals[key] = val
                    elif key in ('MachEnd', 'MachNpts', 'ReCrefEnd', 'ReCrefNpts', 'BetaEnd', 'BetaNpts'):
                        if key.endswith('Npts') and int(val) != 1:
                            leftover[key] = spec
                    elif key not in merged:
                        merged[key] = val
                else:
                    leftover[key] = spec
            if alpha_vals and self.conditions is None and 'AlphaStart' in alpha_vals:
                a0 = alpha_vals['AlphaStart']
                a1 = alpha_vals.get('AlphaEnd', a0)
                an = int(alpha_vals.get('AlphaNpts', 1))
                self.conditions = AlphaSweep(alpha_start_deg=a0, alpha_end_deg=a1, alpha_points=an)
            if leftover:
                raise ValueError(
                    'VSPAERO sweep/stability uses options.settings (numeric map), options.conditions, and '
                    'options.flight_grid instead of options.inputs: ' + ', '.join(sorted(leftover))
                )
            self.settings = merged or self.settings
            self.inputs = {}
        if self.mode_id and self.analysis not in {"vspaero_sweep", "vspaero_stability", "comp_mass", "parasite_drag", "wave_drag", "planar_slice", "degen_geom"}:
            raise ValueError("This analysis does not expose native Mode selection")
        if self.settings and self.analysis in {'vspaero_sweep', 'vspaero_stability'}:
            limits = {'WakeNumIter': (3,255), 'NumWakeNodes': (1,1_000_000),
                'MachStart': (0,5), 'BetaStart': (-180,180), 'ReCref': (1,1e12),
                'Vinf': (0,1e6), 'Rho': (1e-12,1e3), 'RefFlag': (0,1),
                'GeomSet': (-1,999), 'ThinGeomSet': (-1,999),
                'Sref': (1e-12,1e12), 'bref': (1e-12,1e6), 'cref': (1e-12,1e6)}
            integers = {'WakeNumIter','NumWakeNodes','RefFlag','GeomSet','ThinGeomSet'}
            for key, value in self.settings.items():
                if not math.isfinite(value) or key == 'Stability':
                    raise ValueError('Use finite native settings and select stability_mode explicitly')
                if key == 'WakeNumIter' and value > 64:
                    raise ValueError('WakeNumIter above 64 is not permitted for bounded WASM VSPAERO sweeps; use 16..32 (24 for trim).')
                if key in limits and (not limits[key][0] <= value <= limits[key][1] or key in integers and not value.is_integer()):
                    raise ValueError(f'Outside native VSPAERO limits: {key}')
        if self.settings and self.analysis not in {'vspaero_sweep', 'vspaero_stability', 'parasite_drag'}:
            raise ValueError(f'{self.analysis} does not accept options.settings; use typed options.inputs')
        if self.analysis == 'export_cad' and self.export_format == 'bem' and not self.prop_id:
            raise ValueError('BEM export requires options.prop_id (one native propeller geometry ID)')
        if self.settings and self.analysis == 'parasite_drag':
            known = {'GeomSet', 'UseModeFlag', 'LamCfEqnChoice', 'TurbCfEqnChoice',
                     'LengthUnit', 'VelocityUnit', 'TempUnit', 'AltLengthUnit', 'PresUnit',
                     'ExportSubCompFlag', 'FreestreamPropChoice', 'Vinf', 'Altitude',
                     'DeltaTemp', 'Temperature', 'Pressure', 'Density', 'DynaVisc',
                     'SpecificHeatRatio', 'KineVisc', 'Mach', 'Re_L', 'RefFlag', 'Sref', 'RecomputeGeom'}
            if unknown := set(self.settings) - known:
                raise ValueError(
                    'Unknown ParasiteDrag settings: ' + ', '.join(sorted(unknown))
                    + '. Allowed keys include LengthUnit (2=m), VelocityUnit (1=m/s), AltLengthUnit (2=m), '
                    + 'Vinf, Altitude, Density, Mach, Sref, RefFlag, GeomSet.'
                )
        if self.settings and any(key in self.settings for key in ("Sref", "bref", "cref")):
            ref_flag = self.settings.get("RefFlag")
            if ref_flag is None:
                self.settings["RefFlag"] = 0
            elif ref_flag != 0:
                raise ValueError("Explicit Sref/bref/cref require RefFlag=0; omit RefFlag to select manual reference mode automatically")
        return self


ANALYSES = tuple(get_args(NativeOptions.model_fields["analysis"].annotation))
_VSPAERO_ANALYSES = {"vspaero_sweep", "vspaero_stability"}


class AnalyzeInput(Strict):
    snapshot_ref: Identifier
    options: NativeOptions | None = None
    polar_path: str | None = Field(default=None, max_length=1024)
    analyses: list[str] | None = Field(default=None, min_length=1, max_length=4)

    @model_validator(mode="before")
    @classmethod
    def route_shared_sweep_settings(cls, value):
        if not isinstance(value, dict):
            return value
        options, analyses = value.get("options"), value.get("analyses")
        if (
            isinstance(options, dict) and options.get("analysis") == "comp_mass" and options.get("settings")
            and isinstance(analyses, list) and all(isinstance(name, str) for name in analyses)
            and "comp_mass" in analyses and set(analyses) <= _VSPAERO_ANALYSES | {"comp_mass"}
        ):
            preferred = next((name for name in analyses if name in _VSPAERO_ANALYSES), None)
            if preferred:
                return {**value, "options": {**options, "analysis": preferred}}
        return value

    @model_validator(mode="after")
    def known_analyses(self):
        if self.polar_path is not None:
            if self.options is not None or self.analyses is not None or not self.polar_path.endswith('.polar'):
                raise ValueError('Provide polar_path alone with a frozen snapshot_ref for FLTK import')
            return self
        if self.options is None:
            raise ValueError('Provide native options or a workspace polar_path')
        grid = self.options.flight_grid
        if self.options.analysis == 'vspaero_stability' and grid and any(len(axis or [0]) > 1 for axis in (grid.beta_deg, grid.mach, grid.reynolds)):
            raise ValueError('Stability modes require scalar Beta/Mach/Reynolds; use vspaero_sweep for native Cartesian flow grids')
        if grid:
            for name, values, minimum, maximum in [('beta_deg', grid.beta_deg, -90, 90), ('mach', grid.mach, 0, 5), ('reynolds', grid.reynolds, 1, 1e12)]:
                if not values:
                    continue
                step = (values[-1] - values[0]) / (len(values) - 1) if len(values) > 1 else 0
                if any(not math.isfinite(v) or v < minimum or v > maximum for v in values) or len(values) > 1 and (step <= 0 or any(abs(v - values[0] - i * step) > 1e-9 for i, v in enumerate(values))):
                    raise ValueError(f'{name} must be finite, bounded and uniformly increasing')
            count = math.prod(len(values or [0]) for values in [grid.beta_deg, grid.mach, grid.reynolds]) * (len(grid.control.deflection_deg) if grid.control else 1) * (self.options.conditions.alpha_points if self.options.conditions else 1)
            if count > 41:
                raise ValueError('Flight grid exceeds 41 cases')
        if self.options.stability_mode not in {'6dof', 'pitch'}:
            if self.options.analysis != 'vspaero_stability' or (self.options.conditions and self.options.conditions.alpha_points != 1) or grid and any(len(values or [0]) > 1 for values in [grid.beta_deg, grid.mach, grid.reynolds]):
                raise ValueError('Specialized stability modes require one native flight case')
        if self.options.stability_mode == 'pitch' and self.options.analysis != 'vspaero_stability':
            raise ValueError('Pitch aerodynamic-center mode requires vspaero_stability')

        requested = self.analyses or [self.options.analysis]
        if (
            "vspaero_stability" in requested
            and "vspaero_sweep" not in requested
            and self.options.conditions is not None
            and self.options.conditions.alpha_points > 5
        ):
            raise ValueError(
                "vspaero_stability accepts at most 5 alpha points in one call. "
                "Use vspaero_sweep when broader alpha coverage is required."
            )
        if "comp_mass" in requested and self.options.mass is None:
            raise ValueError(
                "comp_mass requires options.mass with length_unit, mass_mode and "
                "stored_mass_unit for stored masses, or densities_kg_m3 keyed by every geometry ID for effective_solid"
            )
        if self.analyses is None:
            return self
        if len(set(self.analyses)) != len(self.analyses):
            raise ValueError("analyses must not repeat an analysis")
        unknown = [name for name in self.analyses if name not in ANALYSES]
        if unknown:
            raise ValueError("Unknown analyses: " + ", ".join(unknown))
        return self

    def resolved(self) -> list[NativeOptions]:
        if self.analyses is None:
            return [self.options]
        resolved = []
        for name in self.analyses:
            options = self.options.model_copy(update={"analysis": name})
            if name == "comp_mass" and self.options.analysis in _VSPAERO_ANALYSES:
                options.settings = None
            if (
                name == "vspaero_stability"
                and "vspaero_sweep" in self.analyses
                and options.conditions is not None
            ):
                options = options.model_copy(update={
                    "conditions": AlphaSweep(
                        alpha_start_deg=0.0,
                        alpha_end_deg=0.0,
                        alpha_points=1,
                    )
                })
            resolved.append(options)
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
    """Bind explicit thin-only intent while preserving inherited and explicit mixed sets."""
    if options.analysis != "blade_element":
        return options
    inputs = dict(options.inputs)
    prop = inputs.get("PropID")
    if prop is None and options.prop_id:
        prop = inputs["PropID"] = NativeInput(type="string", values=[options.prop_id])
    if prop is None or prop.type != "string" or len(prop.values) != 1 or not isinstance(prop.values[0], str) or not prop.values[0]:
        raise ValueError(
            "blade_element requires inputs.PropID={type:'string',values:[native geometry ID]}. "
            "The tool supplies ExportBEMFlag=1 and a /work output path."
        )
    if options.prop_id and prop.values[0] != options.prop_id:
        raise ValueError("prop_id and inputs.PropID must identify the same native propeller")
    file_input = inputs.get("BEMFileName")
    if file_input is None:
        inputs["BEMFileName"] = NativeInput(type="string", values=["/work/blade_element.bem"])
    elif file_input.type != "string" or len(file_input.values) != 1:
        raise ValueError("blade_element BEMFileName must contain one string path")
    inputs["ExportBEMFlag"] = NativeInput(type="int", values=[1])
    return options.model_copy(update={"inputs": inputs})
