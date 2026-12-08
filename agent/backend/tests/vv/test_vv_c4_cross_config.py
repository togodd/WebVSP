"""D1 Public Reference Aircraft V&V Benchmarks — C4 Cross-Configuration & C3 Honest Guards.

Benchmarks the four C4 configuration physics extensions against published aircraft data,
verifies C3 negative `not_applicable` guards, and checks D2 Fidelity tables in Review Reports:
  1. Schleicher ASK 21 (Unpowered Sailplane / Glider)
  2. Robinson R44 Raven II (Rotorcraft / Helicopter Forward Flight)
  3. Northrop F-5E Tiger II (Supersonic Turbojet Fighter)
  4. Parallel Hybrid-Electric Fixed-Wing (Heart ES-30 / Panthera Hybrid-class)
  5. Honest C3 Negative Guards (`airship`, `custom`, hypersonic M>2.5, invalid pairings)
"""
from __future__ import annotations

import pytest

from app.agent3.review_report import render_html_report, render_markdown_report
from app.engineering.loads_weight import class2_component_weights
from app.engineering.performance import analyze_performance, classify_applicability


def test_vv_c4_schleicher_ask21_glider() -> None:
    """Schleicher ASK 21 (MTOW 600 kg, OEW 360 kg, S=17.95 m², AR=16.1, Best L/D 34, w_min 0.65-0.75 m/s)."""
    perf = analyze_performance({
        "aircraft_class": "glider",
        "propulsion_type": "unpowered",
        "mtow_kg": 600.0,
        "oew_kg": 360.0,
        "sref_m2": 17.95,
        "aspect_ratio": 16.1,
        "cd0": 0.010,
        "oswald_e": 0.85,
        "cl_max": 1.45,
        "release_altitude_m": 1000.0,
        "v_cruise_m_s": 25.0,
    })
    assert perf["status"] == "verified"
    assert perf["configuration_model"] == "glider"
    assert perf["fidelity"]["domain"] == "perf_glider"
    assert perf["payload_range"] is None  # Unpowered sailplanes have no fuel/battery range

    gp = perf["glider_polar"]
    assert 30.0 <= gp["best_ld"] <= 38.0  # Published 33.5-34
    assert 22.0 <= gp["v_best_glide_m_s"] <= 32.0
    assert 0.55 <= gp["min_sink_m_s"] <= 0.82
    assert 30.0 <= gp["still_air_glide_range_km"] <= 38.0
    assert gp["v_min_sink_m_s"] < gp["v_best_glide_m_s"] < gp["v_ne_m_s"]
    assert len(gp["points"]) >= 20
    # MacCready speed-to-fly must increase monotonically with thermal climb strength
    stf_speeds = [row["v_stf_m_s"] for row in gp["maccready"]]
    assert stf_speeds[-1] > stf_speeds[0]

    c2 = class2_component_weights({
        "aircraft_class": "glider",
        "mtow_kg": 600.0,
        "n_limit": 6.5,
        "sref_m2": 17.95,
        "aspect_ratio": 16.1,
        "t_c_ratio": 0.16,
        "fuselage_length_m": 8.35,
        "fuselage_diameter_m": 0.72,
        "v_cruise_m_s": 25.0,
    })
    assert c2["breakdown_kg"]["propulsion"] == 0.0
    assert 295.0 <= c2["breakdown_kg"]["empty_total"] <= 430.0  # Published 360 kg


def test_vv_c4_robinson_r44_raven_ii_helicopter() -> None:
    """Robinson R44 Raven II (MTOW 1,134 kg, OEW 680 kg, D=10.06 m, P_SL=183 kW, Range ~560 km)."""
    perf = analyze_performance({
        "aircraft_class": "helicopter",
        "propulsion_type": "fuel",
        "engine_type": "piston",
        "mtow_kg": 1134.0,
        "oew_kg": 680.0,
        "max_payload_kg": 318.0,
        "max_fuel_or_battery_kg": 136.0,
        "rotor_diameter_m": 10.06,
        "rotor_solidity": 0.0322,
        "rotor_tip_speed_m_s": 215.0,
        "equiv_flat_plate_area_m2": 0.78,
        "power_sl_kw": 183.0,
        "bsfc_kg_kw_hr": 0.28,
        "cruise_altitude_m": 1000.0,
        "v_cruise_m_s": 50.0,
        "reserve_fraction": 0.15,
    })
    assert perf["status"] == "verified"
    assert perf["configuration_model"] == "helicopter"
    assert perf["fidelity"]["domain"] == "perf_helicopter"

    hp = perf["helicopter_power"]
    # Canonical helicopter bucket curve: minimum forward power strictly below hover power
    assert hp["p_min_kw"] < hp["p_hover_oge_kw"]
    assert 130.0 <= hp["p_hover_oge_kw"] <= 180.0
    assert hp["hover_power_margin"] > 1.05
    assert 1000.0 <= hp["hover_ceiling_oge_m"] <= 2600.0  # Published MTOW OGE ~1,372 m
    assert 38.0 <= hp["v_best_range_m_s"] <= 62.0  # Published cruise ~56 m/s
    assert hp["v_best_endurance_m_s"] < hp["v_best_range_m_s"] < hp["v_ne_m_s"]
    assert perf["climb_ceiling"]["service_ceiling_m"] >= 3500.0  # Published 4,267 m

    pr = perf["payload_range"]
    assert 420.0 <= pr["harmonic_range_km"] <= 720.0  # Published ~560 km

    c2 = class2_component_weights({
        "aircraft_class": "helicopter",
        "mtow_kg": 1134.0,
        "sref_m2": 79.5,
        "aspect_ratio": 10.0,
        "fuselage_length_m": 9.0,
        "fuselage_diameter_m": 1.28,
        "v_cruise_m_s": 50.0,
        "rotor_diameter_m": 10.06,
    })
    assert 560.0 <= c2["breakdown_kg"]["empty_total"] <= 820.0  # Published 680 kg


