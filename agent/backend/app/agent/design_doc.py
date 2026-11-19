"""The Design Doc: one living document behind every agent action.

A turn does not start a pipeline. It proposes a patch to this document: parameters
(mass, speed, endurance, span limit), assumptions (efficiencies) and the constraints
that follow from them. Applying a patch recomputes sizing and, when a valid sweep
exists, performance; then it records a revision so every change can be undone.

The model may propose patches, but it can only name parameters that exist here, and
every applied patch is a revision with its own evidence.
"""
from __future__ import annotations

import json
import math
import uuid
from datetime import datetime, timezone
from typing import Any, Literal

from pydantic import BaseModel, Field

from app.domain.schemas import (
    Concept,
    DesignRevision,
    Layout,
    ParameterChange,
    Propulsion,
    Requirements,
)
from app.skills.sizing.sizing import SizingResult
from app.skills.performance.performance import compute_performance
from app.skills.sizing.sizing import size_concept

ENUM_OPTIONS: dict[str, list[str]] = {
    "layout": ["conventional", "canard", "tailless", "flying_wing"],
    "propulsion": ["electric", "combustion"],
}

ENUM_LABELS: dict[str, dict[str, str]] = {
    "layout": {"conventional": "常规", "canard": "鸭式", "tailless": "无尾", "flying_wing": "飞翼"},
    "propulsion": {"electric": "电动", "combustion": "油动"},
}

PARAM_SPECS: dict[str, dict[str, Any]] = {
    "layout": {"label": "布局", "unit": "", "path": ("aircraft", "layout"),
               "kind": "enum", "options": ENUM_OPTIONS["layout"]},
    "propulsion": {"label": "推进", "unit": "", "path": ("propulsion", "type"),
                   "kind": "enum", "options": ENUM_OPTIONS["propulsion"]},
    "mtow": {"label": "最大起飞重量", "unit": "kg", "path": ("aircraft", "mtow"),
             "min": 0.5, "max": 500.0, "step": 0.5},
    "cruise_speed": {"label": "巡航速度", "unit": "km/h", "path": ("mission", "cruise_speed"),
                     "min": 5.0, "max": 300.0, "step": 1.0},
    "endurance": {"label": "续航", "unit": "h", "path": ("mission", "endurance"),
                  "min": 0.1, "max": 48.0, "step": 0.1},
    "wingspan_limit": {"label": "翼展上限", "unit": "m", "path": ("aircraft", "wingspan_limit"),
                       "min": 0.3, "max": 60.0, "step": 0.1},
}


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class Param(BaseModel):
    name: str
    label: str
    value: float | None = None
    value_text: str | None = None
    kind: Literal["number", "enum"] = "number"
    options: list[str] = Field(default_factory=list)
    labels: dict[str, str] = Field(default_factory=dict)
    unit: str = ""
    source: str = "user"
    locked: bool = False
    min: float | None = None
    max: float | None = None
    step: float | None = None


class Change(BaseModel):
    name: str
    old: float | str | None = None
    new: float | str | None = None
    unit: str | None = None


class Patch(BaseModel):
    id: str
    reason: str = ""
    changes: list[Change] = Field(default_factory=list)
    created_at: str = Field(default_factory=_now)
    applied: bool = False
    revision_id: str | None = None


class DeltaRow(BaseModel):
    metric: str
    label: str
    before: float | None = None
    after: float | None = None
    delta: float | None = None
    unit: str = ""
    direction: Literal["better", "worse", "same"] = "same"


class DesignDoc(BaseModel):
    project_id: str
    revision_id: str | None = None
    params: list[Param] = Field(default_factory=list)
    assumptions: dict[str, float] = Field(default_factory=dict)
    constraints: list[dict[str, Any]] = Field(default_factory=list)
    patches: list[Patch] = Field(default_factory=list)
    updated_at: str = Field(default_factory=_now)


def _quantity_value(requirements: Requirements, path: tuple[str, str]) -> float | None:
    node = getattr(requirements, path[0], None)
    quantity = getattr(node, path[1], None) if node is not None else None
    return quantity.normalized_value if quantity is not None else None


