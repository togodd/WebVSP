"""Unit parsing and normalization for requirement text.

Numbers arrive in whatever unit the user writes: kg or lb, km/h or knots, hours
or minutes. Everything downstream works in SI, but the original value and unit
stay on the Quantity so a report can quote the user back to themselves.
"""
from __future__ import annotations

import re
from dataclasses import dataclass

from pint import UnitRegistry

from app.domain.schemas import Confidence, Quantity, QuantityStatus, Source

NUMBER = r"(?P<value>\d+(?:[.,]\d+)?)"
_UNITS = UnitRegistry()
_UNIT_ALIASES: dict[str, tuple[str, str]] = {
    # mass -> kg
    "kg": ("kg", "kg"),
    "kgs": ("kg", "kg"),
    "千克": ("kg", "kg"),
    "公斤": ("kg", "kg"),
    "g": ("g", "kg"),
    "克": ("g", "kg"),
    "lb": ("lb", "kg"),
    "lbs": ("lb", "kg"),
    "磅": ("lb", "kg"),
    # speed -> m/s
    "km/h": ("km/h", "m/s"),
    "kmh": ("km/h", "m/s"),
    "kph": ("km/h", "m/s"),
    "公里/小时": ("km/h", "m/s"),
    "m/s": ("m/s", "m/s"),
    "米/秒": ("m/s", "m/s"),
    "kt": ("knot", "m/s"),
    "kts": ("knot", "m/s"),
    "knot": ("knot", "m/s"),
    "节": ("knot", "m/s"),
    "mph": ("mph", "m/s"),
    "ft/s": ("ft/s", "m/s"),
    "fps": ("ft/s", "m/s"),
    # duration -> s
    "h": ("h", "s"),
    "hr": ("h", "s"),
    "hrs": ("h", "s"),
    "hour": ("h", "s"),
    "hours": ("h", "s"),
    "小时": ("h", "s"),
    "min": ("min", "s"),
    "mins": ("min", "s"),
    "分钟": ("min", "s"),
    # distance / length -> m
    "m": ("m", "m"),
    "米": ("m", "m"),
    "km": ("km", "m"),
    "公里": ("km", "m"),
    "nm": ("nautical_mile", "m"),
    "nmi": ("nautical_mile", "m"),
    "海里": ("nautical_mile", "m"),
    "ft": ("ft", "m"),
    "feet": ("ft", "m"),
    "英尺": ("ft", "m"),
    "in": ("inch", "m"),
    "inch": ("inch", "m"),
    "英寸": ("inch", "m"),
    # area -> m**2
    "m2": ("m**2", "m**2"),
    "m^2": ("m**2", "m**2"),
    "ft2": ("ft**2", "m**2"),
    "ft^2": ("ft**2", "m**2"),
    "sqft": ("ft**2", "m**2"),
    # force -> N
    "n": ("N", "N"),
    "kn": ("kN", "N"),
    "lbf": ("lbf", "N"),
    # pressure / wing loading -> Pa
    "pa": ("Pa", "Pa"),
    "kpa": ("kPa", "Pa"),
    "psf": ("lbf/ft**2", "Pa"),
    "lb/ft2": ("lbf/ft**2", "Pa"),
    # moment -> N*m
    "n*m": ("N*m", "N*m"),
    "ft*lbf": ("ft*lbf", "N*m"),
    "ft-lbf": ("ft*lbf", "N*m"),
    # energy -> Wh
    "wh": ("Wh", "Wh"),
    "kwh": ("kWh", "Wh"),
    # power -> W
    "w": ("W", "W"),
    "kw": ("kW", "W"),
    "hp": ("horsepower", "W"),
}

UNIT_PATTERN = "|".join(sorted((re.escape(unit) for unit in _UNIT_ALIASES), key=len, reverse=True))


@dataclass(frozen=True)
class ParsedNumber:
    value: float
    unit: str
    normalized_value: float
    normalized_unit: str


def normalize_number(text: str, unit: str) -> ParsedNumber | None:
    """Parse '12.5' + 'kg' into a normalized number, or None if the unit is unknown."""
    key = unit.strip().lower()
    alias = _UNIT_ALIASES.get(key)
    if alias is None:
        return None
    canonical, normalized_unit = alias
    raw = text.strip()
    # "1,200" is a thousands separator; "12,5" is a decimal comma. Reject neither
    # silently: only a comma group of exactly three digits is read as thousands.
    if re.fullmatch(r"[+-]?\d{1,3}(?:,\d{3})+(?:\.\d+)?", raw):
        raw = raw.replace(",", "")
    else:
        raw = raw.replace(",", ".")
    try:
        value = float(raw)
    except ValueError:
        return None
    return ParsedNumber(value, unit.strip(), _UNITS.Quantity(value, canonical).to(normalized_unit).magnitude, normalized_unit)


def find_number(text: str, unit: str) -> ParsedNumber | None:
    """The first '<number> <unit>' in the text, for a specific unit family member."""
    alias = _UNIT_ALIASES.get(unit.lower())
    if alias is None:
        return None
    _, normalized_unit = alias
    pattern = re.compile(NUMBER + r"\s*(?P<unit>" + UNIT_PATTERN + r")(?![A-Za-z0-9])", re.IGNORECASE)
    for match in pattern.finditer(text):
        parsed = normalize_number(match.group("value"), match.group("unit"))
        if parsed and parsed.normalized_unit == normalized_unit:
            return parsed
    return None


def quantity(
    parsed: ParsedNumber,
    *,
    status: QuantityStatus = QuantityStatus.target,
    confidence: Confidence = Confidence.confirmed,
    source: Source = Source.user,
) -> Quantity:
    return Quantity(
        value=parsed.value,
        unit=parsed.unit,
        normalized_value=round(parsed.normalized_value, 6),
        normalized_unit=parsed.normalized_unit,
        status=status,
        confidence=confidence,
        source=source,
    )


_DIMENSIONLESS_TOKENS = frozenset({"", "-", "—", "none", "unitless", "dimensionless", "n/a"})
_PERCENT_TOKENS = frozenset({"%mac", "pct", "percent", "%_mac"})


def _normalize_pint_unit(unit: str) -> str:
    s = unit.strip()
    low = s.lower()
    if low in _DIMENSIONLESS_TOKENS:
        return "1"
    if low in _PERCENT_TOKENS:
        return "%"
    return s


def convert(value: float, source_unit: str, target_unit: str) -> float:
    """Convert a declared engineering measurement between compatible Pint units."""
    return _UNITS.Quantity(value, _normalize_pint_unit(source_unit)).to(_normalize_pint_unit(target_unit)).magnitude
