"""Isolated Python produces a candidate, never edits the bound page model."""
from __future__ import annotations

from typing import Any

from pydantic import Field

from app.agent3.engineering_tools import Identifier, Strict, _descriptor, _result
from .limits import _CANDIDATE_TYPE, _Name
from .receipt_schemas import CatalogGeometry


class PythonInput(Strict):
    snapshot_ref: Identifier
    code: str = Field(min_length=1, max_length=64_000)
    label: _Name | None = None


class PythonReceipt(Strict):
    solver_launches: int | None = Field(default=None, ge=0, le=40)
    snapshot_sha256: str
    snapshot_base64: str | None = None
    snapshot_size: int | None = Field(default=None, ge=1)
    geometry_count: int = Field(ge=0, le=4096)
    geometry_types: list[str]
    geometries: list[CatalogGeometry] = Field(max_length=4096)
    stdout: str = Field(max_length=80_000)
    value: str = Field(max_length=80_000)
    profile: dict | None = None
    model_summary: dict[str, Any] | None = None
    summary_error: str | None = Field(default=None, max_length=4000)


def execute(tools, args: PythonInput, *, api: str = "python"):
    source = tools.project_snapshot(args.snapshot_ref)
    receipt = tools.browser(api, {
        **tools.payload(source), "code": args.code,
        "model_name": tools.snapshot_label(source),
    }, PythonReceipt)
    if receipt.geometry_count != len(receipt.geometries):
        from .validation import _invalid_host
        raise _invalid_host()
    data = tools._snapshot_bytes(receipt)
    metadata = {
        "base_ref": source.metadata.get("base_ref", source.id),
        "base_revision": source.metadata.get("base_revision", 0),
        "model_ref": source.metadata.get("model_ref", "blank"),
        "derived_from": source.id,
        "label": args.label or "Python candidate",
        "geometry_count": receipt.geometry_count,
        "geometries": [item.model_dump() for item in receipt.geometries],
        "source": "isolated_python",
        "code": args.code,
    }
    candidate = tools.save(_CANDIDATE_TYPE, data, metadata, source.id)
    return _result("Executed Python on an isolated native model and saved its candidate", {
        "candidate_ref": candidate.id, "snapshot_sha256": candidate.content_hash,
        "geometry_count": receipt.geometry_count, "geometries": metadata["geometries"],
        "stdout": receipt.stdout, "value": receipt.value, "profile": receipt.profile,
        "solver_launches": receipt.solver_launches,
        "model_summary": receipt.model_summary,
        "summary_error": receipt.summary_error,
        "artifact": _descriptor(candidate), "analysis_status": "not_run",
        "runtime_scope": "Fresh native snapshot and Python globals; imported modules persist within this Agent run.",
    }, effect="committed")
