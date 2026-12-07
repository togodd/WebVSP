"""General multi-propulsion constraint envelope & mission closure (electric, fuel, eVTOL, transonic)."""
from __future__ import annotations

from functools import lru_cache
from math import asin, cos, exp, isclose, isfinite, sqrt
from typing import Any

import aerosandbox as asb
import numpy as np

from .builtin_priors import load_bundle, method_cards
from .fidelity import fidelity_card

G = 9.80665


@lru_cache(maxsize=1)
def source_cards() -> list[dict[str, Any]]:
    bundle = load_bundle()
    selected = {"prior.webvsp.atmosphere.geopotential", "prior.openvsp.parasite.method",
                "prior.faa.phak.empty-weight-definition"}
    base = [{"id": card.card_id, "version": card.version, "sha256": card.card_sha256,
             "source": card.source_id} for card in bundle["cards"] if card.card_id in selected]
    return base + method_cards("prior.breguet.fuel_and_evtol")


def _flight(altitude_m: float, speed_m_s: float) -> asb.OperatingPoint:
    atmosphere = asb.Atmosphere(altitude=altitude_m, method="isa")
    return asb.OperatingPoint(atmosphere=atmosphere, velocity=speed_m_s)


def _flight_requirement(point, climb_m_s: float, loading: np.ndarray, cd0_eff: float, induced: float):
    pressure = float(point.dynamic_pressure())
    gamma = np.arcsin(climb_m_s / point.velocity)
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


