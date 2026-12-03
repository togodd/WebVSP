"""Metadata contracts for controlled providers; metadata never grants execution rights."""
import re
from typing import Literal

from jsonschema import Draft202012Validator
from pydantic import Field, model_validator

from .domain import Strict

SEMVER = r'^\d+\.\d+\.\d+$'


class Capability(Strict):
    capability_id: str = Field(pattern=r'^(analysis|physics|geometry|vision)\.[a-z_]+$')
    version: str = Field(pattern=SEMVER)
    input_schema: dict
    output_schema: dict
    permissions: list[Literal['read', 'artifact', 'native', 'solver']]
    cost_class: Literal['cheap', 'native', 'expensive']
    project_scoped: bool = True
    validity_contract: str = Field(min_length=1)
    connected: bool = True

    @model_validator(mode='after')
    def schemas(self):
        Draft202012Validator.check_schema(self.input_schema)
        Draft202012Validator.check_schema(self.output_schema)
        if not self.permissions:
            raise ValueError('Capability requires explicit permissions')
        return self


class CapabilityRegistry:
    def __init__(self):
        self.entries = {}

    def register(self, capability):
        item = Capability.model_validate(capability)
        if item.capability_id in self.entries:
            raise ValueError('Duplicate capability ' + item.capability_id)
        self.entries[item.capability_id] = item

    def require(self, name, version='1.0.0'):
        item = self.entries.get(name)
        if item is None or not re.fullmatch(SEMVER, version) or item.version != version:
            raise ValueError(f'PACK_CAPABILITY_MISSING: {name}@{version}')
        return item


def builtin_capabilities():
    registry = CapabilityRegistry()
    # Promoted only after Stage 1's five real Chromium/WASM reopen oracles.
    verified_geometry = {'loft_body', 'multi_wing', 'flow_duct', 'rotor_unit', 'joint', 'bay', 'audit'}
    verified_physics = {'mission','validity','ducted_fan','propulsion_network','mass_cg','control_allocation','vortex_lift'}
    groups = {
        'analysis': ['vspaero', 'bem', 'wave_drag', 'parasite_drag', 'geometry_intersection'],
        'physics': ['mission', 'validity', 'ducted_fan', 'propulsion_network', 'mass_cg', 'control_allocation', 'vortex_lift'],
        'vision': ['reference_extract', 'visual_diff'],
        'geometry': ['loft_body', 'multi_wing', 'flow_duct', 'rotor_unit', 'joint', 'bay', 'audit'],
    }
    from .physics_models import DuctedFanInput, VortexLiftInput, ControlAllocationInput, MassCgInput, NetworkInput, NetworkMissionInput
    from .domain.evidence import EvidenceItem
    physics_models={'ducted_fan':DuctedFanInput,'vortex_lift':VortexLiftInput,'control_allocation':ControlAllocationInput,
                    'mass_cg':MassCgInput,'propulsion_network':NetworkInput,'mission':NetworkMissionInput}
    item_schema=EvidenceItem.model_json_schema()
    definitions=item_schema.pop('$defs',{})
    output={'type':'object','required':['evidence_item'],'properties':{'evidence_item':item_schema},'$defs':definitions}
    for family, names in groups.items():
        for name in names:
            registry.register(dict(capability_id=f'{family}.{name}', version='1.0.0',
                input_schema=physics_models[name].model_json_schema() if family=='physics' and name in physics_models else {'type':'object'},
                output_schema=output if family=='physics' and name in physics_models else {'type':'object'},
                permissions=['artifact', 'native', 'solver'] if family == 'analysis' else ['artifact', 'native'] if family == 'geometry' else ['read', 'artifact'],
                cost_class='expensive' if family == 'analysis' else 'native' if family == 'geometry' else 'cheap',
                validity_contract='Per-item evidence; geometry and visual resemblance do not validate physics.',
                connected=(name in verified_geometry if family == 'geometry' else name in verified_physics if family=='physics' else True)))
    return registry
