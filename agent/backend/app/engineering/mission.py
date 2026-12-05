"""SI point-mass mission integration and explicit mass/energy closure.

No aircraft-class coefficients: topology is context; aerodynamics, installed mass,
propulsion lapse and rotor figure of merit must be supplied with their provenance.
"""
from __future__ import annotations
import json
import math
from typing import Literal
import numpy as np
from pydantic import Field, model_validator
from .mission_types import Input, Positive, Nonnegative, Efficiency
from .priors import EmptyMassRegression, empty_mass
from .rotor import ideal_hover_power
from app.engineering.atmosphere import standard_atmosphere

G = 9.80665
class PropulsionModel(Input):
    kind: Literal['electric', 'propeller_fuel', 'jet_fuel']
    efficiency: Efficiency
    propeller_efficiency: Efficiency = 1
    rated_power_w: Positive | None = None
    rated_thrust_n: Positive | None = None
    density_lapse_exponent: Nonnegative
    mach_lapse_coefficient: Nonnegative
    bsfc_kg_kwh: Positive | None = None
    tsfc_kg_n_s: Positive | None = None
    source: str = Field(min_length=1, max_length=300)

    @model_validator(mode='after')
    def consumption(self):
        if self.kind == 'jet_fuel' and (self.tsfc_kg_n_s is None or self.rated_thrust_n is None):
            raise ValueError('Jet propulsion requires TSFC kg/(N s) and rated thrust')
        if self.kind != 'jet_fuel' and self.rated_power_w is None:
            raise ValueError('Electric/propeller propulsion requires rated shaft power')
        if self.kind == 'propeller_fuel' and self.bsfc_kg_kwh is None:
            raise ValueError('Fuel propeller requires BSFC kg/kWh')
        return self


class PolarPoint(Input):
    cl: float
    cd: Positive


class AeroEvidence(Input):
    sweep_ref: str = Field(min_length=1,max_length=160)
    parasite_ref: str | None = Field(default=None,min_length=1,max_length=160)
    wave_ref: str | None = Field(default=None,min_length=1,max_length=160)
    length_unit: Literal['m','ft']
    solver_density_unit: Literal['kg_m3','slug_ft3']
    method: Literal['vspaero_total','parasite_plus_wake_induced_plus_wave']
    decomposition_source: str = Field(min_length=1,max_length=500)


class Segment(Input):
    name: str = Field(min_length=1, max_length=100)
    mode: Literal['wing', 'hover', 'prescribed']
    duration_s: Positive
    altitude_m: float = Field(ge=-500, le=50000)
    propulsion_ref: str
    speed_mps: Nonnegative = 0
    climb_rate_mps: float = 0
    load_factor: Positive = 1
    wing_area_m2: Positive | None = None
    cd0: Nonnegative | None = None
    induced_k: Nonnegative | None = None
    additive_wave_cd: Nonnegative = 0
    polar: list[PolarPoint] | None = Field(default=None, min_length=2, max_length=100)
    aero_evidence: AeroEvidence | None = None
    disk_area_m2: Positive | None = None
    figure_of_merit: Efficiency | None = None
    shaft_power_w: Positive | None = None
    source: str = Field(min_length=1, max_length=300)

    @model_validator(mode='after')
    def mode_inputs(self):
        if self.mode == 'wing':
            if self.speed_mps <= 0 or self.wing_area_m2 is None:
                raise ValueError('Wing segments require TAS and area')
            if self.aero_evidence is not None and any(v is not None for v in (self.polar,self.cd0,self.induced_k)):
                raise ValueError('Use native evidence OR explicit aero inputs')
            if self.aero_evidence is None and self.polar is None and (self.cd0 is None or self.induced_k is None):
                raise ValueError('Supply a converged total polar OR explicit CD0 and induced k')
            if self.polar is not None and (self.cd0 is not None or self.induced_k is not None):
                raise ValueError('Do not add a second parasite/induced model to a total polar')
            if abs(self.climb_rate_mps) / self.speed_mps > .2:
                raise ValueError('Small-angle climb model requires |ROC/TAS| <= 0.2')
        elif self.mode == 'hover':
            if self.disk_area_m2 is None or self.figure_of_merit is None or self.speed_mps != 0 or self.climb_rate_mps != 0:
                raise ValueError('Hover requires disk area and figure of merit, zero translation/climb')
        elif self.shaft_power_w is None:
            raise ValueError('Prescribed transition/taxi segment requires explicit shaft power')
        return self


