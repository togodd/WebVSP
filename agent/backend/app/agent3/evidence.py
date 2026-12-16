"""Read-only project evidence shared by the project API and reports."""

from __future__ import annotations

import hashlib
import json
import math
import re
from typing import Any

from app.agent3.convergence import standard_convergence


def _sweep(record: dict[str, Any]) -> dict[str, Any]:
    data = record.get("data") or {}
    return {
        "inputs": {"solver_build": record.get("solver_build")},
        "reference": data.get("reference"),
        "sweep_inputs": data.get("sweepInputs"),
        "solver": data.get("solver"),
        "source": record.get("source"),
        "cases": [
            {
                **row,
                "alpha": row.get("alpha_deg"),
                "beta": row.get("beta_deg"),
                "residual": row.get("log10_max_residual"),
                "converged": not row.get("invalid")
                and standard_convergence(row.get("log10_max_residual")),
            }
            for row in data.get("cases", [])
        ],
    }

# Historical artifacts are read through this module; newer sweeps use native receipts.
_LEGACY_SWEEP_TYPE = "aero_result"
_MAX_EVIDENCE_BYTES = 2 * 1024 * 1024


def read_verified_bytes(store, artifact, *, max_bytes):
    digest = artifact.content_hash
    if not re.fullmatch(r"[0-9a-f]{64}", digest) or not 0 <= artifact.size_bytes <= max_bytes:
        raise ValueError("Invalid or oversized artifact.")
    with store.path_for(digest).open("rb") as stream:
        content = stream.read(max_bytes + 1)
    if len(content) != artifact.size_bytes or hashlib.sha256(content).hexdigest() != digest:
        raise ValueError("Artifact content failed its size or hash check.")
    return content


def _finite_json_float(text):
    value = float(text)
    if not math.isfinite(value):
        raise ValueError("Artifact JSON contains a non-finite number.")
    return value


def _read_json(store, artifact):
    try:
        record = json.loads(read_verified_bytes(store, artifact, max_bytes=_MAX_EVIDENCE_BYTES),
                            parse_float=_finite_json_float, parse_constant=_finite_json_float)
    except (OSError, ValueError, RecursionError):
        return None
    return record if isinstance(record, dict) else None


def sweep_evidence(state, project_id, artifact, *, include_historical=False):
    """Return valid readable sweep cases and whether they bind a native snapshot."""
    if artifact.project_id != project_id:
        return None
    metadata = artifact.metadata or {}
    if include_historical and artifact.type == _LEGACY_SWEEP_TYPE:
        record = _read_json(state.artifacts, artifact)
        if record and record.get("mode") == "sweep":
            cases = record.get("cases")
            if isinstance(cases, list) and cases and all(isinstance(case, dict) for case in cases):
                return artifact, record, cases, False
    elif artifact.type == "native_analysis_json" and metadata.get("analysis") == "vspaero_sweep":
        record = _read_json(state.artifacts, artifact)
        if record and record.get("analysis") == "vspaero_sweep" and isinstance(record.get("data"), dict):
            rows = record["data"].get("cases")
            if not isinstance(rows, list) or not rows or not all(isinstance(row, dict) for row in rows):
                return None
            from app.agent3.design.limits import _BASE_TYPE, _CANDIDATE_TYPE, _MAX_BYTES

            source_ref = metadata.get("source_ref")
            source = state.database.get_artifact(source_ref) if isinstance(source_ref, str) else None
            bound = (source is not None and source.project_id == project_id and source.type in {_BASE_TYPE, _CANDIDATE_TYPE}
                     and source.content_hash == record.get("snapshot_sha256") == metadata.get("snapshot_sha256"))
            if bound:
                try:
                    read_verified_bytes(state.artifacts, source, max_bytes=_MAX_BYTES)
                except (ValueError, OSError):
                    bound = False
            return artifact, record, _sweep(record)["cases"], bound
    return None


def project_sweeps(state, project_id):
    for artifact in reversed(state.database.list_artifacts(project_id)):
        if sweep := sweep_evidence(state, project_id, artifact, include_historical=True):
            yield sweep


class ProjectEvidence:
    """Artifact-backed views of a project; no workflow state is mutated."""

    def __init__(self, database: Any, artifacts: Any):
        self.database = database
        self.artifacts = artifacts

    def latest_geometry(self, project_id: str) -> dict[str, Any] | None:
        for artifact in reversed(self.database.list_artifacts(project_id)):
            if artifact.type == "geometry_vsp3":
                return {"metadata": artifact.metadata, "id": artifact.id}
        return None

    def constraint_summary(self, project_id: str) -> dict[str, Any]:
        """Merge sizing, aero and performance constraints into one review table."""
        items: list[dict[str, Any]] = []
        sizing = self.database.get_sizing(project_id)
        if sizing:
            for item in sizing.get("constraints") or []:
                items.append(
                    {
                        "source": "sizing",
                        "name": item.get("name"),
                        "expression": item.get("expression"),
                        "status": item.get("status"),
                        "measured": item.get("measured"),
                        "limit": item.get("limit"),
                        "unit": item.get("unit"),
                        "severity": item.get("severity", "hard"),
                        "basis": item.get("basis"),
                    }
                )
        artifacts = self.database.list_artifacts(project_id)
        selected = next(project_sweeps(self, project_id), None)
        if selected:
            _, _, cases, _ = selected
            converged = sum(case.get("converged") is True for case in cases)
            items.append({
                "source": "aero",
                "name": "sweep_converged",
                "expression": "every swept case converged",
                "status": "satisfied" if converged == len(cases) else "violated",
                "measured": converged,
                "limit": len(cases),
                "unit": "cases",
                "severity": "hard",
            })
        performance = self.latest_json_artifact(project_id, "performance", artifacts=artifacts)
        rows = (performance or {}).get("constraints")
        if isinstance(rows, list):
            for item in rows:
                if not isinstance(item, dict):
                    continue
                items.append(
                    {
                        "source": "performance",
                        "name": item.get("name"),
                        "expression": item.get("expression"),
                        "status": item.get("status"),
                        "measured": item.get("measured"),
                        "limit": item.get("limit"),
                        "unit": item.get("unit"),
                        "severity": item.get("severity", "hard"),
                        "basis": item.get("basis"),
                    }
                )
        blocking = [
            item
            for item in items
            if item["severity"] == "hard"
            and item["status"] not in ("satisfied", "not_applicable")
        ]
        # The constraint summary alone cannot establish a verified design freeze.
        return {"items": items, "blocking": blocking, "ready_to_freeze": False}

    def latest_json_artifact(self, project_id, kind, *, artifacts=None):
        if artifacts is None:
            artifacts = self.database.list_artifacts(project_id)
        for artifact in reversed(artifacts):
            if artifact.project_id == project_id and artifact.type == kind:
                record = _read_json(self.artifacts, artifact)
                if record is not None:
                    return record
        return None
