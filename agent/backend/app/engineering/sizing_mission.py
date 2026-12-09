"""Multi-propulsion mission closure solvers (electric, fuel, eVTOL, hybrid, unpowered)."""
from __future__ import annotations

from math import asin, cos, exp, isclose, pi, sqrt
from typing import Any

import aerosandbox as asb

from .atmosphere import DEFAULT_HYBRID_POWER_RATIO, shroud_power_reduction_factor
from .fidelity import fidelity_card


def _derived_k_induced(buildup: dict, *, default_e: float = 0.80, fallback: float = 0.045) -> float:
    """Derive parabolic induced drag factor k from native VSPAERO CDi/CL^2 or geometry AR."""
    cl_ref = float(buildup.get("lift") or 0.0)
    cdi_ref = float((buildup.get("drag") or {}).get("induced") or 0.0)
    if abs(cl_ref) > 1e-3 and cdi_ref > 0.0:
        return cdi_ref / (cl_ref * cl_ref)
    ref = buildup.get("reference") or {}
    bref = float(ref.get("bref") or 0.0)
    sref = float(ref.get("sref") or 0.0)
    if bref > 0.0 and sref > 0.0:
        ar = (bref * bref) / sref
        if ar > 0.5:
            return 1.0 / (pi * ar * default_e)
    return fallback


_NON_RANGE_KINDS = frozenset({"hover", "loiter", "reserve"})


def _segment_kind(seg: dict) -> str:
    return str(seg.get("kind") or ("hover" if float(seg.get("speed_m_s", 0.0)) <= 2.0 else "cruise")).strip().lower()


def _counts_toward_range(seg: dict, kind: str) -> bool:
    explicit = seg.get("counts_toward_range")
    if explicit is not None:
        return bool(explicit)
    return kind not in _NON_RANGE_KINDS


def _segment_tsfc(seg: dict, mission: dict, base_tsfc: float) -> float:
    override = seg.get("tsfc_override_kg_n_hr")
    if override is not None and float(override) > 0.0:
        return float(override)
    if seg.get("afterburner"):
        mult = float(mission.get("afterburner_tsfc_multiplier") or 1.85)
        return float(base_tsfc) * mult
    return float(base_tsfc)


def _hover_rotor_shaft_power_w(
    weight_n: float,
    rho: float,
    dl_pa: float,
    fm: float,
    climb_m_s: float,
    *,
    shroud_area_ratio: float | None = None,
) -> float:
    """Actuator-disk momentum theory axial-climb + hover profile shaft power [W].

    In axial climb (Vc >= 0), ideal power is T * (Vc/2 + sqrt((Vc/2)^2 + vh^2))
    so potential climb work T*Vc is NOT divided by figure of merit FM, while
    profile losses remain T * vh * (1/FM - 1). Reduces exactly to T*vh/FM at Vc=0.
    When `shroud_area_ratio` (Ae/Amin) is provided, applies lip-adjusted shrouded
    momentum reduction factor `min(1.55, max(1.0, 0.90 * sqrt(2 * sigma_d)))`.
    """
    v_h = sqrt(float(dl_pa) / max(2.0 * rho, 1e-6))
    shroud_div = shroud_power_reduction_factor(shroud_area_ratio)
    v_h_eff = v_h / shroud_div
    v_c = max(0.0, float(climb_m_s))
    p_ideal = weight_n * (0.5 * v_c + sqrt((0.5 * v_c) ** 2 + v_h_eff * v_h_eff))
    p_profile = weight_n * v_h_eff * max(0.0, (1.0 / float(fm)) - 1.0)
    return p_ideal + p_profile


def _safe_flight_path_angle(climb_m_s: float, speed_m_s: float) -> float | None:
    if speed_m_s <= 1e-6 or abs(climb_m_s) >= speed_m_s:
        return None
    return asin(climb_m_s / speed_m_s)


def _empty_mass_floor_kg(buildup: dict, m_start: float) -> float:
    native_empty = float((buildup.get("mass") or {}).get("mass_kg") or 0.0)
    if 0.0 < native_empty < m_start:
        return max(0.1 * m_start, native_empty)
    return 0.1 * m_start


def _apply_payload_drop(
    m_after_burn: float,
    drop_kg: float,
    floor_kg: float,
    seg_name: str,
    case_name: str,
) -> tuple[float, dict | None]:
    if drop_kg <= 0.0:
        return m_after_burn, None
    m_next = m_after_burn - drop_kg
    if m_next < floor_kg - 1e-6:
        return m_after_burn, {
            "status": "fail",
            "reason": (
                f"Segment '{seg_name}' payload_drop_kg ({drop_kg:.2f} kg) drives remaining mass "
                f"({m_next:.2f} kg) below empty-mass floor ({floor_kg:.2f} kg)"
            ),
            "segment": seg_name,
            "load_case": case_name,
        }
    return m_next, None


def _combat_range_fields(
    outbound_km: float,
    inbound_km: float,
    total_km: float,
    reached_turnaround: bool,
    has_combat_marker: bool,
) -> dict[str, float]:
    out: dict[str, float] = {}
    if reached_turnaround:
        out["outbound_range_km"] = round(outbound_km, 3)
        out["inbound_range_km"] = round(inbound_km, 3)
        if inbound_km > 0.0:
            out["combat_radius_km"] = round(min(outbound_km, inbound_km), 3)
    elif has_combat_marker and total_km > 0.0:
        out["combat_radius_km"] = round(0.5 * total_km, 3)
    return out


