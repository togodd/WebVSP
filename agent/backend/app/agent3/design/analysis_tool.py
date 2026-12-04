"""Hash-bound native analysis receipts and binary exports for frozen models."""
from __future__ import annotations

import json
import hashlib
import math
import re
import struct
from typing import Any, Literal, get_args
from pydantic import Field, model_validator
from app.agent3.convergence import standard_convergence, convergence_summary
from app.agent3.engineering_tools import Identifier, Strict, _descriptor, _result
from app.agent3.engineering.contracts import AlphaSweep, ScopeError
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
                raise ValueError('Unknown ParasiteDrag settings: ' + ', '.join(sorted(unknown)))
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
    options: NativeOptions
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


def _one(value):
    if isinstance(value, list) and len(value) == 1:
        return value[0]
    return value


def _compact_scalar(value):
    value = _one(value)
    if isinstance(value, float) and not math.isfinite(value):
        return None
    if isinstance(value, (int, float, str, bool)) or value is None:
        return value
    return None


def _convergence(rows):
    return convergence_summary(
        row.get("max_log10_residual") if isinstance(row, dict) else None
        for row in (rows or [])
    )


def _reference(data):
    sweep = data.get("sweep_inputs") or {}
    keys = ("AlphaStart", "AlphaEnd", "AlphaNpts", "BetaStart", "BetaEnd", "BetaNpts",
            "MachStart", "MachEnd", "MachNpts", "ReCref", "ReCrefEnd", "ReCrefNpts",
            "Sref", "bref", "cref", "Xcg", "Ycg", "Zcg", "Vinf", "Rho",
            "WakeNumIter", "RefFlag", "GeomSet", "ThinGeomSet")
    compact = {key: sweep[key] for key in keys if key in sweep}
    if compact:
        return compact
    return data.get("reference")


_THIN_SWEEP_REPAIR = (
    "For thin-only VLM, use GeomSet=-1, ThinGeomSet=<lifting-only set>, RefFlag=0 and positive Sref, bref and cref. "
    "Exclude thick fuselage/body, verify set membership and references, and do not repeat identical inputs."
)


def _convergence_hint(analysis: str, data: dict[str, Any], reference: dict[str, Any]) -> dict[str, Any] | None:
    """Turn failed native convergence into bounded, actionable diagnostics."""
    residuals: list[float | None] = []
    failed_cases = negative_drag_cases = nonfinite_cases = 0
    if analysis == "vspaero_stability":
        histories = data.get("convergence") or []
        residuals = [row.get("max_log10_residual") if isinstance(row, dict) else None
                     for row in histories]
        for case in data.get("stability") or []:
            fields = case.get("fields") if isinstance(case, dict) else None
            values = (fields or {}).get("CD_Total")
            if isinstance(values, list) and values and isinstance(values[0], (int, float)) and values[0] < 0:
                negative_drag_cases += 1
        failed_cases = max(
            sum(not standard_convergence(value) for value in residuals),
            negative_drag_cases,
        )
    elif analysis == "vspaero_sweep":
        cases = data.get("cases") or []
        residuals = [row.get("log10_max_residual") if isinstance(row, dict) else None
                     for row in cases]
        negative_drag_cases = sum(
            isinstance(row, dict) and isinstance(row.get("cd"), (int, float)) and row["cd"] < 0
            for row in cases
        )
        nonfinite_cases = sum(
            isinstance(row, dict) and isinstance(row.get("invalid"), str)
            and "non-finite" in row["invalid"].lower()
            for row in cases
        )
        failed_cases = sum(
            not isinstance(row, dict)
            or bool(row.get("invalid"))
            or not standard_convergence(row.get("log10_max_residual"))
            or isinstance(row.get("cd"), (int, float)) and row["cd"] < 0
            for row in cases
        )
    else:
        return None

    numeric = [value for value in residuals if isinstance(value, (int, float)) and math.isfinite(value)]
    missing = len(numeric) != len(residuals)
    max_residual = max(numeric) if numeric else None
    unconverged = missing or not residuals or not standard_convergence(max_residual)
    if not unconverged and failed_cases == 0:
        return None

    sweep_inputs = data.get("sweep_inputs") or {}
    merged = {**reference, **sweep_inputs}
    geom_set = merged.get("GeomSet")
    ref_flag = merged.get("RefFlag", merged.get("ref_flag"))
    sref = merged.get("Sref", merged.get("sref"))
    wake = merged.get("WakeNumIter")
    actions = []
    if nonfinite_cases and (
        geom_set != -1 or ref_flag not in (None, 0) or not isinstance(sref, (int, float))
        or not math.isfinite(sref) or sref <= 0
    ):
        actions.append('VSPAERO returned non-finite coefficients. ' + _THIN_SWEEP_REPAIR)
    elif isinstance(geom_set, (int, float)) and geom_set >= 0:
        actions.append(
            "Use VLM for uncut lifting surfaces: configure_vspaero(mode='vlm') "
            "(separate wing-only thin set, thick bodies excluded), or explicitly set "
            "GeomSet=-1 and ThinGeomSet=<wing_set>, then freeze and rerun."
        )
    if isinstance(wake, (int, float)) and wake < 15:
        actions.append(
            "If wake settings may change, try WakeNumIter 20-32 and NumWakeNodes 16 with the same flow settings."
        )
    if negative_drag_cases:
        actions.append(
            "Do not use negative-drag evidence; inspect geometry-set selection and intersections before rerunning."
        )
    if not actions:
        actions.append("Rerun with more wake iterations only if the task permits changing settings and requires stronger convergence.")
    return {
        "status": "invalid_nonphysical" if negative_drag_cases else "unconverged",
        "max_log10_residual": max_residual,
        "failed_cases": failed_cases,
        "negative_drag_cases": negative_drag_cases,
        "nonfinite_cases": nonfinite_cases,
        "actions": actions,
        "evidence_scope": "Standard convergence requires all native residuals at or below -2. If the task accepts exploration, apply its residual threshold and disclose the grade without changing required settings.",
    }


