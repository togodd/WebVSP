"""D1 Public Reference Aircraft V&V Benchmarks — Subsonic Fixed-Wing (GA, Turboprop, Jet).

Benchmarks conceptual performance, Class II weights, FAR-23/25 V-n envelopes, and D2
fidelity disclosures against published type-certificate / Jane's / Raymer reference data:
  1. Cessna 172S Skyhawk (FAR-23 GA Piston)
  2. ATR 72-600 (FAR-25 Regional Turboprop)
  3. Airbus A320-200 (FAR-25 Narrowbody Turbofan)
"""
from __future__ import annotations

from app.engineering.loads_weight import analyze_loads_weight, class2_component_weights
from app.engineering.performance import analyze_performance


def test_vv_cessna_172s_skyhawk() -> None:
    """Cessna 172S Skyhawk (POH: MTOW 1,157 kg, OEW 757 kg, Range 1,185 km, TOFL 497 m, Ceil 4,267 m)."""
    perf = analyze_performance({
        "aircraft_class": "ga",
        "propulsion_type": "fuel",
        "engine_type": "piston",
        "mtow_kg": 1157.0,
        "oew_kg": 757.0,
        "max_payload_kg": 256.0,
        "max_fuel_or_battery_kg": 144.0,
        "sref_m2": 16.2,
        "aspect_ratio": 7.32,
        "cd0": 0.032,
        "oswald_e": 0.78,
        "cl_max": 1.50,
        "cl_max_to": 1.70,
        "cl_max_ldg": 2.00,
        "power_sl_kw": 134.0,
        "propulsive_efficiency": 0.80,
        "bsfc_kg_kw_hr": 0.28,
        "cruise_altitude_m": 2440.0,
        "v_cruise_m_s": 63.0,
        "reserve_fraction": 0.15,
        "include_cost": True,
        "production_qty": 200,
    })
    assert perf["status"] == "verified"
    assert perf["configuration_model"] == "subsonic_fixed_wing"
    assert perf["fidelity"]["domain"] == "perf_subsonic_fixed_wing"
    assert perf["fidelity"]["limitations"]

    pr = perf["payload_range"]
    assert 900.0 <= pr["harmonic_range_km"] <= 1350.0  # POH ~1,185 km
    assert pr["ferry_range_km"] >= pr["harmonic_range_km"]

    fp = perf["field_performance"]
    assert fp["mode"] == "ctol"
    assert 220.0 <= fp["takeoff_total_m"] <= 600.0  # POH ground roll 293 m / 50 ft 497 m
    assert 250.0 <= fp["landing_total_m"] <= 650.0

    cc = perf["climb_ceiling"]
    assert 3.0 <= cc["sea_level_roc_m_s"] <= 7.5
    assert 3500.0 <= cc["service_ceiling_m"] <= 6500.0  # POH 4,267 m

    assert perf["cost_dapca_iv"]["status"] == "estimated"
    assert perf["cost_dapca_iv"]["unit_flyaway_usd"] > 50_000

    lw = analyze_loads_weight({
        "aircraft_class": "ga",
        "category": "normal",
        "mtow_kg": 1157.0,
        "sref_m2": 16.2,
        "aspect_ratio": 7.32,
        "taper_ratio": 0.69,
        "t_c_ratio": 0.12,
        "fuselage_length_m": 8.28,
        "fuselage_diameter_m": 1.22,
        "v_cruise_m_s": 63.0,
        "altitude_m": 2440.0,
        "fuel_mass_kg": 144.0,
        "payload_mass_kg": 256.0,
    })
    oew_est = lw["class2_weights"]["breakdown_kg"]["empty_total"]
    assert 580.0 <= oew_est <= 920.0  # Within +/-23% of published 757 kg
    vn = lw["vn_envelope"]
    assert vn["load_factors"]["n_max_maneuver"] == 3.8
    assert vn["load_factors"]["n_min_maneuver"] == -1.52
    assert lw["class2_weights"]["fidelity"]["domain"] == "class2_weights"
    assert vn["fidelity"]["domain"] == "vn_envelope"


