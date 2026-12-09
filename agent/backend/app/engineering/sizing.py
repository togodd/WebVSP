"""General multi-propulsion constraint envelope & mission closure facade."""
from __future__ import annotations

from functools import lru_cache
from math import isfinite
from typing import Any

import aerosandbox as asb
import numpy as np

from .atmosphere import (
    DEFAULT_HYBRID_POWER_RATIO,
    G0,
    RHO0,
    FlightPoint,
    flight_point,
    hover_power_per_weight_w_n,
    propulsion_lapse,
)
from .builtin_priors import load_bundle, method_cards
from .fidelity import fidelity_card
from .sizing_mission import (
    close_electric_mission,
    close_evtol_mission,
    close_fuel_mission,
    close_hybrid_mission,
    close_unpowered_mission,
)
from .units import convert

G = G0


@lru_cache(maxsize=1)
def source_cards() -> list[dict[str, Any]]:
    bundle = load_bundle()
    selected = {"prior.webvsp.atmosphere.geopotential", "prior.openvsp.parasite.method",
                "prior.faa.phak.empty-weight-definition"}
    base = [{"id": card.card_id, "version": card.version, "sha256": card.card_sha256,
             "source": card.source_id} for card in bundle["cards"] if card.card_id in selected]
    return base + method_cards("prior.breguet.fuel_and_evtol")


def _flight(altitude_m: float, speed_m_s: float) -> FlightPoint:
    """Single-source ISA 1976 flight condition via `atmosphere.flight_point` (`ambiance`)."""
    return flight_point(altitude_m, speed_m_s)


def _flight_requirement(point: FlightPoint, climb_m_s: float, loading: np.ndarray, cd0_eff: float, induced: float):
    pressure = point.dynamic_pressure_pa
    gamma = np.arcsin(climb_m_s / point.speed_m_s)
    lift = loading * np.cos(gamma) / pressure
    thrust_weight = pressure * (cd0_eff + induced * lift**2) / loading + np.sin(gamma)
    return lift, thrust_weight


def _resolve_wave_drag(mach: float, buildup: dict[str, Any] | None, override: float | None) -> tuple[float | None, str | None]:
    if mach < 0.7:
        return 0.0, None
    wave = (buildup or {}).get("drag", {}).get("wave")
    if isinstance(wave, (int, float)) and isfinite(wave) and wave >= 0:
        return float(wave), None
    if isinstance(override, (int, float)) and isfinite(override) and override >= 0:
        return float(override), None
    return None, (
        f"Condition Mach={mach:.3f} >= 0.7 requires native OpenVSP WaveDrag in buildup or a sourced cd_wave; "
        "refusing to assume zero wave drag."
    )


def _thrust_lapse(
    propulsion_type: str,
    engine_type: str | None,
    rho: float,
    rho0: float = RHO0,
    hybrid_power_ratio: float = DEFAULT_HYBRID_POWER_RATIO,
) -> float:
    """Delegate altitude lapse to unified atmosphere.propulsion_lapse (single source of truth)."""
    sigma = max(0.05, rho / max(rho0, 1e-6))
    return propulsion_lapse(propulsion_type, engine_type, sigma, hybrid_power_ratio=hybrid_power_ratio)


