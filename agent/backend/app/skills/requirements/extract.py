"""Extract structured requirements from a sentence.

This is the deterministic half of the requirements skill: it reads what the user
wrote, marks what it inferred, and leaves the rest unknown. An LLM extractor can
later run first and fall back to these rules; the contract stays the same.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

from app.domain.schemas import (
    AircraftRequirements,
    Confidence,
    Layout,
    MissionRequirements,
    Propulsion,
    PropulsionRequirements,
    QuantityStatus,
    Requirements,
    Source,
)
from app.skills.requirements.units import UNIT_PATTERN, find_number, normalize_number, quantity

LAYOUT_WORDS: tuple[tuple[Layout, tuple[str, ...]], ...] = (
    (Layout.flying_wing, ("飞翼", "全翼", "flying wing", "blended wing", "bwb")),
    (Layout.canard, ("鸭式", "鸭翼", "canard")),
    (Layout.tailless, ("无尾", "tailless", "tailless aircraft")),
    (Layout.conventional, ("常规布局", "常规固定翼", "conventional", "常规")),
)

PROPULSION_WORDS: tuple[tuple[Propulsion, tuple[str, ...]], ...] = (
    (Propulsion.electric, ("电动", "电驱", "电池", "electric", "battery", "eVTOL")),
    (Propulsion.combustion, ("油动", "燃油", "活塞", "汽油", "combustion", "piston", "fuel", "turboprop")),
)

# "<label> <number> <unit>" with the label ahead of the number.
_LABELLED = re.compile(
    r"(?P<label>最大起飞重量|起飞重量|总重|重量|载荷|有效载荷|翼展|展长|巡航高度|升限|"
    r"巡航速度|最大速度|速度|续航|航时|航程|电池|燃油)"
    r"[^0-9]{0,8}" + r"(?P<value>\d+(?:[.,]\d+)?)\s*(?P<unit>" + UNIT_PATTERN + r")(?![A-Za-z0-9])"
)


@dataclass
class Extraction:
    requirements: Requirements
    inferred: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)


def _detect(text: str, table: tuple[tuple[object, tuple[str, ...]], ...]):
    lowered = text.lower()
    for value, words in table:
        for word in words:
            if word.lower() in lowered:
                return value
    return None


def extract(text: str) -> Extraction:
    if not text or not text.strip():
        raise ValueError("empty requirement text")

    mission = MissionRequirements()
    aircraft = AircraftRequirements()
    propulsion = PropulsionRequirements()
    inferred: list[str] = []
    notes: list[str] = []

    layout = _detect(text, LAYOUT_WORDS)
    if layout is not None:
        aircraft.layout = layout  # type: ignore[assignment]
    propulsion_type = _detect(text, PROPULSION_WORDS)
    if propulsion_type is not None:
        propulsion.type = propulsion_type  # type: ignore[assignment]

    for match in _LABELLED.finditer(text):
        parsed = normalize_number(match.group("value"), match.group("unit"))
        if parsed is None:
            continue
        label = match.group("label")
        if label in ("最大起飞重量", "起飞重量", "总重", "重量"):
            aircraft.mtow = quantity(parsed, status=QuantityStatus.hard_constraint)
        elif label in ("载荷", "有效载荷"):
            mission.payload_mass = quantity(parsed, status=QuantityStatus.hard_constraint)
        elif label in ("翼展", "展长"):
            aircraft.wingspan_limit = quantity(parsed, status=QuantityStatus.hard_constraint)
        elif label in ("巡航高度", "升限"):
            mission.cruise_altitude = quantity(parsed)
        elif label == "巡航速度":
            mission.cruise_speed = quantity(parsed, status=QuantityStatus.hard_constraint)
        elif label == "最大速度":
            mission.max_speed = quantity(parsed)
        elif label == "速度":
            mission.cruise_speed = quantity(
                parsed, status=QuantityStatus.target, confidence=Confidence.inferred
            )
            inferred.append("mission.cruise_speed")
            notes.append("只写了「速度」，按巡航速度处理")
        elif label in ("续航", "航时"):
            mission.endurance = quantity(parsed, status=QuantityStatus.hard_constraint)
        elif label == "航程":
            mission.range = quantity(parsed, status=QuantityStatus.hard_constraint)
        elif label == "电池":
            propulsion.battery_mass = quantity(parsed)
        elif label == "燃油":
            propulsion.fuel_mass = quantity(parsed)

    # A bare "25 kg" with no label is the take-off mass; that is how people write it.
    if aircraft.mtow is None:
        mass = find_number(text, "kg")
        if mass is not None:
            aircraft.mtow = quantity(mass, status=QuantityStatus.hard_constraint)
            inferred.append("aircraft.mtow")
            notes.append("未标注用途的质量按最大起飞重量处理")

    if mission.cruise_speed is None and mission.max_speed is None:
        speed = find_number(text, "km/h") or find_number(text, "m/s")
        if speed is not None:
            mission.cruise_speed = quantity(
                speed, status=QuantityStatus.target, confidence=Confidence.inferred
            )
            inferred.append("mission.cruise_speed")
            notes.append("未标注用途的速度按巡航速度处理")

    if mission.endurance is None:
        endurance = find_number(text, "h") or find_number(text, "min")
        if endurance is not None:
            mission.endurance = quantity(endurance, status=QuantityStatus.hard_constraint)
            inferred.append("mission.endurance")
            notes.append("未标注用途的时长按续航处理")

    if aircraft.layout is None and "固定翼" in text:
        aircraft.layout = Layout.conventional
        inferred.append("aircraft.layout")
        notes.append("只写了固定翼，按常规布局处理")

    requirements = Requirements(mission=mission, aircraft=aircraft, propulsion=propulsion)
    return Extraction(requirements=requirements, inferred=inferred, notes=notes)
