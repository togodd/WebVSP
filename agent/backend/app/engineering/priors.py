"""Explicit, sourced empirical priors. No class-name selection or hidden values.

Literature tables differ in mass definition, configuration and units. Require
coefficients and calibration domain from the cited edition/page instead of
shipping an unverified table transcription as engineering truth.
"""
from __future__ import annotations
from typing import Literal
from pydantic import Field, model_validator
from .mission_types import Input, Positive


class EmptyMassRegression(Input):
    prior_id: str = Field(min_length=1,max_length=120)
    source_title: str = Field(min_length=1,max_length=300)
    source_locator: str = Field(min_length=1,max_length=300)
    configuration: str = Field(min_length=1,max_length=200)
    mass_definition: Literal['installed_empty_excluding_payload_fuel_battery']
    weight_unit: Literal['kg','lbm']
    coefficient_a: Positive
    exponent_c: float = Field(ge=-1,le=1)
    calibration_min_kg: Positive
    calibration_max_kg: Positive
    correction_factor: float = Field(default=1,gt=0,le=2)
    relative_uncertainty: float = Field(ge=0,lt=1)
    applicability_note: str = Field(min_length=1,max_length=500)

    @model_validator(mode='after')
    def domain(self):
        if self.calibration_min_kg>=self.calibration_max_kg:raise ValueError('Prior calibration mass domain must be ordered')
        return self


def empty_mass(prior: EmptyMassRegression, mtow_kg: float) -> float:
    if not prior.calibration_min_kg<=mtow_kg<=prior.calibration_max_kg:
        raise ValueError('MTOW is outside the cited empty-mass prior calibration domain')
    native=mtow_kg if prior.weight_unit=='kg' else mtow_kg/.45359237
    fraction=prior.correction_factor*prior.coefficient_a*native**prior.exponent_c
    if not 0<fraction<1:raise ValueError('Empirical prior predicts a nonphysical empty mass fraction')
    return mtow_kg*fraction


PRIOR_METHODS = [
    {'id':'sourced_empty_power_law','equation':'We/W0 = correction * A * W0**C',
     'required_source':'Exact edition/page, mass definition, coefficient units and calibration domain supplied explicitly.',
     'defaults':None,'uncertainty':'Must be declared. Re-run MTOW closure at optimistic/pessimistic corrections.',
     'limitations':'No automatic extrapolation to electric, hybrid, BWB, eVTOL or new materials.'},
    {'id':'native_parasite_buildup','source':'OpenVSP 3.55.0 ParasiteDragMgr.cpp',
     'required_source':'Native chosen laminar/turbulent skin-friction and component form-factor equations are returned in the native receipt.',
     'defaults':None,'limitations':'Empirical equivalent flat-plate build-up; no transonic drag-rise or separation certification.'},
]
