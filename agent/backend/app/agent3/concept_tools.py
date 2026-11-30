"""Validated deterministic concept tools; no Python execution or live mutations."""
from __future__ import annotations

from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

from app.agent3.models import ToolResult, ToolSpec
from app.engineering.conceptual import constraints, mass_energy, stability

Positive = Annotated[float, Field(gt=0, allow_inf_nan=False)]
Nonnegative = Annotated[float, Field(ge=0, allow_inf_nan=False)]
Efficiency = Annotated[float, Field(gt=0, le=1, allow_inf_nan=False)]


class Input(BaseModel):
    model_config = ConfigDict(strict=True, extra='forbid', allow_inf_nan=False)


class ConstraintPoint(Input):
    name: str = Field(min_length=1,max_length=80)
    altitude_m: float = Field(ge=-500,le=20000)
    weight_fraction: float = Field(default=1.0, gt=0, le=1)
    cruise_speed_mps: Positive | None = None
    available_thrust_weight: Positive | None = None
    available_power_weight_w_n: Positive | None = None

    @model_validator(mode='before')
    @classmethod
    def speed_alias(cls, value):
        # Older prompts and the legacy constraint_analysis route used `speed_mps`.
        if isinstance(value, dict) and 'speed_mps' in value and 'cruise_speed_mps' not in value:
            value = {**value, 'cruise_speed_mps': value['speed_mps']}
            value.pop('speed_mps')
        return value


class TransitionPoint(Input):
    speed_mps: Positive
    wing_lift_fraction: float = Field(ge=0,le=1)


class RotorConstraint(Input):
    altitude_m: float = Field(ge=-500,le=20000)
    weight_fraction: float = Field(gt=0,le=1)
    disk_area_m2: Positive
    rotor_count: int = Field(ge=2,le=100)
    figure_of_merit: Efficiency
    available_shaft_power_w: Positive
    oei_power_factor: float = Field(ge=0,le=3)
    wing_area_m2: Positive
    transition_points: list[TransitionPoint] = Field(default_factory=list,max_length=40)
    source: str = Field(min_length=1,max_length=1000)


class ConstraintInput(Input):
    operating_points: list[ConstraintPoint] | None = Field(default=None,min_length=1,max_length=16)
    rotor: RotorConstraint | None = None
    mass_kg: Positive | None = None
    altitude_m: float = Field(default=0.0, ge=-500, le=20000)
    cruise_speed_mps: Positive
    stall_speed_mps: Positive
    cl_max: Positive
    cd0: Positive
    aspect_ratio: Positive
    oswald_efficiency: Efficiency
    propulsion: Literal['propeller','jet'] = 'propeller'
    propeller_efficiency: Efficiency = .8
    wing_loadings_n_m2: list[Positive] | None = Field(default=None,min_length=1,max_length=80)
    climb_rate_mps: Nonnegative | None = None
    climb_speed_mps: Positive | None = None
    turn_load_factor: float | None = Field(default=None,ge=1,le=10)
    turn_speed_mps: Positive | None = None
    takeoff_distance_m: Positive | None = None
    takeoff_cl: Positive | None = None
    liftoff_speed_factor: float = Field(default=1.2,ge=1,le=2)
    takeoff_average_speed_fraction: float = Field(default=.7,gt=0,lt=1)
    rolling_friction: float = Field(default=.04,ge=0,le=.5)
    available_thrust_weight: Positive | None = None
    available_power_weight_w_n: Positive | None = None

    @model_validator(mode='before')
    @classmethod
    def normalize_wing_area_alias(cls, value):
        if isinstance(value, dict) and 'wing_area' in value:
            value = dict(value)
            wing_area = value.pop('wing_area')
            rotor = value.get('rotor')
            if isinstance(rotor, dict):
                rotor = dict(rotor)
                rotor.setdefault('wing_area_m2', wing_area)
                value['rotor'] = rotor
        return value

    @model_validator(mode='after')
    def climb_approximation(self):
        if self.operating_points and len({point.name for point in self.operating_points}) != len(self.operating_points):
            raise ValueError('Operating point names must be unique')
        if self.propulsion=='jet' and self.available_power_weight_w_n is not None:
            raise ValueError('Jet constraints require available_thrust_weight; shaft power is a propeller quantity')
        if self.climb_rate_mps is not None and self.climb_rate_mps/(self.climb_speed_mps or self.cruise_speed_mps)>.2:
            raise ValueError('Small-angle climb approximation requires climb_rate/speed <= 0.2')
        if self.takeoff_cl is not None and self.takeoff_cl>self.cl_max:
            raise ValueError('takeoff_cl cannot exceed cl_max')
        return self


