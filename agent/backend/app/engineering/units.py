"""Unit parsing and normalization for requirement text.

Numbers arrive in whatever unit the user writes: kg or lb, km/h or knots, hours
or minutes. Everything downstream works in SI, but the original value and unit
stay on the Quantity so a report can quote the user back to themselves.
"""
from __future__ import annotations

import re
from dataclasses import dataclass

from app.domain.schemas import Confidence, Quantity, QuantityStatus, Source

NUMBER = r"(?P<value>\d+(?:[.,]\d+)?)"
_UNIT_ALIASES: dict[str, tuple[str, float, str]] = {
    # mass -> kg
    "kg": ("kg", 1.0, "kg"),
    "kgs": ("kg", 1.0, "kg"),
    "千克": ("kg", 1.0, "kg"),
    "公斤": ("kg", 1.0, "kg"),
    "g": ("g", 0.001, "kg"),
    "克": ("g", 0.001, "kg"),
    "lb": ("lb", 0.45359237, "kg"),
    "lbs": ("lb", 0.45359237, "kg"),
    "磅": ("lb", 0.45359237, "kg"),
    # speed -> m/s
    "km/h": ("km/h", 1 / 3.6, "m/s"),
    "kmh": ("km/h", 1 / 3.6, "m/s"),
    "kph": ("km/h", 1 / 3.6, "m/s"),
    "公里/小时": ("km/h", 1 / 3.6, "m/s"),
    "m/s": ("m/s", 1.0, "m/s"),
    "米/秒": ("m/s", 1.0, "m/s"),
    "kt": ("kt", 0.514444, "m/s"),
    "kts": ("kt", 0.514444, "m/s"),
    "knot": ("kt", 0.514444, "m/s"),
    "节": ("kt", 0.514444, "m/s"),
    "mph": ("mph", 0.44704, "m/s"),
    # duration -> s
    "h": ("h", 3600.0, "s"),
    "hr": ("h", 3600.0, "s"),
    "hrs": ("h", 3600.0, "s"),
    "hour": ("h", 3600.0, "s"),
    "hours": ("h", 3600.0, "s"),
    "小时": ("h", 3600.0, "s"),
    "min": ("min", 60.0, "s"),
    "mins": ("min", 60.0, "s"),
    "分钟": ("min", 60.0, "s"),
    # distance -> m
    "m": ("m", 1.0, "m"),
    "米": ("m", 1.0, "m"),
    "km": ("km", 1000.0, "m"),
    "公里": ("km", 1000.0, "m"),
    "nm": ("nm", 1852.0, "m"),
    "nmi": ("nm", 1852.0, "m"),
    "海里": ("nm", 1852.0, "m"),
    # energy -> Wh
    "wh": ("Wh", 1.0, "Wh"),
    "kwh": ("kWh", 1000.0, "Wh"),
    # power -> W
    "w": ("W", 1.0, "W"),
    "kw": ("kW", 1000.0, "W"),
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
    _, factor, normalized_unit = alias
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
    return ParsedNumber(value, unit.strip(), value * factor, normalized_unit)


def find_number(text: str, unit: str) -> ParsedNumber | None:
    """The first '<number> <unit>' in the text, for a specific unit family member."""
    alias = _UNIT_ALIASES.get(unit.lower())
    if alias is None:
        return None
    canonical, factor, normalized_unit = alias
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