def build_doc(requirements: Requirements, sizing: dict[str, Any] | None,
              constraints: dict[str, Any] | None, patches: list[dict[str, Any]] | None = None,
              revision_id: str | None = None, project_id: str = "") -> DesignDoc:
    params = []
    for name, spec in PARAM_SPECS.items():
        if spec.get("kind") == "enum":
            current = getattr(requirements, spec["path"][0], None)
            text = getattr(current, spec["path"][1], None) if current is not None else None
            if hasattr(text, "value"):
                text = text.value
            params.append(Param(
                name=name, label=spec["label"], kind="enum", unit="",
                options=list(spec["options"]),
                labels=ENUM_LABELS.get(name, {}),
                value_text=str(text) if text else None,
                locked=name == "layout",
            ))
            continue
        value = _quantity_value(requirements, spec["path"])
        if value is not None:
            if name == "cruise_speed":
                value = value * 3.6  # m/s -> km/h
            elif name == "endurance":
                value = value / 3600.0  # s -> h
        params.append(Param(
            name=name, label=spec["label"], value=value, unit=spec["unit"],
            min=spec["min"], max=spec["max"], step=spec["step"],
            locked=name == "wingspan_limit" and value is not None,
        ))
    assumptions = {
        "eta_prop": requirements.propulsion.propeller_efficiency or 0.78,
        "eta_system": 0.85,
    }
    return DesignDoc(
        project_id=project_id,
        revision_id=revision_id,
        params=params,
        assumptions=assumptions,
        constraints=(constraints or {}).get("items") or [],
        patches=[Patch.model_validate(item) for item in (patches or [])],
    )


def _concept_for(requirements: Requirements) -> Concept:
    layout = requirements.aircraft.layout or Layout.conventional
    propulsion = requirements.propulsion.type
    if propulsion is Propulsion.unknown:
        propulsion = Propulsion.electric
    return Concept(id="design-doc", name="当前设计", layout=layout, propulsion=propulsion)


def _set_quantity(requirements: Requirements, path: tuple[str, str], value: float,
                  unit: str, source: str = "user") -> None:
    from app.domain.schemas import Confidence, Quantity, QuantityStatus, Source

    node = getattr(requirements, path[0])
    current = getattr(node, path[1], None)
    payload = {
        "value": value, "unit": unit, "normalized_value": value, "normalized_unit": unit,
        "source": Source.user, "confidence": Confidence.confirmed,
        "status": current.status if current is not None else QuantityStatus.assumed,
    }
    if current is not None:
        payload["status"] = current.status
    setattr(node, path[1], Quantity.model_validate(payload))


def sizing_of(requirements: Requirements) -> SizingResult:
    return size_concept(requirements, _concept_for(requirements))


def _snapshot(requirements: Requirements, sizing: SizingResult | None,
              performance: dict[str, Any] | None) -> dict[str, float | None]:
    snapshot: dict[str, float | None] = {
        "mtow": requirements.aircraft.mtow.normalized_value if requirements.aircraft.mtow else None,
        "cruise_speed": (requirements.mission.cruise_speed.normalized_value
                         if requirements.mission.cruise_speed else None),
        "endurance": requirements.mission.endurance.normalized_value if requirements.mission.endurance else None,
        "wing_area": sizing.wing_area_m2 if sizing else None,
        "span": sizing.span_m if sizing else None,
        "total_mass": sizing.mass.total_kg if sizing else None,
        "energy_mass": sizing.mass.energy_storage_kg if sizing else None,
        "stall_speed": sizing.stall_speed_mps if sizing else None,
    }
    if performance:
        snapshot.update({
            "lift_to_drag": performance.get("lift_to_drag"),
            "endurance_h": performance.get("endurance_h"),
            "range_km": performance.get("range_km"),
            "cruise_power_w": performance.get("cruise_power_w"),
        })
    return snapshot


DELTA_ROWS = [
    ("wing_area", "机翼面积", "m²"),
    ("span", "翼展", "m"),
    ("total_mass", "总质量", "kg"),
    ("energy_mass", "电池/燃油质量", "kg"),
    ("stall_speed", "失速速度", "m/s"),
    ("lift_to_drag", "L/D", ""),
    ("endurance_h", "续航", "h"),
    ("range_km", "航程", "km"),
    ("cruise_power_w", "巡航功率", "W"),
]

LOWER_IS_BETTER = {"total_mass", "energy_mass", "stall_speed", "cruise_power_w"}


