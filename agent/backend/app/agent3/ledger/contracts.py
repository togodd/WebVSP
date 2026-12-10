"""Project requirements, loading cases, and inputs to frozen-model screening."""
from math import sqrt
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.engineering.taxonomy import (
    AirframeTopology,
    PropulsionArchitecture,
    SpeedRegime,
    VtolMode,
    normalize_taxonomy_fields,
)

Metric = Literal[
    "span", "area", "mass", "xcg", "ycg", "zcg", "drag", "l_d", "static_margin",
    "mission_energy", "mission_fuel", "range",
]
ProvenanceTag = Literal["native_evidence", "verified_prior", "user_input", "explicit_assumption"]
VehicleClass = Literal["ga", "uav", "transport", "evtol", "glider", "helicopter", "airship", "supersonic", "hybrid", "custom"]
VehiclePropulsion = Literal["electric", "fuel", "evtol", "unpowered", "hybrid", "other"]
SizingPropulsion = Literal["electric", "fuel", "evtol", "hybrid", "unpowered"]
METRIC_UNITS = {
    "span": "m", "area": "m²", "mass": "kg", "xcg": "m", "ycg": "m", "zcg": "m",
    "drag": "1", "l_d": "1", "static_margin": "1", "mission_energy": "Wh", "mission_fuel": "kg", "range": "km",
}

_METRIC_ALIASES: dict[str, str] = {
    "wingspan": "span",
    "wing_span": "span",
    "bref": "span",
    "b": "span",
    "wing_area": "area",
    "sref": "area",
    "ref_area": "area",
    "s": "area",
    "mtow": "mass",
    "mass_kg": "mass",
    "takeoff_mass": "mass",
    "total_mass": "mass",
    "gross_mass": "mass",
    "weight": "mass",
    "x_cg": "xcg",
    "cg_x": "xcg",
    "y_cg": "ycg",
    "cg_y": "ycg",
    "z_cg": "zcg",
    "cg_z": "zcg",
    "cd": "drag",
    "cd0": "drag",
    "cd_total": "drag",
    "total_drag": "drag",
    "drag_coeff": "drag",
    "ld": "l_d",
    "l/d": "l_d",
    "lift_to_drag": "l_d",
    "lift_drag_ratio": "l_d",
    "cruise_ld": "l_d",
    "cruise_l_d": "l_d",
    "sm": "static_margin",
    "energy": "mission_energy",
    "battery_energy": "mission_energy",
    "fuel": "mission_fuel",
    "fuel_mass": "mission_fuel",
    "cruise_range": "range",
    "mission_range": "range",
    "range_km": "range",
    "mission_range_km": "range",
}
_UNIT_ALIASES: dict[str, str] = {
    "-": "1",
    "ratio": "1",
    "unitless": "1",
    "none": "1",
    "frac_c": "1",
    "frac_mac": "1",
    "frac_cref": "1",
    "mac": "1",
    "m2": "m²",
}


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)


class VehicleProfile(Strict):
    aircraft_class: VehicleClass = "ga"
    propulsion_type: VehiclePropulsion = "electric"
    cruise_mach: float = Field(default=0.18, ge=0.0, le=5.0)
    airframe_topology: AirframeTopology | None = None
    vtol_mode: VtolMode | None = None
    propulsion_architecture: PropulsionArchitecture | None = None
    speed_regime: SpeedRegime | None = None
    notes: str | None = Field(default=None, max_length=240)

    @model_validator(mode="before")
    @classmethod
    def normalize_enums(cls, data: Any):
        return normalize_taxonomy_fields(data)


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

    @model_validator(mode="before")
    @classmethod
    def normalize_spec_inputs(cls, data: Any):
        if not isinstance(data, dict):
            return data
        out = dict(data)
        qty_raw = out.get("quantity")
        if isinstance(qty_raw, (int, float)) and not isinstance(qty_raw, bool):
            raise ValueError(
                "quantity must be a metric name string ('span'|'area'|'mass'|'xcg'|'ycg'|'zcg'|'drag'|'l_d'|"
                "'static_margin'|'mission_energy'|'mission_fuel'|'range'), NOT a number; put numeric target "
                "bounds in 'lower'/'upper' (speed, altitude, seat/rotor counts belong in mission/vehicle_profile/notes)."
            )
        if isinstance(qty_raw, str):
            tok = qty_raw.strip().lower().replace("-", "_").replace(" ", "_")
            out["quantity"] = _METRIC_ALIASES.get(tok, tok)
        unit_raw = out.get("unit")
        if unit_raw is None or (isinstance(unit_raw, str) and not unit_raw.strip()):
            default_unit = METRIC_UNITS.get(out.get("quantity", ""))
            if default_unit is not None:
                out["unit"] = default_unit
        elif isinstance(unit_raw, str):
            u_clean = unit_raw.strip()
            out["unit"] = _UNIT_ALIASES.get(u_clean.lower(), u_clean)
        return out

    @model_validator(mode="after")
    def bounds(self):
        if self.lower is None and self.upper is None:
            raise ValueError("At least one bound is required")
        if self.lower is not None and self.upper is not None and self.lower > self.upper:
            raise ValueError("Lower bound exceeds upper bound")
        return self


