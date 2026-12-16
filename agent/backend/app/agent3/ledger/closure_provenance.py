"""Stable provenance for ledger evidence without hashing unrelated descriptive notes."""
from __future__ import annotations

import hashlib
import json
from typing import Any

_MISSION_DESCRIPTION_FIELDS = frozenset({"name", "assumption_source"})
_PROFILE_DESCRIPTION_FIELDS = frozenset({"notes"})
_BASELINE_CLOSURE_FIELDS = (
    "snapshot_sha256",
    "length_unit",
    "hover_disk_loading_pa",
    "figure_of_merit",
    "hover_drivetrain_efficiency",
    "hover_power_weight_available_w_n",
    "native_configuration",
)
_BUILDUP_CLOSURE_FIELDS = ("snapshot_sha256", "length_unit", "mass", "drag", "lift", "reference", "condition")


def spec_requirement_fingerprint(spec: dict | None) -> str:
    """Bind a measured result to the full, normalized requirement record."""
    canonical = json.dumps(
        {"schema": 1, "spec": spec or {}},
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def bind_spec_requirement_provenance(result: dict, spec: dict) -> dict:
    """Carry the source requirement beside its measured value and native source."""
    result["requirement_fingerprint_sha256"] = spec_requirement_fingerprint(spec)
    result["requirement_provenance"] = {
        key: spec.get(key)
        for key in (
            "id",
            "name",
            "source_text",
            "source_ref",
            "source_revision",
            "source_tag",
            "hard",
            "verification_method",
            "required_evidence",
            "prohibited",
            "quantity",
            "unit",
            "lower",
            "upper",
            "tolerance",
            "condition",
            "geometry_id",
        )
    }
    return result


def spec_evidence_input_fingerprint(spec: dict, ledger: dict, result: dict) -> str:
    """Fingerprint the current result's actual project inputs for its metric family."""
    quantity = spec.get("quantity")
    buildup = ledger.get("buildup") or {}
    weight_balance = ledger.get("weight_balance") or {}
    mission_closure = ledger.get("mission_closure") or {}
    source = str(result.get("source") or "")

    buildup_fields = (
        "snapshot_sha256",
        "status",
        "condition",
        "reference",
        "mass",
        "drag",
        "lift",
        "sources",
        "convergence_grade",
        "log10_max_residual",
    )
    weight_fields = ("snapshot_sha256", "status", "cases", "min_static_margin", "condition")
    mission_fields = (
        "snapshot_sha256",
        "input_fingerprint_sha256",
        "status",
        "segments",
        "energy_wh",
        "available_after_reserve_wh",
        "margin_wh",
        "fuel_required_kg",
        "fuel_available_after_reserve_kg",
        "fuel_margin_kg",
        "range_km",
        "assumption_source",
        "fidelity",
    )
    payload: dict[str, Any] = {
        "schema": 1,
        "baseline_sha256": (ledger.get("baseline") or {}).get("snapshot_sha256"),
        "requirement_fingerprint_sha256": spec_requirement_fingerprint(spec),
        "measurement": {
            key: result.get(key)
            for key in (
                "status",
                "value",
                "unit",
                "margins",
                "envelope",
                "condition",
                "method",
                "source",
                "sources",
                "evidence_ref",
                "geometry_id",
                "load_cases",
            )
        },
    }

    if quantity in {"span", "area"}:
        if source.startswith("buildup:"):
            payload["buildup"] = {key: buildup.get(key) for key in buildup_fields}
        elif source.startswith("artifact:"):
            payload["evidence_ref"] = result.get("evidence_ref") or source.split(":", 2)[1]
    elif quantity in {"drag", "l_d"}:
        payload["buildup"] = {key: buildup.get(key) for key in buildup_fields}
    elif quantity in {"mass", "xcg", "ycg", "zcg", "static_margin"}:
        payload["load_cases"] = ledger.get("load_cases") or []
        payload["weight_balance"] = {key: weight_balance.get(key) for key in weight_fields}
        payload["mass_source"] = {
            key: buildup.get(key) for key in ("snapshot_sha256", "mass", "sources")
        }
    elif quantity in {"mission_energy", "mission_fuel"}:
        payload["mission"] = mission_computation_inputs(ledger.get("mission"))
        payload["load_cases"] = ledger.get("load_cases") or []
        payload["buildup"] = {key: buildup.get(key) for key in buildup_fields}
        payload["mission_closure"] = {key: mission_closure.get(key) for key in mission_fields}
    elif quantity == "range":
        if source.startswith("ledger:mission_closure."):
            payload["mission"] = mission_computation_inputs(ledger.get("mission"))
            payload["load_cases"] = ledger.get("load_cases") or []
            payload["buildup"] = {key: buildup.get(key) for key in buildup_fields}
            payload["mission_closure"] = {key: mission_closure.get(key) for key in mission_fields}
        else:
            performance = ledger.get("performance") or {}
            payload["performance"] = {
                key: performance.get(key)
                for key in ("snapshot_sha256", "status", "payload_range", "glider_polar", "sources")
            }
            payload["buildup"] = {key: buildup.get(key) for key in buildup_fields}

    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"), allow_nan=False)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def bind_spec_evidence_provenance(result: dict, spec: dict, ledger: dict) -> dict:
    bind_spec_requirement_provenance(result, spec)
    result["input_fingerprint_sha256"] = spec_evidence_input_fingerprint(spec, ledger, result)
    return result


def _without_fields(value: Any, fields: frozenset[str]) -> Any:
    if not isinstance(value, dict):
        return value
    return {key: item for key, item in value.items() if key not in fields}


def mission_computation_inputs(mission: dict | None) -> dict:
    return _without_fields(mission or {}, _MISSION_DESCRIPTION_FIELDS)


def mission_profile_computation_inputs(profile: dict | None) -> dict:
    return _without_fields(profile or {}, _PROFILE_DESCRIPTION_FIELDS)


def mission_closure_input_fingerprint(
    *,
    baseline: dict | None,
    mission: dict | None,
    load_cases: list[dict] | None,
    buildup: dict | None,
    cl_max: float | None,
) -> str:
    baseline = baseline or {}
    buildup = buildup or {}
    payload = {
        "schema": 1,
        "baseline": {key: baseline.get(key) for key in _BASELINE_CLOSURE_FIELDS},
        "mission": mission_computation_inputs(mission),
        "load_cases": load_cases or [],
        "buildup": {key: buildup.get(key) for key in _BUILDUP_CLOSURE_FIELDS},
        "cl_max": cl_max,
    }
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"), allow_nan=False)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def bind_mission_closure_inputs(
    closure: dict,
    *,
    baseline: dict,
    mission: dict,
    load_cases: list[dict],
    buildup: dict,
    cl_max: float | None,
) -> dict:
    closure["snapshot_sha256"] = baseline.get("snapshot_sha256")
    closure["cl_max_used"] = cl_max
    closure["input_fingerprint_sha256"] = mission_closure_input_fingerprint(
        baseline=baseline,
        mission=mission,
        load_cases=load_cases,
        buildup=buildup,
        cl_max=cl_max,
    )
    return closure