def diff(before: dict[str, Any], after: dict[str, Any]) -> list[DeltaRow]:
    rows = []
    for key, label, unit in DELTA_ROWS:
        old = before.get(key)
        new = after.get(key)
        if old is None or new is None:
            continue
        try:
            delta = float(new) - float(old)
        except (TypeError, ValueError):
            continue
        if abs(delta) < 1e-9:
            direction = "same"
        elif key in LOWER_IS_BETTER:
            direction = "worse" if delta > 0 else "better"
        else:
            direction = "better" if delta > 0 else "worse"
        rows.append(DeltaRow(metric=key, label=label, before=round(float(old), 4),
                             after=round(float(new), 4), delta=round(delta, 4),
                             unit=unit, direction=direction))
    return rows


def normalize_changes(changes: list[dict[str, Any] | Change]) -> list[Change]:
    normalized = []
    for raw in changes:
        change = raw if isinstance(raw, Change) else Change.model_validate(raw)
        spec = PARAM_SPECS.get(change.name)
        if spec is None:
            raise ValueError(f"unknown parameter: {change.name}")
        if change.new is None:
            raise ValueError(f"{change.name} needs a value")
        if spec.get("kind") == "enum":
            text = str(change.new)
            if text not in spec["options"]:
                raise ValueError(f"{change.name} must be one of {spec['options']}")
            normalized.append(Change(name=change.name, old=change.old, new=text, unit=""))
            continue
        value = float(change.new)
        if spec["min"] is not None and value < spec["min"]:
            raise ValueError(f"{change.name} below {spec['min']}")
        if spec["max"] is not None and value > spec["max"]:
            raise ValueError(f"{change.name} above {spec['max']}")
        normalized.append(Change(name=change.name, old=change.old, new=value, unit=spec["unit"]))
    if not normalized:
        raise ValueError("a patch needs at least one change")
    return normalized


def apply_to_requirements(requirements: Requirements, changes: list[Change]) -> Requirements:
    updated = requirements.model_copy(deep=True)
    for change in changes:
        spec = PARAM_SPECS[change.name]
        if spec.get("kind") == "enum":
            node = getattr(updated, spec["path"][0])
            setattr(node, spec["path"][1], change.new)
            continue
        value = float(change.new)
        if change.name == "cruise_speed":
            value = value / 3.6  # km/h -> m/s
        elif change.name == "endurance":
            value = value * 3600.0  # h -> s
        _set_quantity(updated, spec["path"], value, spec["unit"])
    return updated


def recompute(requirements: Requirements, sweep_cases: list[dict[str, Any]] | None,
              eta_prop: float | None = None, eta_system: float = 0.85) -> tuple[SizingResult, dict[str, Any] | None]:
    sizing = size_concept(requirements, _concept_for(requirements))
    performance = None
    if sweep_cases:
        performance = compute_performance(
            requirements, sizing, sweep_cases,
            eta_prop=eta_prop or requirements.propulsion.propeller_efficiency or 0.78,
            eta_system=eta_system,
        ).model_dump(mode="json")
    return sizing, performance


def patch_payload(changes: list[Change], reason: str = "") -> dict[str, Any]:
    return {"id": uuid.uuid4().hex[:10], "reason": reason,
            "changes": [change.model_dump(mode="json") for change in changes],
            "created_at": _now(), "applied": False, "revision_id": None}


def revision_for(project_id: str, parent_id: str | None, changes: list[Change],
                 reason: str, created_by: Literal["user", "agent"] = "agent") -> DesignRevision:
    return DesignRevision(
        id=uuid.uuid4().hex[:12],
        project_id=project_id,
        parent_id=parent_id,
        reason=reason or "调整设计参数",
        created_by=created_by,
        changed_parameters=[
            ParameterChange(path=".".join(PARAM_SPECS[change.name]["path"]),
                            old_value=change.old, new_value=change.new,
                            unit=change.unit, reason=reason)
            for change in changes
        ],
    )


def summarize(rows: list[DeltaRow]) -> str:
    if not rows:
        return "参数已更新，但没有可用于对比的性能数据。"
    parts = []
    for row in rows:
        if row.direction == "same" or row.delta is None:
            continue
        sign = "+" if row.delta > 0 else ""
        parts.append(f"{row.label} {sign}{row.delta:g} {row.unit}".strip())
    if not parts:
        return "参数已更新，指标没有变化。"
    return "；".join(parts[:6])


def dump(doc: DesignDoc) -> str:
    return json.dumps(doc.model_dump(mode="json"), ensure_ascii=False)