class Payload(Strict):
    mass_kg: float = Field(gt=0, le=1e7)
    position_m: tuple[float, float, float]


class LoadCase(Strict):
    name: str = Field(min_length=1, max_length=80)
    items: list[Payload] = Field(max_length=32)


class FlightCondition(Strict):
    name: str = Field(min_length=1, max_length=80)
    altitude_m: float = Field(ge=-500, le=25000)
    speed_m_s: float = Field(gt=0, le=900)
    climb_m_s: float = Field(default=0, ge=0, le=200)

    @model_validator(mode="after")
    def climb(self):
        if self.climb_m_s >= self.speed_m_s:
            raise ValueError("Climb rate must be lower than true airspeed")
        return self


class Segment(Strict):
    name: str = Field(min_length=1, max_length=80)
    altitude_m: float = Field(ge=-500, le=25000)
    speed_m_s: float = Field(ge=0, le=900)
    climb_m_s: float = Field(default=0, ge=-150, le=200)
    duration_s: float = Field(gt=0, le=604800)
    kind: Literal["cruise", "climb", "hover", "transition", "loiter", "dash", "descent", "reserve"] = "cruise"
    tsfc_override_kg_n_hr: float | None = Field(default=None, gt=0, le=5)
    afterburner: bool = False
    payload_drop_kg: float = Field(default=0.0, ge=0, le=1e5)
    counts_toward_range: bool | None = None

    @model_validator(mode="before")
    @classmethod
    def derive_duration(cls, data: Any):
        if not isinstance(data, dict):
            return data
        out = dict(data)
        if isinstance(out.get("kind"), str):
            out["kind"] = out["kind"].strip().lower().replace("-", "_").replace(" ", "_")
        if out.get("duration_s") is not None:
            return out

        def _num(val: Any) -> float | None:
            if isinstance(val, bool) or val is None:
                return None
            if isinstance(val, (int, float)):
                return float(val)
            if isinstance(val, str):
                try:
                    return float(val.strip())
                except ValueError:
                    return None
            return None

        speed = _num(out.get("speed_m_s"))
        climb = _num(out.get("climb_m_s")) or 0.0
        horiz_v = None
        if speed is not None and speed > 0:
            v2 = speed ** 2 - climb ** 2
            horiz_v = sqrt(v2) if v2 > 0 else speed
        for key, scale in (("range_km", 1000.0), ("distance_km", 1000.0), ("range_m", 1.0), ("distance_m", 1.0)):
            val = _num(out.get(key))
            if val is not None and val > 0 and horiz_v and horiz_v > 0:
                out["duration_s"] = (val * scale) / horiz_v
                out.pop(key)
                return out
        for key, mult in (("duration_min", 60.0), ("duration_minutes", 60.0), ("duration_hr", 3600.0), ("duration_hours", 3600.0), ("duration_h", 3600.0)):
            val = _num(out.get(key))
            if val is not None and val > 0:
                out["duration_s"] = val * mult
                out.pop(key)
                return out
        dalt = _num(out.get("delta_altitude_m"))
        if dalt is not None and dalt != 0 and abs(climb) > 0:
            out["duration_s"] = abs(dalt / climb)
            out.pop("delta_altitude_m")
            return out
        return out

    @model_validator(mode="after")
    def validate_segment(self):
        if self.kind != "hover":
            if self.speed_m_s <= 0:
                raise ValueError("Non-hover segment requires positive speed_m_s")
            if abs(self.climb_m_s) >= self.speed_m_s:
                raise ValueError("Climb/descent rate magnitude must be lower than true airspeed")
        if self.kind == "climb" and self.climb_m_s < 0:
            raise ValueError("Climb segment requires climb_m_s >= 0 (use kind='descent' for negative rates)")
        if self.kind == "descent" and self.climb_m_s > 0:
            raise ValueError("Descent segment requires climb_m_s <= 0")
        return self


