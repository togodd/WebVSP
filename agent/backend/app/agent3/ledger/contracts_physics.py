"""Typed contracts for Step 5 conceptual physics ledger actions (airfoil, loads_weight, dynamics)."""
from __future__ import annotations

from typing import Literal

from pydantic import Field

from .contracts import Strict, VehicleClass, VehiclePropulsion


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
    aircraft_class: Literal["ga", "uav", "transport", "evtol", "glider", "helicopter", "supersonic", "hybrid"] = "ga"
    category: Literal["normal", "utility", "aerobatic", "transport", "uav"] = "normal"
    rotor_diameter_m: float | None = Field(default=None, gt=0.5, le=50.0)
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
    cl_alpha_per_rad: float | None = Field(default=None, gt=1, le=10)
    n_limit: float | None = Field(default=None, gt=1, le=12)
    n_max: float | None = Field(default=None, gt=1, le=12)
    n_min: float | None = Field(default=None, ge=-10, lt=0)
    fuel_mass_kg: float = Field(default=0.0, ge=0, le=5e5)
    battery_mass_kg: float = Field(default=0.0, ge=0, le=5e5)
    payload_mass_kg: float = Field(default=0.0, ge=0, le=5e5)
    propulsion_mass_kg: float | None = Field(default=None, gt=0, le=2e5)
    engine_dry_mass_kg: float | None = Field(default=None, gt=0, le=2e5)
    composite_factor: float | None = Field(default=None, gt=0.4, le=1.5)
    gust_vc_m_s: float | None = Field(default=None, gt=0, le=40)
    gust_vd_m_s: float | None = Field(default=None, gt=0, le=30)
    loading_stations: list[LoadingStation] | None = Field(default=None, max_length=16)
    run_class2: bool = True


class LoadsWeightActionInput(Strict):
    version: int = Field(ge=0)
    loads: LoadsWeightSpec


class HttpLoadsWeightSpec(LoadsWeightSpec):
    """HTTP-facing Class II loads/weight spec supporting C4 configurations without inflating LLM tool schema."""
    aircraft_class: Literal["ga", "uav", "transport", "evtol", "glider", "helicopter", "supersonic", "hybrid"] = "ga"
    rotor_diameter_m: float | None = Field(default=None, gt=0.5, le=50.0)


class HttpLoadsWeightActionInput(Strict):
    version: int = Field(ge=0)
    loads: HttpLoadsWeightSpec


class DynamicsSpec(Strict):
    pitch_control_name: str | None = Field(default=None, max_length=80)
    max_deflection_deg: float = Field(default=25.0, gt=1, le=60)
    trim_speeds_m_s: list[float] | None = Field(default=None, min_length=1, max_length=16)


class DynamicsActionInput(Strict):
    version: int = Field(ge=0)
    dynamics: DynamicsSpec | None = None


class PerformanceSpec(Strict):
    aircraft_class: VehicleClass = "ga"
    propulsion_type: VehiclePropulsion = "electric"
    engine_type: Literal["jet", "turboprop", "piston"] | None = None
    mtow_kg: float | None = Field(default=None, gt=0, le=1e6)
    oew_kg: float | None = Field(default=None, gt=0, le=1e6)
    max_payload_kg: float | None = Field(default=None, ge=0, le=5e5)
    max_fuel_or_battery_kg: float | None = Field(default=None, ge=0, le=5e5)
    sref_m2: float | None = Field(default=None, gt=0, le=2000)
    aspect_ratio: float | None = Field(default=None, gt=1, le=60)
    cd0: float | None = Field(default=None, gt=0, le=1.0)
    oswald_e: float | None = Field(default=None, gt=0.2, le=1.2)
    cl_max: float = Field(default=1.5, gt=0.2, le=6.0)
    cl_max_to: float | None = Field(default=None, gt=0.2, le=6.0)
    cl_max_ldg: float | None = Field(default=None, gt=0.2, le=6.0)
    thrust_weight_sl: float | None = Field(default=None, gt=0.02, le=4.0)
    power_sl_kw: float | None = Field(default=None, gt=0, le=2e5)
    propulsive_efficiency: float = Field(default=0.80, gt=0.1, le=1.0)
    tsfc_kg_n_hr: float = Field(default=0.062, gt=0.005, le=2.0)
    bsfc_kg_kw_hr: float = Field(default=0.28, gt=0.05, le=2.0)
    battery_wh_kg: float = Field(default=250.0, gt=50.0, le=1500.0)
    reserve_fraction: float = Field(default=0.15, ge=0.0, lt=0.8)
    evtol_hover_wh: float = Field(default=0.0, ge=0.0, le=1e7)
    cruise_altitude_m: float = Field(default=3000.0, ge=0.0, le=20000.0)
    field_altitude_m: float = Field(default=0.0, ge=-500.0, le=6000.0)
    v_cruise_m_s: float = Field(default=60.0, gt=5.0, le=900.0)
    v_mo_m_s: float | None = Field(default=None, gt=5.0, le=900.0)
    m_mo: float | None = Field(default=None, gt=0.05, le=2.5)
    include_cost: bool = False
    production_qty: int = Field(default=100, ge=1, le=10000)
    # C4 cross-configuration optional inputs (HTTP-only; 0 bytes impact on LLM tool schemas)
    release_altitude_m: float | None = Field(default=None, ge=100.0, le=10000.0)
    rotor_diameter_m: float | None = Field(default=None, gt=0.5, le=50.0)
    rotor_solidity: float | None = Field(default=None, gt=0.005, le=0.35)
    rotor_tip_speed_m_s: float | None = Field(default=None, gt=50.0, le=300.0)
    equiv_flat_plate_area_m2: float | None = Field(default=None, gt=0.02, le=20.0)
    hybrid_power_ratio: float | None = Field(default=None, ge=0.0, le=0.95)
    hybrid_battery_mass_kg: float | None = Field(default=None, ge=0.0, le=5e5)
    fineness_ratio: float | None = Field(default=None, ge=4.0, le=22.0)
    afterburner_thrust_ratio: float | None = Field(default=None, ge=1.0, le=2.2)
    cd_wave_override: float | None = Field(default=None, ge=0.0, le=0.5)


class PerformanceActionInput(Strict):
    version: int = Field(ge=0)
    performance: PerformanceSpec
