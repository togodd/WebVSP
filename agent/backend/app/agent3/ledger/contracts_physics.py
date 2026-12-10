"""Typed contracts for Step 5 conceptual physics ledger actions (airfoil, loads_weight, dynamics)."""
from __future__ import annotations

from typing import Any, Literal

from pydantic import Field, model_validator

from app.engineering.taxonomy import (
    AirframeTopology,
    PropulsionArchitecture,
    SpeedRegime,
    VtolMode,
    is_wingless,
    normalize_taxonomy_fields,
)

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

    @model_validator(mode="before")
    @classmethod
    def normalize_alpha_aliases(cls, data: Any):
        if not isinstance(data, dict):
            return data
        out = dict(data)
        if "alpha_start" in out and "alpha_min_deg" not in out:
            out["alpha_min_deg"] = out.pop("alpha_start")
        if "alpha_end" in out and "alpha_max_deg" not in out:
            out["alpha_max_deg"] = out.pop("alpha_end")
        step = out.pop("alpha_step", None)
        if step is not None and "alpha_points" not in out:
            try:
                lo = float(out.get("alpha_min_deg", -6.0))
                hi = float(out.get("alpha_max_deg", 18.0))
                st = float(step)
                if st > 0 and hi > lo:
                    out["alpha_points"] = max(5, min(61, int(round((hi - lo) / st)) + 1))
            except (TypeError, ValueError):
                pass
        return out


class AirfoilActionInput(Strict):
    version: int | None = Field(default=None, ge=0)
    airfoil: AirfoilSpec


class LoadingStation(Strict):
    name: str = Field(min_length=1, max_length=60)
    mass_kg: float = Field(gt=0, le=1e6)
    xcg_m: float


class LoadsWeightSpec(Strict):
    aircraft_class: Literal["ga", "uav", "transport", "evtol", "glider", "helicopter", "supersonic", "hybrid"] = "ga"
    airframe_topology: AirframeTopology | None = None
    vtol_mode: VtolMode | None = None
    propulsion_architecture: PropulsionArchitecture | None = None
    speed_regime: SpeedRegime | None = None
    category: Literal["normal", "utility", "aerobatic", "transport", "uav"] = "normal"
    rotor_diameter_m: float | None = Field(default=None, gt=0.1, le=50.0)
    n_rotors: int | None = Field(default=None, ge=1, le=32)
    mtow_kg: float = Field(gt=0, le=1e6)
    sref_m2: float | None = Field(default=None, gt=0, le=2000)
    aspect_ratio: float | None = Field(default=None, gt=1, le=50)
    taper_ratio: float = Field(default=0.5, gt=0, le=1.5)
    t_c_ratio: float = Field(default=0.12, gt=0.02, le=0.35)
    sweep_c4_deg: float = Field(default=0.0, ge=-30, le=65)
    fuselage_length_m: float = Field(default=0.0, ge=0, le=150)
    fuselage_diameter_m: float = Field(default=0.0, ge=0, le=20)
    htail_area_m2: float | None = Field(default=None, ge=0, le=500)
    vtail_area_m2: float | None = Field(default=None, ge=0, le=500)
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
    component_overrides_kg: dict[
        Literal["wing", "fuselage", "htail", "vtail", "landing_gear", "propulsion", "systems_avionics"],
        float,
    ] | None = None
    run_class2: bool = True

    @model_validator(mode="before")
    @classmethod
    def reject_bool_overrides(cls, data: Any):
        if isinstance(data, dict):
            data = normalize_taxonomy_fields(data)
            raw = data.get("component_overrides_kg")
            if isinstance(raw, dict):
                for key, val in raw.items():
                    if isinstance(val, bool):
                        raise ValueError(f"component_overrides_kg[{key!r}] must be a number, not boolean")
        return data

    @model_validator(mode="after")
    def check_overrides(self):
        wingless = self.aircraft_class == "helicopter" or is_wingless(
            self.airframe_topology or "conventional",
            self.vtol_mode or "none_ctol",
        )
        if not wingless:
            if self.sref_m2 is None:
                raise ValueError("sref_m2 is required for winged configurations (omit only for helicopter/multicopter/rotary_wing)")
            if self.aspect_ratio is None:
                raise ValueError("aspect_ratio is required for winged configurations (omit only for helicopter/multicopter/rotary_wing)")
        if self.component_overrides_kg:
            for key, val in self.component_overrides_kg.items():
                if val < 0 or val > 1e6:
                    raise ValueError(f"component_overrides_kg[{key!r}] must be in [0, 1e6]")
        return self