class MissionSpec(Strict):
    name: str = Field(min_length=1, max_length=120)
    propulsion_type: SizingPropulsion = "electric"
    engine_type: Literal["jet", "turboprop", "piston"] | None = None
    segments: list[Segment] = Field(default_factory=list, max_length=16)
    reserve_fraction: float = Field(default=0, ge=0, lt=1)
    energy_available_wh: float | None = Field(default=None, gt=0)
    fuel_available_kg: float | None = Field(default=None, gt=0)
    tsfc_kg_n_hr: float | None = Field(default=None, gt=0, le=5)
    bsfc_kg_kw_hr: float | None = Field(default=None, gt=0, le=5)
    propulsive_efficiency: float | None = Field(default=None, gt=0, le=1)
    hybrid_power_ratio: float | None = Field(default=None, ge=0.0, le=0.95)
    hover_disk_loading_pa: float | None = Field(default=None, gt=0, le=5000)
    figure_of_merit: float | None = Field(default=None, gt=0.1, le=1.0)
    hover_drivetrain_efficiency: float | None = Field(default=None, gt=0.1, le=1.0)
    shroud_area_ratio: float | None = Field(default=None, ge=0.8, le=1.8)
    hover_suckdown_fraction: float | None = Field(default=None, ge=0.0, le=0.35)
    hover_tsfc_kg_n_hr: float | None = Field(default=None, gt=0, le=5.0)
    afterburner_tsfc_multiplier: float = Field(default=1.85, ge=1.0, le=3.5)
    release_altitude_m: float | None = Field(default=None, ge=100.0, le=10000.0)
    cd_wave: float | None = Field(default=None, ge=0, le=2.0)
    mode_binding: dict[str, str] | None = None
    cl_max: float | None = Field(default=None, gt=0, le=6)
    assumption_source: str | None = Field(default=None, min_length=1, max_length=240)

    @model_validator(mode="before")
    @classmethod
    def normalize_mission_inputs(cls, data: Any):
        if not isinstance(data, dict):
            return data
        misplaced = [k for k in ("mtow_kg", "payload_kg", "payload_mass_kg", "oew_kg") if k in data]
        if misplaced:
            raise ValueError(
                f"Do not place {', '.join(misplaced)} inside mission; record MTOW/mass limits in specs "
                "(quantity='mass') and payloads in load_cases=[{name, items:[{mass_kg, position_m}]}]."
            )
        return normalize_taxonomy_fields(data)


class ModelBaseline(Strict):
    snapshot_ref: str
    snapshot_sha256: str
    workspace_path: str | None = None
    model_ref: str | None = None
    length_unit: Literal["m", "ft"]
    native_configuration: dict | None = None
    des_path: str | None = None
    des_sha256: str | None = None
    parent_candidate_id: str | None = None
    decision_note: str | None = None


class LedgerUpdate(Strict):
    version: int | None = Field(default=None, ge=0)
    baseline_ref: str | None = Field(default=None, max_length=100)
    length_unit: Literal["m", "ft"] | None = None
    des_path: str | None = Field(default=None, max_length=512)
    parent_candidate_id: str | None = Field(default=None, max_length=100)
    decision_note: str | None = Field(default=None, max_length=400)
    specs: list[DesignSpec] | None = Field(default=None, max_length=24)
    mission: MissionSpec | None = None
    load_cases: list[LoadCase] | None = Field(default=None, max_length=24)
    vehicle_profile: VehicleProfile | None = None

    @model_validator(mode="after")
    def changes(self):
        if all(
            value is None
            for value in (self.baseline_ref, self.specs, self.mission, self.load_cases, self.vehicle_profile)
        ):
            raise ValueError("Provide a baseline, constraints, mission, loading cases, or vehicle profile")
        if self.des_path and not self.baseline_ref:
            raise ValueError("des_path requires baseline_ref")
        ids = [item.id for item in self.specs or []]
        if len(ids) != len(set(ids)):
            raise ValueError("Constraint IDs must be unique")
        names = [item.name for item in self.load_cases or []]
        if len(names) != len(set(names)):
            raise ValueError("Loading case names must be unique")
        return self


