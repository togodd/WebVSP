"""Engineering unit conversion backed by Pint."""
from __future__ import annotations

from pint import UnitRegistry

_UNITS = UnitRegistry()

_DIMENSIONLESS_TOKENS = frozenset({"", "-", "—", "none", "unitless", "dimensionless", "n/a"})
_PERCENT_TOKENS = frozenset({"%mac", "pct", "percent", "%_mac"})
_PINT_UNIT_ALIASES: dict[str, str] = {
    "lbm": "lb",
    "lbs": "lb",
    "kgs": "kg",
    "kts": "knot",
    "kt": "knot",
    "kmh": "km/h",
    "kph": "km/h",
    "fps": "ft/s",
    "hrs": "h",
    "hr": "h",
    "mins": "min",
    "nm": "nautical_mile",
    "nmi": "nautical_mile",
    "feet": "ft",
    "psf": "lbf/ft**2",
    "lb/ft2": "lbf/ft**2",
    "sqft": "ft**2",
    "ft2": "ft**2",
    "ft^2": "ft**2",
    "m2": "m**2",
    "m^2": "m**2",
    "hp": "horsepower",
    "ft-lbf": "ft*lbf",
}


def _normalize_pint_unit(unit: str) -> str:
    s = unit.strip()
    low = s.lower()
    if low in _DIMENSIONLESS_TOKENS:
        return "1"
    if low in _PERCENT_TOKENS:
        return "%"
    if low in _PINT_UNIT_ALIASES:
        return _PINT_UNIT_ALIASES[low]
    return s


def convert(value: float, source_unit: str, target_unit: str) -> float:
    """Convert a declared engineering measurement between compatible Pint units."""
    return _UNITS.Quantity(value, _normalize_pint_unit(source_unit)).to(_normalize_pint_unit(target_unit)).magnitude
