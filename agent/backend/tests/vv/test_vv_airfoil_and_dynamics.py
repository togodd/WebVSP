"""D1 Public Reference Benchmarks — 2D Airfoil (NeuralFoil) & 4-DOF Linearized Dynamics.

Benchmarks:
  1. NACA 2412 2D polar (Re=3e6, M=0.15) vs Abbott & von Doenhoff wind-tunnel data
     + Kulfan CST round-trip fidelity
  2. Linearized 4-DOF longitudinal & lateral-directional modal eigenvalues on textbook
     Cessna 182 / Navion stability derivatives (Roskam / Nelson) vs MIL-F-8785C criteria
  3. Zero-fabrication guard when MassProp inertia or VSPAERO_Stab derivatives are absent
"""
from __future__ import annotations

from app.engineering.airfoil_2d import analyze_airfoil_2d
from app.engineering.stability_dynamics import analyze_dynamics


def test_vv_naca2412_neuralfoil_and_kulfan_cst() -> None:
    """NACA 2412 at Re=3e6, M=0.15 vs Abbott & von Doenhoff (Clmax ~1.60-1.68, Cdmin ~0.0052-0.0062, Cm0 ~-0.052)."""
    res = analyze_airfoil_2d({
        "name": "naca2412",
        "reynolds": 3.0e6,
        "mach": 0.15,
        "alpha_min_deg": -6.0,
        "alpha_max_deg": 18.0,
        "alpha_points": 25,
    })
    assert res["status"] == "pass"
    assert res["fidelity"]["domain"] == "airfoil_neuralfoil"

    s = res["summary"]
    assert 1.45 <= s["cl_max"] <= 1.80
    assert 0.0045 <= s["cd_min"] <= 0.0085
    assert -0.070 <= s["cm0"] <= -0.030
    assert s["confidence_mean"] >= 0.85

    # Round-trip Kulfan CST weights must reproduce Clmax and Cm0 closely
    rt = analyze_airfoil_2d({
        "name": "naca2412_cst_roundtrip",
        "kulfan_parameters": res["kulfan_parameters"],
        "reynolds": 3.0e6,
        "mach": 0.15,
    })
    assert abs(rt["summary"]["cl_max"] - s["cl_max"]) <= 0.08
    assert abs(rt["summary"]["cm0"] - s["cm0"]) <= 0.01

    # Swept 25 deg transonic wave drag must strictly drop vs unswept wing in buildup coupling
    from app.agent3.analysis.buildup import _transonic_cd_wave_from_airfoil

    af_unswept = analyze_airfoil_2d({"name": "naca2412", "reynolds": 1e7, "mach": 0.78, "sweep_c4_deg": 0.0})
    af_swept = analyze_airfoil_2d({"name": "naca2412", "reynolds": 1e7, "mach": 0.78, "sweep_c4_deg": 25.0})
    cdw_0, _ = _transonic_cd_wave_from_airfoil(0.78, [af_unswept])
    cdw_25, _ = _transonic_cd_wave_from_airfoil(0.78, [af_swept])
    assert cdw_0 is not None and cdw_25 is not None and cdw_25 < cdw_0 * 0.5