def test_vv_c4_northrop_f5e_supersonic_jet() -> None:
    """Northrop F-5E Tiger II (MTOW 11,214 kg, OEW 4,349 kg, Mmax 1.63, Ceiling 15,800 m)."""
    perf = analyze_performance({
        "aircraft_class": "supersonic",
        "propulsion_type": "fuel",
        "engine_type": "jet",
        "mtow_kg": 11214.0,
        "oew_kg": 4349.0,
        "max_payload_kg": 3175.0,
        "max_fuel_or_battery_kg": 3000.0,
        "sref_m2": 17.28,
        "aspect_ratio": 3.82,
        "cd0": 0.020,
        "oswald_e": 0.78,
        "cl_max": 1.25,
        "thrust_weight_sl": 0.284,
        "afterburner_thrust_ratio": 1.43,
        "tsfc_kg_n_hr": 0.102,
        "fineness_ratio": 9.5,
        "cruise_altitude_m": 11000.0,
        "v_cruise_m_s": 440.0,
        "m_mo": 2.2,
        "reserve_fraction": 0.12,
    })
    assert perf["status"] == "verified"
    assert perf["configuration_model"] == "supersonic"
    assert perf["fidelity"]["domain"] == "perf_supersonic"

    sup = perf["supersonic_summary"]
    assert sup["cd_wave_cruise"] > 0.010
    assert sup["cd_wave_source"] == "explicit_assumption"
    assert 1.35 <= sup["max_ab_mach"] <= 1.85  # Published 1.63
    assert sup["max_ab_mach"] > sup["max_dry_mach"]
    assert 12500.0 <= perf["climb_ceiling"]["service_ceiling_m"] <= 18000.0  # Published 15,800 m
    assert perf["flight_envelope"]["max_level_mach"] >= 1.35
    assert perf["payload_range"]["ferry_range_km"] > 900.0

    # When native WaveDrag is present in buildup, provenance upgrades to native_evidence and magnitude is preserved
    perf_native = analyze_performance(
        {
            "aircraft_class": "supersonic",
            "propulsion_type": "fuel",
            "engine_type": "jet",
            "mtow_kg": 11214.0,
            "oew_kg": 4349.0,
            "sref_m2": 17.28,
            "aspect_ratio": 3.82,
            "cd0": 0.020,
            "thrust_weight_sl": 0.284,
            "cruise_altitude_m": 11000.0,
            "v_cruise_m_s": 440.0,
        },
        buildup={"drag": {"parasite": 0.020, "wave": 0.0195}},
    )
    assert perf_native["supersonic_summary"]["cd_wave_source"] == "native_evidence"
    assert perf_native["supersonic_summary"]["cd_wave_cruise"] == pytest.approx(0.0195, abs=1e-4)

    c2 = class2_component_weights({
        "aircraft_class": "supersonic",
        "mtow_kg": 11214.0,
        "n_limit": 7.33,
        "sref_m2": 17.28,
        "aspect_ratio": 3.82,
        "taper_ratio": 0.31,
        "t_c_ratio": 0.048,
        "sweep_c4_deg": 24.0,
        "fuselage_length_m": 14.45,
        "fuselage_diameter_m": 1.40,
        "v_cruise_m_s": 440.0,
        "altitude_m": 11000.0,
        "fuel_mass_kg": 3000.0,
    })
    assert 3500.0 <= c2["breakdown_kg"]["empty_total"] <= 5250.0  # Published 4,349 kg
    assert 50.0 <= c2["breakdown_kg"]["htail"] <= 160.0
    assert 700.0 <= c2["breakdown_kg"]["fuselage"] <= 1500.0


