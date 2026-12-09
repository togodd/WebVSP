"""V&V benchmark suite for Phase P1-C five multi-aircraft archetypes & 4D taxonomy.

Independently verifies published/analytical engineering bounds across:
1. BWB / Tailless Flying Wing (zero phantom tails, Korn transonic M_dd)
2. eVTOL Tiltrotor & Multicopter (transition corridor, OEI hover margin, C-rate derating, wingless loads)
3. V-BAT Ducted-Fan Tailsitter (shroud momentum gain with lip loss, 90-deg pitch-over vane authority)
4. Vectored Jet-VTOL UAV (suckdown + HGI thrust lapse, hover fuel burn without rotor disk loading)
5. Collaborative Combat Aircraft — CCA YFQ-44A/48A (V-tail weights, Korn M_dd, multi-leg combat radius w/ ordnance drop)
"""
from __future__ import annotations

import math

import pytest

from app.agent3.ledger.contracts import MissionSpec, VehicleProfile
from app.agent3.ledger.contracts_physics import (
    HttpLoadsWeightActionInput,
    PerformanceSpec,
)
from app.agent3.ledger.service_physics import (
    run_performance_action,
)
from app.engineering.class2_weights import class2_component_weights
from app.engineering.loads_weight import analyze_loads_weight
from app.engineering.performance import analyze_performance
from app.engineering.sizing import mission_closure
from app.engineering.taxonomy import resolve_vehicle_taxonomy


def _mock_buildup(*, sref: float, bref: float, cd0: float, cl: float = 0.4, cdi: float = 0.008, cd_wave: float = 0.0) -> dict:
    return {
        "length_unit": "m",
        "reference": {"sref": sref, "bref": bref, "cref": sref / bref},
        "condition": {"mach": 0.25, "rho": 1.225, "vinf": 85.0, "cl": cl},
        "lift": cl,
        "drag": {"parasite": cd0, "induced": cdi, "wave": cd_wave, "total": cd0 + cdi + cd_wave},
    }


def test_bwb_tailless_weights_and_transonic_korn() -> None:
    """BWB omits phantom H/V tails when fuselage=0 and evaluates Korn drag-divergence M_dd."""
    weights = class2_component_weights({
        "aircraft_class": "transport",
        "airframe_topology": "bwb",
        "vtol_mode": "none_ctol",
        "propulsion_architecture": "turbofan",
        "speed_regime": "high_subsonic_transonic",
        "mtow_kg": 180_000.0,
        "sref_m2": 720.0,
        "aspect_ratio": 6.8,
        "sweep_c4_deg": 36.0,
        "t_c_ratio": 0.11,
        "v_cruise_m_s": 240.0,
        "altitude_m": 11_000.0,
    })
    assert weights["breakdown_kg"]["htail"] == 0.0
    assert weights["breakdown_kg"]["vtail"] == 0.0
    assert weights["breakdown_kg"]["fuselage"] == 0.0
    assert weights["taxonomy"]["has_horizontal_tail"] is False
    assert weights["taxonomy"]["has_vertical_tail"] is False

    perf = analyze_performance({
        "aircraft_class": "transport",
        "propulsion_type": "fuel",
        "engine_type": "jet",
        "airframe_topology": "bwb",
        "speed_regime": "high_subsonic_transonic",
        "mtow_kg": 180_000.0,
        "oew_kg": 92_000.0,
        "sref_m2": 720.0,
        "aspect_ratio": 6.8,
        "cd0": 0.015,
        "sweep_c4_deg": 36.0,
        "t_c_ratio": 0.11,
        "cruise_altitude_m": 11_000.0,
        "v_cruise_m_s": 240.0,
    })
    assert perf["status"] == "verified"
    korn = perf["regime_analysis"]["transonic_korn"]
    cos_sw = math.cos(math.radians(36.0))
    expected_mdd = (0.95 / cos_sw) - (0.11 / (cos_sw ** 2)) - (korn["cl_cruise"] / (10.0 * (cos_sw ** 3)))
    assert korn["m_dd"] == pytest.approx(expected_mdd, abs=1e-3)
    assert korn["m_cr"] < korn["m_dd"]
    assert korn["exceeds_mdd"] is False

    # Supersonic vtail_ucav / flying wing at M=1.6 must NOT trigger Lock 4th-power transonic Korn drag!
    sup_ucav = analyze_performance({
        "aircraft_class": "supersonic",
        "propulsion_type": "fuel",
        "engine_type": "jet",
        "airframe_topology": "vtail_ucav",
        "speed_regime": "supersonic",
        "mtow_kg": 4500.0,
        "oew_kg": 2400.0,
        "sref_m2": 12.0,
        "aspect_ratio": 4.2,
        "cd0": 0.020,
        "thrust_weight_sl": 0.85,
        "cruise_altitude_m": 12_000.0,
        "v_cruise_m_s": 472.0,  # M ~ 1.60
    })
    assert sup_ucav["status"] == "verified"
    assert "transonic_korn" not in (sup_ucav.get("regime_analysis") or {})


