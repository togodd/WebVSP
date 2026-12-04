from typing import Literal
from pydantic import Field, model_validator
from . import Strict


class ItemValidity(Strict):
    fidelity: Literal[
        "unscaled_concept", "visual_aligned", "native_reopen_verified",
        "analytical_polar", "vlm_potential", "panel_potential",
        "bem_geometry_only", "wave_drag_area_rule", "ducted_1d_momentum",
        "point_mass_closed", "hybrid_network_closed", "prescribed_transition",
        "first_order_mass_cg", "bounded_control_allocation", "polhamus_vortex_lift",
    ]
    validity_domain: dict[str, str]
    convergence_status: Literal["standard_converged", "exploratory_bounded", "unconverged", "not_applicable"]
    out_of_domain_warnings: list[str] = Field(default_factory=list)
    missing_evidence: list[str] = Field(default_factory=list)

class EvidenceItem(Strict):
    item_id: str = Field(min_length=1, max_length=64)
    kind: Literal[
        "visual_alignment", "geometry_audit", "aero_sweep", "aero_stability",
        "wave_drag", "parasite_drag", "bem", "mass_cg", "propulsion",
        "mission_closure", "control_allocation",
    ]
    method: str
    snapshot_sha256: str
    pose: str = "cruise"
    operating_condition: dict[str, float | str] = Field(default_factory=dict)
    artifact_ref: str | None = None
    summary_metrics: dict[str, float | str | bool] = Field(default_factory=dict)
    trait_parameters: dict[str, dict] = Field(default_factory=dict)
    trait_checks: list[dict] = Field(default_factory=list)
    validity: ItemValidity

class EvidenceBundle(Strict):
    bundle_id: str
    snapshot_sha256: str
    locked_packs: list[dict[str, str]]
    blueprint_id: str | None = None
    items: list[EvidenceItem] = Field(min_length=1)
    unknowns: list[str] = Field(default_factory=list)
    overall_confidence: Literal["L0_assumption", "L1_geometry", "L2_conceptual_closed", "L3_trimmed_comparative"]

    @model_validator(mode="after")
    def same_source(self):
        if len({item.item_id for item in self.items}) != len(self.items):
            raise ValueError("Evidence item IDs must be unique")
        if any(item.snapshot_sha256 != self.snapshot_sha256 for item in self.items):
            raise ValueError("Every evidence item must refer to the bundle snapshot")
        return self