def constraint_envelope(request: Any, buildup: dict[str, Any]) -> dict[str, Any]:
    if buildup["drag"].get("parasite") is None:
        raise ValueError("Constraint screening requires a validated native ParasiteDrag component")
    grid = sorted(set(request.wing_loadings_pa))
    if len(grid) < 2 or any(not isfinite(value) or not 0 < value <= 1e6 for value in grid):
        raise ValueError("Provide distinct positive wing loadings in Pa")
    loading = np.asarray(grid, dtype=float)
    cd0 = float(buildup["drag"]["parasite"])
    opts = getattr(request, "options", None)
    prop_type = (getattr(opts, "propulsion_type", None) if opts is not None else None) or getattr(request, "propulsion_type", "electric") or "electric"
    cd_wave_ov = getattr(opts, "cd_wave", None) if opts is not None else getattr(request, "cd_wave", None)

    points = []
    unverified_reasons: list[str] = []
    for condition in request.conditions:
        flight = _flight(condition.altitude_m, condition.speed_m_s)
        mach = float(flight.mach())
        cd_w, gap = _resolve_wave_drag(mach, buildup, cd_wave_ov)
        if gap:
            unverified_reasons.append(f"{condition.name}: {gap}")
            cd_w = 0.0
        lift, thrust_weight = _flight_requirement(
            flight, condition.climb_m_s, loading, cd0 + float(cd_w), request.induced_factor,
        )
        points.append({
            "name": condition.name,
            "mach": round(mach, 4),
            "cd_wave": round(float(cd_w), 6),
            "cl": lift.tolist(),
            "thrust_weight": thrust_weight.tolist(),
        })

    required = np.max([row["thrust_weight"] for row in points], axis=0)
    feasible = np.all([np.array(row["cl"]) <= request.cl_max for row in points], axis=0)
    feasible &= required <= request.thrust_weight_available

    hover_info: dict[str, Any] | None = None
    dl = getattr(opts, "hover_disk_loading_pa", None) if opts is not None else getattr(request, "hover_disk_loading_pa", None)
    fm = getattr(opts, "figure_of_merit", None) if opts is not None else getattr(request, "figure_of_merit", None)
    if prop_type == "evtol" and dl is not None and fm is not None:
        rho_sl = float(_flight(request.conditions[0].altitude_m, 1.0).atmosphere.density())
        p_over_w = sqrt(dl / (2.0 * rho_sl)) / fm  # W/N == m/s
        pw_avail = getattr(opts, "hover_power_weight_available_w_n", None) if opts is not None else getattr(request, "hover_power_weight_available_w_n", None)
        hover_ok = True if pw_avail is None else (p_over_w <= pw_avail)
        if not hover_ok:
            feasible[:] = False
        hover_info = {
            "disk_loading_pa": dl, "figure_of_merit": fm, "rho_kg_m3": round(rho_sl, 5),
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


def _close_electric_mission(mission: dict, buildup: dict, loaded: list[dict], cl_max: float, area: float, drag: float, flow: dict) -> dict:
    efficiency = mission.get("propulsive_efficiency")
    available = mission.get("energy_available_wh")
    if not efficiency or not available or not mission.get("assumption_source"):
        return {"status": "unverified", "reason": "Supply sourced propulsion efficiency and usable pack energy"}
    rows = []
    for case in loaded:
        weight = case["mass_kg"] * G
        for segment in mission["segments"]:
            flight = _flight(segment["altitude_m"], segment["speed_m_s"])
            mach = float(flight.mach())
            _, wave_gap = _resolve_wave_drag(mach, buildup, mission.get("cd_wave"))
            if wave_gap:
                return {"status": "unverified", "reason": wave_gap, "segment": segment["name"]}
            gamma = asin(segment["climb_m_s"] / flight.velocity)
            q = float(flight.dynamic_pressure())
            required_cl = weight * cos(gamma) / (q * area)
            if required_cl > cl_max:
                return {"status": "fail", "reason": "Required segment CL exceeds the declared CLmax",
                        "required_cl": required_cl, "segment": segment["name"], "load_case": case["name"]}
            if not all(isclose(value, flow[key], rel_tol=tol) for key, value, tol in (
                ("mach", mach, 0.02), ("rho", float(flight.atmosphere.density()), 0.02),
                ("vinf", flight.velocity, 0.01), ("cl", required_cl, 0.02),
            )):
                return {"status": "unverified", "reason": "Segment lift and flow require a matching converged native point",
                        "required_cl": required_cl, "segment": segment["name"], "load_case": case["name"]}
            thrust = q * area * drag + weight * segment["climb_m_s"] / flight.velocity
            power = thrust * flight.velocity / efficiency
            rows.append({"segment": segment["name"], "load_case": case["name"], "required_cl": required_cl,
                         "source_power_w": power, "energy_wh": power * segment["duration_s"] / 3600.0})
    required = max(sum(row["energy_wh"] for row in rows if row["load_case"] == case["name"]) for case in loaded)
    usable = available * (1.0 - mission.get("reserve_fraction", 0.0))
    return {"status": "pass" if required <= usable else "fail", "propulsion_type": "electric",
            "energy_wh": required, "available_after_reserve_wh": usable, "margin_wh": usable - required,
            "segments": rows, "assumption_source": mission["assumption_source"],
            "aerosandbox_version": asb.__version__, "priors": source_cards()}


def _close_fuel_mission(mission: dict, buildup: dict, loaded: list[dict], cl_max: float, area: float, drag: float) -> dict:
    engine_type = mission.get("engine_type") or "jet"
    fuel_avail = mission.get("fuel_available_kg")
    tsfc = mission.get("tsfc_kg_n_hr")
    bsfc = mission.get("bsfc_kg_kw_hr")
    eta_p = mission.get("propulsive_efficiency")
    if not fuel_avail or not mission.get("assumption_source"):
        return {"status": "unverified", "reason": "Fuel mission requires fuel_available_kg and assumption_source"}
    if engine_type == "jet" and not tsfc:
        return {"status": "unverified", "reason": "Jet fuel mission requires tsfc_kg_n_hr"}
    if engine_type in {"turboprop", "piston"} and (not bsfc or not eta_p):
        return {"status": "unverified", "reason": f"{engine_type} fuel mission requires bsfc_kg_kw_hr and propulsive_efficiency"}

    cd0 = float(buildup["drag"].get("parasite") or 0.0)
    cl_ref = float(buildup.get("lift") or 0.0)
    cdi_ref = float(buildup["drag"].get("induced") or 0.0)
    k_ind = (cdi_ref / (cl_ref * cl_ref)) if (abs(cl_ref) > 1e-3 and cdi_ref > 0) else 0.045

    case_results = []
    for case in loaded:
        m_cur = float(case["mass_kg"])
        m_start = m_cur
        seg_rows = []
        total_range_km = 0.0
        for seg in mission["segments"]:
            flight = _flight(seg["altitude_m"], seg["speed_m_s"])
            mach = float(flight.mach())
            cd_w, wave_gap = _resolve_wave_drag(mach, buildup, mission.get("cd_wave"))
            if wave_gap:
                return {"status": "unverified", "reason": wave_gap, "segment": seg["name"]}
            q = float(flight.dynamic_pressure())
            v = float(flight.velocity)
            gamma = asin(seg["climb_m_s"] / v)
            dt = float(seg["duration_s"])
            cl_req = (m_cur * G * cos(gamma)) / (q * area)
            if cl_req > cl_max:
                return {"status": "fail", "reason": "Required segment CL exceeds declared CLmax",
                        "required_cl": cl_req, "segment": seg["name"], "load_case": case["name"]}
            cd_seg = (cd0 + k_ind * cl_req * cl_req + float(cd_w)) if cd0 > 0 else drag
            ld_seg = cl_req / max(cd_seg, 1e-6)
            tw_seg = (cd_seg / max(cl_req, 1e-6)) * cos(gamma) + seg["climb_m_s"] / v
            if engine_type == "jet":
                c_t_s = float(tsfc) / 3600.0  # kg/(N*s)
                wf_ratio = exp(-c_t_s * G * dt * max(tw_seg, 0.0))
                m_end = m_cur * wf_ratio
            else:
                # 2-step midpoint integration for shaft-power Breguet fuel burn
                c_p_w = float(bsfc) / 3.6e6  # kg/(W*s)
                p_start = (m_cur * G * max(tw_seg, 0.0)) * v / float(eta_p)
                m_mid = max(m_cur - 0.5 * c_p_w * p_start * dt, 0.2 * m_start)
                cl_mid = (m_mid * G * cos(gamma)) / (q * area)
                cd_mid = (cd0 + k_ind * cl_mid * cl_mid + float(cd_w)) if cd0 > 0 else drag
                tw_mid = (cd_mid / max(cl_mid, 1e-6)) * cos(gamma) + seg["climb_m_s"] / v
                p_mid = (m_mid * G * max(tw_mid, 0.0)) * v / float(eta_p)
                m_end = max(m_cur - c_p_w * p_mid * dt, 0.1 * m_start)
                wf_ratio = m_end / m_cur
            fuel_used = m_cur - m_end
            total_range_km += (v * cos(gamma) * dt) / 1000.0
            seg_rows.append({
                "segment": seg["name"], "load_case": case["name"], "mach": round(mach, 4),
                "mass_start_kg": round(m_cur, 4), "mass_end_kg": round(m_end, 4),
                "weight_ratio": round(wf_ratio, 6), "fuel_burned_kg": round(fuel_used, 4),
                "required_cl": round(cl_req, 5), "cd": round(cd_seg, 6), "ld": round(ld_seg, 3),
                "cd_wave": round(float(cd_w), 6),
            })
            m_cur = m_end
        fuel_total = m_start - m_cur
        case_results.append({
            "load_case": case["name"], "mtow_kg": round(m_start, 4), "landing_mass_kg": round(m_cur, 4),
            "fuel_burned_kg": round(fuel_total, 4), "fuel_mass_fraction": round(fuel_total / m_start, 5),
            "range_km": round(total_range_km, 3), "segments": seg_rows,
        })

    worst = max(case_results, key=lambda c: c["fuel_burned_kg"])
    usable_fuel = float(fuel_avail) * (1.0 - float(mission.get("reserve_fraction", 0.0)))
    req_fuel = worst["fuel_burned_kg"]
    return {
        "status": "pass" if req_fuel <= usable_fuel else "fail",
        "propulsion_type": "fuel", "engine_type": engine_type,
        "fuel_required_kg": req_fuel, "fuel_available_after_reserve_kg": round(usable_fuel, 4),
        "fuel_margin_kg": round(usable_fuel - req_fuel, 4),
        "fuel_mass_fraction": worst["fuel_mass_fraction"],
        "range_km": worst["range_km"],
        "cases": case_results, "segments": worst["segments"],
        "assumption_source": mission["assumption_source"],
        "aerosandbox_version": asb.__version__, "priors": source_cards(),
    }


def _close_evtol_mission(mission: dict, buildup: dict, loaded: list[dict], cl_max: float, area: float, drag: float, baseline: dict | None) -> dict:
    available = mission.get("energy_available_wh")
    eta_cruise = mission.get("propulsive_efficiency")
    dl = mission.get("hover_disk_loading_pa")
    fm = mission.get("figure_of_merit")
    eta_hover = float(mission.get("hover_drivetrain_efficiency") or 0.85)
    if not available or not eta_cruise or not dl or not fm or not mission.get("assumption_source"):
        return {"status": "unverified", "reason": "eVTOL mission requires energy_available_wh, propulsive_efficiency, hover_disk_loading_pa, figure_of_merit, and assumption_source"}

    cd0 = float(buildup["drag"].get("parasite") or 0.0)
    cl_ref = float(buildup.get("lift") or 0.0)
    cdi_ref = float(buildup["drag"].get("induced") or 0.0)
    k_ind = (cdi_ref / (cl_ref * cl_ref)) if (abs(cl_ref) > 1e-3 and cdi_ref > 0) else 0.045

    rows = []
    for case in loaded:
        weight = float(case["mass_kg"]) * G
        for seg in mission["segments"]:
            kind = seg.get("kind") or ("hover" if seg["speed_m_s"] <= 2.0 else "cruise")
            flight = _flight(seg["altitude_m"], max(float(seg["speed_m_s"]), 0.5))
            rho = float(flight.atmosphere.density())
            p_hover = (weight / float(fm)) * sqrt(float(dl) / (2.0 * rho)) / eta_hover
            if kind == "hover":
                power = p_hover + weight * max(float(seg.get("climb_m_s", 0.0)), 0.0) / (float(fm) * eta_hover)
                req_cl = None
            elif kind == "transition":
                q = float(flight.dynamic_pressure())
                req_cl = min(cl_max, weight / max(q * area, 1e-6))
                p_fwd = (q * area * drag + weight * float(seg.get("climb_m_s", 0.0)) / float(flight.velocity)) * float(flight.velocity) / float(eta_cruise)
                power = 0.5 * p_hover + 0.5 * p_fwd
            else:
                q = float(flight.dynamic_pressure())
                v = float(flight.velocity)
                gamma = asin(float(seg.get("climb_m_s", 0.0)) / v)
                req_cl = weight * cos(gamma) / (q * area)
                if req_cl > cl_max:
                    return {"status": "fail", "reason": "eVTOL cruise segment CL exceeds declared CLmax",
                            "required_cl": req_cl, "segment": seg["name"], "load_case": case["name"]}
                cd_seg = (cd0 + k_ind * req_cl * req_cl) if cd0 > 0 else drag
                thrust = q * area * cd_seg + weight * float(seg.get("climb_m_s", 0.0)) / v
                power = thrust * v / float(eta_cruise)
            rows.append({
                "segment": seg["name"], "kind": kind, "load_case": case["name"],
                "required_cl": round(req_cl, 5) if req_cl is not None else None,
                "source_power_w": round(power, 3), "energy_wh": round(power * float(seg["duration_s"]) / 3600.0, 4),
            })

    required = max(sum(r["energy_wh"] for r in rows if r["load_case"] == case["name"]) for case in loaded)
    usable = float(available) * (1.0 - float(mission.get("reserve_fraction", 0.0)))
    mode_binding = mission.get("mode_binding")
    mode_check: dict[str, Any] | None = None
    if isinstance(mode_binding, dict):
        native_modes = ((baseline or {}).get("native_configuration") or {}).get("modes") or []
        known_ids = {m.get("id") for m in native_modes if isinstance(m, dict)}
        known_names = {m.get("name") for m in native_modes if isinstance(m, dict)}
        hover_m = mode_binding.get("hover_mode")
        cruise_m = mode_binding.get("cruise_mode")
        mode_check = {
            "hover_mode": hover_m, "cruise_mode": cruise_m,
            "hover_bound": (hover_m in known_ids or hover_m in known_names) if hover_m else False,
            "cruise_bound": (cruise_m in known_ids or cruise_m in known_names) if cruise_m else False,
            "available_native_modes": sorted(x for x in known_names if x),
        }
    return {
        "status": "pass" if required <= usable else "fail",
        "propulsion_type": "evtol",
        "energy_wh": round(required, 4), "available_after_reserve_wh": round(usable, 4),
        "margin_wh": round(usable - required, 4),
        "hover_disk_loading_pa": float(dl), "figure_of_merit": float(fm),
        "mode_binding": mode_check, "segments": rows,
        "assumption_source": mission["assumption_source"],
        "aerosandbox_version": asb.__version__, "priors": source_cards(),
    }


def mission_closure(mission: dict | None, buildup: dict, loaded: list[dict], cl_max: float, baseline: dict | None = None) -> dict[str, Any]:
    if not mission or not mission.get("segments"):
        return {"status": "unverified", "reason": "Define mission segments"}
    drag = buildup["drag"].get("total")
    flow = buildup.get("condition") or {}
    if drag is None or not loaded:
        return {"status": "unverified", "reason": "Complete native drag, flow and MassProp before closing mission"}
    if buildup["length_unit"] != "m":
        return {"status": "unverified", "reason": "Mission screening requires SI native reference and flow"}
    area = buildup["reference"]["sref"]
    prop_type = mission.get("propulsion_type") or "electric"
    if prop_type == "fuel":
        return _close_fuel_mission(mission, buildup, loaded, cl_max, area, drag)
    if prop_type == "evtol":
        return _close_evtol_mission(mission, buildup, loaded, cl_max, area, drag, baseline)
    return _close_electric_mission(mission, buildup, loaded, cl_max, area, drag, flow)
