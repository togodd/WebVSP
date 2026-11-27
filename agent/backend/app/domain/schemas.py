"""Domain schemas: the design state the workflow and the API share.

Every engineering number is a Quantity, so its unit, origin and status travel
with it. Nothing in this module talks to a database, a model or OpenVSP; it only
describes what a design is.
"""
from __future__ import annotations

from datetime import datetime, timezone
from enum import Enum
from typing import Any, Literal

from pydantic import BaseModel, Field, field_validator


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


# --------------------------------------------------------------- quantities


class Source(str, Enum):
    user = "user"
    knowledge_base = "knowledge_base"
    inference = "inference"
    calculation = "calculation"
    imported = "imported"


class Confidence(str, Enum):
    confirmed = "confirmed"
    inferred = "inferred"
    estimated = "estimated"
    uncertain = "uncertain"


class QuantityStatus(str, Enum):
    hard_constraint = "hard_constraint"
    soft_constraint = "soft_constraint"
    target = "target"
    assumption = "assumption"


class Quantity(BaseModel):
    """A number with its unit, where it came from, and how much to trust it."""

    value: float
    unit: str
    normalized_value: float
    normalized_unit: str
    source: Source = Source.user
    confidence: Confidence = Confidence.confirmed
    status: QuantityStatus = QuantityStatus.target
    evidence_ids: list[str] = Field(default_factory=list)

    @field_validator("unit", "normalized_unit")
    @classmethod
    def _unit_not_blank(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("a quantity needs a unit")
        return value.strip()


# ------------------------------------------------------------------- stages


class DesignStage(str, Enum):
    requirements = "requirements"
    feasibility = "feasibility"
    concepts = "concepts"
    sizing = "sizing"
    geometry = "geometry"
    aerodynamics = "aerodynamics"
    mass = "mass"
    performance = "performance"
    optimization = "optimization"
    freeze = "freeze"
    report = "report"
    complete = "complete"


class ProjectStatus(str, Enum):
    active = "active"
    waiting_for_user = "waiting_for_user"
    paused = "paused"
    completed = "completed"
    failed = "failed"
    archived = "archived"


class Layout(str, Enum):
    conventional = "conventional"
    canard = "canard"
    tailless = "tailless"
    flying_wing = "flying_wing"


class Propulsion(str, Enum):
    electric = "electric"
    combustion = "combustion"
    unknown = "unknown"


# --------------------------------------------------------------- requirements


class MissionRequirements(BaseModel):
    cruise_speed: Quantity | None = None
    max_speed: Quantity | None = None
    endurance: Quantity | None = None
    range: Quantity | None = None
    cruise_altitude: Quantity | None = None
    payload_mass: Quantity | None = None
    # Explicit simplification for converting range to cruise time; never a flight guarantee.
    model: Literal["steady_cruise_no_wind"] | None = None
    max_speed_role: Literal["limit", "target"] = "target"


class AircraftRequirements(BaseModel):
    mtow: Quantity | None = None
    layout: Layout | None = None
    wingspan_limit: Quantity | None = None
    takeoff_mode: str | None = None
    landing_mode: str | None = None
    stall_speed_limit: Quantity | None = None
    sizing_profile: Literal["small_prop_fixed_wing_v1"] | None = None


class PropulsionRequirements(BaseModel):
    type: Propulsion = Propulsion.unknown
    power: Quantity | None = None
    battery_mass: Quantity | None = None
    fuel_mass: Quantity | None = None
    propeller_efficiency: float | None = None


class Requirements(BaseModel):
    """What the user asked for, once normalized. Unset fields are unknown."""

    mission: MissionRequirements = Field(default_factory=MissionRequirements)
    aircraft: AircraftRequirements = Field(default_factory=AircraftRequirements)
    propulsion: PropulsionRequirements = Field(default_factory=PropulsionRequirements)

    def missing_fields(self) -> list[str]:
        """The fields the workflow cannot proceed without."""
        missing: list[str] = []
        if self.aircraft.mtow is None:
            missing.append("aircraft.mtow")
        if self.aircraft.layout is None:
            missing.append("aircraft.layout")
        if self.mission.cruise_speed is None:
            missing.append("mission.cruise_speed")
        if self.mission.endurance is None and self.mission.range is None:
            missing.append("mission.endurance")
        if self.propulsion.type is Propulsion.unknown:
            missing.append("propulsion.type")
        return missing

    def blocking_missing_fields(self) -> list[str]:
        """Missing fields that make a design impossible to start."""
        return [name for name in self.missing_fields() if name != "mission.endurance" or self.mission.range is None]


# ---------------------------------------------------- assumptions/constraints


class Assumption(BaseModel):
    id: str
    key: str
    value: Any
    unit: str | None = None
    reason: str
    source: str
    confidence: Confidence = Confidence.estimated
    affects: list[str] = Field(default_factory=list)
    status: Literal["proposed", "accepted", "rejected"] = "proposed"
    approved_by: str | None = None


class ConstraintCategory(str, Enum):
    mass = "mass"
    speed = "speed"
    endurance = "endurance"
    geometry = "geometry"
    aerodynamics = "aerodynamics"
    propulsion = "propulsion"
    stability = "stability"
    mission = "mission"


class Constraint(BaseModel):
    id: str
    name: str
    expression: str
    category: ConstraintCategory
    severity: Literal["hard", "soft"] = "hard"
    target: float | None = None
    unit: str | None = None
    status: Literal["unknown", "satisfied", "violated", "inconclusive", "not_applicable"] = "unknown"
    measured_value: float | None = None
    evidence_id: str | None = None


# ------------------------------------------------------------------ concepts


class ConceptScreening(BaseModel):
    estimated_mass_kg: float | None = None
    wing_area_m2: float | None = None
    aspect_ratio: float | None = None
    stall_speed_mps: float | None = None
    cruise_power_w: float | None = None
    endurance_h: float | None = None


class Concept(BaseModel):
    id: str
    name: str
    layout: Layout
    propulsion: Propulsion
    geometry_strategy: str = ""
    advantages: list[str] = Field(default_factory=list)
    risks: list[str] = Field(default_factory=list)
    unresolved_questions: list[str] = Field(default_factory=list)
    screening: ConceptScreening = Field(default_factory=ConceptScreening)
    status: Literal["proposed", "approved", "rejected"] = "proposed"


# ------------------------------------------------------------------ projects


class Project(BaseModel):
    id: str
    name: str
    description: str = ""
    stage: DesignStage = DesignStage.requirements
    status: ProjectStatus = ProjectStatus.active
    created_at: datetime = Field(default_factory=utcnow)
    updated_at: datetime = Field(default_factory=utcnow)
    current_revision_id: str | None = None


class ParameterChange(BaseModel):
    path: str
    old_value: Any = None
    new_value: Any = None
    unit: str | None = None
    reason: str = ""


class DesignRevision(BaseModel):
    id: str
    project_id: str
    parent_id: str | None = None
    reason: str = ""
    created_by: Literal["user", "agent", "optimizer", "system"] = "agent"
    created_at: datetime = Field(default_factory=utcnow)
    changed_parameters: list[ParameterChange] = Field(default_factory=list)
    geometry_artifact_id: str | None = None
    analysis_artifact_ids: list[str] = Field(default_factory=list)
    status: Literal["draft", "proposed", "approved", "rejected", "superseded", "frozen"] = "draft"


class Decision(BaseModel):
    id: str
    project_id: str
    revision_id: str
    title: str
    decision: str
    alternatives: list[str] = Field(default_factory=list)
    rationale: str = ""
    stage: DesignStage
    created_by: Literal["user", "agent", "system"] = "agent"
    approval_status: Literal["proposed", "approved", "rejected"] = "proposed"


# ----------------------------------------------------------------- artifacts


class RuntimeVersion(BaseModel):
    openvsp_version: str = ""
    vspaero_version: str = ""
    adapter_version: str = "0.1.0"
    schema_version: str = "1"


class Artifact(BaseModel):
    id: str
    project_id: str
    revision_id: str | None = None
    type: str
    path: str
    content_hash: str
    size_bytes: int
    created_at: datetime = Field(default_factory=utcnow)
    created_by: str = "agent"
    runtime: RuntimeVersion = Field(default_factory=RuntimeVersion)
    parent_artifact_id: str | None = None
    metadata: dict[str, Any] = Field(default_factory=dict)


# --------------------------------------------------------------------- tasks


class TaskType(str, Enum):
    requirement_analysis = "requirement_analysis"
    concept_sizing = "concept_sizing"
    geometry_build = "geometry_build"
    vspaero = "vspaero"
    isolated_vspaero = "isolated_vspaero"
    mass_estimation = "mass_estimation"
    performance = "performance"
    optimization = "optimization"
    report = "report"


class TaskStatus(str, Enum):
    queued = "queued"
    running = "running"
    waiting_for_approval = "waiting_for_approval"
    waiting_for_host = "waiting_for_host"
    paused = "paused"
    retrying = "retrying"
    succeeded = "succeeded"
    failed = "failed"
    cancelled = "cancelled"
    stale = "stale"


TERMINAL_TASK_STATUSES = frozenset(
    {TaskStatus.succeeded, TaskStatus.failed, TaskStatus.cancelled, TaskStatus.stale}
)


class Task(BaseModel):
    id: str
    project_id: str
    revision_id: str | None = None
    task_type: TaskType
    status: TaskStatus = TaskStatus.queued
    current_node: str = ""
    progress: float = 0.0
    input_manifest_id: str | None = None
    output_manifest_id: str | None = None
    checkpoint_id: str | None = None
    worker_id: str | None = None
    payload: dict[str, Any] = Field(default_factory=dict)
    requires_host: bool = False
    retry_count: int = 0
    cancellation_requested: bool = False
    created_at: datetime = Field(default_factory=utcnow)
    started_at: datetime | None = None
    heartbeat_at: datetime | None = None
    finished_at: datetime | None = None
    error: dict[str, Any] | None = None


class TaskEvent(BaseModel):
    id: str
    task_id: str
    at: datetime = Field(default_factory=utcnow)
    event_type: Literal[
        "started",
        "progress",
        "log",
        "case_started",
        "case_completed",
        "checkpoint",
        "warning",
        "approval_required",
        "succeeded",
        "failed",
        "cancelled",
    ]
    payload: dict[str, Any] = Field(default_factory=dict)


# ----------------------------------------------------------------- approvals


class Approval(BaseModel):
    id: str
    project_id: str
    revision_id: str | None = None
    stage: DesignStage
    kind: Literal["requirements", "concept", "baseline", "repair", "optimization_freeze"]
    status: Literal["pending", "approved", "rejected"] = "pending"
    summary: str = ""
    payload: dict[str, Any] = Field(default_factory=dict)
    requested_at: datetime = Field(default_factory=utcnow)
    decided_at: datetime | None = None
    decided_by: str | None = None


# ------------------------------------------------------------------- events


class DesignEvent(BaseModel):
    id: str
    project_id: str
    at: datetime = Field(default_factory=utcnow)
    stage: DesignStage
    type: str
    message: str
    payload: dict[str, Any] = Field(default_factory=dict)