def test_vv_4dof_dynamics_cessna_182_textbook() -> None:
    """Textbook Cessna 182 cruise stability derivatives (Roskam Part I / Nelson) -> MIL-F-8785C Level 1."""
    buildup = {
        "mass": {
            "mass_kg": 1202.0,
            "cg": [2.2, 0.0, 0.0],
            "inertia_kg_length2": {
                "Ixx": 1285.0,
                "Iyy": 1825.0,
                "Izz": 2667.0,
                "Ixz": 0.0,
            },
        },
        "reference": {"sref": 16.17, "bref": 10.97, "cref": 1.49, "xcg": 2.2},
        "condition": {"rho": 1.058, "vinf": 67.1},
        "lift": 0.307,
        "drag": {"total": 0.032},
        "pitching_moment": 0.04,
        "stability": {
            "derivatives": {
                "static": {
                    "CL_alpha": 4.41,
                    "CD_alpha": 0.121,
                    "CMm_alpha": -0.613,
                    "CS_beta": -0.393,
                    "Cl_beta": -0.0923,
                    "Cn_beta": 0.0587,
                },
                "damping": {
                    "CL_q": 3.9,
                    "Cm_q": -12.4,
                    "Cl_p": -0.484,
                    "Cl_r": 0.0798,
                    "Cn_p": -0.0278,
                    "Cn_r": -0.0937,
                },
                "control_surfaces": [
                    {"name": "elevator", "CMm_d": -1.122, "CL_d": 0.43},
                ],
            }
        },
    }
    dyn = analyze_dynamics(buildup)
    assert dyn["status"] == "pass"
    assert dyn["fidelity"]["domain"] == "dynamics_4dof"
    assert dyn["overall_mil_level"] <= 2

    sp = dyn["longitudinal"]["short_period"]
    assert sp["stable"] is True
    assert 2.0 <= sp["omega_n_rad_s"] <= 8.0  # Textbook ~4.5-5.5 rad/s
    assert 0.35 <= sp["zeta"] <= 1.10  # Textbook ~0.65-0.85
    assert sp["mil_level"] == 1

    ph = dyn["longitudinal"]["phugoid"]
    assert ph["stable"] is True
    assert 0.08 <= ph["omega_n_rad_s"] <= 0.40  # Textbook ~0.20 rad/s

    dr = dyn["lateral_directional"]["dutch_roll"]
    assert dr["stable"] is True
    assert 1.0 <= dr["omega_n_rad_s"] <= 5.0  # Textbook ~2.0-3.2 rad/s
    assert dr["mil_level"] <= 2

    roll = dyn["lateral_directional"]["roll"]
    assert roll["stable"] is True
    assert roll["tau_r_s"] is not None and roll["tau_r_s"] < 0.8  # Textbook ~0.10-0.20 s
    assert roll["mil_level"] == 1

    assert dyn["trim"]["status"] == "pass"
    assert dyn["trim"]["peak_abs_deflection_deg"] <= 25.0

    # Imperial ft model (slug/ft^3 & ft/s) must yield identical 4-DOF eigenvalues as SI m model
    from app.engineering.units import convert

    m_to_ft = convert(1.0, "m", "ft")
    buildup_ft = {
        **buildup,
        "length_unit": "ft",
        "mass": {
            "mass_kg": 1202.0,
            "cg": [2.2 * m_to_ft, 0.0, 0.0],
            "inertia_kg_length2": {
                "Ixx": 1285.0 * m_to_ft**2,
                "Iyy": 1825.0 * m_to_ft**2,
                "Izz": 2667.0 * m_to_ft**2,
                "Ixz": 0.0,
            },
        },
        "reference": {
            "sref": 16.17 * m_to_ft**2,
            "bref": 10.97 * m_to_ft,
            "cref": 1.49 * m_to_ft,
            "xcg": 2.2 * m_to_ft,
        },
        "condition": {
            "rho": convert(1.058, "kg/m**3", "slug/ft**3"),
            "vinf": 67.1 * m_to_ft,
        },
    }
    dyn_ft = analyze_dynamics(buildup_ft)
    assert dyn_ft["status"] == "pass"
    assert abs(dyn_ft["longitudinal"]["short_period"]["omega_n_rad_s"] - sp["omega_n_rad_s"]) < 1e-3
    assert abs(dyn_ft["longitudinal"]["short_period"]["zeta"] - sp["zeta"]) < 1e-3


def test_vv_dynamics_refuses_fabricated_inertia() -> None:
    """Missing native MassProp inertia or VSPAERO_Stab derivatives MUST return unverified."""
    res = analyze_dynamics({"mass": {"mass_kg": 1000.0}, "reference": {"sref": 12.0}})
    assert res["status"] == "unverified"
    assert res["missing_fields"]