class HttpDesignSpec(DesignSpec):
    source_tag: ProvenanceTag = "user_input"


class SelectedDesignPoint(Strict):
    ws_pa: float = Field(gt=0, le=1e6)
    tw: float = Field(gt=0, le=5.0)
    feasible: bool | None = None
    note: str | None = Field(default=None, max_length=200)


class HttpLedgerUpdate(Strict):
    """HTTP-facing ledger update accepting provenance tags, vehicle_profile & design point without inflating LLM tool schema."""
    version: int | None = Field(default=None, ge=0)
    baseline_ref: str | None = Field(default=None, max_length=100)
    length_unit: Literal["m", "ft"] | None = None
    des_path: str | None = Field(default=None, max_length=512)
    parent_candidate_id: str | None = Field(default=None, max_length=100)
    decision_note: str | None = Field(default=None, max_length=400)
    specs: list[HttpDesignSpec] | None = Field(default=None, max_length=24)
    mission: MissionSpec | None = None
    load_cases: list[LoadCase] | None = Field(default=None, max_length=24)
    vehicle_profile: VehicleProfile | None = None
    selected_design_point: SelectedDesignPoint | None = None
    clear_selected_design_point: bool = False

    @model_validator(mode="after")
    def changes(self):
        if not self.clear_selected_design_point and all(
            value is None
            for value in (
                self.baseline_ref,
                self.specs,
                self.mission,
                self.load_cases,
                self.vehicle_profile,
                self.selected_design_point,
            )
        ):
            raise ValueError("Provide a baseline, constraints, mission, loading cases, vehicle profile, or design point")
        if self.des_path and not self.baseline_ref:
            raise ValueError("des_path requires baseline_ref")
        ids = [item.id for item in self.specs or []]
        if len(ids) != len(set(ids)):
            raise ValueError("Constraint IDs must be unique")
        names = [item.name for item in self.load_cases or []]
        if len(names) != len(set(names)):
            raise ValueError("Loading case names must be unique")
        return self


class LedgerBind(Strict):
    version: int | None = Field(default=None, ge=0)
    spec_id: str = Field(max_length=48)
    evidence_ref: str | None = Field(default=None, max_length=100)


class ExternalCurveInput(Strict):
    version: int | None = Field(default=None, ge=0)
    name: str = Field(min_length=1, max_length=80)
    source: str = Field(min_length=1, max_length=200)
    csv_text: str = Field(min_length=1, max_length=262144)
    x_column: str = Field(min_length=1, max_length=64)
    y_column: str = Field(min_length=1, max_length=64)
    x_unit: str = Field(default="1", min_length=1, max_length=24)
    y_unit: str = Field(default="1", min_length=1, max_length=24)
    sref: float | None = Field(default=None, gt=0)
    mach: float | None = Field(default=None, ge=0, le=5)


class ScreenOptions(Strict):
    propulsion_type: SizingPropulsion = "electric"
    engine_type: Literal["jet", "turboprop", "piston"] | None = None
    cd0: float | None = Field(default=None, gt=0, le=1.0)
    cd_wave: float | None = Field(default=None, ge=0, le=2.0)
    hover_altitude_m: float = Field(default=0.0, ge=-500, le=6000)
    hover_disk_loading_pa: float | None = Field(default=None, gt=0, le=5000)
    figure_of_merit: float | None = Field(default=None, gt=0.1, le=1.0)
    hover_drivetrain_efficiency: float = Field(default=0.85, gt=0.1, le=1.0)
    hover_power_weight_available_w_n: float | None = Field(default=None, gt=0, le=500)