class MissionInput(Input):
    aircraft_class: str = Field(default='unspecified aircraft', min_length=1, max_length=100)
    initial_mtow_kg: Positive
    payload_kg: Nonnegative
    empty_mass_kg: Nonnegative | None = None
    empty_fraction: float | None = Field(default=None, gt=0, lt=1)
    empty_mass_prior: EmptyMassRegression | None = None
    propulsion: dict[str, PropulsionModel] = Field(min_length=1, max_length=8)
    segments: list[Segment] = Field(min_length=1, max_length=32)
    battery_specific_energy_wh_kg: Positive | None = None
    battery_usable_fraction: Efficiency = 1
    reserve_fraction: float = Field(default=0, ge=0, le=1)
    step_s: float = Field(default=5, ge=.1, le=30)
    closure_tolerance_kg: Positive = .001
    maximum_mtow_kg: Positive
    empty_mass_source: str = Field(min_length=1, max_length=300)

    @model_validator(mode='before')
    @classmethod
    def decode_json_objects(cls, value):
        # Some OpenAI-compatible tool callers serialize nested objects as JSON text.
        if isinstance(value, dict):
            value = dict(value)
            for key in ('propulsion', 'segments'):
                if isinstance(value.get(key), str):
                    try:
                        parsed = json.loads(value[key])
                    except json.JSONDecodeError as error:
                        raise ValueError(f'{key} must be a JSON object or array') from error
                    if not isinstance(parsed, (dict, list)):
                        raise ValueError(f'{key} must decode to an object or array')
                    value[key] = parsed
        return value

    @model_validator(mode='after')
    def consistent(self):
        if sum(v is not None for v in (self.empty_mass_kg,self.empty_fraction,self.empty_mass_prior))!=1:
            raise ValueError('Supply exactly one installed empty mass, fraction or sourced regression, excluding payload and energy')
        if self.initial_mtow_kg > self.maximum_mtow_kg:
            raise ValueError('Initial MTOW exceeds explicit design bound')
        for segment in self.segments:
            if segment.propulsion_ref not in self.propulsion:
                raise ValueError('Unknown propulsion reference')
            if segment.mode != 'wing' and self.propulsion[segment.propulsion_ref].kind == 'jet_fuel':
                raise ValueError('Jet hover/transition needs a dedicated force/power model')
        if any(p.kind == 'electric' for p in self.propulsion.values()) and self.battery_specific_energy_wh_kg is None:
            raise ValueError('Electric segments require explicit battery specific energy')
        if sum(math.ceil(s.duration_s / self.step_s) for s in self.segments) > 200000:
            raise ValueError('Mission time integration exceeds 200000 steps')
        return self


def _cd(segment: Segment, cl: float) -> float:
    if segment.aero_evidence is not None:
        raise ValueError('Native aerodynamic references must be resolved and verified before integration')
    if segment.polar is None:
        return segment.cd0 + segment.induced_k * cl ** 2 + segment.additive_wave_cd
    rows = segment.polar
    # Require a single strictly increasing lift branch; never extrapolate a
    # stall region or silently choose between multiple trim branches.
    cl_grid = np.asarray([point.cl for point in rows], dtype=float)
    cd_grid = np.asarray([point.cd for point in rows], dtype=float)
    if np.any(np.diff(cl_grid) <= 0):
        raise ValueError('Polar must be one strictly increasing converged CL branch')
    if not np.isfinite(cl) or cl < cl_grid[0] or cl > cl_grid[-1]:
        raise ValueError('Required CL is outside native polar coverage; expand the analysis')
    return float(np.interp(cl, cl_grid, cd_grid)) + segment.additive_wave_cd


