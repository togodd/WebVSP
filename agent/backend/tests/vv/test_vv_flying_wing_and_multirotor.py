"""D1 Public Reference Aircraft V&V Benchmarks — Flying-Wing / BWB & Pure Multi-Rotor.

Extends the conceptual physics V&V suite to two additional non-conventional configurations:
  1. Liebeck BWB-450 Tailless Blended-Wing-Body Transport (Liebeck, J. Aircraft 2004, 41(1)):
     - MTOW ~373,300 kg, OEW ~186,900 kg, Sref ~728 m², AR ~8.4, zero horizontal & vertical tails
     - Verifies htail_area_m2=0 / vtail_area_m2=0 exact zero tail weights, strict weight savings
       over an equivalent tailed transport baseline, and transonic range / L/D closure.
  2. Swept Pure Tailless Flying-Wing UAV (fuselage=0, htail=0, vtail=0):
     - Verifies Class II weight breakdown with zero fuselage and zero empennage,
     - Verifies reflex airfoil (MH 60) positive Cm0 > 0 vs cambered NACA 2412 negative Cm0 < 0,
     - Verifies 4-DOF linearized dynamics auto-selecting the wing `elevon` for longitudinal trim.
  3. DJI Matrice 600 Pro Pure Electric Multi-Rotor Hexacopter (6×21 in = 0.5334 m rotors):
     - MTOW 15.5 kg, dry OEW ~5.5 kg, 6×TB48S battery (~4.0 kg @ ~195 Wh/kg ≈ 780 Wh)
     - Verifies multi-rotor disk-area scaling, Glauert forward-flight power bucket (P_min < P_hover),
       hover endurance at MTOW (~18 min spec) and zero payload (~32-38 min spec), Class II dry OEW
       with htail=vtail=0, and 4-rotor vs 6-rotor disk-loading / hover-power scaling monotonicity.
"""
from __future__ import annotations

import pytest

from app.engineering.airfoil_2d import analyze_airfoil_2d
from app.engineering.loads_weight import class2_component_weights
from app.engineering.performance import analyze_performance
from app.engineering.stability_dynamics import analyze_dynamics


def test_vv_liebeck_bwb450_tailless_transport() -> None:
    """Liebeck BWB-450 (MTOW 373.3 t, OEW 186.9 t, S=728 m², AR=8.4, tailless, R~14,200 km)."""
    perf = analyze_performance({
        "aircraft_class": "transport",
        "propulsion_type": "fuel",
        "engine_type": "jet",
        "mtow_kg": 373300.0,
        "oew_kg": 186900.0,
        "max_payload_kg": 61000.0,
        "max_fuel_or_battery_kg": 125400.0,
        "sref_m2": 728.0,
        "aspect_ratio": 8.4,
        "cd0": 0.0115,
        "oswald_e": 0.85,
        "cl_max": 1.45,
        "thrust_weight_sl": 0.25,
        "tsfc_kg_n_hr": 0.056,
        "cruise_altitude_m": 10670.0,
        "v_cruise_m_s": 250.0,
        "reserve_fraction": 0.08,
    })
    assert perf["status"] == "verified"
    assert perf["configuration_model"] == "subsonic_fixed_wing"
    assert 19.0 <= perf["inputs_used"]["ld_cruise"] <= 26.5  # Published BWB-450 cruise L/D ~23
    pr = perf["payload_range"]
    assert 11000.0 <= pr["harmonic_range_km"] <= 18500.0  # Published ~14,200 km
    assert pr["ferry_range_km"] > pr["harmonic_range_km"]

    # Class II weights with zero empennage (htail_area_m2=0, vtail_area_m2=0)
    bwb_c2 = class2_component_weights({
        "aircraft_class": "transport",
        "mtow_kg": 373300.0,
        "n_limit": 2.5,
        "sref_m2": 728.0,
        "aspect_ratio": 8.4,
        "t_c_ratio": 0.14,
        "sweep_c4_deg": 35.0,
        "taper_ratio": 0.22,
        "fuselage_length_m": 42.0,
        "fuselage_diameter_m": 8.0,
        "htail_area_m2": 0.0,
        "vtail_area_m2": 0.0,
        "v_cruise_m_s": 250.0,
    })
    bk = bwb_c2["breakdown_kg"]
    assert bk["htail"] == 0.0
    assert bk["vtail"] == 0.0
    assert 135000.0 <= bk["empty_total"] <= 235000.0  # Published OEW ~186,900 kg

    # Identical wing/cabin baseline WITH conventional tails must be strictly heavier
    tailed_c2 = class2_component_weights({
        "aircraft_class": "transport",
        "mtow_kg": 373300.0,
        "n_limit": 2.5,
        "sref_m2": 728.0,
        "aspect_ratio": 8.4,
        "t_c_ratio": 0.14,
        "sweep_c4_deg": 35.0,
        "taper_ratio": 0.22,
        "fuselage_length_m": 42.0,
        "fuselage_diameter_m": 8.0,
        "htail_area_m2": 95.0,
        "vtail_area_m2": 65.0,
        "v_cruise_m_s": 250.0,
    })
    assert tailed_c2["breakdown_kg"]["htail"] > 0.0
    assert tailed_c2["breakdown_kg"]["vtail"] > 0.0
    assert bk["empty_total"] < tailed_c2["breakdown_kg"]["empty_total"]


