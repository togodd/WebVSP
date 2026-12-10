"""Project-owned native CompGeom/MassProps receipts from a disposable Worker."""
from __future__ import annotations

from typing import Literal

from pydantic import Field, model_validator

from .common import Identifier, Number, Strict


class CompMassOptions(Strict):
    length_unit: Literal['m','ft','native']
    mass_mode: Literal['stored','effective_solid'] | None = None
    stored_mass_unit: Literal['kg','lbm','slug'] | None = None
    reference_area: Number | None = Field(default=None,gt=0,description='Explicit native squared length units for Swet/Sref.')
    densities_kg_m3: dict[Identifier,Number] | None = Field(default=None,max_length=64,description='Effective SOLID density by every nonblank geometry_id; compute no mass if omitted. Stored point/shell masses are excluded. No physical material defaults.')
    geom_set: int | None = Field(default=None, ge=0, le=999)
    mass_set: int | None = Field(default=None, ge=0, le=999)
    half_mesh: bool = False
    slice_dir: Literal[0, 1, 2] = 0
    slices: int = Field(default=40,ge=10,le=200)

    @model_validator(mode='after')
    def density_units(self):
        if self.half_mesh and (self.mass_mode is not None or self.densities_kg_m3 is not None):
            raise ValueError('Half-mesh CompGeom cannot be combined with full-set MassProps; run separately')
        if self.mass_mode == 'stored' and (self.densities_kg_m3 is not None or self.length_unit == 'native' or self.stored_mass_unit is None):
            raise ValueError('Stored mass needs explicit m/ft and native kg/lbm units without density overrides')
        if self.mass_mode == 'effective_solid' and self.densities_kg_m3 is None:
            raise ValueError('Effective solid mass requires explicit densities')
        if self.densities_kg_m3 is not None:
            if self.length_unit=='native' or not self.densities_kg_m3 or any(not 0<v<=1e7 for v in self.densities_kg_m3.values()):
                raise ValueError('Mass requires m/ft and explicit positive kg/m³ densities for all nonblank geometries')
        return self
