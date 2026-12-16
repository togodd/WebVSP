"""Traceable conceptual engineering method cards with canonical SHA-256 digests."""
from __future__ import annotations

import hashlib
import json


def canonical(value) -> bytes:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False).encode("utf-8")


def sha256(value: bytes) -> str:
    return hashlib.sha256(value).hexdigest()


CONCEPTUAL_METHOD_CARDS: dict[str, dict] = {
    "prior.webvsp.atmosphere.geopotential": {
        "id": "prior.webvsp.atmosphere.geopotential",
        "version": "1.0.0",
        "source": "U.S. Standard Atmosphere, 1976 (NOAA-S/T 76-1562) / ISO 2533 via ambiance",
        "scope": "Geopotential altitude standard atmosphere (temperature, pressure, density, speed of sound, viscosity).",
        "applicability": {"altitude_m": [-5000.0, 80000.0]},
        "limitations": "Standard ISA day only unless explicit temperature offset is modeled.",
    },
    "prior.openvsp.parasite.method": {
        "id": "prior.openvsp.parasite.method",
        "version": "1.0.0",
        "source": "OpenVSP ParasiteDrag component buildup (wetted area, skin friction, form factor, interference).",
        "scope": "Zero-lift parasite drag coefficient CD0 from native OpenVSP geometry and reference area.",
        "applicability": {"subsonic_to_transonic": True},
        "limitations": "Excrescence, cooling, and separated-flow drag require explicit additions.",
    },
    "prior.faa.phak.empty-weight-definition": {
        "id": "prior.faa.phak.empty-weight-definition",
        "version": "1.0.0",
        "source": "FAA Pilot's Handbook of Aeronautical Knowledge (FAA-H-8083-25) Ch.10 Weight and Balance",
        "scope": "Standard empty weight, useful load, and loaded gross mass accounting conventions.",
        "applicability": {"general": True},
        "limitations": "Distinguish airframe empty weight from propulsion energy storage and payload explicitly.",
    },
    "prior.raymer.class2.weights": {
        "id": "prior.raymer.class2.weights",
        "version": "1.0.0",
        "source": "Raymer, Aircraft Design: A Conceptual Approach (6th ed.), Ch.15 Tables 15.2 / Eq.15.25–15.53; Roskam Part V; Torenbeek Ch.8",
        "scope": "Conceptual Class II component weight regressions (GA / UAV / Transport / eVTOL / Glider / Helicopter / Supersonic / Hybrid).",
        "applicability": {
            "ga": {"mtow_kg": [400.0, 5700.0], "nz_ult": [3.0, 9.0]},
            "uav": {"mtow_kg": [1.5, 1500.0], "nz_ult": [2.5, 9.0]},
            "transport": {"mtow_kg": [5700.0, 400000.0], "nz_ult": [3.0, 4.5]},
            "evtol": {"mtow_kg": [150.0, 5000.0], "nz_ult": [3.0, 6.0]},
            "glider": {"mtow_kg": [180.0, 1200.0], "nz_ult": [6.0, 12.0]},
            "helicopter": {"mtow_kg": [300.0, 25000.0], "nz_ult": [3.5, 6.0]},
            "supersonic": {"mtow_kg": [3000.0, 200000.0], "nz_ult": [3.5, 13.5]},
            "hybrid": {"mtow_kg": [400.0, 45000.0], "nz_ult": [3.0, 6.0]},
        },
        "limitations": "Conceptual statistical regression (+/-10-20% scatter); out-of-domain inputs trigger explicit warning.",
    },
    "prior.far23_25.vn_envelope": {
        "id": "prior.far23_25.vn_envelope",
        "version": "1.0.0",
        "source": "14 CFR Part 23 (§23.333/§23.337/§23.341) & Part 25 (§25.333/§25.337/§25.341); Pratt & Walker NACA TN-3364 gust alleviation factor",
        "scope": "Maneuver V-n diagram (VS, VA, VC, VD, nmax, nmin) and discrete Pratt gust envelope.",
        "applicability": {"subsonic_to_transonic": True, "categories": ["normal", "utility", "aerobatic", "transport", "uav"]},
        "limitations": "Rigid-body quasi-steady gust approximation; aeroelastic/flutter boundaries require separate structural analysis.",
    },
    "prior.mil_f_8785c.flying_qualities": {
        "id": "prior.mil_f_8785c.flying_qualities",
        "version": "1.0.0",
        "source": "MIL-F-8785C (1980) §3.2–§3.3 & MIL-STD-1797A; Roskam Airplane Flight Dynamics Part I",
        "scope": "Linearized 4-DOF longitudinal & lateral-directional modal flying-quality Level 1/2/3 criteria.",
        "applicability": {"flight_phases": ["A", "B", "C"], "linear_small_perturbation": True},
        "limitations": "Requires verified native MassProp 6-component inertia and VSPAERO_Stab static/damping derivatives; unaugmented bare airframe.",
    },
    "prior.breguet.fuel_and_evtol": {
        "id": "prior.breguet.fuel_and_evtol",
        "version": "1.0.0",
        "source": "Raymer Ch.3 & Ch.17 Breguet Range/Endurance; Leishman Principles of Helicopter Aerodynamics Ch.2 (Momentum Theory Hover Power)",
        "scope": "Multi-propulsion mission closure: electric battery, Breguet jet/turboprop/piston fuel weight-fraction iteration, and eVTOL disk-loading hover + cruise.",
        "applicability": {"propulsion": ["electric", "fuel", "evtol"], "mach": [0.0, 2.5]},
        "limitations": "Transonic/supersonic Mach >= 0.7 requires native WaveDrag or sourced wave-drag delta; otherwise explicitly marked unverified.",
    },
    "prior.neuralfoil.2d_to_3d_clmax": {
        "id": "prior.neuralfoil.2d_to_3d_clmax",
        "version": "1.0.0",
        "source": "Sharpe (2023) NeuralFoil v0.3.3 (XFoil-trained physics-informed NN) + Raymer Eq.12.15 3D swept-wing CLmax = 0.9 * cl_max * cos(Lambda_c4)",
        "scope": "2D viscous/compressible airfoil polar (Clmax, Cdmin, Cm0, Mcrit, Mdd) and Kulfan CST weight conversion to OpenVSP XS_CST_AIRFOIL.",
        "applicability": {"Re": [1e4, 1e8], "mach": [0.0, 0.9]},
        "limitations": "High-Mach/post-stall accuracy degrades when analysis_confidence < 0.8; 3D wing CLmax is a conceptual sweep reduction pending viscous CFD/test.",
    },
}


def method_cards(*card_ids: str) -> list[dict]:
    """Return traceable conceptual method prior cards with canonical SHA-256 digests."""
    out = []
    for cid in card_ids:
        card = CONCEPTUAL_METHOD_CARDS[cid]
        out.append({**card, "sha256": sha256(canonical(card))})
    return out