def test_evtol_tiltrotor_transition_oei_crate_and_wingless_multicopter() -> None:
    """eVTOL tiltrotor produces monotone transition lift share, OEI check, and C-rate; multicopter omits sref."""
    perf = analyze_performance({
        "aircraft_class": "evtol",
        "propulsion_type": "evtol",
        "airframe_topology": "conventional",
        "vtol_mode": "tiltrotor_tiltwing",
        "propulsion_architecture": "electric_prop",
        "mtow_kg": 2200.0,
        "oew_kg": 1450.0,
        "max_payload_kg": 400.0,
        "max_fuel_or_battery_kg": 550.0,
        "sref_m2": 14.0,
        "aspect_ratio": 10.0,
        "cd0": 0.028,
        "cl_max": 1.6,
        "thrust_weight_sl": 1.55,
        "n_rotors": 6,
        "hover_disk_loading_pa": 480.0,
        "figure_of_merit": 0.74,
        "battery_wh_kg": 240.0,
        "cruise_altitude_m": 1000.0,
        "v_cruise_m_s": 85.0,
    })
    tr = perf["regime_analysis"]["evtol_transition"]
    assert tr["n_rotors"] == 6
    assert tr["oei_hover_feasible"] is True
    assert math.isclose(tr["tw_oei"], 1.55 * (5.0 / 6.0), rel_tol=1e-3)
    assert tr["oei_power_ratio"] > 1.08  # (6/5)^(1/2) ~ 1.095 for fixed total thrust, higher DL_OEI
    assert tr["transition_complete_speed_m_s"] is not None and 25.0 < tr["transition_complete_speed_m_s"] < 65.0
    shares = [row["wing_lift_fraction"] for row in tr["corridor"]]
    assert shares[0] == 0.0 and shares[-1] == 1.0 and shares == sorted(shares)
    assert tr["battery_c_rate"]["c_rate_oei"] > tr["battery_c_rate"]["c_rate_hover"] > 0.5

    # High-altitude field must lapse OEI hover T/W consistently by sigma^(1/3).
    perf_hot_high = analyze_performance({
        "aircraft_class": "evtol",
        "propulsion_type": "evtol",
        "vtol_mode": "tiltrotor_tiltwing",
        "mtow_kg": 2200.0,
        "oew_kg": 1450.0,
        "max_fuel_or_battery_kg": 550.0,
        "sref_m2": 14.0,
        "aspect_ratio": 10.0,
        "cd0": 0.028,
        "thrust_weight_sl": 1.55,
        "n_rotors": 6,
        "field_altitude_m": 2500.0,
        "cruise_altitude_m": 3000.0,
        "v_cruise_m_s": 85.0,
    })
    assert perf_hot_high["regime_analysis"]["evtol_transition"]["tw_oei"] < tr["tw_oei"]

    # Hybrid eVTOL without explicit hybrid_battery_mass_kg uses 40% battery split (not 100%); explicit 0.0 disables C-rate.
    hyb_evtol = analyze_performance({
        "aircraft_class": "evtol",
        "propulsion_type": "hybrid",
        "engine_type": "piston",
        "vtol_mode": "lift_cruise",
        "mtow_kg": 2000.0,
        "oew_kg": 1200.0,
        "max_fuel_or_battery_kg": 500.0,
        "sref_m2": 14.0,
        "aspect_ratio": 10.0,
        "cd0": 0.028,
        "battery_wh_kg": 240.0,
        "cruise_altitude_m": 1500.0,
        "v_cruise_m_s": 70.0,
    })
    assert hyb_evtol["regime_analysis"]["evtol_transition"]["battery_c_rate"]["battery_energy_wh"] == pytest.approx(200.0 * 240.0, rel=1e-3)
    hyb_zero_batt = analyze_performance({
        "aircraft_class": "evtol",
        "propulsion_type": "hybrid",
        "engine_type": "piston",
        "vtol_mode": "lift_cruise",
        "mtow_kg": 2000.0,
        "oew_kg": 1200.0,
        "max_fuel_or_battery_kg": 500.0,
        "hybrid_battery_mass_kg": 0.0,
        "sref_m2": 14.0,
        "aspect_ratio": 10.0,
        "cd0": 0.028,
        "cruise_altitude_m": 1500.0,
        "v_cruise_m_s": 70.0,
    })
    assert hyb_zero_batt["regime_analysis"]["evtol_transition"]["battery_c_rate"] is None

    # Wingless multicopter (uav + rotary_wing + multicopter) uses rotorcraft weight/loads/performance WITHOUT sref_m2!
    mc_req = HttpLoadsWeightActionInput.model_validate({
        "version": 0,
        "loads": {
            "aircraft_class": "uav",
            "airframe_topology": "rotary_wing",
            "vtol_mode": "multicopter",
            "n_rotors": 4,
            "rotor_diameter_m": 0.55,
            "mtow_kg": 18.0,
            "v_cruise_m_s": 14.0,
        },
    })
    mc_res = analyze_loads_weight(mc_req.loads.model_dump(mode="json", exclude_none=True))
    assert mc_res["status"] == "pass"
    assert mc_res["class2_weights"]["breakdown_kg"]["htail"] == 0.0
    assert mc_res["class2_weights"]["breakdown_kg"]["vtail"] == 0.0
    assert mc_res["class2_weights"]["breakdown_kg"]["fuselage"] > 1.0  # carbon hub/arms mass, not 0
    assert mc_res["class2_weights"]["vspkit_mass_plan"][0]["component"] == "MainRotor"
    assert mc_res["vn_envelope"]["load_factors"]["n_max_maneuver"] == 3.5
    assert mc_res["vn_envelope"]["load_factors"]["n_min_maneuver"] == -1.0

    mc_perf = analyze_performance({
        "aircraft_class": "uav",
        "propulsion_type": "electric",
        "airframe_topology": "rotary_wing",
        "vtol_mode": "multicopter",
        "n_rotors": 4,
        "rotor_diameter_m": 0.55,
        "mtow_kg": 18.0,
        "oew_kg": 7.5,
        "max_fuel_or_battery_kg": 6.0,
        "cruise_altitude_m": 100.0,
        "v_cruise_m_s": 14.0,
    })
    assert mc_perf["status"] == "verified"
    assert mc_perf["configuration_model"] == "helicopter"
    assert "evtol_transition" in mc_perf["regime_analysis"]

    # Electric multicopter with aircraft_class="evtol", propulsion_type="evtol" must use battery (NOT piston fuel!).
    evtol_mc = analyze_performance({
        "aircraft_class": "evtol",
        "propulsion_type": "evtol",
        "airframe_topology": "rotary_wing",
        "vtol_mode": "multicopter",
        "n_rotors": 6,
        "rotor_diameter_m": 1.8,
        "mtow_kg": 650.0,
        "oew_kg": 370.0,
        "max_payload_kg": 100.0,
        "max_fuel_or_battery_kg": 180.0,
        "battery_wh_kg": 220.0,
        "cruise_altitude_m": 300.0,
        "v_cruise_m_s": 25.0,
    })
    elec_mc = analyze_performance({
        "aircraft_class": "uav",
        "propulsion_type": "electric",
        "airframe_topology": "rotary_wing",
        "vtol_mode": "multicopter",
        "n_rotors": 6,
        "rotor_diameter_m": 1.8,
        "mtow_kg": 650.0,
        "oew_kg": 370.0,
        "max_payload_kg": 100.0,
        "max_fuel_or_battery_kg": 180.0,
        "battery_wh_kg": 220.0,
        "cruise_altitude_m": 300.0,
        "v_cruise_m_s": 25.0,
    })
    assert evtol_mc["configuration_model"] == "helicopter"
    assert evtol_mc["payload_range"]["ferry_range_km"] == pytest.approx(elec_mc["payload_range"]["ferry_range_km"], rel=1e-3)
    assert evtol_mc["helicopter_power"]["hover_endurance_mtow_min"] < 60.0  # Li-ion ~20-35 min, NOT ~360 min AvGas!


