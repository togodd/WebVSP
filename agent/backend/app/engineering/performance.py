"""Conceptual aircraft performance orchestrator & public facade (Phase A · M3/M4).

Dispatches across all 8 vehicle classes × 5 propulsion types using modular SciPy-backed solvers:
  - Applicability classifier: `applicability.py`
  - Subsonic fixed-wing & eVTOL: `performance_subsonic.py`
  - C4 Glider / Helicopter / Hybrid / Supersonic: `performance_{glider,helicopter,hybrid,supersonic}.py`
  - DAPCA-IV conceptual cost: `cost_dapca.py`

All internal math uses SI units; callers convert for display only.
"""
from __future__ import annotations

from math import pi, sqrt
from typing import Any

from .applicability import classify_applicability as classify_applicability
from .atmosphere import G0, RHO0, isa_atmosphere
from .cost_dapca import compute_dapca_iv
from .fidelity import fidelity_card
from .performance_glider import analyze_glider_performance
from .performance_helicopter import analyze_helicopter_performance
from .performance_hybrid import analyze_hybrid_performance
from .performance_subsonic import (
    compute_climb_ceiling,
    compute_field_performance,
    compute_flight_envelope,
    compute_payload_range,
)
from .performance_supersonic import analyze_supersonic_performance
from .taxonomy import resolve_vehicle_taxonomy
from .transition import evaluate_regime_extensions
from .units import convert


def _performance_status(
    family: str,
    provenance: dict[str, str],
    *,
    cruise_mach: float,
    buildup: dict[str, Any] | None,
    has_wave: bool,
    spec: dict[str, Any],
) -> tuple[str, str | None]:
    """Return ('exploratory', reason) when core inputs fell back to defaults or post-buildup wave drag is absent."""
    core_keys = ("mtow_kg", "rotor_diameter_m") if family == "helicopter" else ("mtow_kg", "sref_m2", "aspect_ratio", "cd0")
    assumed = [k for k in core_keys if provenance.get(k) == "explicit_assumption"]
    if assumed:
        return "exploratory", f"Default placeholder values used for: {', '.join(assumed)}."
    if buildup is not None and cruise_mach >= 0.7 and not has_wave and spec.get("cd_wave_override") is None:
        return "exploratory", f"Cruise Mach={cruise_mach:.2f} >= 0.70 without wave drag in buildup or cd_wave_override."
    return "verified", None


