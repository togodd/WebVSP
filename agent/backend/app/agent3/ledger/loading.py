"""MassProp plus explicit load cases in the native OpenVSP coordinate frame."""
from aerosandbox.weights import MassProperties

from app.engineering.units import convert


def combine_cases(mass, cases):
    if not mass:
        return []
    unit = mass["length_unit"]
    x, y, z = (convert(value, unit, "m") for value in mass["cg"])
    empty = MassProperties(mass=mass["mass_kg"], x_cg=x, y_cg=y, z_cg=z)
    result = []
    for case in cases or [{"name": "MassProp baseline", "items": []}]:
        parts = [empty]
        for item in case["items"]:
            x, y, z = item["position_m"]
            parts.append(MassProperties(mass=item["mass_kg"], x_cg=x, y_cg=y, z_cg=z))
        loaded = sum(parts)
        result.append({"name": case["name"], "mass_kg": float(loaded.mass),
                       "cg_m": [float(loaded.x_cg), float(loaded.y_cg), float(loaded.z_cg)]})
    return result


def weight_balance(buildup, cases):
    rows = combine_cases(buildup.get("mass"), cases)
    stability = buildup.get("stability")
    result = {"status": "unverified", "cases": rows, "forward_cg_m": None, "aft_cg_m": None,
              "max_mass_kg": None, "min_mass_kg": None,
              "min_static_margin": None, "snapshot_sha256": buildup["snapshot_sha256"],
              "reason": "A matching MassProp baseline and converged 6-DOF point are required"}
    if not rows:
        return result
    result.update(
        forward_cg_m=min(row["cg_m"][0] for row in rows),
        aft_cg_m=max(row["cg_m"][0] for row in rows),
        max_mass_kg=max(row["mass_kg"] for row in rows),
        min_mass_kg=min(row["mass_kg"] for row in rows),
    )
    if not stability or stability.get("status") != "pass":
        return result
    unit = buildup["length_unit"]
    neutral = convert(stability["neutral_point"], unit, "m")
    chord = convert(buildup["reference"]["cref"], unit, "m")
    for row in rows:
        row["static_margin"] = (neutral - row["cg_m"][0]) / chord
    margin = min(row["static_margin"] for row in rows)
    return {**result, "status": "pass", "reason": None, "neutral_point_m": neutral,
            "min_static_margin": margin, "condition": buildup["condition"]}
