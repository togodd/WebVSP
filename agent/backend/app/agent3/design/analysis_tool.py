"""Hash-bound native analysis receipts and binary exports for frozen models."""
from __future__ import annotations

import json
from typing import Any, Literal
from pydantic import Field, model_validator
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


class AnalyzeInput(Strict):
    snapshot_ref: Identifier
    options: NativeOptions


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


def execute(tools, args: AnalyzeInput):
    from .validation import _invalid_host
    from .receipt_schemas import SolverBuild
    source = tools.project_snapshot(args.snapshot_ref)
    build = (tools.browser("solver_build", {}, SolverBuild).solver_build
             if args.options.analysis in {"vspaero_sweep", "vspaero_stability"} else None)
    receipt = tools.browser("native_analysis", {
        **tools.payload(source), "model_name": tools.snapshot_label(source),
        "options": args.options.model_dump(exclude_none=True),
    }, NativeReceipt)
    if receipt.snapshot_sha256 != source.content_hash or receipt.analysis != args.options.analysis:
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
        item = tools.save("native_analysis_product", data, {
            "name": product.name, "analysis": receipt.analysis,
            "source_ref": source.id, "snapshot_sha256": source.content_hash,
        }, source.id)
        products.append({**_descriptor(item), "name": product.name})
    artifact = tools.save("native_analysis_json", evidence_bytes, {
        "source_ref": source.id, "snapshot_sha256": source.content_hash, "analysis": receipt.analysis,
    }, source.id)
    return _result("Completed native analysis on the frozen model", {
        **evidence, "evidence": _descriptor(artifact), "products": products,
    }, effect="committed")