def analyze_performance(
    spec: dict[str, Any],
    buildup: dict[str, Any] | None = None,
    weight_balance: dict[str, Any] | None = None,
    mission_closure: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Run standard or C4 cross-configuration conceptual performance suite."""
    aircraft_class = str(spec.get("aircraft_class") or "ga").strip().lower()
    propulsion_type = str(spec.get("propulsion_type") or (mission_closure or {}).get("propulsion_type") or "electric").strip().lower()
    cruise_alt_m = float(spec.get("cruise_altitude_m", 3000.0))
    v_cruise_m_s = float(spec.get("v_cruise_m_s", 60.0))
    cruise_atm = isa_atmosphere(cruise_alt_m)
    cruise_mach = v_cruise_m_s / cruise_atm["a_m_s"]
    default_eng = "jet" if (aircraft_class == "supersonic" or (aircraft_class == "transport" and cruise_mach >= 0.55)) else "piston"
    engine_type = str(spec.get("engine_type") or (mission_closure or {}).get("engine_type") or default_eng).strip().lower()
    taxonomy = resolve_vehicle_taxonomy({**spec, "engine_type": engine_type}, cruise_mach=cruise_mach)

    buildup_drag = (buildup or {}).get("drag") or {}
    buildup_ref = (buildup or {}).get("reference") or {}
    buildup_wave = float(buildup_drag["wave"]) if buildup_drag.get("wave") is not None else None
    has_wave = bool(buildup_wave is not None and buildup_wave > 0.0)

    applicability = classify_applicability(aircraft_class, propulsion_type, cruise_mach, has_wave_drag=has_wave)
    if applicability["applicable"] and taxonomy["is_wingless"] and applicability["model_family"] != "helicopter":
        if propulsion_type == "unpowered":
            applicability = {
                **applicability,
                "applicable": False,
                "status": "not_applicable",
                "model_family": "not_applicable",
                "reasons": [
                    *applicability.get("reasons", []),
                    "Wingless rotorcraft/multicopter configuration requires powered propulsion (electric, evtol, fuel, or hybrid), not 'unpowered'.",
                ],
            }
        elif cruise_mach >= 0.40:
            applicability = {
                **applicability,
                "applicable": False,
                "status": "not_applicable",
                "model_family": "not_applicable",
                "reasons": [
                    *applicability.get("reasons", []),
                    f"Wingless rotorcraft/multicopter forward flight is limited by retreating-blade stall / tip Mach (M < 0.40), got M={cruise_mach:.2f}.",
                ],
            }
        else:
            applicability = {
                **applicability,
                "model_family": "helicopter",
                "fidelity_boundary": (
                    "Glauert forward-flight rotorcraft momentum + blade profile + fuselage parasite power model "
                    "(Leishman Ch. 5; advance ratio μ <= 0.40). Does not model BVI or IGE ground cushion."
                ),
            }
    if not applicability["applicable"]:
        return {
            "status": "not_applicable",
            "configuration_model": "not_applicable",
            "taxonomy": taxonomy,
            "applicability": applicability,
            "provenance": {
                "overall": "explicit_assumption",
                "reason": "Configuration is outside validated conceptual performance correlations.",
            },
            "fidelity": None,
            "payload_range": None,
            "field_performance": None,
            "climb_ceiling": None,
            "flight_envelope": None,
            "cost_dapca_iv": None,
        }

    # Resolve shared aerodynamic & mass inputs with explicit per-input provenance tags
    provenance: dict[str, str] = {}
    wb_max_mass = (weight_balance or {}).get("max_mass_kg")
    if wb_max_mass is None and isinstance((weight_balance or {}).get("cases"), list):
        wb_masses = [
            float(c["mass_kg"])
            for c in weight_balance["cases"]
            if isinstance(c, dict) and isinstance(c.get("mass_kg"), (int, float))
        ]
        wb_max_mass = max(wb_masses) if wb_masses else None
    mtow_kg = float(spec.get("mtow_kg") or wb_max_mass or 1000.0)
    provenance["mtow_kg"] = (
        "user_input" if spec.get("mtow_kg") else ("native_evidence" if wb_max_mass else "explicit_assumption")
    )

    buildup_unit = str((buildup or {}).get("length_unit") or "m").strip().lower()
    l_to_m = float(convert(1.0, buildup_unit, "m")) if buildup_unit != "m" else 1.0
    buildup_sref_m2 = (float(buildup_ref["sref"]) * l_to_m * l_to_m) if buildup_ref.get("sref") else None
    buildup_bref_m = (float(buildup_ref["bref"]) * l_to_m) if buildup_ref.get("bref") else None

    sref_m2 = float(spec.get("sref_m2") or buildup_sref_m2 or 12.0)
    provenance["sref_m2"] = "user_input" if spec.get("sref_m2") else ("native_evidence" if buildup_sref_m2 else "explicit_assumption")

    if spec.get("aspect_ratio") is not None:
        ar = float(spec["aspect_ratio"])
        provenance["aspect_ratio"] = "user_input"
    elif buildup_bref_m and buildup_sref_m2:
        ar = (buildup_bref_m ** 2) / max(1e-6, buildup_sref_m2)
        provenance["aspect_ratio"] = "native_evidence"
    else:
        ar = 16.0 if aircraft_class == "glider" else (4.0 if aircraft_class == "supersonic" else 8.0)
        provenance["aspect_ratio"] = "explicit_assumption"

    if spec.get("cd0") is not None:
        cd0 = float(spec["cd0"])
        provenance["cd0"] = "user_input"
    elif buildup_drag.get("parasite") is not None:
        cd0 = float(buildup_drag["parasite"])
        provenance["cd0"] = "native_evidence"
    else:
        cd0 = 0.011 if aircraft_class == "glider" else (0.020 if aircraft_class == "supersonic" else 0.025)
        provenance["cd0"] = "explicit_assumption"

    oswald_e = float(spec.get("oswald_e", 0.85 if aircraft_class == "glider" else 0.80))
    provenance["oswald_e"] = "user_input" if spec.get("oswald_e") is not None else "verified_prior"
    oew_kg = float(spec.get("oew_kg") if spec.get("oew_kg") is not None else mtow_kg * 0.60)
    max_payload_kg = float(spec.get("max_payload_kg") if spec.get("max_payload_kg") is not None else max(0.0, mtow_kg - oew_kg) * 0.55)
    max_energy_kg = float(spec.get("max_fuel_or_battery_kg") if spec.get("max_fuel_or_battery_kg") is not None else max(0.0, mtow_kg - oew_kg) * 0.65)
    cl_max = float(spec.get("cl_max", 1.5))
    cl_max_to = float(spec.get("cl_max_to") if spec.get("cl_max_to") is not None else cl_max * 1.15)
    cl_max_ldg = float(spec.get("cl_max_ldg") if spec.get("cl_max_ldg") is not None else cl_max * 1.35)
    tsfc = float(spec.get("tsfc_kg_n_hr", 0.062))
    bsfc = float(spec.get("bsfc_kg_kw_hr", 0.28))
    battery_wh = float(spec.get("battery_wh_kg", 250.0))
    reserve = float(spec.get("reserve_fraction", 0.15))
    eta_prop = float(spec.get("propulsive_efficiency", 0.80))

    family = applicability["model_family"]
    if family == "glider":
        res = analyze_glider_performance(
            spec=spec, applicability=applicability, provenance=provenance,
            mtow_kg=mtow_kg, oew_kg=oew_kg, sref_m2=sref_m2, ar=ar, cd0=cd0,
            oswald_e=oswald_e, cl_max=cl_max, cruise_alt_m=cruise_alt_m, v_cruise_m_s=v_cruise_m_s,
        )
        res["taxonomy"] = taxonomy
        st, st_reason = _performance_status(family, res.get("provenance") or provenance, cruise_mach=cruise_mach, buildup=buildup, has_wave=has_wave, spec=spec)
        res["status"] = st
        if st_reason:
            res["reason"] = st_reason
        return res

    if family == "helicopter":
        res = analyze_helicopter_performance(
            spec=spec, applicability=applicability, provenance=provenance,
            propulsion_type=propulsion_type, engine_type=engine_type,
            mtow_kg=mtow_kg, oew_kg=oew_kg, max_payload_kg=max_payload_kg, max_energy_kg=max_energy_kg,
            cruise_alt_m=cruise_alt_m, bsfc_kg_kw_hr=bsfc, battery_wh_kg=battery_wh, reserve_fraction=reserve,
        )
        res["taxonomy"] = taxonomy
        if taxonomy["vtol_mode"] == "multicopter":
            tw_multi = float(spec.get("thrust_weight_sl") or 1.8)
            heli_dl = (res.get("helicopter_power") or {}).get("disk_loading_pa")
            reg_ext = evaluate_regime_extensions(
                spec, taxonomy,
                propulsion_type=propulsion_type,
                mtow_kg=mtow_kg, max_energy_kg=max_energy_kg, sref_m2=None,
                cd0=cd0, k_induced=0.0, cl_max=cl_max, cl_cr=0.0,
                thrust_sl_n=tw_multi * mtow_kg * G0, tsfc_kg_n_hr=tsfc,
                battery_wh_kg=battery_wh, eta_prop=eta_prop, cruise_mach=cruise_mach,
                hover_disk_loading_pa_override=float(heli_dl) if isinstance(heli_dl, (int, float)) else None,
            )
            if reg_ext:
                res["regime_analysis"] = reg_ext
        st, st_reason = _performance_status(family, res.get("provenance") or provenance, cruise_mach=cruise_mach, buildup=buildup, has_wave=has_wave, spec=spec)
        res["status"] = st
        if st_reason:
            res["reason"] = st_reason
        return res

    k_induced = 1.0 / max(1e-6, pi * ar * oswald_e)
    q_cr = 0.5 * cruise_atm["rho_kg_m3"] * v_cruise_m_s * v_cruise_m_s
    cl_cr = (mtow_kg * G0) / max(1e-6, q_cr * sref_m2)
    cd_cr = cd0 + k_induced * cl_cr * cl_cr
    ld_cruise = cl_cr / max(1e-6, cd_cr)

    is_evtol_vehicle = (aircraft_class == "evtol" or propulsion_type == "evtol")
    is_vtol_vehicle = is_evtol_vehicle or taxonomy["is_vtol"]
    default_tw_sl = 1.45 if is_evtol_vehicle else (1.35 if is_vtol_vehicle else 0.30)
    tw_sl = float(spec.get("thrust_weight_sl", default_tw_sl))
    thrust_sl_n = tw_sl * mtow_kg * G0
    drag_cr_n = q_cr * sref_m2 * cd_cr
    if spec.get("power_sl_kw") is not None:
        power_sl_w = float(spec["power_sl_kw"]) * 1000.0
        if engine_type != "jet" and not is_evtol_vehicle and spec.get("thrust_weight_sl") is None:
            v_s_to_est = sqrt(2.0 * mtow_kg * G0 / max(1e-6, RHO0 * sref_m2 * cl_max_to))
            thrust_sl_n = 0.56 * power_sl_w / max(12.0, 0.81 * v_s_to_est)
    elif is_evtol_vehicle:
        dl_pa = float(spec.get("hover_disk_loading_pa") or 450.0)
        fm = float(spec.get("figure_of_merit") or 0.72)
        p_hover_1g_w = (mtow_kg * G0 / max(0.3, fm)) * sqrt(max(50.0, dl_pa) / (2.0 * RHO0))
        p_cruise_min_w = 1.45 * drag_cr_n * v_cruise_m_s / max(0.3, eta_prop)
        power_sl_w = max(0.75 * p_hover_1g_w, p_cruise_min_w)
    else:
        power_sl_w = thrust_sl_n * max(25.0, v_cruise_m_s * 0.65)
    is_lift_cruise = taxonomy["vtol_mode"] == "lift_cruise"
    forward_thrust_sl_n = (
        min(thrust_sl_n, 0.40 * mtow_kg * G0)
        if (is_evtol_vehicle or is_lift_cruise)
        else thrust_sl_n
    )

    regime_ext = evaluate_regime_extensions(
        spec, taxonomy,
        propulsion_type=propulsion_type,
        mtow_kg=mtow_kg, max_energy_kg=max_energy_kg, sref_m2=sref_m2,
        cd0=cd0, k_induced=k_induced, cl_max=cl_max, cl_cr=cl_cr,
        thrust_sl_n=thrust_sl_n, tsfc_kg_n_hr=tsfc,
        battery_wh_kg=battery_wh, eta_prop=eta_prop, cruise_mach=cruise_mach,
    )

    v_cruise_eas = v_cruise_m_s * sqrt(max(0.05, cruise_atm["sigma"]))
    v_mo_m_s = float(spec.get("v_mo_m_s") if spec.get("v_mo_m_s") is not None else v_cruise_eas * 1.28)
    default_m_mo = min(0.98, max(0.86, cruise_mach * 1.08)) if cruise_mach > 0.72 else min(0.86, max(0.35, cruise_mach * 1.20))
    m_mo = float(spec.get("m_mo") if spec.get("m_mo") is not None else default_m_mo)

    if family == "supersonic":
        buildup_cond = (buildup or {}).get("condition") or {}
        buildup_wave_mach = float(buildup_cond["mach"]) if isinstance(buildup_cond.get("mach"), (int, float)) else None
        res = analyze_supersonic_performance(
            spec=spec, applicability=applicability, provenance=provenance,
            aircraft_class=aircraft_class,
            buildup_wave=buildup_wave, buildup_wave_mach=buildup_wave_mach,
            mtow_kg=mtow_kg, oew_kg=oew_kg,
            max_payload_kg=max_payload_kg, max_energy_kg=max_energy_kg,
            sref_m2=sref_m2, ar=ar, cd0=cd0, oswald_e=oswald_e,
            cl_max=cl_max, cl_max_to=cl_max_to, cl_max_ldg=cl_max_ldg,
            thrust_sl_dry_n=thrust_sl_n, tsfc_kg_n_hr=tsfc, reserve_fraction=reserve,
            cruise_alt_m=cruise_alt_m, v_cruise_m_s=v_cruise_m_s, cruise_mach=cruise_mach,
            field_fn=compute_field_performance,
            is_vtol=is_vtol_vehicle,
        )
        res["taxonomy"] = taxonomy
        if regime_ext:
            res["regime_analysis"] = regime_ext
        if spec.get("include_cost", False):
            res["cost_dapca_iv"] = compute_dapca_iv(
                aircraft_class="supersonic", oew_kg=oew_kg,
                v_max_m_s=max(v_cruise_m_s, 360.0), production_qty=int(spec.get("production_qty", 100)),
            )
        st, st_reason = _performance_status(family, res.get("provenance") or provenance, cruise_mach=cruise_mach, buildup=buildup, has_wave=has_wave, spec=spec)
        res["status"] = st
        if st_reason:
            res["reason"] = st_reason
        return res

    if family == "hybrid":
        res = analyze_hybrid_performance(
            spec=spec, applicability=applicability, provenance=provenance,
            aircraft_class=aircraft_class, engine_type=engine_type,
            mtow_kg=mtow_kg, oew_kg=oew_kg, max_payload_kg=max_payload_kg, max_energy_kg=max_energy_kg,
            sref_m2=sref_m2, ar=ar, cd0=cd0, oswald_e=oswald_e, k_induced=k_induced,
            cl_cr=cl_cr, ld_cruise=ld_cruise, cl_max=cl_max, cl_max_to=cl_max_to, cl_max_ldg=cl_max_ldg,
            thrust_sl_n=thrust_sl_n, power_sl_w=power_sl_w, eta_prop=eta_prop,
            tsfc_kg_n_hr=tsfc, bsfc_kg_kw_hr=bsfc, battery_wh_kg=battery_wh, reserve_fraction=reserve,
            cruise_alt_m=cruise_alt_m, v_cruise_m_s=v_cruise_m_s, cruise_mach=cruise_mach,
            v_mo_m_s=v_mo_m_s, m_mo=m_mo, field_fn=compute_field_performance,
            is_vtol=is_vtol_vehicle, is_lift_cruise=is_lift_cruise,
        )
        res["taxonomy"] = taxonomy
        if regime_ext:
            res["regime_analysis"] = regime_ext
        if spec.get("include_cost", False):
            res["cost_dapca_iv"] = compute_dapca_iv(
                aircraft_class="hybrid", oew_kg=oew_kg,
                v_max_m_s=v_mo_m_s, production_qty=int(spec.get("production_qty", 100)),
            )
        st, st_reason = _performance_status(family, res.get("provenance") or provenance, cruise_mach=cruise_mach, buildup=buildup, has_wave=has_wave, spec=spec)
        res["status"] = st
        if st_reason:
            res["reason"] = st_reason
        return res

    payload_range = compute_payload_range(
        propulsion_type=propulsion_type, engine_type=engine_type,
        mtow_kg=mtow_kg, oew_kg=oew_kg, max_payload_kg=max_payload_kg, max_fuel_or_battery_kg=max_energy_kg,
        v_cruise_m_s=v_cruise_m_s, ld_cruise=ld_cruise, tsfc_kg_n_hr=tsfc, bsfc_kg_kw_hr=bsfc,
        eta_prop=eta_prop, battery_wh_kg=battery_wh, reserve_fraction=reserve,
        evtol_hover_wh=float(spec.get("evtol_hover_wh", 0.0)), include_hover_energy=is_evtol_vehicle,
    )
    field_perf = compute_field_performance(
        aircraft_class=aircraft_class, propulsion_type=propulsion_type, engine_type=engine_type,
        mtow_kg=mtow_kg, sref_m2=sref_m2, cl_max_to=cl_max_to, cl_max_ldg=cl_max_ldg,
        cd0=cd0, k_induced=k_induced, thrust_sl_n=thrust_sl_n,
        field_altitude_m=float(spec.get("field_altitude_m", 0.0)),
        is_vtol=is_vtol_vehicle,
    )
    climb_ceiling = compute_climb_ceiling(
        aircraft_class=aircraft_class, propulsion_type=propulsion_type, engine_type=engine_type,
        mtow_kg=mtow_kg, sref_m2=sref_m2, cl_max=cl_max, cd0=cd0, k_induced=k_induced,
        thrust_sl_n=forward_thrust_sl_n, power_sl_w=power_sl_w, eta_prop=eta_prop,
        v_mo_m_s=v_mo_m_s, m_mo=m_mo,
    )
    flight_env = compute_flight_envelope(
        propulsion_type=propulsion_type, engine_type=engine_type,
        mtow_kg=mtow_kg, sref_m2=sref_m2, cl_max=cl_max, cd0=cd0, k_induced=k_induced,
        thrust_sl_n=forward_thrust_sl_n, power_sl_w=power_sl_w, eta_prop=eta_prop,
        v_mo_m_s=v_mo_m_s, m_mo=m_mo,
    )
    cost = (
        compute_dapca_iv(
            aircraft_class=aircraft_class, oew_kg=oew_kg,
            v_max_m_s=v_mo_m_s, production_qty=int(spec.get("production_qty", 100)),
        )
        if spec.get("include_cost", False)
        else None
    )

    st, st_reason = _performance_status(family, provenance, cruise_mach=cruise_mach, buildup=buildup, has_wave=has_wave, spec=spec)
    return {
        "status": st,
        **({"reason": st_reason} if st_reason else {}),
        "configuration_model": "subsonic_fixed_wing",
        "taxonomy": taxonomy,
        **({"regime_analysis": regime_ext} if regime_ext else {}),
        "applicability": applicability,
        "provenance": provenance,
        "fidelity": fidelity_card("perf_subsonic_fixed_wing"),
        "inputs_used": {
            "aircraft_class": aircraft_class,
            "propulsion_type": propulsion_type,
            "engine_type": engine_type,
            "mtow_kg": round(mtow_kg, 2),
            "oew_kg": round(oew_kg, 2),
            "sref_m2": round(sref_m2, 3),
            "aspect_ratio": round(ar, 3),
            "cd0": round(cd0, 5),
            "oswald_e": round(oswald_e, 3),
            "cl_cruise": round(cl_cr, 4),
            "ld_cruise": round(ld_cruise, 3),
            "cruise_altitude_m": cruise_alt_m,
            "v_cruise_m_s": v_cruise_m_s,
            "cruise_mach": round(cruise_mach, 4),
        },
        "payload_range": payload_range,
        "field_performance": field_perf,
        "climb_ceiling": climb_ceiling,
        "flight_envelope": flight_env,
        "cost_dapca_iv": cost,
    }
