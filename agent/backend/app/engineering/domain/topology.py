from typing import Literal
import networkx as nx
from pydantic import Field, model_validator
from . import Strict, Nonnegative, Positive


class PartRoleNode(Strict):
    id: str = Field(min_length=1, max_length=64)
    role: Literal[
        "lifting_surface", "control_surface_body", "body_fuselage", "flow_duct",
        "rotor_propulsor", "hinge_joint", "internal_bay", "landing_gear",
        "canopy_fairing", "store_pylon", "structural_boom",
        "main_wing", "horizontal_tail", "vertical_tail", "canard",
        "fixed_lift_rotor", "cruise_propulsor",
    ]
    vsp_geom_type: str
    geom_id: str | None = None
    parent_id: str | None = None
    aero_set_role: Literal["thin_lifting", "thick_body", "propulsor", "internal_non_aero"]
    orientation: Literal["horizontal", "vertical", "axial", "lift"] | None = None
    position_m: list[float] | None = Field(default=None, min_length=3, max_length=3)
    span_scale: Positive = 1.
    area_scale: Positive = 1.
    controls: list[dict] = Field(default_factory=list)

class KinematicJoint(Strict):
    node_id: str
    hinge_geom_id: str | None = None
    axis: Literal["x", "y", "z"]
    poses_deg: dict[str, float] = Field(min_length=1)

class ControlEffector(Strict):
    id: str = Field(min_length=1, max_length=64)
    kind: Literal["aero_surface", "differential_thrust", "thrust_vector", "tilt_angle"]
    control_group_id: str | None = None
    propulsor_ids: list[str] = Field(default_factory=list)
    axes: list[Literal["pitch", "roll", "yaw", "lift", "drag"]] = Field(min_length=1)
    limits_deg_or_frac: list[float] = Field(min_length=2, max_length=2)

    @model_validator(mode="after")
    def check_limits(self):
        if self.limits_deg_or_frac[0] >= self.limits_deg_or_frac[1]:
            raise ValueError("limits_deg_or_frac must satisfy min < max")
        return self

class ClearancePair(Strict):
    part_a: str
    part_b: str
    min_clearance_m: Nonnegative
    max_clearance_m: Positive | None = None
    sample_poses: list[str] = Field(default_factory=lambda: ["cruise"])

    @model_validator(mode="after")
    def check_bounds(self):
        if self.part_a == self.part_b:
            raise ValueError("ClearancePair must reference two distinct parts")
        if self.max_clearance_m is not None and self.max_clearance_m <= self.min_clearance_m:
            raise ValueError("max_clearance_m must exceed min_clearance_m")
        return self

class TopologyGraph(Strict):
    locked_packs: list[dict[str, str]]          # [{"id": ..., "version": ..., "sha256": ...}]
    blueprint_id: str | None = None
    snapshot_sha256: str | None = None
    parts: list[PartRoleNode] = Field(min_length=1)
    joints: list[KinematicJoint] = Field(default_factory=list)
    effectors: list[ControlEffector] = Field(default_factory=list)
    clearance_pairs: list[ClearancePair] = Field(default_factory=list)
    evidence_scope: Literal["geometry_only"] = "geometry_only"
    public_sources: list[str] = Field(default_factory=list)
    unknowns: list[str] = Field(default_factory=list)
    energy_layout: Literal["unspecified", "single_electric", "multi_source"] = "unspecified"

    @model_validator(mode="after")
    def check_part_references(self):
        ids = {p.id for p in self.parts}
        if len(ids) != len(self.parts):
            raise ValueError("PartRoleNode IDs must be unique")
        graph = nx.DiGraph()
        graph.add_nodes_from(ids)
        graph.add_edges_from((part.id, part.parent_id) for part in self.parts if part.parent_id is not None)
        if not nx.is_directed_acyclic_graph(graph):
            raise ValueError("Topology parent cycle")
        for part in self.parts:
            if part.parent_id is not None and part.parent_id not in ids:
                raise ValueError(f"Part {part.id!r} references unknown parent {part.parent_id!r}")
        for joint in self.joints:
            if joint.node_id not in ids:
                raise ValueError(f"KinematicJoint references unknown part {joint.node_id!r}")
        poses = {"cruise"} | {pose for joint in self.joints for pose in joint.poses_deg}
        if len({eff.id for eff in self.effectors}) != len(self.effectors):
            raise ValueError("Control effector IDs must be unique")
        for effector in self.effectors:
            if set(effector.propulsor_ids) - ids:
                raise ValueError("Effector references unknown propulsor nodes")
        for pair in self.clearance_pairs:
            if not pair.sample_poses or set(pair.sample_poses) - poses:
                raise ValueError("Clearance sample_poses reference unknown joint poses")
            if pair.part_a not in ids or pair.part_b not in ids:
                raise ValueError(f"ClearancePair ({pair.part_a!r}, {pair.part_b!r}) references unknown part")
        return self