class LoadsWeightActionInput(Strict):
    version: int | None = Field(default=None, ge=0)
    loads: LoadsWeightSpec


class HttpLoadsWeightSpec(LoadsWeightSpec):
    """HTTP-facing Class II loads/weight spec supporting C4 configurations without inflating LLM tool schema."""
    aircraft_class: Literal["ga", "uav", "transport", "evtol", "glider", "helicopter", "supersonic", "hybrid"] = "ga"
    rotor_diameter_m: float | None = Field(default=None, gt=0.1, le=50.0)
    n_rotors: int | None = Field(default=None, ge=1, le=32)


class HttpLoadsWeightActionInput(Strict):
    version: int | None = Field(default=None, ge=0)
    loads: HttpLoadsWeightSpec


SweepParamName = Literal[
    "aspect_ratio",
    "wing_loading_pa",
    "cd0",
    "oswald_e",
    "speed_m_s",
    "altitude_m",
    "battery_specific_energy_wh_kg",
    "empty_weight_fraction",
]


_SWEEP_PARAM_BOUNDS: dict[str, tuple[float, float]] = {
    "aspect_ratio": (1.01, 50.0),
    "wing_loading_pa": (10.0, 20000.0),
    "cd0": (0.002, 0.5),
    "oswald_e": (0.2, 1.2),
    "speed_m_s": (5.0, 900.0),
    "altitude_m": (-500.0, 25000.0),
    "battery_specific_energy_wh_kg": (40.0, 2000.0),
    "empty_weight_fraction": (0.1, 0.88),
}


class SweepSpec(Strict):
    """2D parameter sweep / carpet plot specification."""
    propulsion_type: Literal["electric", "fuel", "evtol", "hybrid", "unpowered"] = "electric"
    engine_type: Literal["piston", "turboprop", "jet"] | None = None
    x_param: SweepParamName = "aspect_ratio"
    y_param: SweepParamName = "wing_loading_pa"
    x_min: float
    x_max: float
    x_steps: int = Field(default=6, ge=3, le=11)
    y_min: float
    y_max: float
    y_steps: int = Field(default=6, ge=3, le=11)
    aspect_ratio: float = Field(default=9.0, gt=1.0, le=50.0)
    wing_loading_pa: float = Field(default=450.0, gt=10.0, le=20000.0)
    altitude_m: float = Field(default=1500.0, ge=-500.0, le=25000.0)
    speed_m_s: float = Field(default=45.0, gt=5.0, le=900.0)
    duration_s: float = Field(default=3600.0, gt=60.0, le=86400.0)
    payload_mass_kg: float = Field(default=25.0, gt=0.1, le=2e5)
    cd0: float = Field(default=0.025, gt=0.002, le=0.5)
    cd_wave: float = Field(default=0.0, ge=0.0, le=1.0)
    oswald_e: float = Field(default=0.80, gt=0.2, le=1.2)
    cl_max: float = Field(default=1.5, gt=0.3, le=6.0)
    thrust_weight_available: float = Field(default=0.30, gt=0.02, le=5.0)
    empty_weight_fraction: float = Field(default=0.50, gt=0.1, le=0.88)
    propulsive_efficiency: float = Field(default=0.80, gt=0.1, le=1.0)
    reserve_fraction: float = Field(default=0.15, ge=0.0, le=0.5)
    battery_specific_energy_wh_kg: float = Field(default=240.0, gt=40.0, le=2000.0)
    bsfc_kg_kw_hr: float | None = Field(default=None, gt=0.05, le=2.0)
    tsfc_kg_n_hr: float | None = Field(default=None, gt=0.01, le=2.0)
    hover_disk_loading_pa: float = Field(default=450.0, gt=50.0, le=5000.0)
    figure_of_merit: float = Field(default=0.72, gt=0.2, le=1.0)
    hover_duration_s: float = Field(default=120.0, ge=0.0, le=7200.0)
    hover_drivetrain_efficiency: float = Field(default=0.85, gt=0.2, le=1.0)
    hybrid_power_ratio: float = Field(default=0.25, ge=0.0, le=0.95)

    @model_validator(mode="after")
    def validate_axes(self):
        if self.x_param == self.y_param:
            raise ValueError("x_param and y_param must be different")
        if self.x_max <= self.x_min:
            raise ValueError("x_max must exceed x_min")
        if self.y_max <= self.y_min:
            raise ValueError("y_max must exceed y_min")
        for axis_name, param_name, lo_val, hi_val in (
            ("x", self.x_param, self.x_min, self.x_max),
            ("y", self.y_param, self.y_min, self.y_max),
        ):
            p_lo, p_hi = _SWEEP_PARAM_BOUNDS[param_name]
            if lo_val < p_lo or hi_val > p_hi:
                raise ValueError(
                    f"{axis_name} range [{lo_val}, {hi_val}] for {param_name} must lie within [{p_lo}, {p_hi}]"
                )
        return self


