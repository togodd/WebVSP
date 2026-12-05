"""Project requirements, loading cases, and inputs to frozen-model screening."""
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

Metric = Literal["span", "area", "mass", "xcg", "ycg", "zcg", "drag", "static_margin", "mission_energy"]
METRIC_UNITS = {
    "span": "m", "area": "m²", "mass": "kg", "xcg": "m", "ycg": "m", "zcg": "m",
    "drag": "1", "static_margin": "1", "mission_energy": "Wh",
}


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)


class DesignSpec(Strict):
    id: str = Field(pattern=r"^[A-Za-z0-9_-]{1,48}$")
    name: str = Field(min_length=1, max_length=120)
    quantity: Metric
    unit: str = Field(min_length=1, max_length=24)
    lower: float | None = None
    upper: float | None = None
    tolerance: float = Field(default=0, ge=0)
    hard: bool = True
    condition: dict[Literal["mach", "reynolds", "alpha_deg", "beta_deg", "cl", "vinf", "rho"], float] = Field(
        default_factory=dict
    )
    geometry_id: str | None = Field(default=None, max_length=80)

    @model_validator(mode="after")
    def bounds(self):
        if self.lower is None and self.upper is None:
            raise ValueError("At least one bound is required")
        if self.lower is not None and self.upper is not None and self.lower > self.upper:
            raise ValueError("Lower bound exceeds upper bound")
        if self.quantity in {"span", "area"} and not self.geometry_id:
            raise ValueError("Geometry constraints require geometry_id")
        if self.quantity in {"drag", "static_margin"}:
            if not {"mach", "reynolds", "beta_deg"} <= self.condition.keys() or not {"alpha_deg", "cl"} & self.condition.keys():
                raise ValueError("Aerodynamic constraints require Mach, Reynolds, beta and alpha or CL")
        return self


class Payload(Strict):
    mass_kg: float = Field(gt=0, le=1e7)
    position_m: tuple[float, float, float]


class LoadCase(Strict):
    name: str = Field(min_length=1, max_length=80)
    items: list[Payload] = Field(max_length=32)


class FlightCondition(Strict):
    name: str = Field(min_length=1, max_length=80)
    altitude_m: float = Field(ge=-500, le=20000)
    speed_m_s: float = Field(gt=0, le=350)
    climb_m_s: float = Field(default=0, ge=0, le=100)

    @model_validator(mode="after")
    def climb(self):
        if self.climb_m_s >= self.speed_m_s:
            raise ValueError("Climb rate must be lower than true airspeed")
        return self


class Segment(FlightCondition):
    duration_s: float = Field(gt=0, le=604800)


class MissionSpec(Strict):
    name: str = Field(min_length=1, max_length=120)
    segments: list[Segment] = Field(default_factory=list, max_length=16)
    reserve_fraction: float = Field(default=0, ge=0, lt=1)
    energy_available_wh: float | None = Field(default=None, gt=0)
    propulsive_efficiency: float | None = Field(default=None, gt=0, le=1)
    cl_max: float | None = Field(default=None, gt=0, le=6)
    assumption_source: str | None = Field(default=None, min_length=1, max_length=240)


class ModelBaseline(Strict):
    snapshot_ref: str
    snapshot_sha256: str
    workspace_path: str | None = None
    model_ref: str | None = None
    length_unit: Literal["m", "ft"]
    native_configuration: dict | None = None
    des_path: str | None = None
    des_sha256: str | None = None


class LedgerUpdate(Strict):
    version: int = Field(ge=0)
    baseline_ref: str | None = Field(default=None, max_length=100)
    length_unit: Literal["m", "ft"] | None = None
    des_path: str | None = Field(default=None, max_length=512)
    specs: list[DesignSpec] | None = Field(default=None, max_length=24)
    mission: MissionSpec | None = None
    load_cases: list[LoadCase] | None = Field(default=None, max_length=24)

    @model_validator(mode="after")
    def changes(self):
        if all(value is None for value in (self.baseline_ref, self.specs, self.mission, self.load_cases)):
            raise ValueError("Provide a baseline, constraints, mission or loading cases")
        if bool(self.baseline_ref) != bool(self.length_unit) or (self.des_path and not self.baseline_ref):
            raise ValueError("Baseline updates require length_unit and can include des_path")
        ids = [item.id for item in self.specs or []]
        if len(ids) != len(set(ids)):
            raise ValueError("Constraint IDs must be unique")
        names = [item.name for item in self.load_cases or []]
        if len(names) != len(set(names)):
            raise ValueError("Loading case names must be unique")
        return self


class LedgerBind(Strict):
    version: int = Field(ge=0)
    spec_id: str = Field(max_length=48)
    evidence_ref: str | None = Field(default=None, max_length=100)


class ExternalCurveInput(Strict):
    version: int = Field(ge=0)
    name: str = Field(min_length=1, max_length=80)
    source: str = Field(min_length=1, max_length=200)
    csv_text: str = Field(min_length=1, max_length=262144)
    x_column: str = Field(min_length=1, max_length=64)
    y_column: str = Field(min_length=1, max_length=64)
    x_unit: str = Field(default="1", min_length=1, max_length=24)
    y_unit: str = Field(default="1", min_length=1, max_length=24)
    sref: float | None = Field(default=None, gt=0)
    mach: float | None = Field(default=None, ge=0, le=5)


class ScreenInput(Strict):
    version: int = Field(ge=0)
    conditions: list[FlightCondition] = Field(min_length=1, max_length=16)
    wing_loadings_pa: list[float] = Field(min_length=2, max_length=64)
    cl_max: float = Field(gt=0, le=6)
    induced_factor: float = Field(gt=0, le=1)
    thrust_weight_available: float = Field(gt=0, le=5)
    assumption_source: str = Field(min_length=1, max_length=240)