def constraint_envelope(request: Any, buildup: dict[str, Any] | None = None) -> dict[str, Any]:
    opts = getattr(request, "options", None)
    cd0_opt = getattr(opts, "cd0", None) if opts is not None else getattr(request, "cd0", None)
    buildup_cd0 = ((buildup or {}).get("drag") or {}).get("parasite")
    if buildup_cd0 is not None:
        cd0 = float(buildup_cd0)
        cd0_source = "native_evidence"
    elif isinstance(cd0_opt, (int, float)) and isfinite(cd0_opt) and cd0_opt > 0:
        cd0 = float(cd0_opt)
        cd0_source = "conceptual_input"
    else:
        raise ValueError("Constraint screening requires a validated native ParasiteDrag buildup or conceptual options.cd0")
    grid = sorted(set(request.wing_loadings_pa))
    if len(grid) < 2 or any(not isfinite(value) or not 0 < value <= 1e6 for value in grid):
        raise ValueError("Provide distinct positive wing loadings in Pa")
    loading = np.asarray(grid, dtype=float)
    prop_type = (getattr(opts, "propulsion_type", None) if opts is not None else None) or getattr(request, "propulsion_type", "electric") or "electric"
    engine_type = (getattr(opts, "engine_type", None) if opts is not None else None) or getattr(request, "engine_type", None)
    cd_wave_ov = getattr(opts, "cd_wave", None) if opts is not None else getattr(request, "cd_wave", None)
    rho0 = RHO0

    points = []
    unverified_reasons: list[str] = []
    for condition in request.conditions:
        flight = _flight(condition.altitude_m, condition.speed_m_s)
        mach = flight.mach
        rho = flight.rho_kg_m3
        cd_w, gap = _resolve_wave_drag(mach, buildup, cd_wave_ov)
        if gap:
            unverified_reasons.append(f"{condition.name}: {gap}")
            cd_w = 0.0
        lift, thrust_weight = _flight_requirement(
            flight, condition.climb_m_s, loading, cd0 + float(cd_w), request.induced_factor,
        )
        lapse = _thrust_lapse(prop_type, engine_type, rho, rho0)
        tw_sl_equiv = thrust_weight / max(lapse, 0.05)
        points.append({
            "name": condition.name,
            "mach": round(mach, 4),
            "cd_wave": round(float(cd_w), 6),
            "thrust_lapse": round(lapse, 4),
            "cl": lift.tolist(),
            "thrust_weight": thrust_weight.tolist(),
            "thrust_weight_sl_equiv": tw_sl_equiv.tolist(),
        })

    required = np.max([row["thrust_weight_sl_equiv"] for row in points], axis=0)
    feasible = np.all([np.array(row["cl"]) <= request.cl_max for row in points], axis=0)
    if prop_type != "unpowered":
        feasible &= required <= request.thrust_weight_available

    hover_info: dict[str, Any] | None = None
    dl = getattr(opts, "hover_disk_loading_pa", None) if opts is not None else getattr(request, "hover_disk_loading_pa", None)
    fm = getattr(opts, "figure_of_merit", None) if opts is not None else getattr(request, "figure_of_merit", None)
    if dl is not None and fm is not None and prop_type != "unpowered":
        hover_alt = float(getattr(opts, "hover_altitude_m", 0.0) if opts is not None else getattr(request, "hover_altitude_m", 0.0))
        eta_hover = float(getattr(opts, "hover_drivetrain_efficiency", 0.85) if opts is not None else getattr(request, "hover_drivetrain_efficiency", 0.85))
        rho_hover = _flight(hover_alt, 1.0).rho_kg_m3
        p_over_w = hover_power_per_weight_w_n(dl, rho_hover, fm, drivetrain_efficiency=eta_hover)
        pw_avail = getattr(opts, "hover_power_weight_available_w_n", None) if opts is not None else getattr(request, "hover_power_weight_available_w_n", None)
        hover_ok = True if pw_avail is None else (p_over_w <= pw_avail)
        if not hover_ok:
            feasible[:] = False
        hover_info = {
            "disk_loading_pa": dl, "figure_of_merit": fm,
            "hover_altitude_m": hover_alt, "hover_drivetrain_efficiency": eta_hover,
            "rho_kg_m3": round(rho_hover, 5),
            "hover_power_weight_w_n": round(p_over_w, 4),
            "hover_power_weight_available_w_n": pw_avail,
            "hover_feasible": hover_ok,
        }

    status = "unverified" if unverified_reasons else ("pass" if feasible.any() else "fail")
    return {
        "status": status,
        "reason": "; ".join(unverified_reasons) if unverified_reasons else None,
        "method": f"Raymer multi-propulsion screening ({prop_type})",
        "propulsion_type": prop_type,
        "cd0_source": cd0_source,
        "aerosandbox_version": asb.__version__,
        "priors": source_cards(),
        "assumptions": request.model_dump(),
        "wing_loading_pa": grid,
        "curves": points,
        "required_thrust_weight": required.tolist(),
        "feasible": feasible.tolist(),
        "cd0": cd0,
        "hover": hover_info,
        "fidelity": fidelity_card("constraint_screening"),
    }


def mission_closure(mission: dict | None, buildup: dict, loaded: list[dict], cl_max: float, baseline: dict | None = None) -> dict[str, Any]:
    if not mission or not mission.get("segments"):
        return {"status": "unverified", "reason": "Define mission segments"}
    drag = buildup["drag"].get("total")
    flow = buildup.get("condition") or {}
    if drag is None or not loaded:
        return {"status": "unverified", "reason": "Complete native drag, flow and MassProp before closing mission"}
    length_unit = str(buildup.get("length_unit") or "m").strip().lower()
    if length_unit == "m":
        area = float(buildup["reference"]["sref"])
        flow_si = dict(flow)
    else:
        try:
            l_scale = float(convert(1.0, length_unit, "m"))
        except Exception:
            return {"status": "unverified", "reason": f"Unsupported buildup length_unit: {length_unit!r}"}
        area = float(buildup["reference"]["sref"]) * l_scale * l_scale
        flow_si = dict(flow)
        if flow_si.get("vinf") is not None:
            v_unit = str(flow_si.get("vinf_unit") or f"{length_unit}/s")
            flow_si["vinf"] = float(convert(float(flow_si["vinf"]), v_unit, "m/s"))
        if flow_si.get("rho") is not None:
            r_unit = flow_si.get("rho_unit")
            if r_unit:
                flow_si["rho"] = float(convert(float(flow_si["rho"]), str(r_unit), "kg/m**3"))
            elif length_unit == "ft" and float(flow_si["rho"]) <= 0.02:
                flow_si["rho"] = float(convert(float(flow_si["rho"]), "slug/ft**3", "kg/m**3"))
    prop_type = mission.get("propulsion_type") or "electric"
    shared = {"flight_fn": _flight, "source_cards_fn": source_cards, "g": G}
    if prop_type == "fuel":
        return close_fuel_mission(mission, buildup, loaded, cl_max, area, drag, wave_fn=_resolve_wave_drag, **shared)
    if prop_type == "evtol":
        return close_evtol_mission(mission, buildup, loaded, cl_max, area, drag, baseline, **shared)
    if prop_type == "hybrid":
        return close_hybrid_mission(mission, buildup, loaded, cl_max, area, drag, wave_fn=_resolve_wave_drag, **shared)
    if prop_type == "unpowered":
        return close_unpowered_mission(mission, buildup, loaded, cl_max, area, drag, **shared)
    return close_electric_mission(mission, buildup, loaded, cl_max, area, drag, flow_si, wave_fn=_resolve_wave_drag, **shared)