class GeneralSizingInput(Input):
    method: Literal['electric_energy','propeller_bsfc','jet_tsfc']
    aircraft_class: str = Field(min_length=1,max_length=100,description='Context only, e.g. UAV, GA, HALE, turboprop, transport; never selects hidden coefficients.')
    mtow_kg: Positive
    payload_kg: Nonnegative
    wing_area_m2: Positive
    aspect_ratio: Positive
    cd0: Positive
    oswald_efficiency: Efficiency
    altitude_m: float = Field(ge=-500,le=20000)
    cruise_speed_mps: Positive
    endurance_h: Positive | None = None
    range_km: Positive | None = None
    empty_mass_fraction: float | None = Field(default=None,gt=0,lt=1)
    empty_mass_kg: Positive | None = None
    additional_systems_kg: Nonnegative = 0
    reserve_fraction: float = Field(default=.2,ge=0,le=2)
    propeller_efficiency: Efficiency = .8
    electrical_efficiency: Efficiency = .9
    battery_specific_energy_wh_kg: Positive | None = None
    battery_usable_fraction: Efficiency = .85
    bsfc_kg_kwh: Positive | None = None
    tsfc_kg_n_s: Positive | None = None

    @model_validator(mode='after')
    def explicit_method(self):
        if (self.empty_mass_fraction is None)==(self.empty_mass_kg is None):
            raise ValueError('Give exactly one of empty_mass_fraction or empty_mass_kg, including installed propulsion, excluding energy and additional_systems')
        if self.endurance_h is None and self.range_km is None:raise ValueError('Specify endurance_h or range_km')
        required={'electric_energy':'battery_specific_energy_wh_kg','propeller_bsfc':'bsfc_kg_kwh','jet_tsfc':'tsfc_kg_n_s'}[self.method]
        if getattr(self,required) is None:raise ValueError(f'{self.method} requires {required}')
        return self


class StabilityInput(Input):
    run_id: str | None = Field(default=None,min_length=1,max_length=160)
    cl_alpha: float | None = None
    cm_alpha: float | None = None
    cl0: float | None = None
    cm0: float | None = None
    derivative_unit: Literal['per_rad','per_deg'] = 'per_rad'
    derivative_source: str | None = Field(default=None,min_length=1,max_length=500)
    x_cg: float | None = None
    reference_chord: Positive | None = None
    length_unit: Literal['m','ft','native']
    x_axis: Literal['aft_positive','forward_positive']
    target_cl: float | None = None

    @model_validator(mode='after')
    def identifiable(self):
        if self.run_id:
            if any(v is not None for v in (self.cl_alpha,self.cm_alpha,self.cl0,self.cm0,self.derivative_source)):
                raise ValueError('Use a validated run OR explicit derivatives, not both')
        elif any(v is None for v in (self.cl_alpha,self.cm_alpha,self.cl0,self.cm0,self.x_cg,self.reference_chord,self.derivative_source)):
            raise ValueError('Explicit derivatives require CLalpha, Cmalpha, CL0, Cm0, x_cg, reference_chord and derivative_source')
        return self