class ParameterSweepInput(SweepSpec):
    """Flat HTTP 2D parameter sweep / carpet plot payload."""
    version: int | None = Field(default=None, ge=0)


class SweepActionInput(Strict):
    """Nested LLM tool action wrapper keeping design_ledger wire schema compact."""
    version: int | None = Field(default=None, ge=0)
    sweep: SweepSpec


class DynamicsSpec(Strict):
    pitch_control_name: str | None = Field(default=None, max_length=80)
    max_deflection_deg: float = Field(default=25.0, gt=1, le=60)
    trim_speeds_m_s: list[float] | None = Field(default=None, min_length=1, max_length=16)


class DynamicsActionInput(Strict):
    version: int | None = Field(default=None, ge=0)
    dynamics: DynamicsSpec | None = None


class PerformanceSpec(Strict):
    aircraft_class: VehicleClass = "ga"
    propulsion_type: VehiclePropulsion = "electric"
    airframe_topology: AirframeTopology | None = None
    vtol_mode: VtolMode | None = None
    propulsion_architecture: PropulsionArchitecture | None = None
    speed_regime: SpeedRegime | None = None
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
    rotor_diameter_m: float | None = Field(default=None, gt=0.1, le=50.0)
    n_rotors: int | None = Field(default=None, ge=1, le=32)
    rotor_solidity: float | None = Field(default=None, gt=0.005, le=0.35)
    rotor_tip_speed_m_s: float | None = Field(default=None, gt=50.0, le=300.0)
    drivetrain_efficiency: float | None = Field(default=None, gt=0.3, le=1.0)
    blade_cd0: float | None = Field(default=None, gt=0.003, le=0.06)
    equiv_flat_plate_area_m2: float | None = Field(default=None, gt=0.01, le=20.0)
    hybrid_power_ratio: float | None = Field(default=None, ge=0.0, le=0.95)
    hybrid_battery_mass_kg: float | None = Field(default=None, ge=0.0, le=5e5)
    fineness_ratio: float | None = Field(default=None, ge=4.0, le=22.0)
    afterburner_thrust_ratio: float | None = Field(default=None, ge=1.0, le=2.2)
    cd_wave_override: float | None = Field(default=None, ge=0.0, le=0.5)
    # P1-C multi-regime optional inputs (eVTOL transition, V-BAT shroud/vanes, Jet-VTOL hover, Korn M_dd)
    hover_disk_loading_pa: float | None = Field(default=None, gt=20.0, le=5000.0)
    figure_of_merit: float | None = Field(default=None, gt=0.2, le=1.0)
    battery_energy_wh: float | None = Field(default=None, gt=0.0, le=1e8)
    shroud_area_ratio: float | None = Field(default=None, ge=0.8, le=1.8)
    lip_loss_factor: float | None = Field(default=None, ge=0.65, le=1.0)
    vane_area_m2: float | None = Field(default=None, gt=0.0, le=20.0)
    vane_moment_arm_m: float | None = Field(default=None, gt=0.05, le=30.0)
    crosswind_m_s: float | None = Field(default=None, ge=0.0, le=40.0)
    hover_suckdown_fraction: float | None = Field(default=None, ge=0.0, le=0.35)
    hgi_delta_t_k: float | None = Field(default=None, ge=0.0, le=120.0)
    hover_tsfc_kg_n_hr: float | None = Field(default=None, gt=0.005, le=5.0)
    t_c_ratio: float | None = Field(default=None, gt=0.02, le=0.35)
    sweep_c4_deg: float | None = Field(default=None, ge=-30.0, le=65.0)
    korn_kappa_a: float | None = Field(default=None, ge=0.84, le=0.96)

    @model_validator(mode="before")
    @classmethod
    def normalize_enums(cls, data: Any):
        return normalize_taxonomy_fields(data)


class PerformanceActionInput(Strict):
    version: int | None = Field(default=None, ge=0)
    performance: PerformanceSpec