def test_vbat_ducted_fan_tailsitter_shroud_gain_and_vane_authority() -> None:
    """V-BAT ducted-fan tailsitter quantifies lip-adjusted shroud gain & 90-deg pitch-over vane control."""
    perf = analyze_performance({
        "aircraft_class": "uav",
        "propulsion_type": "fuel",
        "engine_type": "piston",
        "airframe_topology": "tailsitter_wing",
        "vtol_mode": "tailsitter_ducted",
        "propulsion_architecture": "ducted_fan",
        "mtow_kg": 56.0,
        "oew_kg": 34.0,
        "sref_m2": 1.35,
        "aspect_ratio": 8.0,
        "cd0": 0.032,
        "rotor_diameter_m": 0.56,
        "shroud_area_ratio": 1.08,
        "lip_loss_factor": 0.90,
        "vane_area_m2": 0.14,
        "vane_moment_arm_m": 0.95,
        "crosswind_m_s": 8.0,
        "cruise_altitude_m": 1500.0,
        "v_cruise_m_s": 28.0,
    })
    ts = perf["regime_analysis"]["ducted_tailsitter"]
    # Ideal sqrt(2*1.08)*0.90 = 1.3227 -> thrust gain 1.3227^(2/3) = 1.205
    assert 1.25 <= ts["shroud_power_reduction_factor"] <= 1.40
    assert 1.15 <= ts["fixed_power_thrust_gain"] <= 1.28
    assert ts["hover_power_shrouded_kw"] < ts["hover_power_open_kw"]
    assert ts["pitch_over_authority_ratio"] > 1.5
    assert ts["pitch_over_controllable"] is True
    assert perf["field_performance"]["mode"] == "vtol"

    # Doubling vane_moment_arm_m must strictly double pitch_over_authority_ratio (no algebraic cancellation).
    perf_long_arm = analyze_performance({
        "aircraft_class": "uav",
        "propulsion_type": "fuel",
        "engine_type": "piston",
        "airframe_topology": "tailsitter_wing",
        "vtol_mode": "tailsitter_ducted",
        "propulsion_architecture": "ducted_fan",
        "mtow_kg": 56.0,
        "oew_kg": 34.0,
        "sref_m2": 1.35,
        "aspect_ratio": 8.0,
        "cd0": 0.032,
        "rotor_diameter_m": 0.56,
        "shroud_area_ratio": 1.08,
        "lip_loss_factor": 0.90,
        "vane_area_m2": 0.14,
        "vane_moment_arm_m": 1.90,
        "crosswind_m_s": 8.0,
        "cruise_altitude_m": 1500.0,
        "v_cruise_m_s": 28.0,
    })
    assert perf_long_arm["regime_analysis"]["ducted_tailsitter"]["pitch_over_authority_ratio"] == pytest.approx(
        2.0 * ts["pitch_over_authority_ratio"], rel=1e-2
    )
    # Explicit crosswind_m_s=0.0 must be preserved (not falsy-defaulted to 10.0).
    perf_calm = analyze_performance({
        "aircraft_class": "uav",
        "propulsion_type": "fuel",
        "engine_type": "piston",
        "airframe_topology": "tailsitter_wing",
        "vtol_mode": "tailsitter_ducted",
        "propulsion_architecture": "ducted_fan",
        "mtow_kg": 56.0,
        "sref_m2": 1.35,
        "aspect_ratio": 8.0,
        "crosswind_m_s": 0.0,
        "cruise_altitude_m": 1500.0,
        "v_cruise_m_s": 28.0,
    })
    assert perf_calm["regime_analysis"]["ducted_tailsitter"]["crosswind_m_s"] == 0.0

    # Mission hover segment with shroud_area_ratio must burn strictly less fuel than open rotor!
    buildup = _mock_buildup(sref=1.35, bref=3.29, cd0=0.032)
    base_mission = {
        "name": "VBAT-ISR",
        "propulsion_type": "fuel",
        "engine_type": "piston",
        "fuel_available_kg": 14.0,
        "bsfc_kg_kw_hr": 0.42,
        "propulsive_efficiency": 0.72,
        "hover_disk_loading_pa": 2200.0,
        "figure_of_merit": 0.75,
        "assumption_source": "V-BAT class sizing",
        "segments": [
            {"name": "VerticalLaunch", "kind": "hover", "altitude_m": 0.0, "speed_m_s": 0.0, "climb_m_s": 2.0, "duration_s": 120.0},
            {"name": "Cruise", "kind": "cruise", "altitude_m": 1500.0, "speed_m_s": 28.0, "duration_s": 7200.0},
        ],
    }
    open_m = mission_closure(base_mission, buildup, [{"name": "MTOW", "mass_kg": 56.0}], 1.4)
    shroud_m = mission_closure({**base_mission, "shroud_area_ratio": 1.08}, buildup, [{"name": "MTOW", "mass_kg": 56.0}], 1.4)
    assert open_m["status"] == "pass" and shroud_m["status"] == "pass"
    assert shroud_m["segments"][0]["fuel_burned_kg"] < open_m["segments"][0]["fuel_burned_kg"]


