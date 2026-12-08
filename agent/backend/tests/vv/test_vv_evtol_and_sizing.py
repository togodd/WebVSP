"""D1 Public Reference Aircraft V&V Benchmarks — eVTOL & Conceptual Sizing/Pareto.

Benchmarks:
  1. Joby S4-class electric tilt-rotor eVTOL (performance + Class II weights)
  2. Constraint envelope screening (`sizing.constraint_envelope`)
  3. AeroSandbox Opti IPOPT Pareto tradeoff monotonicity & CasADi AD sensitivity
"""
from __future__ import annotations

from app.agent3.ledger.contracts import FlightCondition, ScreenInput, ScreenOptions
from app.engineering.loads_weight import class2_component_weights
from app.engineering.performance import analyze_performance
from app.engineering.sizing import constraint_envelope
from app.engineering.sizing_opti import pareto_tradeoff


def test_vv_joby_s4_class_evtol() -> None:
    """Joby S4-class tilt-rotor eVTOL (MTOW 2,404 kg, OEW 1,950 kg, Vcr 89 m/s, Range ~160-240 km)."""
    perf = analyze_performance({
        "aircraft_class": "evtol",
        "propulsion_type": "evtol",
        "mtow_kg": 2404.0,
        "oew_kg": 1350.0,  # Airframe+propulsion dry OEW excluding battery pack
        "max_payload_kg": 454.0,
        "max_fuel_or_battery_kg": 600.0,
        "sref_m2": 13.0,
        "aspect_ratio": 10.5,
        "cd0": 0.026,
        "oswald_e": 0.80,
        "cl_max": 1.45,
        "thrust_weight_sl": 1.45,
        "propulsive_efficiency": 0.82,
        "battery_wh_kg": 235.0,
        "reserve_fraction": 0.20,
        "evtol_hover_wh": 18000.0,
        "cruise_altitude_m": 600.0,
        "v_cruise_m_s": 85.0,
    })
    assert perf["status"] == "verified"
    assert perf["fidelity"]["domain"] == "perf_subsonic_fixed_wing"

    fp = perf["field_performance"]
    assert fp["mode"] == "vtol"
    assert fp["hover_tw_ratio"] >= 1.25
    assert fp["takeoff_total_m"] == 0.0

    pr = perf["payload_range"]
    assert 130.0 <= pr["harmonic_range_km"] <= 320.0  # Published ~161-241 km mission
    assert pr["ferry_range_km"] >= pr["harmonic_range_km"]
    # Realistic wingborne climb rate (decoupled from hover T/W=1.45)
    assert 4.0 <= perf["climb_ceiling"]["sea_level_roc_m_s"] <= 18.0

    # Hybrid-electric eVTOL routes to hybrid model with VTOL field mode and hover energy deduction
    hyb_evtol = analyze_performance({
        "aircraft_class": "evtol", "propulsion_type": "hybrid", "engine_type": "piston",
        "mtow_kg": 2404.0, "oew_kg": 1350.0, "max_payload_kg": 454.0, "max_fuel_or_battery_kg": 600.0,
        "sref_m2": 13.0, "aspect_ratio": 10.5, "cd0": 0.026, "oswald_e": 0.80, "cl_max": 1.45,
        "thrust_weight_sl": 1.45, "propulsive_efficiency": 0.82, "battery_wh_kg": 235.0,
        "reserve_fraction": 0.20, "evtol_hover_wh": 18000.0, "cruise_altitude_m": 600.0, "v_cruise_m_s": 85.0,
    })
    assert hyb_evtol["configuration_model"] == "hybrid"
    assert hyb_evtol["field_performance"]["mode"] == "vtol"

    c2 = class2_component_weights({
        "aircraft_class": "evtol",
        "mtow_kg": 2404.0,
        "sref_m2": 13.0,
        "aspect_ratio": 10.5,
        "taper_ratio": 0.55,
        "t_c_ratio": 0.14,
        "fuselage_length_m": 6.4,
        "fuselage_diameter_m": 1.5,
        "v_cruise_m_s": 85.0,
        "battery_mass_kg": 600.0,
        "payload_mass_kg": 454.0,
    })
    # Dry OEW excluding battery typically 45-65% of MTOW (~1,080-1,560 kg)
    assert 900.0 <= c2["breakdown_kg"]["empty_total"] <= 1650.0