def test_vv_pure_flying_wing_uav_reflex_and_elevon_dynamics() -> None:
    """Pure swept tailless flying-wing UAV (fuselage=0, tails=0), MH 60 reflex airfoil & elevon trim."""
    fw_c2 = class2_component_weights({
        "aircraft_class": "uav",
        "mtow_kg": 25.0,
        "n_limit": 4.0,
        "sref_m2": 2.0,
        "aspect_ratio": 8.0,
        "t_c_ratio": 0.12,
        "sweep_c4_deg": 25.0,
        "taper_ratio": 0.40,
        "fuselage_length_m": 0.0,
        "fuselage_diameter_m": 0.0,
        "htail_area_m2": 0.0,
        "vtail_area_m2": 0.0,
        "v_cruise_m_s": 30.0,
    })
    bk = fw_c2["breakdown_kg"]
    assert bk["fuselage"] == 0.0
    assert bk["htail"] == 0.0
    assert bk["vtail"] == 0.0
    assert bk["wing"] > 0.0
    assert 6.5 <= bk["empty_total"] <= 18.0

    # Reflex airfoil MH 60 (used on tailless flying wings) must provide positive Cm0 > 0,
    # contrasting with conventional cambered NACA 2412 (Cm0 < 0).
    mh60 = analyze_airfoil_2d({
        "name": "mh60",
        "reynolds": 1.0e6,
        "mach": 0.10,
        "alpha_min_deg": -4.0,
        "alpha_max_deg": 12.0,
        "alpha_points": 17,
    })
    n2412 = analyze_airfoil_2d({
        "name": "naca2412",
        "reynolds": 1.0e6,
        "mach": 0.10,
        "alpha_min_deg": -4.0,
        "alpha_max_deg": 12.0,
        "alpha_points": 17,
    })
    assert mh60["status"] == "pass" and n2412["status"] == "pass"
    # Hepperle MH 60 reflex section has near-zero/slightly positive Cm0 (~0.000..+0.010),
    # contrasting strongly with cambered NACA 2412 (Cm0 ~ -0.05).
    assert mh60["summary"]["cm0"] > 0.0
    assert n2412["summary"]["cm0"] < -0.025
    assert mh60["summary"]["cm0"] - n2412["summary"]["cm0"] > 0.04

    # 4-DOF linearized dynamics on swept tailless flying wing must auto-select `elevon` for trim
    buildup = {
        "mass": {
            "mass_kg": 25.0,
            "cg": [0.52, 0.0, 0.0],
            "inertia_kg_length2": {"Ixx": 11.5, "Iyy": 2.4, "Izz": 13.6, "Ixz": 0.0},
        },
        "reference": {"sref": 2.0, "bref": 4.0, "cref": 0.54, "xcg": 0.52},
        "condition": {"rho": 1.225, "vinf": 30.0},
        "lift": 0.223,
        "drag": {"total": 0.019},
        "pitching_moment": 0.025,
        "stability": {
            "derivatives": {
                "static": {
                    "CL_alpha": 4.15,
                    "CD_alpha": 0.095,
                    "CMm_alpha": -0.42,
                    "CS_beta": -0.085,
                    "Cl_beta": -0.075,
                    "Cn_beta": 0.032,
                },
                "damping": {
                    "CL_q": 2.1,
                    "Cm_q": -3.2,
                    "Cl_p": -0.44,
                    "Cl_r": 0.065,
                    "Cn_p": -0.022,
                    "Cn_r": -0.028,
                },
                "control_surfaces": [
                    {"name": "elevon", "CMm_d": -0.68, "CL_d": 0.35},
                    {"name": "elevon_roll", "CMm_d": 0.0, "CL_d": 0.0},
                ],
            }
        },
    }
    dyn = analyze_dynamics(buildup)
    assert dyn["status"] == "pass"
    assert dyn["longitudinal"]["short_period"]["stable"] is True
    assert dyn["longitudinal"]["phugoid"]["stable"] is True
    assert dyn["trim"]["control_surface"] == "elevon"
    assert dyn["trim"]["status"] == "pass"
    assert dyn["trim"]["peak_abs_deflection_deg"] <= 20.0


