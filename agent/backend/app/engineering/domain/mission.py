"""Shared mission inputs for the engineering SDK and project ledger."""
from math import sqrt
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.engineering.taxonomy import normalize_taxonomy_fields

SizingPropulsion = Literal["electric", "fuel", "evtol", "hybrid", "unpowered"]


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)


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