def analysis_digest(evidence: dict[str, Any], products: list[dict[str, Any]]) -> dict[str, Any]:
    """A stable, <4 KiB engineering view; the full receipt stays in the artifact."""
    data = evidence.get("data") or {}
    digest: dict[str, Any] = {
        "analysis": evidence.get("analysis"),
        "native_analysis": evidence.get("native_analysis"),
        "snapshot_sha256": evidence.get("snapshot_sha256"),
        "solver_launches": evidence.get("solver_launches"),
        "reference": _reference(data),
        "warnings": [str(item)[:240] for item in (evidence.get("warnings") or [])[:8]],
        "products": [
            {
                "name": str(item.get("name", ""))[:128],
                "artifact_ref": item.get("artifact_ref"),
                **({"size_bytes": item["size_bytes"]} if "size_bytes" in item else {}),
                **({"sha256": item["sha256"]} if "sha256" in item else {}),
                **({"verification": item["verification"]} if "verification" in item else {}),
            }
            for item in products[:6]
        ],
        "artifact_ref": (evidence.get("evidence") or {}).get("artifact_ref"),
    }
    analysis = evidence.get("analysis")
    if analysis in {"vspaero_sweep", "vspaero_stability"}:
        digest["configuration"] = data.get("configuration")
        sweep = (evidence.get("effective_inputs") or {}).get("sweep") or {}
        digest["effective_setup"] = {key: sweep[key] for key in (
            "GeomSet", "ThinGeomSet", "RefFlag", "Sref", "bref", "cref", "Xcg", "Ycg", "Zcg",
            "AlphaStart", "AlphaEnd", "AlphaNpts", "MachStart", "BetaStart", "ReCref", "Vinf", "Rho",
        ) if key in sweep}
    reference = digest["reference"]
    hint = _convergence_hint(analysis, data, reference if isinstance(reference, dict) else {})
    if hint:
        digest["convergence_hint"] = hint
    if analysis == "vspaero_stability":
        rows = []
        for item in (data.get("stability") or [])[:12]:
            fields = item.get("fields") or {}
            def value(key):
                return _compact_scalar(fields.get(key))
            rows.append({
                "alpha_deg": value("FC_AoA_"), "beta_deg": value("FC_Beta_"),
                "CL": value("CL_Total"), "CD": value("CD_Total"), "CMy": value("CMy_Total"),
                "CL_alpha": value("CL_Alpha"), "CMy_alpha": value("CMy_Alpha"), "CMm_alpha": value("CMm_Alpha"),
                "X_np": value("X_np"), "SM": value("SM"),
                "Cl_beta": value("CMl_Beta"), "Cn_beta": value("CMn_Beta"),
                "Cmq": value("CMm_q"), "Cnr": value("CMn_r"),
            })
        digest["rows"] = rows
        digest["row_count"] = len(data.get("stability") or [])
        digest["convergence"] = _convergence(data.get("convergence"))
        digest["solver"] = {key: data["solver"].get(key) for key in ("exitCode", "version", "args") if isinstance(data.get("solver"), dict) and key in data["solver"]}
    elif analysis == "vspaero_sweep":
        cases = []
        for item in (data.get("cases") or [])[:16]:
            cases.append({key: item.get(key) for key in (
                "alpha_deg", "beta_deg", "mach", "reynolds", "cl", "cd", "cdi", "cdi_wake",
                "cmy", "cmz", "ld", "log10_max_residual", "converged") if key in item})
        digest["cases"] = cases
        digest["case_count"] = len(data.get("cases") or [])
        digest["convergence"] = _convergence(
            [{"max_log10_residual": row.get("log10_max_residual")}
             for row in (data.get("cases") or [])]
        )
        eligible = [r for r in data.get("cases", [])
                    if not r.get("invalid") and standard_convergence(r.get("log10_max_residual"))
                    and isinstance(r.get("ld"), (int, float))]
        digest["max_ld_case"] = max(eligible, key=lambda r:r['ld']) if eligible else None
        sections = []
        for item in (data.get("spanwise_loads") or [])[:8]:
            fields = item.get("fields") or {}
            cl = [value for value in (fields.get("cl") or []) if isinstance(value, (int, float))]
            sections.append({"id": item.get("id"), "points": len(fields.get("cl") or []),
                             "cl_min": min(cl) if cl else None, "cl_max": max(cl) if cl else None})
        digest["spanwise"] = {"section_count": len(data.get("spanwise_loads") or []), "sections": sections}
        digest["solver"] = {key: data["solver"].get(key) for key in ("exitCode", "version", "args") if isinstance(data.get("solver"), dict) and key in data["solver"]}
    elif analysis == "comp_mass":
        digest["totals"] = data.get("totals")
        digest["mass_properties"] = data.get("mass_properties")
        digest["wetted_reference_ratio"] = data.get("wetted_reference_ratio")
        digest["components"] = [
            {key: item.get(key) for key in ("name", "type", "wet_area", "theoretical_area", "volume", "mass") if key in item}
            for item in (data.get("components") or [])[:12]
        ]
        digest["component_count"] = len(data.get("components") or [])
    else:
        objects = (evidence.get('results') or {}).get('objects') or []
        digest['native_fields'] = []
        for obj in objects[:4]:
            fields = {field['name']:_compact_scalar(field.get('value')) for field in obj.get('fields',[])
                      if _compact_scalar(field.get('value')) is not None}
            digest['native_fields'].append({'name':obj.get('name'),'fields':dict(list(fields.items())[:20])})
        digest['effective_inputs'] = evidence.get('effective_inputs')
    # Preserve the full receipt in its artifact, while bounding every modality,
    # including large flight grids and native result trees.
    for key in ('rows','cases','components','native_fields','products','warnings'):
        while len(json.dumps(digest,ensure_ascii=False,default=str).encode()) > 3800 and len(digest.get(key,[])) > 1:
            digest[key].pop()
    if len(json.dumps(digest,ensure_ascii=False,default=str).encode()) > 4000:
        digest = {key:digest[key] for key in ('analysis','snapshot_sha256','artifact_ref','reference','warnings')}
        digest['details'] = 'Read the artifact JSON path for this large analysis; no solver rerun is needed.'
    return digest