def test_vv_constraint_screening_and_ipopt_pareto() -> None:
    """Verify AeroSandbox constraint screening, IPOPT Pareto monotonicity, and D2 fidelity cards."""
    buildup = {
        "drag": {"parasite": 0.028, "induced": 0.015, "total": 0.043},
        "reference": {"sref": 12.0, "bref": 10.0, "cref": 1.2},
    }
    req = ScreenInput(
        version=0,
        conditions=[
            FlightCondition(name="cruise", altitude_m=1500.0, speed_m_s=50.0, climb_m_s=0.0),
            FlightCondition(name="climb", altitude_m=0.0, speed_m_s=35.0, climb_m_s=4.0),
        ],
        wing_loadings_pa=[200.0, 400.0, 600.0, 800.0, 1000.0],
        cl_max=1.5,
        induced_factor=0.045,
        thrust_weight_available=0.35,
        assumption_source="D1 V&V conceptual sizing benchmark",
        options=ScreenOptions(
            propulsion_type="evtol",
            hover_disk_loading_pa=450.0,
            figure_of_merit=0.72,
            hover_power_weight_available_w_n=30.0,
        ),
    )
    env = constraint_envelope(req, buildup)
    assert env["status"] == "pass"
    assert env["hover"]["hover_feasible"] is True
    assert env["fidelity"]["domain"] == "constraint_screening"

    trade = pareto_tradeoff(
        {
            "propulsion_type": "electric",
            "altitude_m": 1000.0,
            "speed_m_s": 28.0,
            "duration_s": 3600.0,
            "payload_mass_kg": 15.0,
            "ar_bounds": [6.0, 16.0],
            "ws_bounds": [80.0, 260.0],
            "n_points": 7,
            "cl_max": 1.4,
            "thrust_weight_available": 0.35,
            "oswald_e": 0.80,
            "empty_weight_fraction": 0.45,
            "battery_specific_energy_wh_kg": 220.0,
            "propulsive_efficiency": 0.72,
            "reserve_fraction": 0.15,
            "cd0": 0.028,
            "assumption_source": "D1 V&V Pareto benchmark",
        },
        buildup,
    )
    assert trade["status"] == "pass"
    assert trade["fidelity"]["domain"] == "pareto_tradeoff"
    front = trade["pareto_front"]
    assert len(front) >= 3
    # Strict Pareto tradeoff monotonicity: as energy increases, span strictly decreases
    for a, b in zip(front, front[1:], strict=False):
        assert b["energy_wh"] >= a["energy_wh"]
        assert b["span_m"] < a["span_m"]
    # Sensitivity ranking must report finite elasticities with CD0 / empty weight / battery energy
    sens_vars = {r["variable"] for r in trade["sensitivity"]["ranked_sensitivities"]}
    assert {"cd0", "empty_weight_fraction", "battery_specific_energy_wh_kg"} <= sens_vars

    # Multi-propulsion mission closure + glider AD sensitivity + hybrid fuel/battery separation
    from app.engineering.sizing import mission_closure
    from app.engineering.sizing_opti import analytical_sensitivity

    b_mc = {
        "length_unit": "m",
        "reference": {"sref": 13.0, "bref": 11.7, "cref": 1.11},
        "condition": {"mach": 0.25, "rho": 1.15, "vinf": 85.0, "cl": 0.43},
        "lift": 0.43,
        "drag": {"parasite": 0.026, "induced": 0.007, "total": 0.033},
    }
    loaded = [{"name": "mtow", "mass_kg": 2404.0}]
    for prop in ("electric", "fuel", "hybrid", "evtol"):
        mc = mission_closure(
            {
                "propulsion_type": prop, "engine_type": "piston", "assumption_source": "V&V",
                "energy_available_wh": 150000.0, "fuel_available_kg": 200.0,
                "propulsive_efficiency": 0.82, "bsfc_kg_kw_hr": 0.28,
                "hover_disk_loading_pa": 450.0, "figure_of_merit": 0.72,
                "segments": [
                    {"name": "hover_to", "kind": "hover", "altitude_m": 0.0, "speed_m_s": 0.0, "climb_m_s": 1.5, "duration_s": 60.0},
                    {"name": "cruise", "kind": "cruise", "altitude_m": 600.0, "speed_m_s": 85.0, "climb_m_s": 0.0, "duration_s": 1200.0},
                ],
            },
            b_mc, loaded, 1.45,
        )
        assert mc["status"] in {"pass", "fail"}
        assert mc["range_km"] > 90.0

    gl_sens = analytical_sensitivity({
        "propulsion_type": "unpowered", "altitude_m": 1000.0, "speed_m_s": 28.0, "duration_s": 1800.0,
        "payload_mass_kg": 180.0, "aspect_ratio": 16.1, "wing_loading_pa": 330.0, "cd0": 0.010,
        "oswald_e": 0.85, "empty_weight_fraction": 0.60, "propulsive_efficiency": 1.0, "reserve_fraction": 0.0,
    })
    e_row = next(r for r in gl_sens["ranked_sensitivities"] if r["variable"] == "oswald_e")
    assert e_row["elasticity_energy"] < -0.2

    hyb_trade = pareto_tradeoff(
        {
            "propulsion_type": "hybrid", "engine_type": "piston", "hybrid_power_ratio": 0.30,
            "altitude_m": 3000.0, "speed_m_s": 72.0, "duration_s": 7200.0, "payload_mass_kg": 320.0,
            "ar_bounds": [7.0, 14.0], "ws_bounds": [600.0, 1400.0], "n_points": 5, "cl_max": 1.5,
            "thrust_weight_available": 0.35, "oswald_e": 0.82, "empty_weight_fraction": 0.52,
            "battery_specific_energy_wh_kg": 240.0, "bsfc_kg_kw_hr": 0.28,
            "propulsive_efficiency": 0.82, "reserve_fraction": 0.15, "cd0": 0.024,
            "assumption_source": "V&V hybrid Pareto",
        },
        buildup,
    )
    assert hyb_trade["status"] == "pass"
    pt0 = hyb_trade["pareto_front"][0]
    assert pt0["fuel_mass_fraction"] < pt0["propulsion_mass_fraction"]
    assert pt0["battery_mass_fraction"] > 0.0