def test_jet_vtol_hover_suckdown_hgi_and_mission_without_rotor_dl() -> None:
    """Vectored jet-VTOL evaluates suckdown + HGI lapse and closes hover mission WITHOUT rotor DL/FM."""
    perf = analyze_performance({
        "aircraft_class": "uav",
        "propulsion_type": "fuel",
        "engine_type": "jet",
        "airframe_topology": "conventional",
        "vtol_mode": "jet_vtol_vectored",
        "propulsion_architecture": "turbojet",
        "speed_regime": "high_subsonic_transonic",
        "mtow_kg": 450.0,
        "oew_kg": 240.0,
        "max_fuel_or_battery_kg": 150.0,
        "sref_m2": 3.2,
        "aspect_ratio": 5.5,
        "cd0": 0.022,
        "thrust_weight_sl": 1.40,
        "tsfc_kg_n_hr": 0.095,
        "hover_suckdown_fraction": 0.07,
        "hgi_delta_t_k": 20.0,
        "cruise_altitude_m": 6000.0,
        "v_cruise_m_s": 220.0,
    })
    jv = perf["regime_analysis"]["jet_vtol_hover"]
    assert jv["hover_feasible"] is True
    assert 1.15 < jv["tw_hover_effective"] < 1.32
    assert jv["hover_fuel_kg_per_min"] > 5.0
    assert jv["max_hover_endurance_min"] is not None and jv["max_hover_endurance_min"] > 5.0
    assert perf["field_performance"]["mode"] == "vtol"

    # Mission closure for jet hover/transition MUST NOT ask for hover_disk_loading_pa or figure_of_merit!
    spec = MissionSpec.model_validate({
        "name": "JetVTOL-Strike",
        "propulsion_type": "fuel",
        "engine_type": "jet",
        "fuel_available_kg": 150.0,
        "tsfc_kg_n_hr": 0.095,
        "hover_suckdown_fraction": 0.07,
        "hover_tsfc_kg_n_hr": 0.11,
        "cd_wave": 0.002,
        "assumption_source": "Micro-turbojet VTOL bench data",
        "segments": [
            {"name": "VTOL_TO", "kind": "hover", "altitude_m": 0.0, "speed_m_s": 0.0, "duration_s": 45.0},
            {"name": "Transition", "kind": "transition", "altitude_m": 100.0, "speed_m_s": 55.0, "duration_s": 45.0},
            {"name": "Cruise", "kind": "cruise", "altitude_m": 6000.0, "speed_m_s": 220.0, "duration_s": 1800.0},
            {"name": "VTOL_LDG", "kind": "hover", "altitude_m": 0.0, "speed_m_s": 0.0, "duration_s": 45.0},
        ],
    })
    buildup = _mock_buildup(sref=3.2, bref=4.2, cd0=0.022, cd_wave=0.002)
    mc = mission_closure(spec.model_dump(mode="json"), buildup, [{"name": "MTOW", "mass_kg": 450.0}], 1.3)
    assert mc["status"] == "pass"
    assert mc["segments"][0]["fuel_burned_kg"] > 4.0  # ~6.2 kg in 45s jet hover
    assert mc["segments"][1]["fuel_burned_kg"] < mc["segments"][0]["fuel_burned_kg"]  # blended transition < pure hover

    # Hybrid jet-VTOL hover applies suckdown and allows hp=0.0 without rotor DL/FM.
    hyb_no_suck = mission_closure(
        {
            "name": "HybJetVTOL",
            "propulsion_type": "hybrid",
            "engine_type": "jet",
            "hybrid_power_ratio": 0.0,
            "fuel_available_kg": 150.0,
            "energy_available_wh": 2000.0,
            "tsfc_kg_n_hr": 0.095,
            "propulsive_efficiency": 0.85,
            "hover_suckdown_fraction": 0.0,
            "assumption_source": "Hybrid jet-VTOL test",
            "segments": [{"name": "Hover", "kind": "hover", "altitude_m": 0.0, "speed_m_s": 0.0, "duration_s": 45.0}],
        },
        buildup,
        [{"name": "MTOW", "mass_kg": 450.0}],
        1.3,
    )
    hyb_suck = mission_closure(
        {
            "name": "HybJetVTOL",
            "propulsion_type": "hybrid",
            "engine_type": "jet",
            "hybrid_power_ratio": 0.0,
            "fuel_available_kg": 150.0,
            "energy_available_wh": 2000.0,
            "tsfc_kg_n_hr": 0.095,
            "propulsive_efficiency": 0.85,
            "hover_suckdown_fraction": 0.12,
            "assumption_source": "Hybrid jet-VTOL test",
            "segments": [{"name": "Hover", "kind": "hover", "altitude_m": 0.0, "speed_m_s": 0.0, "duration_s": 45.0}],
        },
        buildup,
        [{"name": "MTOW", "mass_kg": 450.0}],
        1.3,
    )
    assert hyb_no_suck["status"] == "pass" and hyb_suck["status"] == "pass"
    assert hyb_suck["fuel_required_kg"] > hyb_no_suck["fuel_required_kg"] * 1.10