def _verify_export_product(name: str, data: bytes) -> dict[str, Any]:
    """Inspect exported CAD bytes deterministically so callers get real non-empty proof."""
    ext = name.rsplit(".", 1)[-1].lower() if "." in name else ""
    size = len(data)
    if ext == "bem":
        header = dict(line.split(b":", 1) for line in data[:512].splitlines()[1:] if b":" in line)
        try:
            sections = int(header[b"Num_Sections"])
            blades = int(header[b"Num_Blade"])
            diameter = float(header[b"Diameter"])
            normal = [float(value) for value in header[b"Normal"].split(b",")]
        except (KeyError, ValueError):
            return {"format": "bem", "valid_header": False, "size_bytes": size}
        valid = (
            data.startswith((b"...BEM Propeller...\n", b"...BEM Propeller...\r\n"))
            and sections >= 2 and blades >= 1 and math.isfinite(diameter) and diameter > 0
            and len(normal) == 3 and all(math.isfinite(value) for value in normal)
        )
        return {
            "format": "bem", "valid_header": valid, "size_bytes": size,
            **({"sections": sections, "blades": blades, "diameter": diameter, "normal": normal} if valid else {}),
        }
    if ext == "stl":
        head = data[:256].lstrip()
        if head.startswith(b"solid") and b"facet normal" in data[:8192]:
            triangles = len(re.findall(rb"\bfacet\s+normal\b", data))
            return {
                "format": "ascii_stl",
                "nonempty": size > 0 and triangles > 0,
                "triangle_count": triangles,
                "size_bytes": size,
            }
        if size >= 84:
            declared = struct.unpack("<I", data[80:84])[0]
            if 84 + declared * 50 == size:
                return {
                    "format": "binary_stl",
                    "nonempty": declared > 0,
                    "triangle_count": declared,
                    "size_bytes": size,
                }
        return {"format": "stl", "nonempty": size > 0, "size_bytes": size}
    if ext == "obj":
        vertices = len(re.findall(rb"(?m)^v\s+", data))
        faces = len(re.findall(rb"(?m)^f\s+", data))
        return {
            "format": "obj",
            "nonempty": size > 0 and (vertices > 0 or faces > 0),
            "vertex_count": vertices,
            "face_count": faces,
            "size_bytes": size,
        }
    return {"format": ext or "binary", "nonempty": size > 0, "size_bytes": size}