class ScreenInput(Strict):
    version: int | None = Field(default=None, ge=0)
    conditions: list[FlightCondition] = Field(min_length=1, max_length=16)
    wing_loadings_pa: list[float] = Field(min_length=2, max_length=64)
    cl_max: float = Field(gt=0, le=6)
    induced_factor: float = Field(gt=0, le=1)
    thrust_weight_available: float = Field(gt=0, le=5)
    assumption_source: str = Field(min_length=1, max_length=240)
    options: ScreenOptions | None = None

    @model_validator(mode="before")
    @classmethod
    def normalize_options(cls, data):
        if isinstance(data, dict):
            extra_keys = (
                "propulsion_type", "engine_type", "cd0", "cd_wave",
                "hover_altitude_m", "hover_disk_loading_pa", "figure_of_merit",
                "hover_drivetrain_efficiency", "hover_power_weight_available_w_n",
            )
            if any(k in data for k in extra_keys):
                data = dict(data)
                opts = dict(data.get("options") or {})
                for k in extra_keys:
                    if k in data:
                        opts[k] = data.pop(k)
                data["options"] = opts
        return data


class TradeoffStudy(Strict):
    propulsion_type: SizingPropulsion = "electric"
    engine_type: Literal["jet", "turboprop", "piston"] | None = None
    hybrid_power_ratio: float | None = Field(default=None, ge=0.0, le=0.95)
    altitude_m: float = Field(ge=-500, le=25000)
    speed_m_s: float = Field(gt=0, le=900)
    duration_s: float = Field(gt=0, le=604800)
    payload_mass_kg: float = Field(gt=0, le=1e6)
    ar_bounds: tuple[float, float] = (5.0, 16.0)
    ws_bounds: tuple[float, float] = (60.0, 260.0)
    n_points: int = Field(default=7, ge=5, le=9)
    cl_max: float = Field(default=1.4, gt=0, le=6)
    thrust_weight_available: float = Field(default=0.35, gt=0, le=5)
    oswald_e: float = Field(default=0.8, gt=0.1, le=1.2)
    empty_weight_fraction: float = Field(default=0.45, gt=0.05, lt=0.9)
    battery_specific_energy_wh_kg: float = Field(default=220.0, gt=20, le=2000)
    tsfc_kg_n_hr: float | None = Field(default=None, gt=0, le=5)
    bsfc_kg_kw_hr: float | None = Field(default=None, gt=0, le=5)
    hover_duration_s: float | None = Field(default=None, ge=0, le=7200)
    hover_disk_loading_pa: float | None = Field(default=None, gt=0, le=5000)
    figure_of_merit: float | None = Field(default=None, gt=0.1, le=1.0)
    hover_drivetrain_efficiency: float | None = Field(default=None, gt=0.1, le=1.0)
    hover_power_weight_available_w_n: float | None = Field(default=None, gt=0, le=500)
    propulsive_efficiency: float = Field(default=0.72, gt=0.1, le=1.0)
    reserve_fraction: float = Field(default=0.15, ge=0, lt=0.8)
    cd0: float | None = Field(default=None, gt=0, le=2.0)
    cd_wave: float | None = Field(default=None, ge=0, le=2.0)
    assumption_source: str = Field(min_length=1, max_length=240)

    @model_validator(mode="after")
    def ordered_bounds(self):
        if self.ar_bounds[0] >= self.ar_bounds[1] or self.ar_bounds[0] <= 1.0:
            raise ValueError("ar_bounds must satisfy 1 < low < high")
        if self.ws_bounds[0] >= self.ws_bounds[1] or self.ws_bounds[0] <= 0:
            raise ValueError("ws_bounds must satisfy 0 < low < high")
        return self


class CandidateReconcile(Strict):
    candidate_ref: str = Field(min_length=1, max_length=100)
    label: str = Field(min_length=1, max_length=80)
    role: str = Field(default="candidate", min_length=1, max_length=40)
    geometry_id: str | None = Field(default=None, max_length=80)
    evidence: dict[str, str] = Field(min_length=1, max_length=5)
    alpha_deg: float = 4.0


class TradeoffInput(Strict):
    version: int | None = Field(default=None, ge=0)
    study: TradeoffStudy | None = None
    candidates: list[CandidateReconcile] | None = Field(default=None, max_length=6)

    @model_validator(mode="after")
    def nonempty(self):
        if self.study is None and not self.candidates:
            raise ValueError("Provide study (AeroSandbox AD/Pareto) and/or candidates (OpenVSP 3D verification)")
        return self