def test_vv_dji_m600_pro_multirotor_hexacopter() -> None:
    """DJI Matrice 600 Pro (6×21 in rotors, MTOW 15.5 kg, dry OEW ~5.5 kg, hover 18 / 38 min)."""
    base_spec = {
        "aircraft_class": "helicopter",
        "propulsion_type": "electric",
        "mtow_kg": 15.5,
        "oew_kg": 5.5,
        "max_payload_kg": 6.0,
        "max_fuel_or_battery_kg": 4.0,
        "n_rotors": 6,
        "rotor_diameter_m": 0.5334,  # 21 in
        "rotor_solidity": 0.085,
        "rotor_tip_speed_m_s": 115.0,
        "equiv_flat_plate_area_m2": 0.18,  # Open hexacopter arms, landing skids & gimbal
        "v_mo_m_s": 18.0,  # Published DJI M600 Pro max forward speed (65 km/h)
        "power_sl_kw": 6.0,
        "battery_wh_kg": 195.0,  # 6×TB48S ~780 Wh / 4.0 kg
        "reserve_fraction": 0.15,
        "cruise_altitude_m": 120.0,
        "v_cruise_m_s": 12.0,
    }
    perf = analyze_performance(base_spec)
    assert perf["status"] == "verified"
    assert perf["configuration_model"] == "helicopter"
    assert perf["inputs_used"]["n_rotors"] == 6

    hp = perf["helicopter_power"]
    assert hp["n_rotors"] == 6
    assert 1.28 <= hp["disk_area_m2"] <= 1.40  # 6 * pi * (0.5334/2)^2 = 1.341 m²
    assert 100.0 <= hp["disk_loading_pa"] <= 130.0  # 152 N / 1.341 m² = 113.4 Pa
    assert 1.40 <= hp["p_hover_oge_kw"] <= 2.45  # ~1.94 kW electric hover draw
    assert hp["p_min_kw"] < hp["p_hover_oge_kw"]  # Forward-flight translational-lift power bucket
    assert hp["hover_power_margin"] > 2.0  # 6 kW installed vs ~1.94 kW hover
    # Published DJI M600 Pro w/ 6×TB48S: ~18 min @ MTOW (5.5 kg payload), ~38 min empty (no payload)
    assert 14.0 <= hp["hover_endurance_mtow_min"] <= 26.0
    assert 26.0 <= hp["hover_endurance_empty_min"] <= 46.0
    assert hp["hover_endurance_empty_min"] > hp["hover_endurance_mtow_min"]
    assert hp["max_endurance_min"] > hp["hover_endurance_mtow_min"]

    pr = perf["payload_range"]
    assert 8.0 <= pr["harmonic_range_km"] <= 28.0
    assert pr["ferry_range_km"] > pr["harmonic_range_km"]

    # Class II dry OEW for 6-rotor electric multirotor (published M600 Pro airframe ~5.5 kg)
    c2 = class2_component_weights({
        "aircraft_class": "helicopter",
        "mtow_kg": 15.5,
        "n_rotors": 6,
        "rotor_diameter_m": 0.5334,
        "fuselage_length_m": 0.45,
        "fuselage_diameter_m": 0.32,
        "htail_area_m2": 0.0,
        "vtail_area_m2": 0.0,
        "v_cruise_m_s": 12.0,
    })
    bk = c2["breakdown_kg"]
    assert bk["htail"] == 0.0
    assert bk["vtail"] == 0.0
    assert 4.2 <= bk["empty_total"] <= 7.5  # Published ~5.5 kg dry OEW

    # Physics monotonicity: 4 identical rotors at the same MTOW have smaller total disk area
    # -> higher disk loading and strictly higher hover power than 6 rotors.
    quad_perf = analyze_performance({**base_spec, "n_rotors": 4})
    qhp = quad_perf["helicopter_power"]
    assert qhp["disk_area_m2"] < hp["disk_area_m2"]
    assert qhp["disk_loading_pa"] > hp["disk_loading_pa"]
    assert qhp["p_hover_oge_kw"] > hp["p_hover_oge_kw"]
    assert qhp["hover_endurance_mtow_min"] < hp["hover_endurance_mtow_min"]

    # Guard: negative or zero rotor_diameter_m must raise ValueError (never produce complex weights)
    with pytest.raises(ValueError, match="rotor_diameter_m"):
        class2_component_weights({
            "aircraft_class": "helicopter",
            "mtow_kg": 15.5,
            "n_rotors": 6,
            "rotor_diameter_m": -0.5,
            "v_cruise_m_s": 12.0,
        })

    # Regression (P0): hybrid helicopter endurance must split battery vs fuel energy mass,
    # never treating battery mass as liquid aviation fuel.
    heli_common = {
        "aircraft_class": "helicopter",
        "engine_type": "piston",
        "mtow_kg": 1000.0,
        "oew_kg": 600.0,
        "max_payload_kg": 200.0,
        "max_fuel_or_battery_kg": 200.0,
        "rotor_diameter_m": 9.5,
        "power_sl_kw": 180.0,
        "bsfc_kg_kw_hr": 0.28,
        "battery_wh_kg": 250.0,
        "reserve_fraction": 0.10,
        "cruise_altitude_m": 1000.0,
        "v_cruise_m_s": 45.0,
    }
    fuel_heli = analyze_performance({**heli_common, "propulsion_type": "fuel"})
    hybrid_heli = analyze_performance({
        **heli_common,
        "propulsion_type": "hybrid",
        "hybrid_battery_mass_kg": 120.0,
    })
    assert (
        hybrid_heli["helicopter_power"]["hover_endurance_mtow_min"]
        < fuel_heli["helicopter_power"]["hover_endurance_mtow_min"] * 0.55
    )
    assert (
        hybrid_heli["helicopter_power"]["max_endurance_min"]
        < fuel_heli["helicopter_power"]["max_endurance_min"] * 0.55
    )
