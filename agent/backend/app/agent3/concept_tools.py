"""Validated deterministic concept tools; no Python execution or live mutations."""
from __future__ import annotations

from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

from app.agent3.models import ToolResult, ToolSpec
from app.engineering.conceptual import constraints

Positive = Annotated[float, Field(gt=0, allow_inf_nan=False)]
Nonnegative = Annotated[float, Field(ge=0, allow_inf_nan=False)]
Efficiency = Annotated[float, Field(gt=0, le=1, allow_inf_nan=False)]


class Input(BaseModel):
    model_config = ConfigDict(strict=True, extra='forbid', allow_inf_nan=False)


class ConstraintPoint(Input):
    name: str = Field(min_length=1,max_length=80)
    altitude_m: float = Field(ge=-500,le=50000)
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
    altitude_m: float = Field(ge=-500,le=50000)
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
    altitude_m: float = Field(default=0.0, ge=-500, le=50000)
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






def register_concept_tools(registry, runtime, project_id):
    from app.agent3.atmosphere import standard_atmosphere
    from app.engineering.mission import MissionInput

    def mission_handler(a):
        from app.agent3.design.tools import DesignTools
        from app.agent3.design.multidisciplinary import mission
        return mission(DesignTools(registry,runtime,project_id),a)


    from app.engineering.priors import PRIOR_METHODS
    from app.agent3.design.physics_tool import PhysicsInput, execute as physics_execute
    def physics_handler(args):
        from app.agent3.design.tools import DesignTools
        return physics_execute(DesignTools(registry,runtime,project_id),args)

    definitions=[
        ('physics_compute',PhysicsInput,physics_handler,
         'Generic SI physics(method, parameters); query method=contract for typed fields. Sourced screening is separate from native evidence closure.'),
        ('engineering_prior_catalog',Input,lambda _: {'method':'explicit_engineering_priors','priors':PRIOR_METHODS},
         'List explicit empirical method contracts and provenance requirements. No unverified literature table values or aircraft-class defaults. Empty-mass regression coefficients, calibration mass range, definition, units, uncertainty and exact source must be supplied explicitly and remain overridable.'),
        ('vsp_mission',MissionInput,mission_handler,
         'Integrate explicit wing/hover/prescribed-transition mission segments in SI and iterate MTOW closure. Requires installed empty mass/source, propulsion lapse/efficiency/consumption and aero or rotor assumptions. Preserves fuel mass decay, battery reserve and power/thrust feasibility. Rejects polar extrapolation; configuration names select no hidden priors.'),
        ('constraint_analysis',ConstraintInput,lambda a:constraints(a,standard_atmosphere(a.altitude_m)['density_kg_m3']),
         'Screen fixed-wing stall/cruise/climb/turn/takeoff constraints in SI with explicit CLmax/polar/AR assumptions. Returns sampled W/S, T/W, shaft P/W, binding constraints and minimum area. No geometry, no performance certification; propulsion available must be at constraint altitude/speed.'),
    ]
    for name,schema,handler,description in definitions:
        def execute(raw, schema=schema, handler=handler):
            from app.agent3.engineering.contracts import ScopeError, _failure
            try:
                data=handler(schema.model_validate(raw))
                return ToolResult(call_id='',ok=True,summary=data.get('method','Concept calculation'),data=data)
            except ScopeError as error:
                return _failure(error)
            except ValidationError as error:
                issues = [{'parameter_path': '.'.join(map(str, item['loc'])), 'code': item['type'],
                           'reason': item['msg']} for item in error.errors(include_input=False, include_url=False)[:8]]
                return ToolResult(call_id='',ok=False,summary='Invalid concept inputs',error=str(error)[:800],
                                  data={'code':'INVALID_CONCEPT_INPUT','validation_status':'unverified',
                                        'integration_performed':False,'issues':issues,
                                        'next_action':'Query the physics contract field and correct the indicated parameter paths.'})
            except ValueError as error:
                return ToolResult(call_id='',ok=False,summary='Invalid concept inputs',error=str(error)[:800],data={'code':getattr(error,'code','INVALID_CONCEPT_INPUT'),**getattr(error,'report',{})})
        registry.register(ToolSpec(name=name,family='engineering',description=description,effect='artifact' if name=='physics_compute' else 'read',approval='auto',parameters=schema.model_json_schema()),execute,validator=schema.model_validate)
