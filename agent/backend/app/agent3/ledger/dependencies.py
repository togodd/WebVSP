"""Dependency edges of derived engineering quantities."""
from math import isfinite

from pint.errors import PintError

from app.engineering.units import convert

from .contracts import METRIC_UNITS

DEPENDENCIES = {
    "span": {"geometry"}, "area": {"geometry"}, "drag": {"geometry"}, "l_d": {"geometry"},
    "mass": {"geometry", "loading"}, "xcg": {"geometry", "loading"},
    "ycg": {"geometry", "loading"}, "zcg": {"geometry", "loading"},
    "static_margin": {"geometry", "loading"},
    "mission_energy": {"geometry", "loading", "mission", "airfoil"},
    "mission_fuel": {"geometry", "loading", "mission", "airfoil"},
    "range": {"geometry", "loading", "mission", "airfoil"},
}


def invalidate(ledger, changes):
    if not changes:
        return
    reason = "Changed project inputs: " + ", ".join(sorted(changes))
    for key, row in ledger.get("evidence", {}).items():
        spec = ledger["specs"].get(key)
        if spec and changes & DEPENDENCIES[spec["quantity"]]:
            row.update(status="stale", reason=reason)
    for key, dependencies in {
        "buildup": {"geometry"}, "weight_balance": {"geometry", "loading"},
        "constraint_envelope": {"geometry", "loading", "mission", "airfoil"},
        "mission_closure": {"geometry", "loading", "mission", "airfoil"},
        "loads_weight": {"geometry", "loading", "mission", "airfoil"},
        "dynamics": {"geometry", "loading"},
        "tradeoff": {"geometry", "loading", "mission", "airfoil"},
        "performance": {"geometry", "loading", "mission", "airfoil"},
        "parameter_sweep": {"geometry", "loading", "mission", "airfoil"},
    }.items():
        if ledger.get(key) and changes & dependencies:
            ledger[key].update(status="stale", reason=reason)
    if "loading" in changes and ledger.get("buildup"):
        stability = ledger["buildup"].get("stability")
        if stability:
            stability.update(status="stale", reason=reason)


def evaluate(spec, value, source_unit, **provenance):
    try:
        value = convert(value, source_unit, spec["unit"])
        if not isfinite(value):
            raise ValueError("Measurement is non-finite")
    except (PintError, ValueError) as error:
        raise ValueError("Measurement unit is incompatible with " + spec["quantity"]) from error
    margins = {}
    if spec["lower"] is not None:
        margins["lower"] = value - spec["lower"]
    if spec["upper"] is not None:
        margins["upper"] = spec["upper"] - value
    governing = min(margins.values())
    return {**provenance, "status": "pass" if governing >= -spec["tolerance"] else "fail",
            "value": value, "unit": spec["unit"], "margins": margins,
            "reason": None if governing >= -spec["tolerance"] else "Measurement exceeds the allowed bound"}


def validate_units(spec):
    expected = METRIC_UNITS[spec.quantity]
    try:
        convert(1, expected, spec.unit)
    except (PintError, ValueError) as error:
        raise ValueError(f"Invalid unit for {spec.id}: {spec.unit} (expected unit compatible with '{expected}')") from error
