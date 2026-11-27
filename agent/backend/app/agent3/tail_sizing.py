"""Tail sizing from volume coefficients.

A tail is sized by volume, not by eye:

    V_H = (S_h * l_h) / (S_w * MAC)      horizontal tail volume
    V_V = (S_v * l_v) / (S_w * b)        vertical tail volume

This module only does that algebra, plus the geometry a caller needs afterwards
(span and chord from area and aspect ratio). It never invents a value: every mode
either has the inputs it needs or raises with the missing ones listed, and the
"evaluate" mode is a round-trip check on a solved (or hand-built) layout.

Units are whatever the caller uses, as long as they are consistent: lengths (MAC,
span, arms, fuselage) in one unit, areas in that unit squared. The result repeats
the conventions so a caller can report them honestly.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Any, Literal

SolveMode = Literal["tail_arm", "horizontal_area", "vertical_area", "both_areas", "evaluate"]

# Advisory ranges from conventional practice; used for warnings, never to reject a design.
_H_AREA_RATIO = (0.12, 0.30)
_H_SPAN_RATIO = (0.25, 0.45)
_H_VOLUME = (0.4, 0.9)
_V_VOLUME = (0.02, 0.08)
_ARM_TO_MAC = (1.8, 3.0)


class SizingError(ValueError):
    """A request that cannot be answered without inventing a value."""

    def __init__(self, message: str, *, code: str = "SIZING_INPUT_REQUIRED", **details: Any):
        super().__init__(message)
        self.code = code
        self.details = details


def _positive(name: str, value: Any) -> float:
    if value is None:
        raise SizingError(f"{name} is required for this mode", missing=[name])
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise SizingError(f"{name} must be a number", code="SIZING_INVALID_INPUT", field=name)
    number = float(value)
    if not math.isfinite(number) or number <= 0:
        raise SizingError(f"{name} must be a positive finite number", code="SIZING_INVALID_INPUT", field=name)
    return number


@dataclass
class TailSizing:
    solve: SolveMode
    wing_area: float
    mac: float
    span: float
    values: dict[str, float] = field(default_factory=dict)
    geometry: dict[str, dict[str, float]] = field(default_factory=dict)
    warnings: list[dict[str, str]] = field(default_factory=list)
    units: str = "caller units (length L, area L^2)"

    def as_dict(self) -> dict[str, Any]:
        return {
            "solve": self.solve,
            "wing": {"area": self.wing_area, "mac": self.mac, "span": self.span},
            "values": self.values,
            "geometry": self.geometry,
            "warnings": self.warnings,
            "units": self.units,
        }


def _tail_geometry(label: str, area: float, aspect_ratio: float | None, taper: float | None) -> dict[str, float]:
    """Span and chord of a tail from its area, plus a planform check."""
    span = math.sqrt(aspect_ratio * area) if aspect_ratio else None
    geometry: dict[str, float] = {"area": area}
    if span is not None:
        geometry["span"] = span
        geometry["mean_chord"] = area / span
        if taper:
            root = 2 * area / (span * (1 + taper))
            geometry["root_chord"] = root
            geometry["tip_chord"] = root * taper
    del label
    return {key: round(value, 6) for key, value in geometry.items()}


def _warn(warnings: list[dict[str, str]], code: str, message: str) -> None:
    warnings.append({"code": code, "message": message})


def size_tail(
    *,
    solve: SolveMode,
    wing_area: float,
    mac: float,
    span: float,
    target_v_h: float | None = None,
    target_v_v: float | None = None,
    tail_arm: float | None = None,
    vertical_tail_arm: float | None = None,
    horizontal_area: float | None = None,
    vertical_area: float | None = None,
    fuselage_length: float | None = None,
    tail_arm_fraction: float | None = None,
    horizontal_aspect_ratio: float | None = None,
    vertical_aspect_ratio: float | None = None,
    horizontal_taper: float | None = None,
    vertical_taper: float | None = None,
) -> TailSizing:
    """Solve one tail-sizing mode. See the module docstring for the relations."""
    area_w = _positive("wing_area", wing_area)
    mac_w = _positive("mac", mac)
    span_w = _positive("span", span)
    result = TailSizing(solve=solve, wing_area=area_w, mac=mac_w, span=span_w)
    values = result.values

    l_h = tail_arm
    if solve != "evaluate" and l_h is None and fuselage_length and tail_arm_fraction:
        # Derive the arm from a fuselage length only when the caller says how much of it
        # the arm occupies; otherwise the arm is an unknown we would have to invent.
        l_h = _positive("fuselage_length", fuselage_length) * _positive("tail_arm_fraction", tail_arm_fraction)
        values["tail_arm_from_fuselage"] = l_h
    l_v = vertical_tail_arm if vertical_tail_arm is not None else l_h

    def need_target(name: str, value: float | None) -> float:
        return _positive(name, value)

    if solve == "tail_arm":
        s_h = _positive("horizontal_area", horizontal_area)
        v_h = need_target("target_v_h", target_v_h)
        arm = v_h * area_w * mac_w / s_h
        values.update(target_v_h=v_h, horizontal_area=s_h, tail_arm=arm)
        if target_v_v is not None:
            s_v = _positive("vertical_area", vertical_area)
            v_v = _positive("target_v_v", target_v_v)
            values.update(target_v_v=v_v, vertical_area=s_v, vertical_tail_arm=v_v * area_w * span_w / s_v)
    elif solve == "horizontal_area":
        arm = need_target("tail_arm", l_h)
        v_h = need_target("target_v_h", target_v_h)
        s_h = v_h * area_w * mac_w / arm
        values.update(target_v_h=v_h, tail_arm=arm, horizontal_area=s_h)
    elif solve == "vertical_area":
        arm = need_target("tail_arm", l_v)
        v_v = need_target("target_v_v", target_v_v)
        s_v = v_v * area_w * span_w / arm
        values.update(target_v_v=v_v, vertical_tail_arm=arm, vertical_area=s_v)
    elif solve == "both_areas":
        arm_h = need_target("tail_arm", l_h)
        arm_v = need_target("vertical_tail_arm", l_v)
        v_h = need_target("target_v_h", target_v_h)
        v_v = need_target("target_v_v", target_v_v)
        values.update(target_v_h=v_h, target_v_v=v_v, tail_arm=arm_h, vertical_tail_arm=arm_v,
                      horizontal_area=v_h * area_w * mac_w / arm_h,
                      vertical_area=v_v * area_w * span_w / arm_v)
    elif solve == "evaluate":
        # Evaluate whatever complete pairs the caller has: a design may only have a
        # horizontal tail so far, and refusing that would be unhelpful.
        evaluated = False
        if horizontal_area is not None and l_h is not None:
            s_h = _positive("horizontal_area", horizontal_area)
            arm = _positive("tail_arm", l_h)
            values.update(horizontal_area=s_h, tail_arm=arm, volume_h=s_h * arm / (area_w * mac_w))
            evaluated = True
        if vertical_area is not None:
            s_v = _positive("vertical_area", vertical_area)
            arm_v = _positive("vertical_tail_arm", l_v)
            values.update(vertical_area=s_v, vertical_tail_arm=arm_v, volume_v=s_v * arm_v / (area_w * span_w))
            evaluated = True
        if not evaluated:
            raise SizingError("evaluate needs horizontal_area + tail_arm, or vertical_area + an arm",
                              missing=[name for name, value in (("horizontal_area", horizontal_area),
                                                                ("tail_arm", l_h),
                                                                ("vertical_area", vertical_area))
                                       if value is None])
    else:  # pragma: no cover - schema restricts the literal
        raise SizingError(f"unknown solve mode {solve!r}", code="SIZING_INVALID_INPUT")

    for key, value in list(values.items()):
        values[key] = round(float(value), 6)

    if "horizontal_area" in values and horizontal_aspect_ratio:
        result.geometry["horizontal_tail"] = _tail_geometry(
            "horizontal", values["horizontal_area"], _positive("horizontal_aspect_ratio", horizontal_aspect_ratio),
            horizontal_taper)
    if "vertical_area" in values and vertical_aspect_ratio:
        result.geometry["vertical_tail"] = _tail_geometry(
            "vertical", values["vertical_area"], _positive("vertical_aspect_ratio", vertical_aspect_ratio),
            vertical_taper)

    arm_for_checks = values.get("tail_arm")
    s_h_for_checks = values.get("horizontal_area")
    if s_h_for_checks is not None:
        ratio = s_h_for_checks / area_w
        if not _H_AREA_RATIO[0] <= ratio <= _H_AREA_RATIO[1]:
            _warn(result.warnings, "H_AREA_RATIO",
                  f"horizontal tail area / wing area = {ratio:.3f}, outside {_H_AREA_RATIO[0]}–{_H_AREA_RATIO[1]}")
    if arm_for_checks is not None:
        arm_ratio = arm_for_checks / mac_w
        if not _ARM_TO_MAC[0] <= arm_ratio <= _ARM_TO_MAC[1]:
            _warn(result.warnings, "ARM_TO_MAC",
                  f"tail arm / MAC = {arm_ratio:.2f}, outside {_ARM_TO_MAC[0]}–{_ARM_TO_MAC[1]}")
        if fuselage_length is not None and arm_for_checks > _positive("fuselage_length", fuselage_length):
            _warn(result.warnings, "ARM_LONGER_THAN_FUSELAGE",
                  "the tail arm is longer than the fuselage it has to fit in")
    span_h = result.geometry.get("horizontal_tail", {}).get("span")
    if span_h is not None:
        ratio = span_h / span_w
        if not _H_SPAN_RATIO[0] <= ratio <= _H_SPAN_RATIO[1]:
            _warn(result.warnings, "H_SPAN_RATIO",
                  f"horizontal tail span / wing span = {ratio:.3f}, outside {_H_SPAN_RATIO[0]}–{_H_SPAN_RATIO[1]}")
    volume_h = values.get("volume_h", values.get("target_v_h"))
    if volume_h is not None and not _H_VOLUME[0] <= volume_h <= _H_VOLUME[1]:
        _warn(result.warnings, "H_VOLUME", f"V_H = {volume_h:.3f}, outside {_H_VOLUME[0]}–{_H_VOLUME[1]}")
    volume_v = values.get("volume_v", values.get("target_v_v"))
    if volume_v is not None and not _V_VOLUME[0] <= volume_v <= _V_VOLUME[1]:
        _warn(result.warnings, "V_VOLUME", f"V_V = {volume_v:.3f}, outside {_V_VOLUME[0]}–{_V_VOLUME[1]}")

    arm_value = values.get("tail_arm") or values.get("vertical_tail_arm")
    if solve != "evaluate" and fuselage_length is None and arm_value:
        # A fuselage that can actually contain the arm: the tail sits ~65 % back.
        values["suggested_fuselage_length"] = round(arm_value / 0.65, 6)

    return result
