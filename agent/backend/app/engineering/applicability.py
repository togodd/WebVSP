"""Cross-configuration conceptual design applicability classifier (Phase A · C4).

Honest scope classification across all 8 vehicle classes and 5 propulsion types,
explicitly rejecting out-of-scope regimes (airship, custom, hypersonic M > 2.5,
contradictory class/propulsion pairings) instead of silently fabricating results.
"""
from __future__ import annotations

from typing import Any

SUPPORTED_CLASSES = ("ga", "uav", "transport", "evtol", "glider", "helicopter", "supersonic", "hybrid")
SUPPORTED_PROPULSION = ("electric", "fuel", "evtol", "unpowered", "hybrid")
UNSUPPORTED_CLASS_REASONS = {
    "airship": "Lighter-than-air vehicles are governed by aerostatic buoyancy rather than aerodynamic wing loading or rotor disk loading.",
    "custom": "Custom configuration falls outside validated conceptual performance correlations.",
}


def classify_applicability(
    aircraft_class: str,
    propulsion_type: str,
    cruise_mach: float,
    has_wave_drag: bool = False,
) -> dict[str, Any]:
    """Honest cross-configuration scope classification for conceptual performance & weight models."""
    ac = (aircraft_class or "ga").strip().lower()
    prop = (propulsion_type or "electric").strip().lower()
    reasons: list[str] = []
    warnings: list[str] = []
    model_family = "subsonic_fixed_wing"
    fidelity_boundary = (
        "Subsonic conceptual point-mass performance (ISA 1976, parabolic drag polar CD = CD0 + k·CL², "
        "standard propulsion lapse). Does not model viscous stall separation or aeroelastic flutter."
    )

    if ac not in SUPPORTED_CLASSES:
        reasons.append(
            UNSUPPORTED_CLASS_REASONS.get(
                ac,
                f"Aircraft class '{ac}' is outside supported conceptual models ({', '.join(SUPPORTED_CLASSES)}).",
            )
        )
    if prop not in SUPPORTED_PROPULSION:
        reasons.append(
            f"Propulsion type '{prop}' is outside supported ledger propulsion models ({', '.join(SUPPORTED_PROPULSION)})."
        )
    if cruise_mach > 2.5:
        reasons.append(
            f"Hypersonic / high-supersonic cruise Mach ({cruise_mach:.2f} > 2.50) exceeds real-gas & aerodynamic-heating limits of conceptual models."
        )

    if not reasons:
        if ac == "glider":
            if prop != "unpowered":
                reasons.append("Unpowered sailplane/glider model requires propulsion_type='unpowered' (use 'ga' or 'uav' for powered motorgliders).")
            elif cruise_mach >= 0.50:
                reasons.append(f"Glider glide-polar model is valid for low-subsonic flight (M < 0.50), got M={cruise_mach:.2f}.")
            else:
                model_family = "glider"
                fidelity_boundary = (
                    "Unpowered sailplane equilibrium glide polar (parabolic drag polar, still-air glide range, "
                    "and MacCready speed-to-fly). Powered takeoff/climb/range are intentionally omitted."
                )
        elif prop == "unpowered":
            reasons.append(f"Propulsion 'unpowered' is only supported for aircraft_class='glider', not '{ac}'.")
        elif ac == "helicopter":
            if prop not in {"fuel", "electric", "hybrid"}:
                reasons.append(f"Helicopter forward-flight model requires fuel, electric, or hybrid propulsion, not '{prop}'.")
            elif cruise_mach >= 0.40:
                reasons.append(f"Conventional rotorcraft forward flight is limited by retreating-blade stall / tip Mach (M < 0.40), got M={cruise_mach:.2f}.")
            else:
                model_family = "helicopter"
                fidelity_boundary = (
                    "Glauert forward-flight rotorcraft momentum + blade profile + fuselage parasite power model "
                    "(Leishman Ch. 5; advance ratio μ <= 0.40). Does not model BVI or IGE ground cushion."
                )
        elif ac == "supersonic" or cruise_mach >= 1.0:
            if prop != "fuel":
                reasons.append(f"Supersonic flight (M={cruise_mach:.2f}) requires fuel turbojet/turbofan propulsion, not '{prop}'.")
            elif cruise_mach < 0.70 and ac == "supersonic":
                warnings.append(f"Supersonic configuration evaluated at subsonic cruise Mach ({cruise_mach:.2f}); subsonic ferry polar applied with supersonic envelope.")
                model_family = "supersonic"
                fidelity_boundary = (
                    "Supersonic fixed-wing Sears–Haack / Raymer Ch. 12 wave drag + supersonic K(M) + dry/AB turbojet "
                    "ram-recovery lapse (M <= 2.5, h <= 20 km). Excludes inlet shock maps & aero-thermal heating."
                )
            else:
                model_family = "supersonic"
                if not has_wave_drag:
                    warnings.append("Native OpenVSP WaveDrag not present; using analytical Sears–Haack volume wave-drag model (verified_prior).")
                fidelity_boundary = (
                    "Supersonic fixed-wing Sears–Haack / Raymer Ch. 12 wave drag + supersonic K(M) + dry/AB turbojet "
                    "ram-recovery lapse (M <= 2.5, h <= 20 km). Excludes inlet shock maps & aero-thermal heating."
                )
        elif ac == "hybrid" or (prop == "hybrid" and ac in {"ga", "uav", "transport"}):
            if ac == "hybrid" and prop != "hybrid":
                reasons.append(f"Hybrid aircraft class requires propulsion_type='hybrid', not '{prop}'.")
            elif cruise_mach >= 0.88:
                reasons.append(f"Hybrid-electric subsonic model is limited to M < 0.88, got M={cruise_mach:.2f}.")
            else:
                model_family = "hybrid"
                if cruise_mach >= 0.72 and not has_wave_drag:
                    warnings.append(f"Transonic cruise Mach ({cruise_mach:.2f}) without WaveDrag: high-speed drag may be underpredicted.")
                fidelity_boundary = (
                    "Parallel hybrid-electric conceptual model (dual battery + Breguet fuel accounting, "
                    "electric-boost altitude lapse H_P). Excludes dynamic SoC trajectory optimization."
                )
        elif ac == "evtol":
            if prop not in {"evtol", "electric", "hybrid"}:
                reasons.append(f"eVTOL class requires evtol, electric, or hybrid propulsion, not '{prop}'.")
            elif cruise_mach >= 0.50:
                reasons.append(f"eVTOL conceptual model is limited to low-subsonic cruise (M < 0.50), got M={cruise_mach:.2f}.")
            elif prop == "hybrid":
                model_family = "hybrid"
                fidelity_boundary = (
                    "Hybrid-electric eVTOL momentum-theory hover + parallel hybrid fixed-wing cruise model. "
                    "Excludes transition rotor-wing aerodynamic interference and dynamic SoC trajectory optimization."
                )
            else:
                model_family = "subsonic_fixed_wing"
                fidelity_boundary = (
                    "eVTOL momentum-theory hover + subsonic fixed-wing cruise conceptual model. "
                    "Does not model transition rotor-wing aerodynamic interference."
                )
        else:
            if prop == "evtol":
                warnings.append(f"eVTOL propulsion paired with '{ac}'; vertical takeoff hover pad mode will be applied.")
            if cruise_mach >= 0.88:
                if prop == "fuel":
                    warnings.append(
                        f"High-transonic Mach ({cruise_mach:.2f}) uses subsonic polar with Korn drag-divergence screening; "
                        "run native WaveDrag for geometry-specific transonic drag."
                    )
                else:
                    reasons.append(f"High-transonic Mach ({cruise_mach:.2f} >= 0.88) for non-fuel propulsion '{prop}' is outside subsonic polar validity.")
            elif cruise_mach >= 0.72 and not has_wave_drag:
                warnings.append(f"Transonic cruise Mach ({cruise_mach:.2f}) without WaveDrag/cd_wave: high-speed drag may be underpredicted.")

    applicable = len(reasons) == 0
    return {
        "applicable": applicable,
        "status": "applicable" if applicable else "not_applicable",
        "model_family": model_family if applicable else "not_applicable",
        "aircraft_class": ac,
        "propulsion_type": prop,
        "supported_classes": list(SUPPORTED_CLASSES),
        "supported_propulsion": list(SUPPORTED_PROPULSION),
        "reasons": reasons,
        "warnings": warnings,
        "fidelity_boundary": fidelity_boundary,
    }
