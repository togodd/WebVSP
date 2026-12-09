"""Structured physics fidelity and validity boundary disclosures (Phase A · M4 / D2).

Every conceptual and native-coupled engineering calculation emits a concise,
machine-readable `fidelity` record so UI cards and Design Review Reports state
method assumptions, valid regimes, and explicit limitations without ambiguity.
"""
from __future__ import annotations

from typing import Any

FIDELITY_CATALOG: dict[str, dict[str, Any]] = {
    "buildup_vspaero": {
        "domain": "buildup_vspaero",
        "title": "VSPAERO Inviscid Potential Flow + Component Parasite Drag",
        "level": "L3_Inviscid_Potential",
        "method": "OpenVSP 3.55.0 VSPAERO (VLM / Panel) + ParasiteDrag form-factor buildup + MassProp",
        "regime": "Attached subsonic/low-transonic flow (M < 0.72 without WaveDrag); rigid geometry",
        "assumptions": [
            "Inviscid, irrotational, steady potential flow with thin-wing or panel wake modeling",
            "Component skin-friction & form-factor buildup (Eckert / Blasius / Hoerner) added linearly to CDi",
        ],
        "limitations": [
            "Does not resolve viscous boundary-layer separation, post-stall lift drop, or shock-induced buffeting",
            "Transonic/supersonic drag requires native WaveDrag or high-fidelity CFD",
            "Propeller/rotor slipstream interference is only modeled when explicit actuator disks are configured",
        ],
        "reference": "OpenVSP 3.55.0 VSPAERO & ParasiteDrag User Documentation; Raymer Ch. 12",
    },
    "constraint_screening": {
        "domain": "constraint_screening",
        "title": "Conceptual Constraint Envelope (W/S vs T/W)",
        "level": "L2_Conceptual_Analytical",
        "method": "Raymer point-mass parabolic drag polar screening (ISA 1976)",
        "regime": "Subsonic fixed-wing, eVTOL, hybrid, glider & transonic/supersonic screening (M < 0.7 without cd_wave)",
        "assumptions": [
            "Parabolic polar CD = CD0 + k·CL² with constant Oswald efficiency and user-declared CLmax",
            "Quasi-steady flight conditions at ISA density with propulsion-regime altitude thrust lapse",
        ],
        "limitations": [
            "No trim drag penalty, compressibility drag rise (unless cd_wave supplied), or OEI yaw drag",
            "eVTOL hover power uses momentum-theory disk loading, Figure of Merit & hover drivetrain efficiency",
        ],
        "reference": "Raymer Ch. 5; Gudmundsson Ch. 3; Leishman Ch. 2",
    },
    "mission_closure": {
        "domain": "mission_closure",
        "title": "Multi-Segment Mission Energy / Fuel / Glide Closure",
        "level": "L2_Conceptual_Analytical",
        "method": "Segment-wise Breguet (jet/prop), battery energy, momentum hover, parallel-hybrid or sailplane glide closure",
        "regime": "Conceptual fixed-wing, eVTOL, parallel-hybrid, transonic/supersonic (with wave drag), and glider missions",
        "assumptions": [
            "Steady segment-level quasi-equilibrium with parabolic polar coupled to native buildup",
            "Constant segment SFC/BSFC or propulsive efficiency and declared reserve fraction",
        ],
        "limitations": [
            "Does not integrate full 6-DOF trajectory optimization, wind gradients, or battery Peukert voltage sag",
            "Transonic/supersonic segments require declared/NeuralFoil cd_wave or native WaveDrag",
        ],
        "reference": "Raymer Ch. 3 & Ch. 17; Gudmundsson Ch. 21; Thomas Sailplane Design",
    },
    "pareto_tradeoff": {
        "domain": "pareto_tradeoff",
        "title": "IPOPT Continuous Pareto Sizing & CasADi AD Sensitivity",
        "level": "L2_Conceptual_Analytical",
        "method": "AeroSandbox Opti (IPOPT NLP) + CasADi reverse-mode automatic differentiation",
        "regime": "Single-point cruise conceptual sizing (electric, fuel Breguet, or eVTOL hover+cruise)",
        "assumptions": [
            "Constant empty weight fraction and fixed CD0 across AR/wing-loading sweep",
            "Unconstrained structural aeroelasticity and wing-box fuel/battery volume",
        ],
        "limitations": [
            "Conceptual sizing optimum must be reconciled against 3D OpenVSP geometry and native VSPAERO",
            "Fixed empty-weight fraction under-penalizes very high aspect ratio wing bending mass",
        ],
        "reference": "Sharpe AeroSandbox (2021); Raymer Ch. 3 & Ch. 6",
    },
    "parameter_sweep": {
        "domain": "parameter_sweep",
        "title": "2D Conceptual Parameter Sweep & Carpet Plot",
        "level": "L2_Conceptual_Analytical",
        "method": "Parametric 2D grid evaluation using ISA 1976 + Raymer/Breguet/battery/eVTOL sizing closure",
        "regime": "Conceptual design-space exploration across AR, W/S, CD0, Oswald e, speed, altitude, battery or We/W0",
        "assumptions": [
            "Parabolic drag polar with propulsion altitude lapse and constant empty-weight fraction unless swept",
            "Feasibility requires CL <= CLmax, required T/W <= available T/W(h), and closed mass fraction denom >= 0.05",
        ],
        "limitations": [
            "Does not re-solve 3D OpenVSP geometry or aeroelastic weight coupling across the carpet grid",
            "Selected carpet-plot operating point should be validated with 3D OpenVSP + VSPAERO buildup",
        ],
        "reference": "Raymer Ch. 5 & Ch. 19; Roskam Part I",
    },
    "airfoil_neuralfoil": {
        "domain": "airfoil_neuralfoil",
        "title": "2D Viscous/Compressible Airfoil Polar (NeuralFoil)",
        "level": "L2_Neural_Surrogate",
        "method": "NeuralFoil (XFoil-trained physics-informed neural surrogate) + Kulfan CST + Raymer Eq. 12.15",
        "regime": "2D airfoil sections, Re ∈ [1e4, 1e8], M ∈ [0.0, 0.90], attached through mild post-stall",
        "assumptions": [
            "2D infinite-span section aerodynamics with XFoil e^N free transition model",
            "3D wing CLmax estimated via Raymer sweep reduction 0.9 · Clmax · cos(Λ_c/4)",
        ],
        "limitations": [
            "Accuracy degrades when analysis_confidence < 0.80, in deep post-stall, or strong transonic shocks",
            "Does not capture 3D tip stall, high-lift flap slots, or fuselage-wing junction separation",
        ],
        "reference": "Sharpe NeuralFoil (2023); Abbott & von Doenhoff; Raymer Eq. 12.15",
    },
    "class2_weights": {
        "domain": "class2_weights",
        "title": "Class II Statistical Component Weight Buildup",
        "level": "L1_Empirical",
        "method": "Raymer / Roskam / Torenbeek / Thomas / Prouty Class II empirical regressions",
        "regime": "Conceptual aircraft configurations within class MTOW and load-factor envelopes",
        "assumptions": [
            "Historical statistical scaling from geometry, MTOW, dynamic pressure, and ultimate load factor",
            "Composite material adjustment modeled via scalar structural factor",
        ],
        "limitations": [
            "Typical statistical scatter is ±10–20% relative to detailed CAD/FEM weight statements",
            "Novel structures, distributed propulsion mounts, and certification systems require bottom-up weights",
        ],
        "reference": "Raymer Ch. 15; Roskam Part V; Prouty Ch. 9; Thomas Sailplane Design",
    },
    "vn_envelope": {
        "domain": "vn_envelope",
        "title": "FAR-23/25 Maneuver & Discrete Gust V-n Envelope",
        "level": "L2_Conceptual_Analytical",
        "method": "14 CFR Part 23/25 maneuver bounds + Pratt & Walker discrete gust alleviation (K_g)",
        "regime": "Subsonic/transonic rigid-body symmetric flight loads",
        "assumptions": [
            "Rigid-body quasi-steady lift-curve slope and discrete 1-cos equivalent Pratt gust",
            "Wing root bending coupled linearly from native VSPAERO_Load 1g coefficient when present",
        ],
        "limitations": [
            "Excludes aeroelastic load alleviation, flutter/divergence boundaries, and asymmetric rolling pull-outs",
            "Does not replace full CS-23/25 continuous turbulence or FEM structural sizing",
        ],
        "reference": "14 CFR §23.333–23.341 / §25.333–25.341; NACA TN-3364",
    },
    "dynamics_4dof": {
        "domain": "dynamics_4dof",
        "title": "Linearized 4-DOF Modal Stability & MIL-F-8785C Rating",
        "level": "L3_Linearized_4DOF",
        "method": "SciPy state-space eigenanalysis from native MassProp inertia & VSPAERO_Stab derivatives",
        "regime": "Small perturbations about steady level trimmed flight; unaugmented bare airframe",
        "assumptions": [
            "Decoupled longitudinal (u, w, q, θ) and lateral-directional (β, p, r, φ) linear state matrices",
            "Quasi-steady aerodynamic derivatives evaluated at a single trim flight condition",
        ],
        "limitations": [
            "Inviscid VLM/Panel damping derivatives omit viscous roll-damping decay near stall and fuselage vortex shedding",
            "Unaugmented bare airframe only; closed-loop flight control laws (SAS/FBW) are not included",
        ],
        "reference": "MIL-F-8785C §3.2–3.3; Roskam Airplane Flight Dynamics Part I; Nelson Ch. 4–5",
    },
    "perf_subsonic_fixed_wing": {
        "domain": "perf_subsonic_fixed_wing",
        "title": "Subsonic Conceptual Point-Mass Performance",
        "level": "L2_Conceptual_Analytical",
        "method": "ISA 1976 + parabolic polar + Breguet / battery Payload–Range, Raymer field length, climb & h-M envelope",
        "regime": "Subsonic fixed-wing (GA, UAV, Transport) & eVTOL (M < 0.88)",
        "assumptions": [
            "Parabolic drag polar CD = CD0 + CL²/(π·AR·e) and steady point-mass equations of motion",
            "Standard propulsion lapse (jet σ^0.7, turboprop σ^0.85, piston Gagg-Farrar, electric constant power)",
        ],
        "limitations": [
            "Transonic drag rise (M >= 0.72) is approximate without native WaveDrag or airfoil M_dd data",
            "Takeoff/landing field lengths use conceptual average acceleration rather than OEI balanced-field simulation",
        ],
        "reference": "Raymer Ch. 17; Gudmundsson Ch. 17–19; Anderson Aircraft Performance",
    },
    "perf_glider": {
        "domain": "perf_glider",
        "title": "Unpowered Sailplane Glide Polar & Speed-to-Fly",
        "level": "L2_Conceptual_Analytical",
        "method": "Equilibrium unpowered parabolic glide polar, minimum sink, and MacCready cross-country speed-to-fly",
        "regime": "Unpowered fixed-wing sailplanes & gliders (subsonic incompressible, M < 0.50)",
        "assumptions": [
            "Small glide-path angle (cos γ ≈ 1), constant wing loading, still-air or uniform thermal climb rate",
            "Parabolic drag polar without flap-camber polar envelope shift across speed bands",
        ],
        "limitations": [
            "Does not model Reynolds-number laminar bucket shift at low speeds or water-ballast jettison transients",
            "Powered takeoff, climb, and fuel/battery range are intentionally omitted for unpowered sailplanes",
        ],
        "reference": "Thomas Fundamentals of Sailplane Design; Reichmann Cross-Country Soaring",
    },
    "perf_helicopter": {
        "domain": "perf_helicopter",
        "title": "Rotorcraft Forward-Flight Momentum & Power-Bucket Model",
        "level": "L2_Conceptual_Analytical",
        "method": "Glauert forward-flight inflow + blade profile (1 + 4.65μ²) + fuselage parasite power (Leishman Ch. 5)",
        "regime": "Conventional single-main-rotor helicopters in hover OGE & forward flight (advance ratio μ <= 0.40)",
        "assumptions": [
            "Uniform disk inflow with induced factor κ = 1.15 and lumped tail-rotor/transmission efficiency η_mech = 0.87",
            "Retreating-blade stall & advancing-tip Mach limit bounded by V_NE <= min(0.40·V_tip, 0.85·a - V_tip)",
        ],
        "limitations": [
            "Does not resolve nonuniform wake vortex interaction (BVI), blade flapping dynamics, or IGE ground cushion",
            "Autorotation height-velocity dead-man's curve and OEI Category A profiles require blade-element simulation",
        ],
        "reference": "Leishman Principles of Helicopter Aerodynamics Ch. 2 & 5; Prouty Helicopter Performance Ch. 1–3",
    },
    "perf_hybrid": {
        "domain": "perf_hybrid",
        "title": "Parallel Hybrid-Electric Fixed-Wing Performance",
        "level": "L2_Conceptual_Analytical",
        "method": "Dual-source energy accounting (constant-mass battery + Breguet fuel burn) & electric-boost altitude lapse",
        "regime": "Subsonic parallel hybrid-electric fixed-wing aircraft (M < 0.85)",
        "assumptions": [
            "Parallel architecture with fixed power split H_P and battery-first + fuel-Breguet cruise superposition",
            "Electric boost maintains rated power with altitude while thermal core follows piston/turboprop/jet lapse",
        ],
        "limitations": [
            "Does not optimize dynamic state-of-charge (SoC) trajectory, battery C-rate thermal derating, or regeneration",
            "Series-hybrid generator losses and inverter cooling drag increments require subsystem sizing",
        ],
        "reference": "Finger et al. (AIAA); Vries et al. Hybrid-Electric Sizing; Raymer Ch. 17",
    },
    "perf_supersonic": {
        "domain": "perf_supersonic",
        "title": "Supersonic Fixed-Wing Wave-Drag & Turbojet Performance",
        "level": "L2_Conceptual_Analytical",
        "method": "Sears–Haack / Raymer Ch. 12 wave drag + supersonic K(M) + dry/afterburning turbojet ram-lapse & Breguet",
        "regime": "Supersonic fixed-wing aircraft (0.85 <= M <= 2.5, h <= 20 km)",
        "assumptions": [
            "Volume wave drag from native WaveDrag when present, otherwise Raymer Eq. 12.46 Sears–Haack scaling",
            "Turbojet thrust model includes ISA density lapse and supersonic ram recovery; AB TSFC penalty applied when AB active",
        ],
        "limitations": [
            "Excludes detailed inlet shock-recovery maps, sonic-boom overpressure, and aerodynamic heating (M > 2.2)",
            "Transonic pitch-up, trim drag shift as AC moves from 25% to 50% MAC, and combat energy-maneuverability turn rates are simplified",
        ],
        "reference": "Raymer Ch. 12, 13 & 17; Mattingly Aircraft Engine Design; Nicolai Ch. 11",
    },
    "regime_transition_vtol": {
        "domain": "regime_transition_vtol",
        "title": "VTOL Transition Corridor, Shrouded-Fan, OEI & Jet-Hover Model",
        "level": "L2_Conceptual_Analytical",
        "method": "Momentum-theory rotor/ducted-fan hover, quasi-steady wing-lift transition, OEI power scaling, and suckdown/HGI jet lapse",
        "regime": "Conceptual eVTOL (lift+cruise, tiltrotor, multicopter), ducted-fan tailsitter (V-BAT class), and vectored jet-VTOL UAV",
        "assumptions": [
            "Quasi-steady speed-sweep transition balancing wing lift share against vertical rotor thrust",
            "Shrouded fan augmentation bounded by lip/tip-clearance loss; jet hover applies lump suckdown and HGI delta-T lapse",
        ],
        "limitations": [
            "Excludes unsteady rotor-wing wake interaction, dynamic transition trajectory optimization, and 3D thermal jet-impingement CFD",
            "Battery C-rate sag uses first-order linear internal-resistance approximation rather than full electrochemical cell model",
        ],
        "reference": "Leishman Ch. 2; Pereira Shrouded Rotor Theory (2008); Raymer Ch. 22 V/STOL",
    },
    "transonic_korn_drag": {
        "domain": "transonic_korn_drag",
        "title": "Transonic Korn Drag-Divergence (M_dd) & Lock Wave-Drag Estimate",
        "level": "L2_Conceptual_Analytical",
        "method": "Swept Korn equation (Mason/Gur) for M_dd and M_cr with Lock fourth-power transonic drag rise",
        "regime": "High-subsonic / transonic swept wings, BWBs, and CCA UCAVs (0.60 <= M <= 1.05)",
        "assumptions": [
            "Simple-sweep equivalence using quarter-chord sweep, average wing t/c, and airfoil technology factor kappa_A",
            "Attached transonic flow up to mild shock formation; assumes area-ruled fuselage integration",
        ],
        "limitations": [
            "Does not resolve 3D fuselage-wing junction shocks, shock-induced buffet onset, or aft-loaded supercritical pitching moment shift",
            "Use native OpenVSP WaveDrag/EmintonLord for supersonic M > 1.05 or transonic CFD for detailed shock tailoring",
        ],
        "reference": "Mason Configuration Aerodynamics Ch. 6; Gur, Mason & Schetz (2010); Korn (1975)",
    },
}


def fidelity_card(
    key: str,
    *,
    extra_limitations: list[str] | None = None,
    regime_override: str | None = None,
    method_override: str | None = None,
) -> dict[str, Any]:
    """Return a clean copy of a structured fidelity & validity boundary card."""
    base = FIDELITY_CATALOG[key]
    card = {
        "domain": base["domain"],
        "title": base["title"],
        "level": base["level"],
        "method": method_override or base["method"],
        "regime": regime_override or base["regime"],
        "assumptions": list(base["assumptions"]),
        "limitations": list(base["limitations"]),
        "reference": base["reference"],
    }
    if extra_limitations:
        card["limitations"].extend(extra_limitations)
    return card
