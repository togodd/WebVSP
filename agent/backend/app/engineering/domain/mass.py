from typing import Literal
import numpy as np
from pydantic import Field, model_validator
from . import Strict, Positive, Nonnegative


class MassItem(Strict):
    id: str = Field(min_length=1, max_length=64)
    category: Literal["structure", "propulsion", "systems", "energy_battery", "energy_fuel", "payload", "crew"]
    mass_kg: Nonnegative
    cg_xyz_m: list[float] = Field(min_length=3, max_length=3)
    geom_id: str | None = None
    method: Literal["native_comp_mass", "beam_bending_first_order", "regression_prior", "user_fixed", "mission_closure"]
    source: str = Field(min_length=1, max_length=300)
    inertia_cg_kg_m2: list[list[float]] | None = None
    consumable: bool = False
    droppable: bool = False

    @model_validator(mode='after')
    def physical_item(self):
        if self.consumable and self.droppable:
            raise ValueError('A mass item cannot be both continuously consumed and discretely dropped')
        if self.inertia_cg_kg_m2 is not None: validate_inertia(self.inertia_cg_kg_m2)
        return self


def validate_inertia(value):
    matrix=np.asarray(value,dtype=float)
    if matrix.shape!=(3,3) or not np.isfinite(matrix).all() or not np.allclose(matrix,matrix.T,atol=1e-10):
        raise ValueError('Inertia requires a finite symmetric 3x3 tensor')
    eigen=np.linalg.eigvalsh(matrix)
    if eigen[0]<-1e-9 or eigen[-1]>sum(eigen[:-1])+1e-8:
        raise ValueError('Inertia must be positive semidefinite and obey principal-moment triangle inequalities')


class CGEnvelopePoint(Strict):
    case: Literal["empty", "mtow", "zero_fuel", "payload_dropped", "fwd_most", "aft_most"]
    mass_kg: Positive
    cg_xyz_m: list[float] = Field(min_length=3, max_length=3)
    inertia_body_kg_m2: list[list[float]] | None = None

    @model_validator(mode='after')
    def tensor(self):
        if self.inertia_body_kg_m2 is not None: validate_inertia(self.inertia_body_kg_m2)
        return self


class MassCgModel(Strict):
    """Common SI body frame: x forward, y right, z down, including native adapters."""
    snapshot_sha256: str | None = Field(default=None,pattern=r'^[0-9a-f]{64}$')
    items: list[MassItem] = Field(min_length=1)
    envelope: list[CGEnvelopePoint] = Field(default_factory=list)
    structural_penalty_applied: bool = False

    @model_validator(mode='after')
    def identities(self):
        if len({item.id for item in self.items})!=len(self.items): raise ValueError('Mass item IDs must be unique')
        if sum(item.mass_kg for item in self.items)<=0: raise ValueError('Model total mass must be positive')
        if len({p.case for p in self.envelope})!=len(self.envelope): raise ValueError('Envelope cases must be unique')
        return self
