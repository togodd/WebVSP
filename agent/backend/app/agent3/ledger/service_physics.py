"""Step 5 conceptual physics ledger operations (airfoil_2d, loads_weight, stability_dynamics)."""
from __future__ import annotations

from typing import Any

from app.engineering.airfoil_2d import analyze_airfoil_2d
from app.engineering.atmosphere import isa_atmosphere
from app.engineering.loads_weight import analyze_loads_weight
from app.engineering.performance import analyze_performance
from app.engineering.stability_dynamics import analyze_dynamics

from .contracts import VehicleProfile
from .contracts_physics import (
    AirfoilActionInput,
    DynamicsActionInput,
    HttpLoadsWeightActionInput,
    PerformanceActionInput,
)
from .dependencies import invalidate
from .lineage import update_active_node_metrics


def run_airfoil_action(repo: Any, project_id: str, payload: dict[str, Any]) -> dict[str, Any]:
    request = AirfoilActionInput.model_validate(payload)
    current = repo.read(project_id)
    if request.version is not None and request.version != current["version"]:
        raise ValueError("Ledger version changed. Read the project ledger before running airfoil analysis.")
    result = analyze_airfoil_2d(request.airfoil.model_dump(mode="json", exclude_none=True), current.get("buildup"))

    def edit(ledger: dict[str, Any]) -> None:
        studies = [s for s in ledger.get("airfoil_studies", []) if s.get("airfoil") != result["airfoil"]]
        studies.append(result)
        ledger["airfoil_studies"] = studies[-8:]
        invalidate(ledger, {"airfoil"})

    repo.change(project_id, edit, expected_version=request.version)
    return result


_TAXONOMY_KEYS = ("airframe_topology", "vtol_mode", "propulsion_architecture", "speed_regime")


def merge_profile_taxonomy(spec_dict: dict[str, Any], profile: dict[str, Any] | None) -> dict[str, Any]:
    if not isinstance(profile, dict):
        return spec_dict
    if (
        (
            spec_dict.get("aircraft_class") is not None
            and profile.get("aircraft_class") is not None
            and spec_dict["aircraft_class"] != profile["aircraft_class"]
        )
        or (
            spec_dict.get("propulsion_type") is not None
            and profile.get("propulsion_type") is not None
            and spec_dict["propulsion_type"] != profile["propulsion_type"]
        )
    ):
        return dict(spec_dict)
    merged = dict(spec_dict)
    for key in _TAXONOMY_KEYS:
        if merged.get(key) is None and profile.get(key) is not None:
            merged[key] = profile[key]
    return merged


def run_loads_weight_action(repo: Any, project_id: str, payload: dict[str, Any]) -> dict[str, Any]:
    current = repo.read(project_id)
    effective_payload = payload
    if isinstance(payload, dict) and isinstance(payload.get("loads"), dict):
        effective_payload = {
            **payload,
            "loads": merge_profile_taxonomy(payload["loads"], current.get("vehicle_profile")),
        }
    request = HttpLoadsWeightActionInput.model_validate(effective_payload)
    if request.version is not None and request.version != current["version"]:
        raise ValueError("Ledger version changed. Read the project ledger before running loads/weight analysis.")
    loads_dict = request.loads.model_dump(mode="json", exclude_none=True)
    result = analyze_loads_weight(
        loads_dict,
        current.get("buildup"),
        current.get("weight_balance"),
    )
    baseline = current.get("baseline")
    if baseline:
        result["snapshot_sha256"] = baseline["snapshot_sha256"]

    def edit(ledger: dict[str, Any]) -> None:
        ledger["loads_weight"] = result

    repo.change(project_id, edit, expected_version=request.version)
    return result


def run_dynamics_action(repo: Any, project_id: str, payload: dict[str, Any]) -> dict[str, Any]:
    request = DynamicsActionInput.model_validate(payload)
    current = repo.read(project_id)
    if request.version is not None and request.version != current["version"]:
        raise ValueError("Ledger version changed. Read the project ledger before running dynamics analysis.")
    opts = request.dynamics.model_dump(mode="json", exclude_none=True) if request.dynamics is not None else {}
    result = analyze_dynamics(current.get("buildup"), current.get("weight_balance"), opts)
    baseline = current.get("baseline")
    if baseline:
        result["snapshot_sha256"] = baseline["snapshot_sha256"]

    def edit(ledger: dict[str, Any]) -> None:
        ledger["dynamics"] = result
        update_active_node_metrics(ledger)

    repo.change(project_id, edit, expected_version=request.version)
    return result


def run_performance_action(repo: Any, project_id: str, payload: dict[str, Any]) -> dict[str, Any]:
    request = PerformanceActionInput.model_validate(payload)
    current = repo.read(project_id)
    if request.version is not None and request.version != current["version"]:
        raise ValueError("Ledger version changed. Read the project ledger before running performance analysis.")
    perf_dict = merge_profile_taxonomy(
        request.performance.model_dump(mode="json", exclude_none=True),
        current.get("vehicle_profile"),
    )
    result = analyze_performance(
        perf_dict,
        current.get("buildup"),
        current.get("weight_balance"),
        current.get("mission_closure"),
    )
    baseline = current.get("baseline")
    if baseline:
        result["snapshot_sha256"] = baseline["snapshot_sha256"]

    # Preserve requested cruise Mach even when performance is not_applicable (e.g. hypersonic M=3.2).
    req_atm = isa_atmosphere(request.performance.cruise_altitude_m)
    fallback_mach = round(request.performance.v_cruise_m_s / max(req_atm["a_m_s"], 1.0), 4)
    recorded_mach = (result.get("inputs_used") or {}).get("cruise_mach", fallback_mach)

    def edit(ledger: dict[str, Any]) -> None:
        ledger["performance"] = result
        existing = dict(ledger.get("vehicle_profile") or {})
        archetype_changed = (
            (existing.get("aircraft_class") is not None and existing.get("aircraft_class") != request.performance.aircraft_class)
            or (existing.get("propulsion_type") is not None and existing.get("propulsion_type") != request.performance.propulsion_type)
        )
        updated: dict[str, Any] = {
            **existing,
            "aircraft_class": request.performance.aircraft_class,
            "propulsion_type": request.performance.propulsion_type,
            "cruise_mach": recorded_mach,
        }
        for key in _TAXONOMY_KEYS:
            val = getattr(request.performance, key, None)
            if val is not None:
                updated[key] = val
            elif archetype_changed:
                updated.pop(key, None)
        ledger["vehicle_profile"] = VehicleProfile.model_validate(updated).model_dump(mode="json", exclude_none=True)

    repo.change(project_id, edit, expected_version=request.version)
    return result
