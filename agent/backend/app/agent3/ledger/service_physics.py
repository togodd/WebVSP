"""Step 5 conceptual physics ledger operations (airfoil_2d, loads_weight, stability_dynamics)."""
from __future__ import annotations

from typing import Any

from app.engineering.airfoil_2d import analyze_airfoil_2d
from app.engineering.atmosphere import isa_atmosphere
from app.engineering.loads_weight import analyze_loads_weight
from app.engineering.performance import analyze_performance
from app.engineering.stability_dynamics import analyze_dynamics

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
    if request.version != current["version"]:
        raise ValueError("Ledger version changed. Read the project ledger before running airfoil analysis.")
    result = analyze_airfoil_2d(request.airfoil.model_dump(mode="json", exclude_none=True), current.get("buildup"))

    def edit(ledger: dict[str, Any]) -> None:
        studies = [s for s in ledger.get("airfoil_studies", []) if s.get("airfoil") != result["airfoil"]]
        studies.append(result)
        ledger["airfoil_studies"] = studies[-8:]
        invalidate(ledger, {"airfoil"})

    repo.change(project_id, edit, expected_version=request.version)
    return result


def run_loads_weight_action(repo: Any, project_id: str, payload: dict[str, Any]) -> dict[str, Any]:
    request = HttpLoadsWeightActionInput.model_validate(payload)
    current = repo.read(project_id)
    if request.version != current["version"]:
        raise ValueError("Ledger version changed. Read the project ledger before running loads/weight analysis.")
    result = analyze_loads_weight(
        request.loads.model_dump(mode="json", exclude_none=True),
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
    if request.version != current["version"]:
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
    if request.version != current["version"]:
        raise ValueError("Ledger version changed. Read the project ledger before running performance analysis.")
    result = analyze_performance(
        request.performance.model_dump(mode="json", exclude_none=True),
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
        ledger["vehicle_profile"] = {
            "aircraft_class": request.performance.aircraft_class,
            "propulsion_type": request.performance.propulsion_type,
            "cruise_mach": recorded_mach,
        }

    repo.change(project_id, edit, expected_version=request.version)
    return result