def test_cca_yfq_combat_mission_payload_drop_vtail_weights_and_profile_merge() -> None:
    """CCA (YFQ-44A/48A class): V-tail zero-Htail weights, Korn M_dd, combat radius w/ ordnance drop, profile merge."""
    weights = class2_component_weights({
        "aircraft_class": "uav",
        "airframe_topology": "vtail_ucav",
        "vtol_mode": "none_ctol",
        "propulsion_architecture": "turbofan",
        "speed_regime": "high_subsonic_transonic",
        "mtow_kg": 2300.0,
        "sref_m2": 8.5,
        "aspect_ratio": 6.2,
        "sweep_c4_deg": 32.0,
        "t_c_ratio": 0.08,
        "fuselage_length_m": 6.5,
        "fuselage_diameter_m": 0.95,
        "v_cruise_m_s": 255.0,
        "altitude_m": 10_500.0,
    })
    assert weights["breakdown_kg"]["htail"] == 0.0
    assert weights["breakdown_kg"]["vtail"] > 0.0
    # Combined V-tail area defaults to 0.25*Sref (> 2x conventional 0.10*Sref single vertical fin).
    conv_weights = class2_component_weights({
        "aircraft_class": "uav",
        "airframe_topology": "conventional",
        "mtow_kg": 2300.0,
        "sref_m2": 8.5,
        "aspect_ratio": 6.2,
        "sweep_c4_deg": 32.0,
        "t_c_ratio": 0.08,
        "fuselage_length_m": 6.5,
        "fuselage_diameter_m": 0.95,
        "v_cruise_m_s": 255.0,
        "altitude_m": 10_500.0,
    })
    assert weights["breakdown_kg"]["vtail"] > 2.0 * conv_weights["breakdown_kg"]["vtail"]

    # High-transonic CCA cruise (M ~ 0.90) is accepted with Korn screening (not rejected at M>=0.88).
    cca_m90 = analyze_performance({
        "aircraft_class": "uav",
        "propulsion_type": "fuel",
        "engine_type": "jet",
        "airframe_topology": "vtail_ucav",
        "speed_regime": "high_subsonic_transonic",
        "mtow_kg": 2300.0,
        "oew_kg": 1200.0,
        "sref_m2": 8.5,
        "aspect_ratio": 6.2,
        "cd0": 0.018,
        "sweep_c4_deg": 35.0,
        "t_c_ratio": 0.08,
        "cruise_altitude_m": 10_500.0,
        "v_cruise_m_s": 268.0,  # M ~ 0.90
    })
    assert cca_m90["status"] == "verified"
    assert "transonic_korn" in cca_m90["regime_analysis"]

    # Multi-leg combat mission: Climb -> Cruise Out -> Loiter -> Dash (AB + payload drop) -> Cruise Back -> Descent -> Reserve
    spec = MissionSpec.model_validate({
        "name": "CCA-HiLoHi",
        "propulsion_type": "fuel",
        "engine_type": "jet",
        "fuel_available_kg": 800.0,
        "tsfc_kg_n_hr": 0.072,
        "afterburner_tsfc_multiplier": 1.85,
        "cd_wave": 0.003,
        "assumption_source": "YFQ-44A/48A class conceptual mission",
        "segments": [
            {"name": "Climb", "kind": "climb", "altitude_m": 5000.0, "speed_m_s": 180.0, "climb_m_s": 25.0, "duration_s": 400.0},
            {"name": "Ingress", "kind": "cruise", "altitude_m": 10500.0, "speed_m_s": 255.0, "duration_s": 1800.0},
            {"name": "StationLoiter", "kind": "loiter", "altitude_m": 9000.0, "speed_m_s": 195.0, "duration_s": 1200.0},
            {"name": "CombatDash", "kind": "dash", "altitude_m": 9000.0, "speed_m_s": 280.0, "duration_s": 240.0, "afterburner": True, "payload_drop_kg": 220.0},
            {"name": "Egress", "kind": "cruise", "altitude_m": 10500.0, "speed_m_s": 255.0, "duration_s": 1800.0},
            {"name": "Descent", "kind": "descent", "altitude_m": 4000.0, "speed_m_s": 180.0, "climb_m_s": -15.0, "duration_s": 400.0},
            {"name": "Reserve", "kind": "reserve", "altitude_m": 3000.0, "speed_m_s": 160.0, "duration_s": 1200.0},
        ],
    })
    buildup = _mock_buildup(sref=8.5, bref=7.26, cd0=0.018, cdi=0.006, cd_wave=0.003)
    mc = mission_closure(spec.model_dump(mode="json"), buildup, [{"name": "Combat_MTOW", "mass_kg": 2300.0}], 1.4)
    assert mc["status"] == "pass"
    assert mc["outbound_range_km"] > mc["inbound_range_km"] > 500.0
    assert mc["combat_radius_km"] == pytest.approx(min(mc["outbound_range_km"], mc["inbound_range_km"]), abs=1e-3)
    # Verify payload drop reduced mass entering Egress and loiter/reserve excluded from transit range.
    dash_row = next(s for s in mc["segments"] if s["segment"] == "CombatDash")
    egress_row = next(s for s in mc["segments"] if s["segment"] == "Egress")
    assert dash_row["payload_dropped_kg"] == 220.0
    assert math.isclose(egress_row["mass_start_kg"], dash_row["mass_end_kg"], abs_tol=1e-3)
    assert egress_row["fuel_burned_kg"] < mc["segments"][1]["fuel_burned_kg"]  # lighter return leg burns less fuel!

    # One-way drop (no return leg) must NOT report a combat_radius_km; excessive drop must FAIL cleanly!
    one_way = mission_closure(
        {**spec.model_dump(mode="json"), "segments": spec.model_dump(mode="json")["segments"][:4]},
        buildup,
        [{"name": "Combat_MTOW", "mass_kg": 2300.0}],
        1.4,
    )
    assert one_way["status"] == "pass"
    assert "combat_radius_km" not in one_way
    bad_drop = mission_closure(
        {
            **spec.model_dump(mode="json"),
            "segments": [
                {"name": "ExcessDrop", "kind": "dash", "altitude_m": 9000.0, "speed_m_s": 250.0, "duration_s": 60.0, "payload_drop_kg": 5000.0},
            ],
        },
        buildup,
        [{"name": "Combat_MTOW", "mass_kg": 2300.0}],
        1.4,
    )
    assert bad_drop["status"] == "fail"
    assert "empty-mass floor" in bad_drop["reason"]

    # Verify service_physics MERGES into vehicle_profile instead of clobbering notes/4D taxonomy!
    class _MemRepo:
        def __init__(self):
            self.data = {
                "version": 1,
                "vehicle_profile": VehicleProfile(
                    aircraft_class="uav",
                    propulsion_type="fuel",
                    cruise_mach=0.82,
                    airframe_topology="vtail_ucav",
                    vtol_mode="none_ctol",
                    propulsion_architecture="turbofan",
                    speed_regime="high_subsonic_transonic",
                    notes="YFQ-44A baseline",
                ).model_dump(mode="json"),
            }

        def read(self, _pid: str) -> dict:
            return dict(self.data)

        def change(self, _pid: str, fn, expected_version: int) -> None:
            assert expected_version == self.data["version"]
            fn(self.data)
            self.data["version"] += 1

    repo = _MemRepo()
    perf_res = run_performance_action(repo, "proj-cca", {
        "version": 1,
        "performance": PerformanceSpec(
            aircraft_class="uav",
            propulsion_type="fuel",
            engine_type="jet",
            mtow_kg=2300.0,
            sref_m2=8.5,
            aspect_ratio=6.2,
            cd0=0.018,
            cruise_altitude_m=10_500.0,
            v_cruise_m_s=255.0,
        ).model_dump(mode="json", exclude_none=True),
    })
    assert perf_res["taxonomy"]["airframe_topology"] == "vtail_ucav"
    assert "transonic_korn" in perf_res["regime_analysis"]
    # Existing notes and 4D taxonomy MUST survive run_performance_action!
    assert repo.data["vehicle_profile"]["notes"] == "YFQ-44A baseline"
    assert repo.data["vehicle_profile"]["airframe_topology"] == "vtail_ucav"

    # Switching aircraft_class clears stale inherited 4D fields in BOTH vehicle_profile AND returned performance result!
    glider_res = run_performance_action(repo, "proj-cca", {
        "version": 2,
        "performance": PerformanceSpec(
            aircraft_class="glider",
            propulsion_type="unpowered",
            mtow_kg=600.0,
            sref_m2=17.95,
            aspect_ratio=16.1,
            cd0=0.010,
            cruise_altitude_m=1500.0,
            v_cruise_m_s=25.0,
        ).model_dump(mode="json", exclude_none=True),
    })
    assert glider_res["configuration_model"] == "glider"
    assert glider_res["taxonomy"]["airframe_topology"] == "conventional"
    assert glider_res["taxonomy"]["propulsion_architecture"] == "unpowered"
    assert repo.data["vehicle_profile"]["aircraft_class"] == "glider"
    assert "airframe_topology" not in repo.data["vehicle_profile"]
    assert repo.data["vehicle_profile"]["notes"] == "YFQ-44A baseline"

    # Verify LLM tool path (`design_ledger(action="loads_weight")`) inherits wingless profile without pre-validation failure!
    import tempfile
    from pathlib import Path

    from app.agent3.ledger.tools import register as register_ledger_tools
    from app.agent3.model_tools import resolve_call
    from app.agent3.models import ToolCall
    from app.agent3.store import AgentStore
    from app.agent3.tools import Registry
    from app.domain.schemas import Project
    from app.store.sqlite_store import Database

    with tempfile.TemporaryDirectory() as td:
        db_path = Path(td) / "agent.sqlite3"
        db = Database(db_path)
        db.init()
        AgentStore(db_path)
        db.save_project(Project(id="proj-llm-mc", name="MC Test"))

        class _FakeState:
            database = db

        class _FakeRuntime:
            state = _FakeState()

        reg = Registry()
        register_ledger_tools(reg, _FakeRuntime(), "proj-llm-mc")
        # Seed vehicle_profile with wingless multicopter via ledger_update.
        upd_resolved = resolve_call(reg, ToolCall(
            id="c1",
            name="design_ledger",
            arguments={
                "action": "update",
                "version": 0,
                "vehicle_profile": {
                    "aircraft_class": "uav",
                    "propulsion_type": "electric",
                    "cruise_mach": 0.04,
                    "airframe_topology": "rotary_wing",
                    "vtol_mode": "multicopter",
                },
            },
        ))
        upd_res = reg.execute(upd_resolved, "thread-vv")
        assert upd_res.ok is True
        # Now invoke design_ledger(action="loads_weight") omitting sref_m2, aspect_ratio, and 4D keys.
        lw_resolved = resolve_call(reg, ToolCall(
            id="c2",
            name="design_ledger",
            arguments={
                "action": "loads_weight",
                "version": 1,
                "loads": {"aircraft_class": "uav", "mtow_kg": 12.0, "n_rotors": 4, "v_cruise_m_s": 12.0},
            },
        ))
        assert lw_resolved.name == "ledger_loads_weight"
        tool_res = reg.execute(lw_resolved, "thread-vv")
        assert tool_res.ok is True
        lw_data = tool_res.data["loads_weight"]
        assert lw_data["status"] == "pass"
        assert lw_data["class2_weights"]["taxonomy"]["is_wingless"] is True
        assert lw_data["class2_weights"]["vspkit_mass_plan"][0]["component"] == "MainRotor"


def test_legacy_taxonomy_resolution_backwards_compatibility() -> None:
    """Omitting all 4D fields preserves exact legacy interpretations across all classic classes."""
    assert resolve_vehicle_taxonomy({"aircraft_class": "ga", "propulsion_type": "fuel", "engine_type": "piston"})["airframe_topology"] == "conventional"
    assert resolve_vehicle_taxonomy({"aircraft_class": "glider", "propulsion_type": "unpowered"})["propulsion_architecture"] == "unpowered"
    assert resolve_vehicle_taxonomy({"aircraft_class": "helicopter", "propulsion_type": "fuel"})["vtol_mode"] == "helicopter"
    assert resolve_vehicle_taxonomy({"aircraft_class": "helicopter", "propulsion_type": "electric", "n_rotors": 6})["vtol_mode"] == "multicopter"
    assert resolve_vehicle_taxonomy({"aircraft_class": "supersonic", "propulsion_type": "fuel"}, cruise_mach=1.8)["speed_regime"] == "supersonic"
    with pytest.raises(ValueError, match="Unsupported airframe_topology"):
        resolve_vehicle_taxonomy({"airframe_topology": "ornithopter"})
