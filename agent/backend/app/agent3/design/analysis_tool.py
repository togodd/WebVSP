"""Hash-bound native analysis receipts and binary exports for frozen models."""
from __future__ import annotations

import json
import hashlib
import math
import re
import struct
from typing import Any, Literal, get_args
from pydantic import Field, model_validator
from app.agent3.convergence import acceptable_convergence, convergence_summary
from app.agent3.engineering_tools import Identifier, Strict, _descriptor, _result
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
    control: ControlGrid | None = None


class NativeOptions(Strict):
    analysis: Literal["vspaero_sweep", "vspaero_stability", "comp_mass", "parasite_drag", "wave_drag", "blade_element", "geometry_check", "surface_intersection", "fea_mesh", "export_cad"]
    conditions: AlphaSweep | None = None
    settings: dict[str, float] | None = Field(default=None, max_length=32)
    mass: CompMassOptions | None = None
    fea_structure_id: Identifier | None = None
    inputs: dict[str, NativeInput] = Field(default_factory=dict, max_length=64)
    export_format: Literal["iges", "stl", "obj", "degen_geom"] | None = None
    set: int | None = Field(default=None, ge=0, le=999)
    flight_grid: FlightGrid | None = None

    @model_validator(mode="after")
    def manual_reference_dimensions(self):
        if self.settings and self.analysis not in {'vspaero_sweep', 'vspaero_stability', 'parasite_drag'}:
            raise ValueError(f'{self.analysis} does not accept options.settings; use typed options.inputs')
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
        if (
            self.settings
            and self.settings.get("GeomSet") is not None
            and self.settings.get("GeomSet") == self.settings.get("ThinGeomSet")
            and self.settings.get("ThinGeomSet") >= 0
        ):
            # A named lift set represents the thin surface set in VLM. Thick and
            # thin sets must differ, so selecting VLM is the unambiguous repair.
            self.settings["GeomSet"] = -1
        return self


ANALYSES = tuple(get_args(NativeOptions.model_fields["analysis"].annotation))


class AnalyzeInput(Strict):
    snapshot_ref: Identifier
    options: NativeOptions
    analyses: list[str] | None = Field(default=None, min_length=1, max_length=4)

    @model_validator(mode="after")
    def known_analyses(self):
        requested = self.analyses or [self.options.analysis]
        aerodynamic = {"vspaero_sweep", "vspaero_stability"}
        if aerodynamic.intersection(requested) and self.options.conditions is None:
            if "vspaero_sweep" not in requested:
                self.options = self.options.model_copy(update={
                    "conditions": AlphaSweep(
                        alpha_start_deg=0.0,
                        alpha_end_deg=0.0,
                        alpha_points=1,
                    )
                })
            else:
                raise ValueError(
                    "vspaero_sweep requires options.conditions; "
                    "vspaero_stability defaults to alpha=0 when requested alone"
                )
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
    """Apply the root-producing native BladeElement export contract."""
    if options.analysis != "blade_element":
        return options
    inputs = dict(options.inputs)
    prop = inputs.get("PropID")
    if prop is None or prop.type != "string" or len(prop.values) != 1 or not isinstance(prop.values[0], str) or not prop.values[0]:
        raise ValueError(
            "blade_element requires inputs.PropID={type:'string',values:[native geometry ID]}. "
            "The tool supplies ExportBEMFlag=1 and a /work output path."
        )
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