def register_concept_tools(registry, runtime, project_id):
    from app.agent3.atmosphere import standard_atmosphere
    from app.engineering.mission import MissionInput

    def mission_handler(a):
        from app.agent3.design.tools import DesignTools
        from app.agent3.design.multidisciplinary import mission
        return mission(DesignTools(registry,runtime,project_id),a)

    def stability_handler(a):
        if not a.run_id:return stability(a)
        from app.agent3.engineering.tools import EngineeringTools
        from app.agent3.engineering.contracts import _case, sweep_quality, ScopeError
        engineering=EngineeringTools(registry,runtime,project_id)
        task=engineering.sweep_task(a.run_id)
        artifact,record=engineering.exact_result(task)
        if not record or not engineering.isolated_record(task,record) or not engineering.effective_config_verified(record):
            raise ScopeError('UNVERIFIED_REFERENCE','Need a completed, hash-bound isolated run with verified effective references.','Run a matched converged sweep.')
        cases=[_case(c) for c in record['cases']]
        if sweep_quality(cases,snapshot_bound=True)['grade']!='verified':
            raise ValueError('All cases must be converged and physically usable for a stability fit')
        ref=record['reference']
        if a.length_unit!='native':raise ValueError('Native run references have unknown physical length units; use length_unit=native')
        if a.x_axis!='aft_positive':raise ValueError('OpenVSP run x axis is aft-positive')
        if a.reference_chord is not None and abs(a.reference_chord-ref['cref'])>1e-7*max(1,abs(ref['cref'])):
            raise ValueError('reference_chord differs from the native run')
        if a.x_cg is not None and abs(a.x_cg-ref['xcg'])>1e-7*max(1,abs(ref['cref'])):
            raise ValueError('x_cg differs from the native moment reference; reanalyse at the new CG')
        a=a.model_copy(update={'x_cg':ref['xcg'],'reference_chord':ref['cref']})
        if len(cases)<2 or any(not all(isinstance(c.get(k),(float,int)) for k in ('alpha','cl','cmy')) for c in cases):
            raise ValueError('Need at least two finite CL and Cm alpha samples')
        return stability(a,cases,{'run_id':task.id,'artifact_ref':artifact.id,'snapshot_sha256':record['inputs']['snapshot_sha256'],'reference':ref})

    from app.engineering.priors import PRIOR_METHODS
    definitions=[
        ('engineering_prior_catalog',Input,lambda _: {'method':'explicit_engineering_priors','priors':PRIOR_METHODS},
         'List explicit empirical method contracts and provenance requirements. No unverified literature table values or aircraft-class defaults. Empty-mass regression coefficients, calibration mass range, definition, units, uncertainty and exact source must be supplied explicitly and remain overridable.'),
        ('vsp_mission',MissionInput,mission_handler,
         'Integrate explicit wing/hover/prescribed-transition mission segments in SI and iterate MTOW closure. Requires installed empty mass/source, propulsion lapse/efficiency/consumption and aero or rotor assumptions. Preserves fuel mass decay, battery reserve and power/thrust feasibility. Rejects polar extrapolation; configuration names select no hidden priors.'),
        ('constraint_analysis',ConstraintInput,lambda a:constraints(a,standard_atmosphere(a.altitude_m)['density_kg_m3']),
         'Screen fixed-wing stall/cruise/climb/turn/takeoff constraints in SI with explicit CLmax/polar/AR assumptions. Returns sampled W/S, T/W, shaft P/W, binding constraints and minimum area. No geometry, no performance certification; propulsion available must be at constraint altitude/speed.'),
        ('sizing_estimate_general',GeneralSizingInput,lambda a:mass_energy(a,standard_atmosphere(a.altitude_m)['density_kg_m3']),
         'Check general fixed-wing mass/mission energy closure: electric pack energy, propeller BSFC kg/kWh, or jet TSFC kg/(N s). User supplies empty mass/fraction and aero assumptions; aircraft_class adds no hidden priors. Returns full budget/provenance, not achieved endurance or certified mass. Legacy sizing_estimate remains compatible.'),
        ('stability_trim',StabilityInput,stability_handler,
         'Compute longitudinal static margin, neutral point and zero-moment trim from explicit sourced derivatives OR a completed verified isolated run_id. Requires CG/chord/units/axis; rejects unconverged or mismatched run references. Static linear fit does not prove controlled trim, lateral or dynamic stability.'),
    ]
    for name,schema,handler,description in definitions:
        def execute(raw, schema=schema, handler=handler):
            from app.agent3.engineering.contracts import ScopeError, _failure
            try:
                data=handler(schema.model_validate(raw))
                return ToolResult(call_id='',ok=True,summary=data.get('method','Concept calculation'),data=data)
            except ScopeError as error:
                return _failure(error)
            except (ValueError,ValidationError) as error:
                return ToolResult(call_id='',ok=False,summary='Invalid concept inputs',error=str(error)[:800],data={'code':'INVALID_CONCEPT_INPUT'})
        registry.register(ToolSpec(name=name,family='engineering',description=description,effect='read',approval='auto',parameters=schema.model_json_schema()),execute)
