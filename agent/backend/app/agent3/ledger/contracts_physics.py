"""Typed contracts for Step 5 conceptual physics ledger actions (airfoil, loads_weight, dynamics)."""
from __future__ import annotations

from typing import Literal

from pydantic import Field

from .contracts import Strict


class AirfoilSpec(Strict):
    name: str | None = Field(default=None, max_length=80)
    coordinates: list[tuple[float, float]] | None = None
    kulfan_parameters: dict[str, list[float] | float] | None = None
    reynolds: float = Field(default=1e6, gt=0, le=1e9)
    mach: float = Field(default=0.15, ge=0, le=0.95)
    alpha_min_deg: float = Field(default=-6.0, ge=-25, le=10)
    alpha_max_deg: float = Field(default=18.0, ge=0, le=30)
    alpha_points: int = Field(default=25, ge=5, le=61)
    n_weights_per_side: int = Field(default=6, ge=3, le=12)
    sweep_c4_deg: float = Field(default=0.0, ge=-45, le=65)
    model_size: Literal["xxsmall", "xsmall", "small", "medium", "large", "xlarge", "xxlarge", "xxxlarge"] = "large"


class AirfoilActionInput(Strict):
    version: int = Field(ge=0)
    airfoil: AirfoilSpec


class LoadingStation(Strict):
    name: str = Field(min_length=1, max_length=60)
    mass_kg: float = Field(gt=0, le=1e6)
    xcg_m: float


class LoadsWeightSpec(Strict):
    aircraft_class: Literal["ga", "uav", "transport", "evtol"] = "ga"
    category: Literal["normal", "utility", "aerobatic", "transport", "uav"] = "normal"
    mtow_kg: float = Field(gt=0, le=1e6)
    sref_m2: float = Field(gt=0, le=2000)
    aspect_ratio: float = Field(gt=1, le=50)
    taper_ratio: float = Field(default=0.5, gt=0, le=1.5)
    t_c_ratio: float = Field(default=0.12, gt=0.02, le=0.35)
    sweep_c4_deg: float = Field(default=0.0, ge=-30, le=65)
    fuselage_length_m: float = Field(gt=0, le=150)
    fuselage_diameter_m: float = Field(gt=0, le=20)
    htail_area_m2: float | None = Field(default=None, gt=0, le=500)
    vtail_area_m2: float | None = Field(default=None, gt=0, le=500)
    cref_m: float | None = Field(default=None, gt=0, le=50)
    bref_m: float | None = Field(default=None, gt=0, le=150)
    altitude_m: float = Field(default=0.0, ge=-500, le=25000)
    v_cruise_m_s: float = Field(gt=0, le=900)
    v_dive_m_s: float | None = Field(default=None, gt=0, le=1000)
    cl_max: float = Field(default=1.5, gt=0, le=6)
    cl_min: float = Field(default=-0.8, ge=-4, lt=0)
    cl_alpha_per_rad: float = Field(default=5.0, gt=1, le=10)
    n_limit: float | None = Field(default=None, gt=1, le=12)
    n_max: float | None = Field(default=None, gt=1, le=12)
    n_min: float | None = Field(default=None, ge=-10, lt=0)
    fuel_mass_kg: float = Field(default=0.0, ge=0, le=5e5)
    battery_mass_kg: float = Field(default=0.0, ge=0, le=5e5)
    payload_mass_kg: float = Field(default=0.0, ge=0, le=5e5)
    propulsion_mass_kg: float | None = Field(default=None, gt=0, le=2e5)
    engine_dry_mass_kg: float | None = Field(default=None, gt=0, le=2e5)
    composite_factor: float = Field(default=1.0, gt=0.4, le=1.5)
    gust_vc_m_s: float = Field(default=15.24, gt=0, le=40)
    gust_vd_m_s: float = Field(default=7.62, gt=0, le=30)
    loading_stations: list[LoadingStation] | None = Field(default=None, max_length=16)
    run_class2: bool = True


class LoadsWeightActionInput(Strict):
    version: int = Field(ge=0)
    loads: LoadsWeightSpec


class DynamicsSpec(Strict):
    pitch_control_name: str | None = Field(default=None, max_length=80)
    max_deflection_deg: float = Field(default=25.0, gt=1, le=60)
    trim_speeds_m_s: list[float] | None = Field(default=None, min_length=1, max_length=16)


class DynamicsActionInput(Strict):
    version: int = Field(ge=0)
    dynamics: DynamicsSpec | None = None