def _convergence_hint(analysis: str, data: dict[str, Any], reference: dict[str, Any]) -> dict[str, Any] | None:
    """Turn failed native convergence into bounded, actionable diagnostics."""
    residuals: list[float | None] = []
    failed_cases = negative_drag_cases = 0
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
            sum(not acceptable_convergence(value) for value in residuals),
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
        failed_cases = sum(
            not isinstance(row, dict)
            or bool(row.get("invalid"))
            or not acceptable_convergence(row.get("log10_max_residual"))
            or isinstance(row.get("cd"), (int, float)) and row["cd"] < 0
            for row in cases
        )
    else:
        return None

    numeric = [value for value in residuals if isinstance(value, (int, float)) and math.isfinite(value)]
    missing = len(numeric) != len(residuals)
    max_residual = max(numeric) if numeric else None
    unconverged = missing or not residuals or not acceptable_convergence(max_residual)
    if not unconverged and failed_cases == 0:
        return None

    sweep_inputs = data.get("sweep_inputs") or {}
    merged = {**reference, **sweep_inputs}
    geom_set = merged.get("GeomSet")
    wake = merged.get("WakeNumIter")
    actions = []
    if isinstance(geom_set, (int, float)) and geom_set >= 0:
        actions.append(
            "Use VLM for uncut lifting surfaces: configure_vspaero(mode='vlm') "
            "(separate wing-only thin set, thick bodies excluded), or explicitly set "
            "GeomSet=-1 and ThinGeomSet=<wing_set>, then freeze and rerun."
        )
    if isinstance(wake, (int, float)) and wake < 15:
        actions.append(
            "Increase WakeNumIter to 20-32 and NumWakeNodes to 16 while keeping other flow settings equal."
        )
    if negative_drag_cases:
        actions.append(
            "Do not use negative-drag evidence; inspect geometry-set selection and intersections before rerunning."
        )
    if not actions:
        actions.append("Rerun this exact snapshot with higher wake iterations and verify the native setup/readback.")
    return {
        "status": "invalid_nonphysical" if negative_drag_cases else "unconverged",
        "max_log10_residual": max_residual,
        "failed_cases": failed_cases,
        "negative_drag_cases": negative_drag_cases,
        "actions": actions,
        "evidence_scope": "Diagnostic suggestions only; the returned coefficients remain unusable until a converged rerun.",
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
                "CL_alpha": value("CL_Alpha"), "CMy_alpha": value("CMy_Alpha"),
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
                    if not r.get("invalid") and acceptable_convergence(r.get("log10_max_residual"))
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
    cache_key = hashlib.sha256(json.dumps({'snapshot':source.content_hash,'build':build,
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
                **cached, 'evidence': descriptor, 'products': products, 'solver_launches': 0, 'cache_hit': True,
                'digest': analysis_digest({**cached, 'evidence': descriptor}, products),
            }
            return 'Reused the identical frozen-model native analysis', payload, 'no_change'
    receipt = tools.browser("native_analysis", {
        **tools.payload(source), "model_name": tools.snapshot_label(source),
        "options": options.model_dump(exclude_none=True),
    }, NativeReceipt)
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
        verification = _verify_export_product(product.name, data) if receipt.analysis == "export_cad" else None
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
    guidance = (
        "Accepted concept evidence. Do not rerun this analysis solely for wake tuning; "
        "label its convergence grade and continue."
        if isinstance(convergence, dict) and convergence.get("acceptable") is True
        else "Follow convergence_hint before using coefficients; do not infer convergence from solver exit."
        if convergence is not None
        else (
            "Exported native CAD products are verified non-empty with SHA-256 and geometry counts in products[].verification; "
            "do not re-export or parse them in vsp_python."
            if receipt.analysis == "export_cad" and products
            else "This analysis has no aerodynamic convergence grade."
        )
    )
    return 'Completed native analysis on the frozen model', {
        **evidence, "digest": digest, "convergence": convergence, "next_action": guidance,
        "evidence": evidence_descriptor, "products": products,
    }, 'committed'


_REUSE_SETTING_KEYS = {
    "Sref", "bref", "cref", "Xcg", "Ycg", "Zcg", "Vinf", "Rho",
    "MachStart", "BetaStart", "ReCref", "RefFlag", "GeomSet", "ThinGeomSet",
}
_REUSE_GRID_KEYS = {"AlphaStart", "AlphaEnd", "AlphaNpts"}


def _accepted_prior_analysis(tools, source, options: NativeOptions):
    """Reuse accepted evidence instead of relaunching solely for wake tuning."""
    runtime = getattr(tools, "runtime", None)
    thread_id = getattr(runtime, "_thread_id", None)
    run_id = getattr(runtime, "_run_id", None)
    if not thread_id or not run_id:
        return None
    conditions = options.conditions.model_dump() if options.conditions else {}
    requested = {
        "AlphaStart": conditions.get("alpha_start_deg"),
        "AlphaEnd": conditions.get("alpha_end_deg"),
        "AlphaNpts": conditions.get("alpha_points"),
        **(options.settings or {}),
    }
    for event in reversed(runtime.store.run_tool_results(thread_id, run_id, "vsp_analyze")):
        payload = event.payload
        if payload.get("ok") is not True:
            continue
        data = payload.get("data") or {}
        entries = data.get("batch") if isinstance(data.get("batch"), list) else [data]
        for entry in entries:
            if not isinstance(entry, dict) or entry.get("analysis") != options.analysis:
                continue
            digest = entry.get("digest") or {}
            reference = digest.get("reference") or {}
            if digest.get("snapshot_sha256") != source.content_hash:
                continue
            convergence = (digest.get("convergence") or {}).get("acceptable")
            if convergence is not True:
                continue
            compatible = True
            for key in _REUSE_SETTING_KEYS | _REUSE_GRID_KEYS:
                if key not in requested or requested[key] is None:
                    continue
                previous = reference.get(key)
                if not isinstance(previous, (int, float)):
                    compatible = False
                    break
                if abs(float(requested[key]) - float(previous)) > 1e-8 * max(1.0, abs(previous)):
                    compatible = False
                    break
            if compatible:
                return entry
    return None


def execute(tools, args: AnalyzeInput):
    source = tools.project_snapshot(args.snapshot_ref)
    options_list = args.resolved()
    if len(options_list) == 1:
        prior = _accepted_prior_analysis(tools, source, options_list[0])
        if prior is not None:
            return _result(
                'Reused an accepted analysis from this run; no solver was relaunched',
                {
                    'analysis': options_list[0].analysis,
                    'snapshot_sha256': source.content_hash,
                    'digest': prior.get('digest'),
                    'evidence': prior.get('evidence'),
                    'products': prior.get('products', []),
                    'solver_launches': 0,
                    'reused': True,
                    'reuse_reason': 'same frozen model, analysis, reference and flow conditions',
                },
                effect='no_change',
            )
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

