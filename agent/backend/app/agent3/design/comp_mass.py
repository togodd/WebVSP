"""Project-owned native CompGeom/MassProps receipts from a disposable Worker."""
from __future__ import annotations

from typing import Literal

from pydantic import Field, model_validator

from app.agent3.engineering.contracts import Identifier, Number, Strict, _result


class CompMassOptions(Strict):
    length_unit: Literal['m','ft','native']
    mass_mode: Literal['stored','effective_solid'] | None = None
    stored_mass_unit: Literal['kg','lbm'] | None = None
    reference_area: Number | None = Field(default=None,gt=0,description='Explicit native squared length units for Swet/Sref.')
    densities_kg_m3: dict[Identifier,Number] | None = Field(default=None,max_length=64,description='Effective SOLID density by every nonblank geometry_id; compute no mass if omitted. Stored point/shell masses are excluded. No physical material defaults.')
    geom_set: int = Field(default=0, ge=0, le=999)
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


class CompMassInput(CompMassOptions):
    candidate_ref: Identifier = Field(description='Frozen base_ref or candidate_ref belonging to this project.')


class Component(Strict):
    name: str
    wet_area: Number = Field(ge=0)
    theoretical_area: Number = Field(ge=0)
    wet_volume: Number = Field(ge=0)
    theoretical_volume: Number = Field(ge=0)


class Totals(Strict):
    wet_area: Number = Field(gt=0)
    theoretical_area: Number = Field(ge=0)
    wet_volume: Number = Field(ge=0)
    theoretical_volume: Number = Field(ge=0)


class MassProperties(Strict):
    mass_kg: Number = Field(gt=0)
    cg: list[Number] = Field(min_length=3,max_length=3)
    inertia_kg_length2: dict[str,Number]
    component_masses_kg: list[Number]
    approximation: str


class CompMassReceipt(Strict):
    snapshot_sha256: str = Field(pattern=r'^[a-f0-9]{64}$')
    length_unit: Literal['m','ft','native']
    components: list[Component] = Field(min_length=1,max_length=512)
    totals: Totals
    mass_properties: MassProperties | None
    density_assumptions: dict[str,Number]
    wetted_reference_ratio: Number | None
    warnings: list[str]


def calculate(owner, args: CompMassInput):
    from app.agent3.design.validation import _invalid_host

    item=owner.project_snapshot(args.candidate_ref)
    options=args.model_dump(exclude={'candidate_ref'},exclude_none=True)
    receipt=owner.browser('comp_mass',{**owner.payload(item),'model_name':owner.snapshot_label(item),'options':options},CompMassReceipt)
    if (receipt.snapshot_sha256!=item.content_hash or receipt.length_unit!=args.length_unit
            or receipt.density_assumptions!=(args.densities_kg_m3 or {})
            or (receipt.mass_properties is not None)!=(args.densities_kg_m3 is not None or args.mass_mode == 'stored')):
        raise _invalid_host(detail='CompGeom/MassProps identity or assumptions mismatch')
    ratio=receipt.totals.wet_area/args.reference_area if args.reference_area else None
    if (ratio is None)!=(receipt.wetted_reference_ratio is None) or (ratio is not None and abs(ratio-receipt.wetted_reference_ratio)>1e-8*max(1,ratio)):
        raise _invalid_host(detail='CompGeom reference area mismatch')
    return _result('Native isolated CompGeom/MassProps',{'candidate_ref':item.id,'evidence_level':'native_geometry_with_explicit_mass_assumptions',
        'units':{'area':f'{args.length_unit}^2','volume':f'{args.length_unit}^3','cg':args.length_unit,'mass':'kg','inertia':f'kg*{args.length_unit}^2'},
        **receipt.model_dump(exclude_none=False)})
