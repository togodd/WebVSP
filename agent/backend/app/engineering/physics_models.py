"""Exact contracts queried on demand; no expansion of the small provider schema."""
from typing import Literal
from pydantic import Field, model_validator

from .domain import Strict, Positive, Nonnegative, Efficiency
from .domain.mass import MassCgModel
from .domain.propulsion import PropulsionNetwork
from .domain.mission import MissionSpec
from .mission import AeroEvidence, PolarPoint
from .prior_adoption import PriorBinding, ExplicitAssumption


class Context(Strict):
    source: str = Field(min_length=1,max_length=500)
    snapshot_sha256: str | None = Field(default=None,pattern=r'^[0-9a-f]{64}$')


class DuctedFanInput(Context):
    thrust_n: Positive
    density_kg_m3: Positive
    disk_area_m2: Positive
    sigma_duct: Positive
    figure_of_merit: Efficiency
    tip_clearance_ratio: Nonnegative
    clearance_loss_per_ratio: Nonnegative

    @model_validator(mode='after')
    def gap(self):
        if self.tip_clearance_ratio>=.5 or self.clearance_loss_per_ratio*self.tip_clearance_ratio>=1:
            raise ValueError('Explicit clearance efficiency must remain in (0,1]')
        return self


class VortexCalibration(Strict):
    source: str = Field(min_length=1, max_length=500)
    alpha_deg: list[float] = Field(min_length=2, max_length=2)
    mach: list[Nonnegative] = Field(min_length=2, max_length=2)
    speed_m_s: list[Nonnegative] = Field(min_length=2, max_length=2)

    @model_validator(mode='after')
    def domains(self):
        if any(values[0] > values[1] for values in (self.alpha_deg, self.mach, self.speed_m_s)):
            raise ValueError('Empty coefficient calibration domain')
        return self


class VortexLiftInput(Context):
    mach: Nonnegative = 0.
    alpha_deg: float = Field(ge=-35,le=35)
    sweep_deg: float = Field(ge=45,lt=90)
    k_p: Nonnegative
    k_v: Nonnegative
    max_valid_alpha_deg: Positive = Field(le=35)
    coefficient_source: str | None = Field(default=None, min_length=1, max_length=500)
    speed_m_s: Positive | None = None
    calibration: VortexCalibration | None = None


class StructuralPenalty(Strict):
    root_bending_moment_nm: Nonnegative
    aspect_ratio: Positive
    load_factor: Positive
    reference_ar: Positive
    ar_exponent: Nonnegative
    kg_per_nm: Nonnegative
    cg_xyz_m: list[float] = Field(min_length=3,max_length=3)
    source: str = Field(min_length=1)


class MassCgInput(Context):
    model: MassCgModel
    penalty: StructuralPenalty | None = None
    native_mass_ref: str | None = None


class Effector(Strict):
    id: str = Field(min_length=1)
    kind: Literal['aero_surface','differential_thrust','thrust_vector','tilt_angle']
    column: list[float] = Field(min_length=6,max_length=6)
    max_abs_command: Positive
    unit: Literal['deg','rad','frac']
    lower_bound: float | None = None
    drag_cost_n_per_command2: Nonnegative = 0.
    power_cost_w_per_command2: Nonnegative = 0.

    @model_validator(mode='after')
    def lower(self):
        if self.lower_bound is not None and not -self.max_abs_command<=self.lower_bound<self.max_abs_command:
            raise ValueError('Lower command bound must lie in [-max_abs_command, max_abs_command)')
        return self


class ControlAllocationInput(Context):
    effectors: list[Effector] = Field(min_length=1,max_length=32)
    demand: list[float] = Field(min_length=6,max_length=6)
    axis_weights: list[Positive] = Field(min_length=6,max_length=6)
    residual_tolerance: Positive = 1e-7
    require_trim: bool = True
    static_margin: float | None = None
    stability_mode: Literal['natural','rss'] = 'natural'
    open_loop_growth_rate_s_inv: Positive | None = None

    @model_validator(mode='after')
    def ids(self):
        if len({e.id for e in self.effectors})!=len(self.effectors): raise ValueError('Effector IDs must be unique')
        if self.stability_mode=='rss' and self.open_loop_growth_rate_s_inv is None:
            raise ValueError('RSS disclosure requires an explicit open-loop unstable growth rate')
        return self


class NetworkInput(Context):
    network: PropulsionNetwork
    demands: dict[str, Nonnegative]
    power_split: dict[str, Positive] = Field(default_factory=dict)
    altitude_m: float = Field(default=0.,ge=-500,le=50000)
    mach: Nonnegative = 0.
    duration_s: Positive = 1.
    failure_case_id: str | None = None
    afterburner: bool = False
    use_peak_power: bool = False


class SegmentPhysics(Strict):
    source: str = Field(min_length=1,max_length=500)
    wing_area_m2: Positive | None = None
    cd0: Nonnegative | None = None
    induced_k: Nonnegative | None = None
    polar: list[PolarPoint] | None = Field(default=None,min_length=2,max_length=100)
    aero_evidence: AeroEvidence | None = None
    prescribed_shaft_power_w: Nonnegative | None = None
    propeller_efficiency: Efficiency = 1.
    clearance_loss_per_ratio: Nonnegative = 0.


class NetworkMissionInput(Context):
    prior_bindings: list[PriorBinding] = Field(default_factory=list, max_length=16)
    assumptions: list[ExplicitAssumption] = Field(default_factory=list, max_length=100)
    mission: MissionSpec
    network: PropulsionNetwork
    segment_models: dict[str, SegmentPhysics]
    stage: Literal['screening','native'] = 'screening'
    initial_mtow_kg: Positive
    empty_mass_kg: Nonnegative
    empty_mass_source: str = Field(min_length=1,max_length=500)
    initial_energy_masses_kg: dict[str, Positive] = Field(default_factory=dict)
    maximum_mtow_kg: Positive
    step_s: float = Field(default=1.,ge=.05,le=30)
    closure_tolerance_kg: Positive = .00001
    maximum_iterations: int = Field(default=100,ge=1,le=200)

    @model_validator(mode='after')
    def references(self):
        if set(self.segment_models)!={s.id for s in self.mission.segments}: raise ValueError('One physics model per mission segment is required')
        source_ids={s.id for s in self.network.sources}
        failure_ids={f.id for f in self.network.failure_cases}
        if self.initial_energy_masses_kg.keys()-source_ids: raise ValueError('Unknown energy sizing source')
        for segment in self.mission.segments:
            if segment.power_split.keys()-source_ids: raise ValueError('power_split references unknown source')
            if segment.failure_case_id and segment.failure_case_id not in failure_ids: raise ValueError('Unknown failure case')
        if self.initial_mtow_kg>self.maximum_mtow_kg: raise ValueError('Initial MTOW exceeds design bound')
        return self