def integrate_mission(a: MissionInput, mtow: float) -> dict:
    mass, energy, fuel, rows = mtow, 0., 0., []
    rho0 = standard_atmosphere(0)['density_kg_m3']
    for segment in a.segments:
        model = a.propulsion[segment.propulsion_ref]
        start_mass, consumed_wh, consumed_fuel, max_power, max_thrust, feasible = mass, 0., 0., 0., 0., True
        count = math.ceil(segment.duration_s/a.step_s)
        dt = segment.duration_s/count
        for i in range(count):
            altitude = segment.altitude_m + segment.climb_rate_mps*(i+.5)*dt
            if not -500 <= altitude <= 50000:
                raise ValueError('Segment altitude exits the supported atmosphere')
            atmosphere = standard_atmosphere(altitude)
            rho = atmosphere['density_kg_m3']
            mach = segment.speed_mps/atmosphere['sound_speed_mps']
            lapse = (rho/rho0)**model.density_lapse_exponent * max(0, 1-model.mach_lapse_coefficient*mach)
            if segment.mode == 'wing':
                q = .5*rho*segment.speed_mps**2
                cl = mass*G*segment.load_factor/(q*segment.wing_area_m2)
                thrust = q*segment.wing_area_m2*_cd(segment, cl) + mass*G*segment.climb_rate_mps/segment.speed_mps
                # No regeneration or negative fuel is inferred on descent.
                thrust = max(0.,thrust)
                shaft = thrust*segment.speed_mps/model.propeller_efficiency
            elif segment.mode == 'hover':
                thrust = mass*G
                shaft = ideal_hover_power(thrust, rho, segment.disk_area_m2) / segment.figure_of_merit
            else:
                thrust, shaft = 0.,segment.shaft_power_w
            max_power, max_thrust = max(max_power,shaft), max(max_thrust,thrust)
            if model.kind == 'jet_fuel':
                feasible &= thrust <= model.rated_thrust_n*lapse
                burned = thrust*model.tsfc_kg_n_s*dt
            else:
                feasible &= shaft <= model.rated_power_w*lapse
                burned = shaft/1000*model.bsfc_kg_kwh*dt/3600 if model.kind == 'propeller_fuel' else 0.
            electrical_wh = shaft/model.efficiency*dt/3600 if model.kind == 'electric' else 0.
            consumed_wh += electrical_wh; consumed_fuel += burned; mass -= burned
            if mass <= 0: raise ValueError('Mission fuel exceeds initial mass')
        energy += consumed_wh; fuel += consumed_fuel
        rows.append({'name': segment.name, 'mode': segment.mode, 'initial_mass_kg': start_mass, 'final_mass_kg': mass,
            'electrical_energy_wh': consumed_wh, 'fuel_kg': consumed_fuel, 'maximum_shaft_power_w': max_power,
            'maximum_thrust_n': max_thrust, 'propulsion_feasible': bool(feasible), 'steps': count, 'source': segment.source})
    battery = energy*(1+a.reserve_fraction)/(a.battery_specific_energy_wh_kg*a.battery_usable_fraction) if energy else 0.
    reserve_fuel = fuel*a.reserve_fraction
    empty = empty_mass(a.empty_mass_prior,mtow) if a.empty_mass_prior is not None else a.empty_mass_kg if a.empty_mass_kg is not None else mtow*a.empty_fraction
    required_mass = empty+a.payload_kg+battery+fuel+reserve_fuel
    return {'segments': rows, 'energy_wh': energy, 'fuel_burn_kg': fuel, 'reserve_fuel_kg': reserve_fuel, 'battery_mass_kg': battery,
        'empty_mass_kg': empty, 'required_mtow_kg': required_mass, 'closure_error_kg': required_mass-mtow,
        'propulsion_feasible': all(row['propulsion_feasible'] for row in rows)}


def close_mission(a: MissionInput) -> dict:
    # Damped fixed point: preserves the per-iteration mtow/residual audit trail
    # and the maximum_mtow guard; the residual is non-smooth and its root can
    # lie below the initial MTOW, so a fixed brentq bracket is not robust.
    mtow, history, result = a.initial_mtow_kg, [], None
    for iteration in range(100):
        result = integrate_mission(a,mtow)
        history.append({'iteration': iteration, 'mtow_kg': mtow, 'residual_kg': result['closure_error_kg']})
        if abs(result['closure_error_kg']) <= a.closure_tolerance_kg:
            break
        proposed = mtow + .5*result['closure_error_kg']
        if not 0 < proposed <= a.maximum_mtow_kg: break
        mtow = proposed
    converged = abs(result['closure_error_kg']) <= a.closure_tolerance_kg
    return {'method': 'multi_segment_point_mass_v1', 'aircraft_class': a.aircraft_class, 'mtow_kg': mtow,
        'converged': converged, 'status': 'closed' if converged and result['propulsion_feasible'] else 'infeasible_or_unclosed',
        **result, 'iterations': history, 'inputs': a.model_dump(),
        'limitations': ['User-sourced empty mass/lapse/aerodynamics; no hidden class priors or structural certification.',
            'Quasi-steady point-mass integration; hover momentum theory; transition energy must be prescribed explicitly.',
            'Reserve is extra energy/fuel fraction; thermal, battery rate, interference and detailed takeoff are unmodelled.']}