def test_vv_atr_72_600_regional_turboprop() -> None:
    """ATR 72-600 (MTOW 23,000 kg, OEW 13,500 kg, Range 1,370-1,528 km, TOFL 1,315 m, Ceil 7,620 m)."""
    perf = analyze_performance({
        "aircraft_class": "transport",
        "propulsion_type": "fuel",
        "engine_type": "turboprop",
        "mtow_kg": 23000.0,
        "oew_kg": 13500.0,
        "max_payload_kg": 7500.0,
        "max_fuel_or_battery_kg": 5000.0,
        "sref_m2": 61.0,
        "aspect_ratio": 12.0,
        "cd0": 0.025,
        "oswald_e": 0.82,
        "cl_max": 1.60,
        "cl_max_to": 2.10,
        "cl_max_ldg": 2.60,
        "power_sl_kw": 4100.0,
        "propulsive_efficiency": 0.84,
        "bsfc_kg_kw_hr": 0.28,
        "cruise_altitude_m": 6100.0,
        "v_cruise_m_s": 142.0,
        "reserve_fraction": 0.12,
    })
    assert perf["status"] == "verified"
    pr = perf["payload_range"]
    assert 1150.0 <= pr["harmonic_range_km"] <= 1850.0  # Published ~1,370-1,528 km
    assert pr["ferry_range_km"] > pr["harmonic_range_km"]

    fp = perf["field_performance"]
    assert fp["balanced_field_factor_applied"] is True
    assert 1000.0 <= fp["takeoff_total_m"] <= 1700.0  # Published 1,315 m

    cc = perf["climb_ceiling"]
    assert 5500.0 <= cc["service_ceiling_m"] <= 9200.0  # Published 7,620 m

    c2 = class2_component_weights({
        "aircraft_class": "transport",
        "mtow_kg": 23000.0,
        "sref_m2": 61.0,
        "aspect_ratio": 12.0,
        "taper_ratio": 0.54,
        "t_c_ratio": 0.16,
        "fuselage_length_m": 27.17,
        "fuselage_diameter_m": 2.86,
        "v_cruise_m_s": 142.0,
        "altitude_m": 6100.0,
        "fuel_mass_kg": 5000.0,
        "payload_mass_kg": 7500.0,
    })
    assert 10500.0 <= c2["breakdown_kg"]["empty_total"] <= 16200.0  # Within +/-22% of 13,500 kg
    assert 95.0 <= c2["breakdown_kg"]["vtail"] <= 350.0  # Raymer Eq. 15.27 full V-tail factors (default 0.10*Sref)


def test_vv_airbus_a320_200_subsonic_jet() -> None:
    """Airbus A320-200 (MTOW 78,000 kg, OEW 42,600 kg, M0.78, Harmonic ~5,000 km, TOFL 2,090 m)."""
    perf = analyze_performance({
        "aircraft_class": "transport",
        "propulsion_type": "fuel",
        "engine_type": "jet",
        "mtow_kg": 78000.0,
        "oew_kg": 42600.0,
        "max_payload_kg": 20000.0,
        "max_fuel_or_battery_kg": 19000.0,
        "sref_m2": 122.6,
        "aspect_ratio": 9.5,
        "cd0": 0.020,
        "oswald_e": 0.82,
        "cl_max": 1.50,
        "cl_max_to": 2.20,
        "cl_max_ldg": 2.80,
        "thrust_weight_sl": 0.295,
        "tsfc_kg_n_hr": 0.058,
        "cruise_altitude_m": 11000.0,
        "v_cruise_m_s": 230.0,
        "v_mo_m_s": 180.0,
        "m_mo": 0.82,
        "reserve_fraction": 0.12,
    })
    assert perf["status"] == "verified"
    # Transonic M=0.78 without WaveDrag must emit explicit warning
    assert any("Transonic" in w for w in perf["applicability"]["warnings"])

    pr = perf["payload_range"]
    assert 4200.0 <= pr["harmonic_range_km"] <= 6200.0  # Published ~4,800-5,500 km
    assert pr["ferry_range_km"] > pr["harmonic_range_km"]

    fp = perf["field_performance"]
    assert 1600.0 <= fp["takeoff_total_m"] <= 2600.0  # Published 2,090 m

    fe = perf["flight_envelope"]
    assert 0.78 <= fe["max_level_mach"] <= 0.82
    assert fe["max_envelope_altitude_m"] >= 11000.0

    c2 = class2_component_weights({
        "aircraft_class": "transport",
        "mtow_kg": 78000.0,
        "sref_m2": 122.6,
        "aspect_ratio": 9.5,
        "taper_ratio": 0.24,
        "t_c_ratio": 0.12,
        "sweep_c4_deg": 25.0,
        "fuselage_length_m": 37.57,
        "fuselage_diameter_m": 3.95,
        "v_cruise_m_s": 230.0,
        "altitude_m": 11000.0,
        "fuel_mass_kg": 19000.0,
        "payload_mass_kg": 20000.0,
    })
    assert 33000.0 <= c2["breakdown_kg"]["empty_total"] <= 51500.0  # Within +/-23% of 42,600 kg
    assert 400.0 <= c2["breakdown_kg"]["htail"] <= 850.0
    assert 350.0 <= c2["breakdown_kg"]["vtail"] <= 800.0

    # FAR 25.337(c) n_min=-1.0 and FAR 25.341 high-altitude gust attenuation above 20,000 ft
    lw_sl = analyze_loads_weight({
        "aircraft_class": "transport", "category": "transport", "mtow_kg": 78000.0,
        "sref_m2": 122.6, "aspect_ratio": 9.5, "fuselage_length_m": 37.57,
        "fuselage_diameter_m": 3.95, "v_cruise_m_s": 230.0, "altitude_m": 3000.0,
    })
    lw_hi = analyze_loads_weight({
        "aircraft_class": "transport", "category": "transport", "mtow_kg": 78000.0,
        "sref_m2": 122.6, "aspect_ratio": 9.5, "fuselage_length_m": 37.57,
        "fuselage_diameter_m": 3.95, "v_cruise_m_s": 230.0, "altitude_m": 11000.0,
    })
    assert lw_hi["vn_envelope"]["load_factors"]["n_min_maneuver"] == -1.0
    assert lw_hi["vn_envelope"]["load_factors"]["n_gust_vc_pos"] < lw_sl["vn_envelope"]["load_factors"]["n_gust_vc_pos"]
