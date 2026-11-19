"""Semantic enrichment for requirement text.

The rules extract numbers and units; this layer only fills what regexes cannot read
(purpose, takeoff style, ambiguity in "speed" or "endurance"). It never writes a
numeric quantity: any number in the model's answer is ignored, so the model cannot
invent a mass or a speed.
"""
from __future__ import annotations

import json
from typing import Any

from pydantic import BaseModel, Field, ValidationError

from app.domain.schemas import Layout, Propulsion

SEMANTIC_PROMPT = """You read one aircraft requirement in Chinese or English and return ONLY JSON:
{
  "layout": "conventional" | "canard" | "tailless" | "flying_wing" | null,
  "propulsion": "electric" | "combustion" | null,
  "takeoff_mode": "runway" | "catapult" | "hand_launch" | "vtol" | null,
  "landing_mode": "runway" | "parachute" | "belly" | "vtol" | null,
  "payload_purpose": "short phrase or null",
  "ambiguities": ["..."],
  "notes": ["..."]
}

Rules:
- Only classify what the text states; use null when it is not stated.
- Do NOT output any number, mass, speed, duration or unit. Numbers are extracted elsewhere.
- `ambiguities` lists things a designer must clarify (e.g. whether a speed is cruise or maximum, whether endurance includes climb).
- Keep notes to short factual statements.
"""


class Semantics(BaseModel):
    layout: Layout | None = None
    propulsion: Propulsion | None = None
    takeoff_mode: str | None = None
    landing_mode: str | None = None
    payload_purpose: str | None = None
    ambiguities: list[str] = Field(default_factory=list)
    notes: list[str] = Field(default_factory=list)


def parse_semantics(payload: dict[str, Any]) -> Semantics:
    """Keep only known fields and drop anything numeric the model may have added."""
    cleaned: dict[str, Any] = {}
    for key in ("layout", "propulsion", "takeoff_mode", "landing_mode", "payload_purpose"):
        value = payload.get(key)
        if isinstance(value, str) and value.strip() and not _looks_numeric(value):
            cleaned[key] = value.strip()
        else:
            cleaned[key] = None
    for key in ("ambiguities", "notes"):
        value = payload.get(key)
        if isinstance(value, list):
            cleaned[key] = [str(item)[:200] for item in value
                            if isinstance(item, (str, int, float)) and not _looks_numeric(str(item))][:6]
        else:
            cleaned[key] = []
    try:
        return Semantics.model_validate(cleaned)
    except ValidationError:
        # Unknown enum value: keep the rest rather than losing the whole answer.
        cleaned["layout"] = None
        cleaned["propulsion"] = None
        return Semantics.model_validate(cleaned)


def _looks_numeric(text: str) -> bool:
    import re

    return bool(re.search(r"\d", text))


def enrich(text: str, client) -> Semantics | None:
    """Ask the model for semantics; None when it is unavailable or unusable."""
    if client is None or not getattr(client.config, "configured", False):
        return None
    try:
        payload = client.json_object([
            {"role": "system", "content": SEMANTIC_PROMPT},
            {"role": "user", "content": text},
        ])
    except Exception:  # noqa: BLE001 - rules remain authoritative
        return None
    if not isinstance(payload, dict):
        return None
    return parse_semantics(payload)


def merge(analysis, semantics: Semantics | None):
    """Fill only fields the rules left empty, and record what came from the model."""
    if semantics is None:
        return analysis
    requirements = analysis.requirements
    added: list[str] = []
    if requirements.aircraft.layout is None and semantics.layout is not None:
        requirements.aircraft.layout = semantics.layout
        added.append("aircraft.layout")
    if requirements.propulsion.type is Propulsion.unknown and semantics.propulsion is not None:
        requirements.propulsion.type = semantics.propulsion
        added.append("propulsion.type")
    if requirements.aircraft.takeoff_mode is None and semantics.takeoff_mode:
        requirements.aircraft.takeoff_mode = semantics.takeoff_mode
        added.append("aircraft.takeoff_mode")
    if requirements.aircraft.landing_mode is None and semantics.landing_mode:
        requirements.aircraft.landing_mode = semantics.landing_mode
        added.append("aircraft.landing_mode")
    if added:
        analysis.inferred.extend(added)
        analysis.notes.append("模型补充语义：" + ", ".join(added))
    for note in semantics.notes:
        if note not in analysis.notes:
            analysis.notes.append(note)
    for ambiguity in semantics.ambiguities:
        if ambiguity not in analysis.ambiguities:
            analysis.ambiguities.append(ambiguity)
    return analysis