def _analyze_one(tools, source, options: NativeOptions):
    options = _normalize_native_options(options)
    from .validation import _invalid_host
    from .receipt_schemas import SolverBuild
    build = (tools.browser("solver_build", {}, SolverBuild).solver_build
             if options.analysis in {"vspaero_sweep", "vspaero_stability"} else None)
    cache_key = hashlib.sha256(json.dumps({'configuration_contract': 1, 'snapshot':source.content_hash,'build':build,
        'options':options.model_dump(mode='json')},sort_keys=True).encode()).hexdigest()
    if build is not None:
        for item in tools.state.database.list_artifacts(tools.project_id):
            if item.type != 'native_analysis_json' or item.metadata.get('cache_key') != cache_key:
                continue
            raw = tools.state.artifacts.read_bytes(item.content_hash)
            if len(raw) != item.size_bytes or hashlib.sha256(raw).hexdigest() != item.content_hash:
                continue
            cached = json.loads(raw)
            products = item.metadata.get('products', [])
            if any(tools.state.database.get_artifact(p['artifact_ref']) is None for p in products):
                continue
            descriptor = _descriptor(item)
            payload = {
                'analysis': cached['analysis'], 'snapshot_sha256': cached['snapshot_sha256'], 'solver_build': cached.get('solver_build'), 'evidence': descriptor, 'products': products, 'solver_launches': 0, 'cache_hit': True,
                'digest': analysis_digest({**cached, 'evidence': descriptor}, products),
            }
            payload['snapshot_label'] = tools.snapshot_label(source)
            return 'Reused the identical frozen-model native analysis', payload, 'no_change'
    try:
        receipt = tools.browser("native_analysis", {
            **tools.payload(source), "model_name": tools.snapshot_label(source),
            "options": options.model_dump(exclude_none=True),
        }, NativeReceipt)
    except ScopeError as error:
        if (options.analysis == 'vspaero_sweep' and error.effect == 'no_change'
                and 'vspaero' in str(error).lower() and 'non-finite' in str(error).lower()):
            error.next_action = 'The returned coefficients are unusable. ' + _THIN_SWEEP_REPAIR
        raise
    if receipt.snapshot_sha256 != source.content_hash or receipt.analysis != options.analysis:
        raise _invalid_host(detail="Native analysis did not bind to the requested frozen model")
    if sum(product.snapshot_size for product in receipt.products) > 32 * 1024 * 1024:
        raise _invalid_host(detail="Native products exceed the transport bound")
    if len({product.name for product in receipt.products}) != len(receipt.products):
        raise _invalid_host(detail="Native products have duplicate names")
    decoded = [(product, tools._snapshot_bytes(product)) for product in receipt.products]
    if any(len(data) != product.snapshot_size for product, data in decoded):
        raise _invalid_host(detail="Native product size differs")
    evidence = receipt.model_dump(exclude={"products"})
    if build is not None:
        evidence["solver_build"] = build
    try:
        evidence_bytes = json.dumps(evidence, allow_nan=False, ensure_ascii=False).encode()
    except (ValueError, TypeError) as error:
        raise _invalid_host(detail="Native analysis returned invalid JSON values") from error
    products = []
    for product, data in decoded:
        verification = (
            _verify_export_product(product.name, data)
            if receipt.analysis == "export_cad" or (receipt.analysis == "blade_element" and product.name.endswith(".bem"))
            else None
        )
        item = tools.save("native_analysis_product", data, {
            "name": product.name, "analysis": receipt.analysis,
            "source_ref": source.id, "snapshot_sha256": source.content_hash,
            **({"verification": verification} if verification is not None else {}),
        }, source.id)
        products.append({
            **_descriptor(item),
            "name": product.name,
            **({"verification": verification} if verification is not None else {}),
        })
    artifact = tools.save("native_analysis_json", evidence_bytes, {
        "source_ref": source.id, "snapshot_sha256": source.content_hash, "analysis": receipt.analysis,
        "cache_key": cache_key, "products": products,
    }, source.id)
    evidence_descriptor = _descriptor(artifact)
    digest = analysis_digest({**evidence, "evidence": evidence_descriptor}, products)
    convergence = digest.get("convergence")
    hint = digest.get("convergence_hint") or {}
    guidance = (
        'The returned coefficients are unusable. ' + _THIN_SWEEP_REPAIR
        if hint.get('nonfinite_cases')
        else "The standard residual gate passed. Check applicability and requested accuracy before using this evidence."
        if isinstance(convergence, dict) and convergence.get("standard_converged") is True
        else "Follow convergence_hint before using coefficients; do not infer convergence from solver exit."
        if convergence is not None
        else (
            "Exported native CAD products are verified non-empty with SHA-256 and geometry counts in products[].verification; "
            "do not re-export or parse them in vsp_python."
            if receipt.analysis == "export_cad" and products
            else "Use the BEM product receipt for bytes, hash and header. It describes geometry only. The file lives in the artifact, outside vsp_python."
            if receipt.analysis == "blade_element" and products
            else "This analysis has no aerodynamic convergence grade."
        )
    )
    return 'Completed native analysis on the frozen model', {
        "analysis": receipt.analysis, "snapshot_sha256": receipt.snapshot_sha256,
        "snapshot_label": tools.snapshot_label(source),
        "solver_launches": receipt.solver_launches, "solver_build": build,
        "digest": digest, "convergence": convergence, "next_action": guidance,
        "evidence": evidence_descriptor, "products": products,
    }, 'committed'


def execute(tools, args: AnalyzeInput):
    source = tools.project_snapshot(args.snapshot_ref)
    options_list = args.resolved()
    if args.analyses is None:
        summary, payload, effect = _analyze_one(tools, source, options_list[0])
        return _result(summary, payload, effect=effect)
    items = []
    committed = False
    launches = 0
    for options in options_list:
        summary, payload, effect = _analyze_one(tools, source, options)
        committed = committed or effect == 'committed'
        launches += payload.get('solver_launches') or 0
        items.append({
            'summary': summary, 'effect': effect, 'analysis': options.analysis,
            'digest': payload.get('digest'), 'evidence': payload.get('evidence'),
            'snapshot_sha256': payload['snapshot_sha256'], 'snapshot_label': payload['snapshot_label'],
            'products': payload.get('products', []),
            'convergence': (payload.get('digest') or {}).get('convergence'),
            'next_action': payload.get('next_action'),
            'solver_launches': payload.get('solver_launches'),
            **({'cache_hit': True} if payload.get('cache_hit') else {}),
        })
    return _result(
        'Completed a native analysis batch on one frozen model',
        {'batch': items, 'analysis_count': len(items), 'solver_launches': launches},
        effect='committed' if committed else 'no_change',
    )

