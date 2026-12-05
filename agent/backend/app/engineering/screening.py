"""Fixed-wing Raymer screening using AeroSandbox flight and mass primitives."""
from functools import lru_cache
from math import asin, cos, isclose, isfinite

import aerosandbox as asb
import numpy as np

from .builtin_priors import load_bundle

G = 9.80665


@lru_cache(maxsize=1)
def source_cards():
    bundle = load_bundle()
    selected = {"prior.webvsp.atmosphere.geopotential", "prior.openvsp.parasite.method",
                "prior.faa.phak.empty-weight-definition"}
    return [{"id": card.card_id, "version": card.version, "sha256": card.card_sha256,
             "source": card.source_id} for card in bundle["cards"] if card.card_id in selected]


def _flight(altitude_m, speed_m_s):
    atmosphere = asb.Atmosphere(altitude=altitude_m, method="isa")
    return asb.OperatingPoint(atmosphere=atmosphere, velocity=speed_m_s)


def _flight_requirement(point, climb_m_s, loading, cd0, induced):
    pressure = float(point.dynamic_pressure())
    gamma = np.arcsin(climb_m_s / point.velocity)
    lift = loading * np.cos(gamma) / pressure
    thrust_weight = pressure * (cd0 + induced * lift**2) / loading + np.sin(gamma)
    return lift, thrust_weight


def constraint_envelope(request, buildup):
    if buildup["drag"].get("parasite") is None:
        raise ValueError("Constraint screening requires a validated native ParasiteDrag component")
    grid = sorted(set(request.wing_loadings_pa))
    if len(grid) < 2 or any(not isfinite(value) or not 0 < value <= 1e6 for value in grid):
        raise ValueError("Provide distinct positive wing loadings in Pa")
    loading = np.asarray(grid)
    points = []
    cd0 = buildup["drag"]["parasite"]
    for condition in request.conditions:
        flight = _flight(condition.altitude_m, condition.speed_m_s)
        if float(flight.mach()) >= 0.7:
            raise ValueError("The fixed-wing parabolic screening polar requires Mach below 0.7")
        lift, thrust_weight = _flight_requirement(flight, condition.climb_m_s, loading, cd0, request.induced_factor)
        points.append({"name": condition.name, "cl": lift.tolist(), "thrust_weight": thrust_weight.tolist()})
    required = np.max([row["thrust_weight"] for row in points], axis=0)
    feasible = np.all([np.array(row["cl"]) <= request.cl_max for row in points], axis=0)
    feasible &= required <= request.thrust_weight_available
    return {"status": "pass" if feasible.any() else "fail", "method": "Raymer fixed-wing screening",
            "aerosandbox_version": asb.__version__, "priors": source_cards(), "assumptions": request.model_dump(),
            "wing_loading_pa": grid, "curves": points, "required_thrust_weight": required.tolist(),
            "feasible": feasible.tolist(), "cd0": cd0}


def mission_closure(mission, buildup, loaded, cl_max):
    if not mission or not mission["segments"]:
        return {"status": "unverified", "reason": "Define fixed-wing mission segments"}
    efficiency = mission["propulsive_efficiency"]
    available = mission["energy_available_wh"]
    if not efficiency or not available or not mission["assumption_source"]:
        return {"status": "unverified", "reason": "Supply sourced propulsion efficiency and usable pack energy"}
    drag = buildup["drag"].get("total")
    flow = buildup.get("condition") or {}
    if drag is None or not loaded:
        return {"status": "unverified", "reason": "Complete native drag, flow and MassProp before closing mission energy"}
    if buildup["length_unit"] != "m":
        return {"status": "unverified", "reason": "Mission screening requires SI native reference and flow"}
    area = buildup["reference"]["sref"]
    rows = []
    for case in loaded:
        weight = case["mass_kg"] * G
        for segment in mission["segments"]:
            flight = _flight(segment["altitude_m"], segment["speed_m_s"])
            gamma = asin(segment["climb_m_s"] / flight.velocity)
            dynamic_pressure = float(flight.dynamic_pressure())
            required_cl = weight * cos(gamma) / (dynamic_pressure * area)
            if required_cl > cl_max:
                return {"status": "fail", "reason": "Required segment CL exceeds the declared CLmax",
                        "required_cl": required_cl, "segment": segment["name"], "load_case": case["name"]}
            if not all(isclose(value, flow[key], rel_tol=tolerance) for key, value, tolerance in (
                ("mach", float(flight.mach()), 0.02), ("rho", float(flight.atmosphere.density()), 0.02),
                ("vinf", flight.velocity, 0.01), ("cl", required_cl, 0.02),
            )):
                return {"status": "unverified", "reason": "Segment lift and flow require a matching converged native point",
                        "required_cl": required_cl, "segment": segment["name"], "load_case": case["name"]}
            thrust = dynamic_pressure * area * drag + weight * segment["climb_m_s"] / flight.velocity
            power = thrust * flight.velocity / efficiency
            rows.append({"segment": segment["name"], "load_case": case["name"], "required_cl": required_cl,
                         "source_power_w": power, "energy_wh": power * segment["duration_s"] / 3600})
    required = max(sum(row["energy_wh"] for row in rows if row["load_case"] == case["name"]) for case in loaded)
    usable = available * (1 - mission["reserve_fraction"])
    return {"status": "pass" if required <= usable else "fail", "energy_wh": required,
            "available_after_reserve_wh": usable, "margin_wh": usable - required, "segments": rows,
            "assumption_source": mission["assumption_source"], "aerosandbox_version": asb.__version__, "priors": source_cards()}