def _mission_range_summary(segments: list[dict]) -> tuple[float, dict[str, float]]:
    total_km = 0.0
    outbound_km = 0.0
    inbound_km = 0.0
    reached_turnaround = False
    has_combat_marker = False
    for seg in segments:
        kind = _segment_kind(seg)
        v_s = float(seg["speed_m_s"])
        c_s = float(seg.get("climb_m_s", 0.0))
        drop_kg = float(seg.get("payload_drop_kg") or 0.0)
        if kind in {"dash", "loiter"} or drop_kg > 0.0:
            has_combat_marker = True
        seg_dist_km = 0.0
        if _counts_toward_range(seg, kind) and v_s > 0.0:
            g_s = _safe_flight_path_angle(c_s, v_s)
            cos_g = cos(g_s) if g_s is not None else 1.0
            seg_dist_km = (v_s * cos_g * float(seg["duration_s"])) / 1000.0
        total_km += seg_dist_km
        if not reached_turnaround:
            outbound_km += seg_dist_km
        else:
            inbound_km += seg_dist_km
        if drop_kg > 0.0:
            reached_turnaround = True
    return total_km, _combat_range_fields(outbound_km, inbound_km, total_km, reached_turnaround, has_combat_marker)


def close_electric_mission(
    mission: dict, buildup: dict, loaded: list[dict], cl_max: float, area: float, drag: float, flow: dict,
    *, flight_fn: Any, wave_fn: Any, source_cards_fn: Any, g: float,
) -> dict:
    efficiency = mission.get("propulsive_efficiency")
    available = mission.get("energy_available_wh")
    if not efficiency or not available or not mission.get("assumption_source"):
        return {"status": "unverified", "reason": "Supply sourced propulsion efficiency and usable pack energy"}
    cd0 = float(buildup["drag"].get("parasite") or 0.0)
    buildup_wave = float(buildup["drag"].get("wave") or 0.0)
    k_ind = _derived_k_induced(buildup)
    dl = mission.get("hover_disk_loading_pa")
    fm = mission.get("figure_of_merit")
    eta_hover = float(mission.get("hover_drivetrain_efficiency") or 0.85)
    shroud_ratio = mission.get("shroud_area_ratio")
    off_design_segments: list[str] = []
    rows = []
    for case in loaded:
        m_cur = float(case["mass_kg"])
        m_start = m_cur
        floor_kg = _empty_mass_floor_kg(buildup, m_start)
        for segment in mission["segments"]:
            weight = m_cur * g
            kind = _segment_kind(segment)
            v_raw = float(segment["speed_m_s"])
            climb_raw = float(segment.get("climb_m_s", 0.0))
            dt = float(segment["duration_s"])
            drop_kg = float(segment.get("payload_drop_kg") or 0.0)
            if kind in {"hover", "transition"}:
                if not dl or not fm or float(dl) <= 0.0 or float(fm) <= 0.0:
                    return {
                        "status": "unverified",
                        "reason": f"Segment '{segment['name']}' ({kind}) requires positive hover_disk_loading_pa and figure_of_merit",
                        "segment": segment["name"],
                    }
                flight = flight_fn(segment["altitude_m"], max(v_raw, 0.5))
                rho = flight.rho_kg_m3
                p_hover = _hover_rotor_shaft_power_w(
                    weight, rho, float(dl), float(fm), climb_raw, shroud_area_ratio=shroud_ratio,
                ) / eta_hover
                if kind == "hover":
                    power = p_hover
                    req_cl = None
                else:
                    q = flight.dynamic_pressure_pa
                    req_cl = min(cl_max, weight / max(q * area, 1e-6))
                    cd_tr = (cd0 + k_ind * req_cl * req_cl) if cd0 > 0 else drag
                    p_fwd = max(0.0, q * area * cd_tr * flight.speed_m_s + weight * climb_raw) / float(efficiency)
                    power = 0.5 * p_hover + 0.5 * p_fwd
                m_next, drop_err = _apply_payload_drop(m_cur, drop_kg, floor_kg, segment["name"], case["name"])
                if drop_err is not None:
                    return drop_err
                rows.append({
                    "segment": segment["name"], "kind": kind, "load_case": case["name"],
                    "required_cl": round(req_cl, 5) if req_cl is not None else None,
                    "source_power_w": round(power, 3), "energy_wh": round(power * dt / 3600.0, 4),
                    **({"payload_dropped_kg": round(drop_kg, 4)} if drop_kg > 0.0 else {}),
                })
                m_cur = m_next
                continue

            flight = flight_fn(segment["altitude_m"], v_raw)
            mach = flight.mach
            cd_w, wave_gap = wave_fn(mach, buildup, mission.get("cd_wave"))
            if wave_gap:
                return {"status": "unverified", "reason": wave_gap, "segment": segment["name"]}
            gamma = _safe_flight_path_angle(climb_raw, flight.speed_m_s)
            if gamma is None:
                return {"status": "fail", "reason": "Segment climb_m_s magnitude equals or exceeds airspeed",
                        "segment": segment["name"], "load_case": case["name"]}
            q = flight.dynamic_pressure_pa
            required_cl = weight * cos(gamma) / (q * area)
            if required_cl > cl_max:
                return {"status": "fail", "reason": "Required segment CL exceeds the declared CLmax",
                        "required_cl": required_cl, "segment": segment["name"], "load_case": case["name"]}
            matches_point = all(
                flow.get(key) is not None and isclose(value, float(flow[key]), rel_tol=tol)
                for key, value, tol in (
                    ("mach", mach, 0.02), ("rho", flight.rho_kg_m3, 0.02),
                    ("vinf", flight.speed_m_s, 0.01), ("cl", required_cl, 0.02),
                )
            )
            if matches_point:
                cd_seg = drag + max(0.0, float(cd_w) - buildup_wave)
            elif cd0 > 0.0:
                cd_seg = cd0 + k_ind * required_cl * required_cl + float(cd_w)
                if segment["name"] not in off_design_segments:
                    off_design_segments.append(segment["name"])
            else:
                return {"status": "unverified", "reason": "Segment lift and flow require a matching converged native point or ParasiteDrag polar",
                        "required_cl": required_cl, "segment": segment["name"], "load_case": case["name"]}
            thrust = max(0.0, q * area * cd_seg + weight * climb_raw / flight.speed_m_s)
            power = thrust * flight.speed_m_s / float(efficiency)
            m_next, drop_err = _apply_payload_drop(m_cur, drop_kg, floor_kg, segment["name"], case["name"])
            if drop_err is not None:
                return drop_err
            rows.append({
                "segment": segment["name"], "kind": kind, "load_case": case["name"],
                "mach": round(mach, 4), "required_cl": round(required_cl, 5),
                "cd": round(cd_seg, 6), "cd_wave": round(float(cd_w), 6),
                "source_power_w": round(power, 3), "energy_wh": round(power * dt / 3600.0, 4),
                **({"payload_dropped_kg": round(drop_kg, 4)} if drop_kg > 0.0 else {}),
            })
            m_cur = m_next
    required = max(sum(row["energy_wh"] for row in rows if row["load_case"] == case["name"]) for case in loaded)
    total_range_km, combat_fields = _mission_range_summary(mission["segments"])
    usable = float(available) * (1.0 - float(mission.get("reserve_fraction", 0.0)))
    extra_lim = (
        [f"Off-design segment(s) {off_design_segments} evaluated via parabolic polar (CD0 + k*CL^2 + CDw) anchored to native buildup."]
        if off_design_segments else None
    )
    return {
        "status": "pass" if required <= usable else "fail", "propulsion_type": "electric",
        "energy_wh": round(required, 4), "available_after_reserve_wh": round(usable, 4),
        "margin_wh": round(usable - required, 4),
        "range_km": round(total_range_km, 3),
        **combat_fields,
        "segments": rows, "assumption_source": mission["assumption_source"],
        "aerosandbox_version": asb.__version__, "priors": source_cards_fn(),
        "fidelity": fidelity_card("mission_closure", extra_limitations=extra_lim),
    }