def test_vv_c4_parallel_hybrid_fixed_wing() -> None:
    """Parallel hybrid-electric GA/regional aircraft: dual battery+fuel conservation and altitude boost."""
    spec = {
        "aircraft_class": "hybrid",
        "propulsion_type": "hybrid",
        "engine_type": "piston",
        "mtow_kg": 1600.0,
        "oew_kg": 960.0,
        "max_payload_kg": 320.0,
        "max_fuel_or_battery_kg": 320.0,
        "hybrid_power_ratio": 0.40,
        "hybrid_battery_mass_kg": 140.0,
        "sref_m2": 15.5,
        "aspect_ratio": 9.5,
        "cd0": 0.024,
        "oswald_e": 0.82,
        "power_sl_kw": 210.0,
        "propulsive_efficiency": 0.82,
        "bsfc_kg_kw_hr": 0.27,
        "battery_wh_kg": 240.0,
        "cruise_altitude_m": 3000.0,
        "v_cruise_m_s": 72.0,
        "reserve_fraction": 0.15,
    }
    hyb = analyze_performance(spec)
    assert hyb["status"] == "verified"
    assert hyb["configuration_model"] == "hybrid"
    assert hyb["fidelity"]["domain"] == "perf_hybrid"

    hs = hyb["hybrid_summary"]
    assert hs["battery_mass_kg"] == 140.0
    assert hs["fuel_mass_kg"] == 180.0
    assert 0.0 < hs["energy_hybridization_he"] < 0.20
    # Combined hybrid range must strictly exceed electric-only range and conserve sum
    assert hyb["payload_range"]["harmonic_range_km"] == pytest.approx(
        hs["electric_only_harmonic_km"] + hs["fuel_harmonic_km"], abs=0.1
    )
    assert hyb["payload_range"]["harmonic_range_km"] > hs["electric_only_harmonic_km"] * 3.0

    # Compare ceiling against pure naturally-aspirated piston at identical SL power -> electric boost raises ceiling
    pure_piston = analyze_performance({**spec, "aircraft_class": "ga", "propulsion_type": "fuel"})
    assert hyb["climb_ceiling"]["service_ceiling_m"] > pure_piston["climb_ceiling"]["service_ceiling_m"]


@pytest.mark.parametrize(
    ("ac_class", "prop_type", "mach"),
    [
        ("airship", "electric", 0.08),
        ("airship", "fuel", 0.08),
        ("custom", "electric", 0.20),
        ("glider", "fuel", 0.10),
        ("ga", "unpowered", 0.15),
        ("supersonic", "electric", 1.40),
        ("supersonic", "unpowered", 1.20),
        ("helicopter", "fuel", 0.55),
        ("supersonic", "fuel", 3.20),  # Hypersonic M > 2.5
    ],
)
def test_vv_c3_honest_not_applicable_guards(ac_class: str, prop_type: str, mach: float) -> None:
    """Out-of-scope and contradictory configurations MUST return not_applicable with zero fabricated numbers."""
    app = classify_applicability(ac_class, prop_type, mach)
    assert app["applicable"] is False
    assert app["status"] == "not_applicable"
    assert len(app["reasons"]) >= 1

    perf = analyze_performance({
        "aircraft_class": ac_class,
        "propulsion_type": prop_type,
        "cruise_altitude_m": 0.0,
        "v_cruise_m_s": max(15.0, mach * 340.29),
    })
    assert perf["status"] == "not_applicable"
    assert perf["payload_range"] is None
    assert perf["field_performance"] is None
    assert perf["climb_ceiling"] is None
    assert perf["flight_envelope"] is None


def test_vv_d2_review_report_fidelity_boundaries_and_c4_charts() -> None:
    """Design Review Report (MD + HTML) must render Fidelity & Validity Boundaries table and C4 SVGs."""
    glider_perf = analyze_performance({
        "aircraft_class": "glider",
        "propulsion_type": "unpowered",
        "mtow_kg": 600.0,
        "sref_m2": 17.95,
        "aspect_ratio": 16.1,
        "cd0": 0.010,
        "v_cruise_m_s": 25.0,
    })
    ledger = {"version": 1, "performance": glider_perf, "applicability": glider_perf["applicability"]}
    md = render_markdown_report("ASK 21 V&V", "proj-vv", ledger, [])
    html_out = render_html_report("ASK 21 V&V", "proj-vv", ledger, [], md)
    assert "## 8. Physics Fidelity & Validity Boundaries" in md
    assert "perf_glider" in md or "Sailplane Glide Polar" in md
    assert "Physics Fidelity &amp; Validity Boundaries" in html_out
    assert "Sailplane Glide Polar" in html_out
