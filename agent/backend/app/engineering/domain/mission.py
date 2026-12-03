from typing import Literal
from pydantic import Field, model_validator
from . import Strict, Positive, Nonnegative


METRIC_UNITS: dict[str, set[str]] = {
    "mtow_kg": {"kg"},
    "wing_loading_n_m2": {"N/m2", "Pa"},
    "disk_loading_n_m2": {"N/m2", "Pa"},
    "stall_speed_mps": {"m/s"},
    "takeoff_distance_m": {"m"},
    "landing_distance_m": {"m"},
    "cruise_mach": {"1", "Mach"},
    "ceiling_m": {"m"},
    "turn_load_factor": {"1", "g"},
    "ps_excess_mps": {"m/s"},
    "oei_thrust_weight": {"1"},
    "hover_endurance_s": {"s"},
    "span_limit_m": {"m"},
    "noise_tip_mach": {"1", "Mach"},
    "static_margin_min": {"1", "frac_mac"},
    "static_margin_max": {"1", "frac_mac"},
}


class SourcedAssumption(Strict):
    key: str = Field(min_length=1, max_length=80)
    value: float | str | bool
    unit: str | None = None
    source: Literal["user", "public_estimate", "image_estimated", "pack_default", "computed"]
    uncertainty: str | None = None
    note: str = Field(min_length=1, max_length=300)


class HardConstraint(Strict):
    metric: Literal[
        "mtow_kg", "wing_loading_n_m2", "disk_loading_n_m2", "stall_speed_mps",
        "takeoff_distance_m", "landing_distance_m", "cruise_mach", "ceiling_m",
        "turn_load_factor", "ps_excess_mps", "oei_thrust_weight", "hover_endurance_s",
        "span_limit_m", "noise_tip_mach", "static_margin_min", "static_margin_max",
    ]
    op: Literal["<=", ">=", "==", "range"]
    value: float | list[float]
    unit: str
    source: Literal["user", "regulation", "pack_default", "assumed"]
    condition_ref: str | None = None

    @model_validator(mode="after")
    def check_operator_and_unit(self):
        if self.unit not in METRIC_UNITS[self.metric]:
            raise ValueError(f"Unit {self.unit!r} is invalid for metric {self.metric!r}; expected {sorted(METRIC_UNITS[self.metric])}")
        if self.op == "range":
            if not isinstance(self.value, list) or len(self.value) != 2 or self.value[0] >= self.value[1]:
                raise ValueError("op='range' requires a [low, high] pair with low < high")
        elif isinstance(self.value, list):
            raise ValueError(f"op={self.op!r} requires a scalar value, not a range")
        return self


class MissionSegmentSpec(Strict):
    id: str = Field(min_length=1, max_length=64)
    mode: Literal[
        "wing_cruise", "wing_climb", "wing_loiter", "hover", "vertical_climb",
        "transition", "takeoff", "landing", "dash_supersonic", "maneuver", "prescribed",
    ]
    duration_s: Positive | None = None
    distance_m: Positive | None = None
    altitude_start_m: float = Field(ge=-500, le=50000)
    altitude_end_m: float | None = Field(default=None, ge=-500, le=50000)
    speed_mps: Nonnegative | None = None
    mach: Positive | None = None
    climb_rate_mps: float = 0.0
    load_factor: Positive = 1.0
    payload_drop_kg: Nonnegative = 0.0
    kinematic_state: str = "cruise"
    power_split: dict[str, float] = Field(default_factory=dict)
    reserve: bool = False
    afterburner: bool = False
    use_peak_power: bool = False
    failure_case_id: str | None = None

    @model_validator(mode="after")
    def check_segment_extent_and_split(self):
        if self.duration_s is None and self.distance_m is None:
            raise ValueError(f"Segment {self.id!r} requires duration_s or distance_m")
        if self.distance_m is not None and not (self.speed_mps or self.mach):
            raise ValueError(f"Distance-defined segment {self.id!r} requires speed_mps or mach")
        if self.mode == "hover" and (self.speed_mps not in (None, 0) or self.mach is not None or self.climb_rate_mps != 0):
            raise ValueError("Hover segment requires zero horizontal speed and zero climb rate")
        if self.mode in {"wing_cruise", "wing_climb", "wing_loiter", "dash_supersonic"} and not (self.speed_mps or self.mach):
            raise ValueError(f"Wing segment {self.id!r} requires speed_mps or mach")
        if self.mode == 'hover' and self.altitude_end_m not in (None,self.altitude_start_m):
            raise ValueError('Hover cannot change altitude')
        if self.duration_s and self.distance_m and self.speed_mps is not None and abs(self.speed_mps*self.duration_s-self.distance_m)>1e-6*max(1,self.distance_m):
            raise ValueError('Duration, TAS and distance disagree')
        if self.speed_mps is not None and self.mach is not None:
            raise ValueError('Provide TAS or Mach, not both')
        if self.altitude_end_m is not None and self.duration_s is not None and abs(self.altitude_end_m-self.altitude_start_m-self.climb_rate_mps*self.duration_s)>1e-6:
            raise ValueError('Altitude endpoints and climb rate/duration disagree')
        if self.power_split:
            if any(w <= 0 or w > 1 for w in self.power_split.values()):
                raise ValueError("power_split fractions must lie in (0, 1]")
            if abs(sum(self.power_split.values()) - 1.0) > 1e-6:
                raise ValueError("power_split fractions must sum to 1.0")
        return self


class MissionSpec(Strict):
    schema_version: Literal["1.0"] = "1.0"
    objective: str = Field(min_length=1, max_length=400)
    payload_kg: Nonnegative
    crew_or_pax: int = Field(default=0, ge=0)
    takeoff_mode: Literal["ctol", "stol", "vtol", "catapult", "hand_launch"]
    segments: list[MissionSegmentSpec] = Field(min_length=1, max_length=32)
    constraints: list[HardConstraint] = Field(default_factory=list)
    assumptions: list[SourcedAssumption] = Field(default_factory=list)

    @model_validator(mode="after")
    def check_unique_segments(self):
        ids = [s.id for s in self.segments]
        if len(ids) != len(set(ids)):
            raise ValueError("Segment IDs must be unique")
        if any(c.condition_ref is not None and c.condition_ref not in ids for c in self.constraints):
            raise ValueError('Constraint condition_ref requires a known mission segment')
        if sum(s.payload_drop_kg for s in self.segments) > self.payload_kg + 1e-9:
            raise ValueError("Total dropped payload exceeds initial payload_kg")
        return self