def close_fuel_mission(
    mission: dict, buildup: dict, loaded: list[dict], cl_max: float, area: float, drag: float,
    *, flight_fn: Any, wave_fn: Any, source_cards_fn: Any, g: float,
) -> dict:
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
    k_ind = _derived_k_induced(buildup)
    dl = mission.get("hover_disk_loading_pa")
    fm = mission.get("figure_of_merit")
    eta_hover = float(mission.get("hover_drivetrain_efficiency") or 0.92)
    shroud_ratio = mission.get("shroud_area_ratio")
    suckdown = min(0.35, max(0.0, float(mission.get("hover_suckdown_fraction") or 0.0)))

    case_results = []
    for case in loaded:
        m_cur = float(case["mass_kg"])
        m_start = m_cur
        floor_kg = _empty_mass_floor_kg(buildup, m_start)
        fuel_burned_total = 0.0
        payload_dropped_total = 0.0
        seg_rows = []
        total_range_km = 0.0
        outbound_range_km = 0.0
        inbound_range_km = 0.0
        reached_turnaround = False
        has_combat_marker = False
        for seg in mission["segments"]:
            kind = _segment_kind(seg)
            dt = float(seg["duration_s"])
            climb_raw = float(seg.get("climb_m_s", 0.0))
            v_raw = float(seg["speed_m_s"])
            drop_kg = float(seg.get("payload_drop_kg") or 0.0)
            if kind in {"dash", "loiter"} or drop_kg > 0.0:
                has_combat_marker = True
            if kind in {"hover", "transition"}:
                flight = flight_fn(seg["altitude_m"], max(v_raw, 0.5))
                rho = flight.rho_kg_m3
                q_tr = flight.dynamic_pressure_pa
                req_cl_tr: float | None = None
                if engine_type == "jet":
                    # Vectored-jet VTOL hover requires no rotor disk loading; apply hover TSFC & suckdown penalty.
                    base_hover_tsfc = float(mission.get("hover_tsfc_kg_n_hr") or (float(tsfc) * 1.15))
                    seg_tsfc = _segment_tsfc(seg, mission, base_hover_tsfc)
                    c_t_s = seg_tsfc / 3600.0
                    # Hover thrust T = W / (1 - suckdown) with +5% axial climb margin when climb_m_s > 0.
                    t_over_w_hover = (1.0 / max(1.0 - suckdown, 0.5)) * (1.05 if climb_raw > 0.0 else 1.0)
                    if kind == "transition":
                        req_cl_tr = min(cl_max, (m_cur * g) / max(q_tr * area, 1e-6))
                        cd_tr = (cd0 + k_ind * req_cl_tr * req_cl_tr) if cd0 > 0 else drag
                        tw_fwd = max(0.0, (q_tr * area * cd_tr) / max(m_cur * g, 1e-6) + climb_raw / max(flight.speed_m_s, 1.0))
                        tw_eff = 0.5 * t_over_w_hover + 0.5 * tw_fwd
                    else:
                        tw_eff = t_over_w_hover
                    wf_ratio = exp(-c_t_s * g * dt * tw_eff)
                    m_end = m_cur * wf_ratio
                else:
                    if not dl or not fm or float(dl) <= 0.0 or float(fm) <= 0.0:
                        return {
                            "status": "unverified",
                            "reason": f"Segment '{seg['name']}' ({kind}) requires positive hover_disk_loading_pa and figure_of_merit",
                            "segment": seg["name"],
                        }
                    c_p_w = float(bsfc) / 3.6e6

                    def _prop_vtol_power(
                        mass_val: float,
                        _rho: float = rho,
                        _q: float = q_tr,
                        _v: float = flight.speed_m_s,
                        _climb: float = climb_raw,
                        _kind: str = kind,
                    ) -> tuple[float, float | None]:
                        p_hov = _hover_rotor_shaft_power_w(
                            mass_val * g, _rho, float(dl), float(fm), _climb, shroud_area_ratio=shroud_ratio,
                        ) / eta_hover
                        if _kind == "hover":
                            return p_hov, None
                        cl_v = min(cl_max, (mass_val * g) / max(_q * area, 1e-6))
                        cd_v = (cd0 + k_ind * cl_v * cl_v) if cd0 > 0 else drag
                        p_fwd = max(0.0, _q * area * cd_v * _v + mass_val * g * _climb) / float(eta_p)
                        return 0.5 * p_hov + 0.5 * p_fwd, cl_v

                    p_start, req_cl_tr = _prop_vtol_power(m_cur)
                    m_mid = max(m_cur - 0.5 * c_p_w * p_start * dt, 0.2 * m_start)
                    p_mid, _ = _prop_vtol_power(m_mid)
                    m_end = max(m_cur - c_p_w * p_mid * dt, 0.1 * m_start)
                    wf_ratio = m_end / m_cur
                fuel_used = m_cur - m_end
                fuel_burned_total += fuel_used
                seg_dist_km = ((v_raw * dt) / 1000.0) if (_counts_toward_range(seg, kind) and v_raw > 0.0) else 0.0
                total_range_km += seg_dist_km
                if not reached_turnaround:
                    outbound_range_km += seg_dist_km
                else:
                    inbound_range_km += seg_dist_km
                m_after_drop, drop_err = _apply_payload_drop(m_end, drop_kg, floor_kg, seg["name"], case["name"])
                if drop_err is not None:
                    return drop_err
                if drop_kg > 0.0:
                    payload_dropped_total += drop_kg
                    reached_turnaround = True
                seg_rows.append({
                    "segment": seg["name"], "kind": kind, "load_case": case["name"], "mach": round(flight.mach, 4),
                    "mass_start_kg": round(m_cur, 4), "mass_end_kg": round(m_after_drop, 4),
                    "weight_ratio": round(wf_ratio, 6), "fuel_burned_kg": round(fuel_used, 4),
                    **({"payload_dropped_kg": round(drop_kg, 4)} if drop_kg > 0.0 else {}),
                    "required_cl": round(req_cl_tr, 5) if req_cl_tr is not None else None,
                    "cd": None, "ld": None, "cd_wave": 0.0,
                })
                m_cur = m_after_drop
                continue

            flight = flight_fn(seg["altitude_m"], v_raw)
            mach = flight.mach
            cd_w, wave_gap = wave_fn(mach, buildup, mission.get("cd_wave"))
            if wave_gap:
                return {"status": "unverified", "reason": wave_gap, "segment": seg["name"]}
            q = flight.dynamic_pressure_pa
            v = flight.speed_m_s
            gamma = _safe_flight_path_angle(climb_raw, v)
            if gamma is None:
                return {"status": "fail", "reason": "Segment climb_m_s magnitude equals or exceeds airspeed",
                        "segment": seg["name"], "load_case": case["name"]}
            cl_req = (m_cur * g * cos(gamma)) / (q * area)
            if cl_req > cl_max:
                return {"status": "fail", "reason": "Required segment CL exceeds declared CLmax",
                        "required_cl": cl_req, "segment": seg["name"], "load_case": case["name"]}
            cd_seg = (cd0 + k_ind * cl_req * cl_req + float(cd_w)) if cd0 > 0 else drag
            ld_seg = cl_req / max(cd_seg, 1e-6)
            raw_tw = (cd_seg / max(cl_req, 1e-6)) * cos(gamma) + climb_raw / v
            # Idle thrust floor (~5% of level-flight drag) prevents unphysical zero burn during fuel-engine descents.
            idle_floor = (0.05 * (cd_seg / max(cl_req, 1e-6))) if kind == "descent" else 0.0
            tw_seg = max(raw_tw, idle_floor)
            if engine_type == "jet":
                seg_tsfc = _segment_tsfc(seg, mission, float(tsfc))
                c_t_s = seg_tsfc / 3600.0
                wf_ratio = exp(-c_t_s * g * dt * max(tw_seg, 0.0))
                m_end = m_cur * wf_ratio
            else:
                c_p_w = float(bsfc) / 3.6e6
                p_start = (m_cur * g * max(tw_seg, 0.0)) * v / float(eta_p)
                m_mid = max(m_cur - 0.5 * c_p_w * p_start * dt, 0.2 * m_start)
                cl_mid = (m_mid * g * cos(gamma)) / (q * area)
                cd_mid = (cd0 + k_ind * cl_mid * cl_mid + float(cd_w)) if cd0 > 0 else drag
                raw_tw_mid = (cd_mid / max(cl_mid, 1e-6)) * cos(gamma) + climb_raw / v
                tw_mid = max(raw_tw_mid, idle_floor)
                p_mid = (m_mid * g * max(tw_mid, 0.0)) * v / float(eta_p)
                m_end = max(m_cur - c_p_w * p_mid * dt, 0.1 * m_start)
                wf_ratio = m_end / m_cur
            fuel_used = m_cur - m_end
            fuel_burned_total += fuel_used
            seg_dist_km = ((v * cos(gamma) * dt) / 1000.0) if _counts_toward_range(seg, kind) else 0.0
            total_range_km += seg_dist_km
            if not reached_turnaround:
                outbound_range_km += seg_dist_km
            else:
                inbound_range_km += seg_dist_km
            m_after_drop, drop_err = _apply_payload_drop(m_end, drop_kg, floor_kg, seg["name"], case["name"])
            if drop_err is not None:
                return drop_err
            if drop_kg > 0.0:
                payload_dropped_total += drop_kg
                reached_turnaround = True
            seg_rows.append({
                "segment": seg["name"], "kind": kind, "load_case": case["name"], "mach": round(mach, 4),
                "mass_start_kg": round(m_cur, 4), "mass_end_kg": round(m_after_drop, 4),
                "weight_ratio": round(wf_ratio, 6), "fuel_burned_kg": round(fuel_used, 4),
                **({"payload_dropped_kg": round(drop_kg, 4)} if drop_kg > 0.0 else {}),
                **({"afterburner": True} if seg.get("afterburner") else {}),
                "required_cl": round(cl_req, 5), "cd": round(cd_seg, 6), "ld": round(ld_seg, 3),
                "cd_wave": round(float(cd_w), 6),
            })
            m_cur = m_after_drop
        combat_fields = _combat_range_fields(
            outbound_range_km, inbound_range_km, total_range_km, reached_turnaround, has_combat_marker
        )
        case_results.append({
            "load_case": case["name"], "mtow_kg": round(m_start, 4), "landing_mass_kg": round(m_cur, 4),
            "fuel_burned_kg": round(fuel_burned_total, 4),
            "fuel_mass_fraction": round(fuel_burned_total / m_start, 5),
            **({"payload_dropped_kg": round(payload_dropped_total, 4)} if payload_dropped_total > 0.0 else {}),
            "range_km": round(total_range_km, 3),
            **combat_fields,
            "segments": seg_rows,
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
        **{k: worst[k] for k in ("combat_radius_km", "outbound_range_km", "inbound_range_km") if k in worst},
        "cases": case_results, "segments": worst["segments"],
        "assumption_source": mission["assumption_source"],
        "aerosandbox_version": asb.__version__, "priors": source_cards_fn(),
        "fidelity": fidelity_card("mission_closure"),
    }


def close_hybrid_mission(
    mission: dict, buildup: dict, loaded: list[dict], cl_max: float, area: float, drag: float,
    *, flight_fn: Any, wave_fn: Any, source_cards_fn: Any, g: float,
) -> dict:
    """Close a parallel-hybrid mission splitting shaft/thrust power between fuel engine and electric battery."""
    engine_type = mission.get("engine_type") or "turboprop"
    fuel_avail = mission.get("fuel_available_kg")
    energy_avail = mission.get("energy_available_wh")
    eta_p = mission.get("propulsive_efficiency")
    hp = float(mission.get("hybrid_power_ratio") if mission.get("hybrid_power_ratio") is not None else DEFAULT_HYBRID_POWER_RATIO)
    tsfc = mission.get("tsfc_kg_n_hr")
    bsfc = mission.get("bsfc_kg_kw_hr")
    if not fuel_avail or not energy_avail or not eta_p or not mission.get("assumption_source"):
        return {"status": "unverified", "reason": "Hybrid mission requires fuel_available_kg, energy_available_wh, propulsive_efficiency, and assumption_source"}
    if engine_type == "jet" and not tsfc:
        return {"status": "unverified", "reason": "Hybrid jet mission requires tsfc_kg_n_hr"}
    if engine_type in {"turboprop", "piston"} and not bsfc:
        return {"status": "unverified", "reason": f"Hybrid {engine_type} mission requires bsfc_kg_kw_hr"}

    cd0 = float(buildup["drag"].get("parasite") or 0.0)
    k_ind = _derived_k_induced(buildup)
    eta_elec = float(eta_p) * 0.90
    dl = mission.get("hover_disk_loading_pa")
    fm = mission.get("figure_of_merit")
    eta_hover = float(mission.get("hover_drivetrain_efficiency") or 0.85)
    shroud_ratio = mission.get("shroud_area_ratio")
    suckdown = min(0.35, max(0.0, float(mission.get("hover_suckdown_fraction") or 0.0)))

    case_results = []
    for case in loaded:
        m_cur = float(case["mass_kg"])
        m_start = m_cur
        floor_kg = _empty_mass_floor_kg(buildup, m_start)
        fuel_burned_total = 0.0
        elec_wh_total = 0.0
        total_range_km = 0.0
        outbound_range_km = 0.0
        inbound_range_km = 0.0
        reached_turnaround = False
        has_combat_marker = False
        seg_rows = []
        for seg in mission["segments"]:
            kind = _segment_kind(seg)
            dt = float(seg["duration_s"])
            climb_raw = float(seg.get("climb_m_s", 0.0))
            v_raw = float(seg["speed_m_s"])
            drop_kg = float(seg.get("payload_drop_kg") or 0.0)
            if kind in {"dash", "loiter"} or drop_kg > 0.0:
                has_combat_marker = True
            if kind in {"hover", "transition"}:
                needs_rotor = (engine_type != "jet") or (hp > 0.0)
                if needs_rotor and (not dl or not fm or float(dl) <= 0.0 or float(fm) <= 0.0):
                    return {
                        "status": "unverified",
                        "reason": f"Segment '{seg['name']}' ({kind}) requires positive hover_disk_loading_pa and figure_of_merit",
                        "segment": seg["name"],
                    }
                flight = flight_fn(seg["altitude_m"], max(v_raw, 0.5))
                rho = flight.rho_kg_m3
                q_tr = flight.dynamic_pressure_pa
                req_cl_tr: float | None = None
                t_fwd_tr = 0.0
                if kind == "transition":
                    req_cl_tr = min(cl_max, (m_cur * g) / max(q_tr * area, 1e-6))
                    cd_tr = (cd0 + k_ind * req_cl_tr * req_cl_tr) if cd0 > 0 else drag
                    t_fwd_tr = max(0.0, q_tr * area * cd_tr + m_cur * g * (climb_raw / max(flight.speed_m_s, 1.0)))

                p_tot_start = (
                    _hover_rotor_shaft_power_w(
                        m_cur * g, rho, float(dl), float(fm), climb_raw, shroud_area_ratio=shroud_ratio,
                    )
                    if needs_rotor
                    else 0.0
                )
                p_elec_hov = (p_tot_start * hp) / eta_hover
                if kind == "transition":
                    p_elec_fwd = (t_fwd_tr * hp) * flight.speed_m_s / max(eta_elec, 1e-6)
                    p_elec_w = 0.5 * p_elec_hov + 0.5 * p_elec_fwd
                else:
                    p_elec_w = p_elec_hov
                seg_wh = p_elec_w * dt / 3600.0
                elec_wh_total += seg_wh
                if engine_type == "jet":
                    base_hover_tsfc = float(mission.get("hover_tsfc_kg_n_hr") or (float(tsfc) * 1.15))
                    seg_tsfc = _segment_tsfc(seg, mission, base_hover_tsfc)
                    t_hov_jet = ((m_cur * g * (1.0 - hp)) / max(1.0 - suckdown, 0.5)) * (1.05 if climb_raw > 0.0 else 1.0)
                    t_jet_eff = (0.5 * t_hov_jet + 0.5 * (t_fwd_tr * (1.0 - hp))) if kind == "transition" else t_hov_jet
                    fuel_used = (seg_tsfc / 3600.0) * t_jet_eff * dt
                else:
                    c_p_w = float(bsfc) / 3.6e6

                    def _hyb_prop_fuel_power(
                        mass_val: float,
                        _rho: float = rho,
                        _q: float = q_tr,
                        _v: float = flight.speed_m_s,
                        _climb: float = climb_raw,
                        _kind: str = kind,
                    ) -> float:
                        p_hov_f = (
                            _hover_rotor_shaft_power_w(
                                mass_val * g, _rho, float(dl), float(fm), _climb, shroud_area_ratio=shroud_ratio,
                            )
                            * (1.0 - hp)
                        ) / max(eta_hover, 0.5)
                        if _kind == "hover":
                            return p_hov_f
                        cl_v = min(cl_max, (mass_val * g) / max(_q * area, 1e-6))
                        cd_v = (cd0 + k_ind * cl_v * cl_v) if cd0 > 0 else drag
                        t_v = max(0.0, _q * area * cd_v + mass_val * g * (_climb / max(_v, 1.0)))
                        p_fwd_f = (t_v * (1.0 - hp)) * _v / max(float(eta_p), 1e-6)
                        return 0.5 * p_hov_f + 0.5 * p_fwd_f

                    p_fuel_start = _hyb_prop_fuel_power(m_cur)
                    m_mid = max(m_cur - 0.5 * c_p_w * p_fuel_start * dt, 0.2 * m_start)
                    fuel_used = c_p_w * _hyb_prop_fuel_power(m_mid) * dt
                m_end = max(m_cur - fuel_used, 0.1 * m_start)
                fuel_used = m_cur - m_end
                fuel_burned_total += fuel_used
                seg_dist_km = ((v_raw * dt) / 1000.0) if (_counts_toward_range(seg, kind) and v_raw > 0.0) else 0.0
                total_range_km += seg_dist_km
                if not reached_turnaround:
                    outbound_range_km += seg_dist_km
                else:
                    inbound_range_km += seg_dist_km
                m_after_drop, drop_err = _apply_payload_drop(m_end, drop_kg, floor_kg, seg["name"], case["name"])
                if drop_err is not None:
                    return drop_err
                if drop_kg > 0.0:
                    reached_turnaround = True
                seg_rows.append({
                    "segment": seg["name"], "kind": kind, "load_case": case["name"], "mach": round(flight.mach, 4),
                    "required_cl": round(req_cl_tr, 5) if req_cl_tr is not None else None, "cd": None,
                    "fuel_burned_kg": round(fuel_used, 4), "energy_wh": round(seg_wh, 4),
                    **({"payload_dropped_kg": round(drop_kg, 4)} if drop_kg > 0.0 else {}),
                })
                m_cur = m_after_drop
                continue

            flight = flight_fn(seg["altitude_m"], v_raw)
            mach = flight.mach
            cd_w, wave_gap = wave_fn(mach, buildup, mission.get("cd_wave"))
            if wave_gap:
                return {"status": "unverified", "reason": wave_gap, "segment": seg["name"]}
            q = flight.dynamic_pressure_pa
            v = flight.speed_m_s
            gamma = _safe_flight_path_angle(climb_raw, v)
            if gamma is None:
                return {"status": "fail", "reason": "Segment climb_m_s magnitude equals or exceeds airspeed",
                        "segment": seg["name"], "load_case": case["name"]}
            cl_req = (m_cur * g * cos(gamma)) / (q * area)
            if cl_req > cl_max:
                return {"status": "fail", "reason": "Required segment CL exceeds declared CLmax",
                        "required_cl": cl_req, "segment": seg["name"], "load_case": case["name"]}

            def _thrust_for_mass(
                mass_val: float,
                _gamma: float = gamma,
                _q: float = q,
                _cd_w: float = cd_w,
                _climb_raw: float = climb_raw,
                _v: float = v,
                _kind: str = kind,
            ) -> tuple[float, float, float]:
                cl_v = (mass_val * g * cos(_gamma)) / (_q * area)
                cd_v = (cd0 + k_ind * cl_v * cl_v + float(_cd_w)) if cd0 > 0 else drag
                drag_n = _q * area * cd_v
                raw_t = drag_n + mass_val * g * (_climb_raw / _v)
                idle_t = (0.05 * drag_n) if _kind == "descent" else 0.0
                return cl_v, cd_v, max(raw_t, idle_t)

            _, cd_seg, t_start = _thrust_for_mass(m_cur)
            if engine_type == "jet":
                seg_tsfc = _segment_tsfc(seg, mission, float(tsfc))
                fuel_est = (seg_tsfc / 3600.0) * (t_start * (1.0 - hp)) * dt
            else:
                seg_tsfc = 0.0
                fuel_est = (float(bsfc) / 3.6e6) * ((t_start * (1.0 - hp)) * v / max(float(eta_p), 1e-6)) * dt
            m_mid = max(m_cur - 0.5 * fuel_est, 0.2 * m_start)
            _, _, t_mid = _thrust_for_mass(m_mid)
            p_elec_w = (t_mid * hp) * v / max(eta_elec, 1e-6)
            seg_wh = p_elec_w * dt / 3600.0
            elec_wh_total += seg_wh
            if engine_type == "jet":
                fuel_used = (seg_tsfc / 3600.0) * (t_mid * (1.0 - hp)) * dt
            else:
                p_shaft_w = (t_mid * (1.0 - hp)) * v / max(float(eta_p), 1e-6)
                fuel_used = (float(bsfc) / 3.6e6) * p_shaft_w * dt
            m_end = max(m_cur - fuel_used, 0.1 * m_start)
            fuel_used = m_cur - m_end
            fuel_burned_total += fuel_used
            seg_dist_km = ((v * cos(gamma) * dt) / 1000.0) if _counts_toward_range(seg, kind) else 0.0
            total_range_km += seg_dist_km
            if not reached_turnaround:
                outbound_range_km += seg_dist_km
            else:
                inbound_range_km += seg_dist_km
            m_after_drop, drop_err = _apply_payload_drop(m_end, drop_kg, floor_kg, seg["name"], case["name"])
            if drop_err is not None:
                return drop_err
            if drop_kg > 0.0:
                reached_turnaround = True
            seg_rows.append({
                "segment": seg["name"], "kind": kind, "load_case": case["name"], "mach": round(mach, 4),
                "required_cl": round(cl_req, 5), "cd": round(cd_seg, 6),
                "fuel_burned_kg": round(fuel_used, 4), "energy_wh": round(seg_wh, 4),
                **({"payload_dropped_kg": round(drop_kg, 4)} if drop_kg > 0.0 else {}),
            })
            m_cur = m_after_drop
        combat_fields = _combat_range_fields(
            outbound_range_km, inbound_range_km, total_range_km, reached_turnaround, has_combat_marker
        )
        case_results.append({
            "load_case": case["name"], "mtow_kg": round(m_start, 4),
            "fuel_burned_kg": round(fuel_burned_total, 4), "energy_wh": round(elec_wh_total, 4),
            "range_km": round(total_range_km, 3),
            **combat_fields,
            "segments": seg_rows,
        })

    worst = max(case_results, key=lambda c: c["fuel_burned_kg"])
    reserve = float(mission.get("reserve_fraction", 0.0))
    usable_fuel = float(fuel_avail) * (1.0 - reserve)
    usable_wh = float(energy_avail) * (1.0 - reserve)
    req_fuel = worst["fuel_burned_kg"]
    req_wh = max(c["energy_wh"] for c in case_results)
    ok = (req_fuel <= usable_fuel) and (req_wh <= usable_wh)
    return {
        "status": "pass" if ok else "fail",
        "propulsion_type": "hybrid", "engine_type": engine_type, "hybrid_power_ratio": hp,
        "fuel_required_kg": req_fuel, "fuel_available_after_reserve_kg": round(usable_fuel, 4),
        "fuel_margin_kg": round(usable_fuel - req_fuel, 4),
        "energy_wh": round(req_wh, 4), "available_after_reserve_wh": round(usable_wh, 4),
        "margin_wh": round(usable_wh - req_wh, 4),
        "range_km": worst["range_km"],
        **{k: worst[k] for k in ("combat_radius_km", "outbound_range_km", "inbound_range_km") if k in worst},
        "cases": case_results, "segments": worst["segments"],
        "assumption_source": mission["assumption_source"],
        "aerosandbox_version": asb.__version__, "priors": source_cards_fn(),
        "fidelity": fidelity_card("mission_closure"),
    }


def close_unpowered_mission(
    mission: dict, buildup: dict, loaded: list[dict], cl_max: float, area: float, drag: float,
    *, flight_fn: Any, source_cards_fn: Any, g: float,
) -> dict:
    """Close an unpowered sailplane / glider mission via altitude-loss glide ratio & sink rate."""
    cd0 = float(buildup["drag"].get("parasite") or 0.0)
    k_ind = _derived_k_induced(buildup, default_e=0.85, fallback=0.015)
    rel_alt = float(mission.get("release_altitude_m") or max((float(s["altitude_m"]) for s in mission["segments"]), default=1000.0))
    rows = []
    worst_alt_loss = 0.0
    total_range_km = 0.0
    for case in loaded:
        weight = float(case["mass_kg"]) * g
        case_alt_loss = 0.0
        case_range_km = 0.0
        for seg in mission["segments"]:
            v_raw = float(seg["speed_m_s"])
            if v_raw <= 2.0 or _segment_kind(seg) == "hover":
                return {"status": "unverified", "reason": f"Unpowered glider segment '{seg['name']}' requires positive forward airspeed"}
            flight = flight_fn(seg["altitude_m"], v_raw)
            q = flight.dynamic_pressure_pa
            v = flight.speed_m_s
            dt = float(seg["duration_s"])
            cl_req = weight / max(q * area, 1e-6)
            if cl_req > cl_max:
                return {"status": "fail", "reason": "Glider segment CL exceeds declared CLmax",
                        "required_cl": cl_req, "segment": seg["name"], "load_case": case["name"]}
            cd_seg = (cd0 + k_ind * cl_req * cl_req) if cd0 > 0 else drag
            ld_seg = cl_req / max(cd_seg, 1e-6)
            sink_m_s = v / max(ld_seg, 1e-6)
            alt_loss = sink_m_s * dt
            case_alt_loss += alt_loss
            if _counts_toward_range(seg, _segment_kind(seg)):
                case_range_km += (v * dt) / 1000.0
            rows.append({
                "segment": seg["name"], "load_case": case["name"],
                "required_cl": round(cl_req, 5), "ld": round(ld_seg, 3),
                "sink_m_s": round(sink_m_s, 4), "altitude_loss_m": round(alt_loss, 2),
            })
        worst_alt_loss = max(worst_alt_loss, case_alt_loss)
        total_range_km = max(total_range_km, case_range_km)
    return {
        "status": "pass" if worst_alt_loss <= rel_alt else "fail",
        "propulsion_type": "unpowered",
        "release_altitude_m": round(rel_alt, 2),
        "altitude_loss_m": round(worst_alt_loss, 2),
        "altitude_margin_m": round(rel_alt - worst_alt_loss, 2),
        "range_km": round(total_range_km, 3),
        "segments": rows,
        "assumption_source": mission.get("assumption_source") or "Unpowered glider still-air polar",
        "aerosandbox_version": asb.__version__, "priors": source_cards_fn(),
        "fidelity": fidelity_card("mission_closure"),
    }


def close_evtol_mission(
    mission: dict, buildup: dict, loaded: list[dict], cl_max: float, area: float, drag: float, baseline: dict | None,
    *, flight_fn: Any, source_cards_fn: Any, g: float,
) -> dict:
    available = mission.get("energy_available_wh")
    eta_cruise = mission.get("propulsive_efficiency")
    dl = mission.get("hover_disk_loading_pa")
    fm = mission.get("figure_of_merit")
    eta_hover = float(mission.get("hover_drivetrain_efficiency") or 0.85)
    shroud_ratio = mission.get("shroud_area_ratio")
    if not available or not eta_cruise or not dl or not fm or not mission.get("assumption_source"):
        return {"status": "unverified", "reason": "eVTOL mission requires energy_available_wh, propulsive_efficiency, hover_disk_loading_pa, figure_of_merit, and assumption_source"}

    cd0 = float(buildup["drag"].get("parasite") or 0.0)
    k_ind = _derived_k_induced(buildup)

    rows = []
    total_range_km, combat_fields = _mission_range_summary(mission["segments"])

    for case in loaded:
        m_cur = float(case["mass_kg"])
        m_start = m_cur
        floor_kg = _empty_mass_floor_kg(buildup, m_start)
        for seg in mission["segments"]:
            weight = m_cur * g
            kind = _segment_kind(seg)
            climb_raw = float(seg.get("climb_m_s", 0.0))
            drop_kg = float(seg.get("payload_drop_kg") or 0.0)
            flight = flight_fn(seg["altitude_m"], max(float(seg["speed_m_s"]), 0.5))
            rho = flight.rho_kg_m3
            p_hover = _hover_rotor_shaft_power_w(
                weight, rho, float(dl), float(fm), climb_raw, shroud_area_ratio=shroud_ratio,
            ) / eta_hover
            if kind == "hover":
                power = p_hover
                req_cl = None
            elif kind == "transition":
                q = flight.dynamic_pressure_pa
                req_cl = min(cl_max, weight / max(q * area, 1e-6))
                cd_tr = (cd0 + k_ind * req_cl * req_cl) if cd0 > 0 else drag
                p_fwd = max(0.0, q * area * cd_tr * flight.speed_m_s + weight * climb_raw) / float(eta_cruise)
                power = 0.5 * p_hover + 0.5 * p_fwd
            else:
                q = flight.dynamic_pressure_pa
                v = flight.speed_m_s
                gamma = _safe_flight_path_angle(climb_raw, v)
                if gamma is None:
                    return {"status": "fail", "reason": "eVTOL cruise segment climb_m_s magnitude equals or exceeds airspeed",
                            "segment": seg["name"], "load_case": case["name"]}
                req_cl = weight * cos(gamma) / (q * area)
                if req_cl > cl_max:
                    return {"status": "fail", "reason": "eVTOL cruise segment CL exceeds declared CLmax",
                            "required_cl": req_cl, "segment": seg["name"], "load_case": case["name"]}
                cd_seg = (cd0 + k_ind * req_cl * req_cl) if cd0 > 0 else drag
                thrust = max(0.0, q * area * cd_seg + weight * climb_raw / v)
                power = thrust * v / float(eta_cruise)
            m_next, drop_err = _apply_payload_drop(m_cur, drop_kg, floor_kg, seg["name"], case["name"])
            if drop_err is not None:
                return drop_err
            rows.append({
                "segment": seg["name"], "kind": kind, "load_case": case["name"],
                "required_cl": round(req_cl, 5) if req_cl is not None else None,
                "source_power_w": round(power, 3), "energy_wh": round(power * float(seg["duration_s"]) / 3600.0, 4),
                **({"payload_dropped_kg": round(drop_kg, 4)} if drop_kg > 0.0 else {}),
            })
            m_cur = m_next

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
        "range_km": round(total_range_km, 3),
        **combat_fields,
        "hover_disk_loading_pa": float(dl), "figure_of_merit": float(fm),
        "mode_binding": mode_check, "segments": rows,
        "assumption_source": mission["assumption_source"],
        "aerosandbox_version": asb.__version__, "priors": source_cards_fn(),
        "fidelity": fidelity_card("mission_closure"),
    }
