# 通用飞行器概念设计平台架构总设计

2026-12-03 · 状态：经复核修订，待 Stage 0 收口后按垂直切片启动 · 前置依赖：[常规固定翼执行蓝图](FIXED_WING_EXECUTION_PLAN.md) Batch 1–3 · 平台记录：[平台重构记录](PLATFORM_REBUILD.md)

本文档定义 WebVSP 演进为**通用多构型飞行器概念设计平台**的总体架构。目标是用同一套领域模型、能力注册表、声明式扩展包和阶段门控流程，同时支撑**多模态参考图驱动建模闭环**与多类飞行器概念设计（四旋翼、复合/倾转 eVTOL、涵道垂起、无尾飞翼/BWB、常规/鸭式固定翼、超声速及公开资料约束下的现代战机外形参考，以及无预设蓝图的新构型）。

---

## 1. 核心架构原则（不可妥协红线）

1. **零机型特例，新能力走统一注册表**：核心代码与 Agent 主循环不包含 F-16、J-20、V-BOT 等具体机型分支。组合已有能力表达新构型无需改动核心代码；新增几何原语、物理模型、求解器或视觉算法必须作为受控 `Capability Provider` 注册进 `Capability Registry`。
2. **OpenVSP `.vsp3` 是唯一几何真源**：不引入持久化 `GeometryGraph`。`TopologyGraph` 仅保存逻辑角色、父子/关节关系、执行器映射与原生 `geom_id`；几何尺寸、包围盒与截面参数始终以 `.vsp3` 原生读回视图为准。
3. **扩展包严格声明式、受安全策略与版本锁定约束**：Trait Pack 与 Blueprint 仅包含声明式配置、规则与精简方法文档，不携带任意可执行脚本，沿用 [skills.py](../../agent/backend/app/agent3/skills.py) 安全边界，并随任务持久化锁定 `pack_id + version + sha256`。
4. **几何表达与物理性能严格解耦**：OpenVSP 的 `BODYOFREVOLUTION`、`STACK`、`PROP` 或 `CONFORMAL` 表达了概念几何，不等价于涵道风扇推力、进气道总压恢复、隐身 RCS 或结构强度验证。每项性能须经独立物理模型核算并按分析项绑定适用域。
5. **视觉闭环只校准外形，绝不替代工程验证**：看图建模逐图记录投影类型、尺度锚点、相机假设、不确定度与人工确认项；`Visual-Diff` 仅产出外形相似度、尺度误差与几何置信度，并置于“几何定型阶段”（昂贵气动/操稳分析之前）。
6. **保持 15 个正交顶层工具与 28,000 B Schema 门禁**：当前 Batch 1 基线为 `27,770 B / 28,000 B`（仅余 `230 B`）。扩展 Pack 加载能力必须优先复用现有 `knowledge` 参数位并压缩描述，严禁碎片化新增顶层工具。遵循 [AGENTS.md](../../AGENTS.md)。

---

## 2. 四层正交总体架构

```mermaid
flowchart TB
    subgraph L4["Layer 4 · 阶段门控通用 Agent 状态机 (零机型硬编码)"]
        S1["Stage 1 定题<br/>需求/逐图提取 → 尺度确认与假设账本 → Trait 组合 → 解析级拓扑初筛"]
        S2["Stage 2 定型<br/>原语建模 → 几何审计 ↔ 有界视觉校准(预算≤3轮) → 锁定冻结快照 SHA"]
        S3["Stage 3 定性<br/>质量与 CG 包线 → 原生气动/波阻/BEM → 控制分配配平 → 原生证据任务闭合"]
        S4["Stage 4 交付<br/>逐条证据适用域与收敛审查 → 输出外形置信度 + 工程证据 + 缺失项"]
        S1 --> S2 --> S3 --> S4
    end

    subgraph L3["Layer 3 · 可插拔声明式扩展层 (PackRegistry)"]
        TR["正交特性包 Trait Packs (分类确定性合并，冲突显式报错)"]
        BP["可选参考蓝图 Blueprints (严格分列 traits + capabilities + topology_skeleton)"]
    end

    subgraph L2["Layer 2 · Capability Registry (受控可执行能力)"]
        CG["geometry.*<br/>loft_body · multi_wing · flow_duct<br/>rotor_unit · joint · bay · audit"]
        CP["physics.*<br/>mission · propulsion_network · ducted_fan<br/>mass_cg · control_allocation · vortex_lift · validity"]
        CA["analysis.*<br/>vspaero · bem · wave_drag<br/>parasite_drag · geometry_intersection"]
        CV["vision.*<br/>reference_extract · visual_diff"]
    end

    subgraph L1["Layer 1 · 共享类型化领域模型 + 唯一几何真源"]
        DM["MissionSpec · PropulsionNetwork · TopologyGraph<br/>MassCgModel · ReferenceVisualSpec · EvidenceBundle"]
        VSP[("OpenVSP 3.55 WASM (.vsp3)<br/>原生几何 / 原生分析 / 正交渲染")]
    end

    L4 <--> L3
    L4 --> L2
    L3 -.->|"运行期锁定版本并挂载规则/审计项/适用域"| L2
    L2 <--> L1
```

---

## 3. Layer 1：共享类型化领域模型规范（含工程语义校验）

落位于 `agent/backend/app/engineering/domain/`，全部基于 Pydantic v2 `Strict` 模型（`extra='forbid'`、`allow_inf_nan=False`）。下方模型均自带可执行语义校验；与既有 [mission.py](../../agent/backend/app/engineering/mission.py) 的迁移采用**增量适配层**（`domain.adapters` 将旧 `MissionInput` 转换为 `MissionSpec + PropulsionNetwork`，保留现有工具与测试零破坏，再逐步切换内部实现）。

> **大气模型现状核实**：现有 [atmosphere.py:30-37](../../agent/backend/app/agent3/atmosphere.py) 已经原生支持 `-500 m ~ 84,852 m` 标准大气，当前 `20,000 m` 上限仅卡在 [mission.py](../../agent/backend/app/engineering/mission.py) 与 [concept_tools.py](../../agent/backend/app/agent3/concept_tools.py) 的字段校验，无需重写大气模型。

### 3.1 `MissionSpec`（广义任务与约束规约）

```python
METRIC_UNITS: dict[str, set[str]] = {
    "mtow_kg": {"kg"},
    "wing_loading_n_m2": {"N/m2", "Pa"},
    "disk_loading_n_m2": {"N/m2", "Pa"},
    "stall_speed_mps": {"m/s"},
    "takeoff_distance_m": {"m"},
    "landing_distance_m": {"m"},
    "cruise_mach": {"1", "Mach"},
    "ceiling_m": {"m"},
    "turn_load_factor": {"1", "g"},
    "ps_excess_mps": {"m/s"},
    "oei_thrust_weight": {"1"},
    "hover_endurance_s": {"s"},
    "span_limit_m": {"m"},
    "noise_tip_mach": {"1", "Mach"},
    "static_margin_min": {"1", "frac_mac"},
    "static_margin_max": {"1", "frac_mac"},
}


class SourcedAssumption(Strict):
    key: str = Field(min_length=1, max_length=80)
    value: float | str | bool
    unit: str | None = None
    source: Literal["user", "public_estimate", "image_estimated", "pack_default", "computed"]
    uncertainty: str | None = None
    note: str = Field(min_length=1, max_length=300)


class HardConstraint(Strict):
    metric: Literal[
        "mtow_kg", "wing_loading_n_m2", "disk_loading_n_m2", "stall_speed_mps",
        "takeoff_distance_m", "landing_distance_m", "cruise_mach", "ceiling_m",
        "turn_load_factor", "ps_excess_mps", "oei_thrust_weight", "hover_endurance_s",
        "span_limit_m", "noise_tip_mach", "static_margin_min", "static_margin_max",
    ]
    op: Literal["<=", ">=", "==", "range"]
    value: float | list[float]
    unit: str
    source: Literal["user", "regulation", "pack_default", "assumed"]
    condition_ref: str | None = None

    @model_validator(mode="after")
    def check_operator_and_unit(self):
        if self.unit not in METRIC_UNITS[self.metric]:
            raise ValueError(f"Unit {self.unit!r} is invalid for metric {self.metric!r}; expected {sorted(METRIC_UNITS[self.metric])}")
        if self.op == "range":
            if not isinstance(self.value, list) or len(self.value) != 2 or self.value[0] >= self.value[1]:
                raise ValueError("op='range' requires a [low, high] pair with low < high")
        elif isinstance(self.value, list):
            raise ValueError(f"op={self.op!r} requires a scalar value, not a range")
        return self


class MissionSegmentSpec(Strict):
    id: str = Field(min_length=1, max_length=64)
    mode: Literal[
        "wing_cruise", "wing_climb", "wing_loiter", "hover", "vertical_climb",
        "transition", "takeoff", "landing", "dash_supersonic", "maneuver", "prescribed",
    ]
    duration_s: Positive | None = None
    distance_m: Positive | None = None
    altitude_start_m: float = Field(ge=-500, le=50000)
    altitude_end_m: float | None = Field(default=None, ge=-500, le=50000)
    speed_mps: Nonnegative | None = None
    mach: Positive | None = None
    climb_rate_mps: float = 0.0
    load_factor: Positive = 1.0
    payload_drop_kg: Nonnegative = 0.0
    kinematic_state: str = "cruise"
    power_split: dict[str, float] = Field(default_factory=dict)
    reserve: bool = False

    @model_validator(mode="after")
    def check_segment_extent_and_split(self):
        if self.duration_s is None and self.distance_m is None:
            raise ValueError(f"Segment {self.id!r} requires duration_s or distance_m")
        if self.distance_m is not None and not (self.speed_mps or self.mach):
            raise ValueError(f"Distance-defined segment {self.id!r} requires speed_mps or mach")
        if self.mode == "hover" and (self.speed_mps not in (None, 0) or self.climb_rate_mps != 0):
            raise ValueError("Hover segment requires zero horizontal speed and zero climb rate")
        if self.mode in {"wing_cruise", "wing_climb", "wing_loiter", "dash_supersonic"} and not (self.speed_mps or self.mach):
            raise ValueError(f"Wing segment {self.id!r} requires speed_mps or mach")
        if self.power_split:
            if any(w <= 0 or w > 1 for w in self.power_split.values()):
                raise ValueError("power_split fractions must lie in (0, 1]")
            if abs(sum(self.power_split.values()) - 1.0) > 1e-6:
                raise ValueError("power_split fractions must sum to 1.0")
        return self


class MissionSpec(Strict):
    schema_version: Literal["1.0"] = "1.0"
    objective: str = Field(min_length=1, max_length=400)
    payload_kg: Nonnegative
    crew_or_pax: int = Field(default=0, ge=0)
    takeoff_mode: Literal["ctol", "stol", "vtol", "catapult", "hand_launch"]
    segments: list[MissionSegmentSpec] = Field(min_length=1, max_length=32)
    constraints: list[HardConstraint] = Field(default_factory=list)
    assumptions: list[SourcedAssumption] = Field(default_factory=list)

    @model_validator(mode="after")
    def check_unique_segments(self):
        ids = [s.id for s in self.segments]
        if len(ids) != len(set(ids)):
            raise ValueError("Segment IDs must be unique")
        if sum(s.payload_drop_kg for s in self.segments) > self.payload_kg + 1e-9:
            raise ValueError("Total dropped payload exceeds initial payload_kg")
        return self
```

### 3.2 `PropulsionNetwork`（多能源与推进有向无环图 DAG）

```python
class EnergySource(Strict):
    id: str = Field(min_length=1, max_length=64)
    kind: Literal["battery", "jet_fuel", "avgas", "hydrogen_tank", "solar_array"]
    mass_kg: Nonnegative | None = None
    specific_energy_wh_kg: Positive | None = None
    usable_fraction: Efficiency = 0.85
    max_c_rate: Positive | None = None
    reserve_fraction: float = Field(default=0.1, ge=0, le=0.5)
    source: str = Field(min_length=1, max_length=300)


class PowertrainNode(Strict):
    id: str = Field(min_length=1, max_length=64)
    kind: Literal[
        "electric_motor", "piston_engine", "turboshaft", "turbofan",
        "turbojet", "fuel_cell", "generator", "gearbox", "inverter",
    ]
    rated_power_w: Positive | None = None
    continuous_power_w: Positive | None = None
    rated_thrust_n: Positive | None = None
    afterburner_thrust_n: Positive | None = None
    efficiency: Efficiency = 0.9
    bsfc_kg_kwh: Positive | None = None
    tsfc_kg_n_s: Positive | None = None
    afterburner_tsfc_kg_n_s: Positive | None = None
    density_lapse_exp: Nonnegative = 0.0
    mach_lapse_coeff: Nonnegative = 0.0
    source: str = Field(min_length=1, max_length=300)

    @model_validator(mode="after")
    def check_ratings(self):
        if self.continuous_power_w and self.rated_power_w and self.continuous_power_w > self.rated_power_w:
            raise ValueError("continuous_power_w cannot exceed rated_power_w")
        if self.afterburner_thrust_n and self.rated_thrust_n and self.afterburner_thrust_n < self.rated_thrust_n:
            raise ValueError("afterburner_thrust_n cannot be lower than dry rated_thrust_n")
        return self


class PropulsorUnit(Strict):
    id: str = Field(min_length=1, max_length=64)
    kind: Literal["open_prop", "open_rotor", "ducted_fan", "jet_nozzle"]
    geom_id: str | None = None
    shroud_geom_id: str | None = None
    hinge_geom_id: str | None = None
    count: int = Field(default=1, ge=1)
    disk_area_m2: Positive | None = None
    exit_area_m2: Positive | None = None
    tip_clearance_ratio: Nonnegative | None = None
    figure_of_merit: Efficiency | None = None
    max_tip_mach: float = Field(default=0.8, gt=0, le=1.2)
    tiltable: bool = False


class PowerEdge(Strict):
    from_id: str = Field(min_length=1, max_length=64)
    to_id: str = Field(min_length=1, max_length=64)
    transmission_efficiency: Efficiency


class FailureCase(Strict):
    id: str = Field(min_length=1, max_length=64)
    failed_node_ids: list[str] = Field(min_length=1)
    required_mode: Literal["hover", "transition", "climb", "cruise"]
    min_control_margin: float = Field(default=0.1, ge=0, le=1)


class PropulsionNetwork(Strict):
    sources: list[EnergySource] = Field(min_length=1)
    nodes: list[PowertrainNode] = Field(min_length=1)
    propulsors: list[PropulsorUnit] = Field(min_length=1)
    edges: list[PowerEdge] = Field(min_length=1)
    failure_cases: list[FailureCase] = Field(default_factory=list)

    @model_validator(mode="after")
    def check_dag_and_references(self):
        all_ids = [x.id for x in (*self.sources, *self.nodes, *self.propulsors)]
        if len(all_ids) != len(set(all_ids)):
            raise ValueError("All source, powertrain node, and propulsor IDs must be globally unique")
        known = set(all_ids)
        source_ids = {s.id for s in self.sources}
        propulsor_ids = {p.id for p in self.propulsors}
        adjacency: dict[str, list[str]] = {nid: [] for nid in known}
        indegree: dict[str, int] = {nid: 0 for nid in known}
        for edge in self.edges:
            if edge.from_id not in known or edge.to_id not in known:
                raise ValueError(f"Edge ({edge.from_id!r} -> {edge.to_id!r}) references unknown node")
            if edge.from_id == edge.to_id:
                raise ValueError(f"Self-loop on node {edge.from_id!r} is forbidden")
            if edge.to_id in source_ids:
                raise ValueError(f"EnergySource {edge.to_id!r} cannot be a downstream edge target")
            if edge.from_id in propulsor_ids:
                raise ValueError(f"PropulsorUnit {edge.from_id!r} cannot feed another node")
            adjacency[edge.from_id].append(edge.to_id)
            indegree[edge.to_id] += 1
        # Kahn topological sort to reject cycles and confirm every propulsor is fed.
        queue = [nid for nid, deg in indegree.items() if deg == 0]
        visited = 0
        while queue:
            cur = queue.pop()
            visited += 1
            for nxt in adjacency[cur]:
                indegree[nxt] -= 1
                if indegree[nxt] == 0:
                    queue.append(nxt)
        if visited != len(known):
            raise ValueError("PropulsionNetwork edges must form an acyclic DAG")
        fed = {e.to_id for e in self.edges}
        unfed = [p.id for p in self.propulsors if p.id not in fed]
        if unfed:
            raise ValueError(f"Propulsors have no upstream power edge: {unfed}")
        for case in self.failure_cases:
            missing = [nid for nid in case.failed_node_ids if nid not in known]
            if missing:
                raise ValueError(f"FailureCase {case.id!r} references unknown nodes: {missing}")
        return self
```

### 3.3 `TopologyGraph`（轻量逻辑索引，绑定 `.vsp3` 真源）

```python
class PartRoleNode(Strict):
    id: str = Field(min_length=1, max_length=64)
    role: Literal[
        "lifting_surface", "control_surface_body", "body_fuselage", "flow_duct",
        "rotor_propulsor", "hinge_joint", "internal_bay", "landing_gear",
        "canopy_fairing", "store_pylon", "structural_boom",
    ]
    vsp_geom_type: str
    geom_id: str | None = None
    parent_id: str | None = None
    aero_set_role: Literal["thin_lifting", "thick_body", "propulsor", "internal_non_aero"]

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

    @model_validator(mode="after")
    def check_part_references(self):
        ids = {p.id for p in self.parts}
        if len(ids) != len(self.parts):
            raise ValueError("PartRoleNode IDs must be unique")
        for part in self.parts:
            if part.parent_id is not None and part.parent_id not in ids:
                raise ValueError(f"Part {part.id!r} references unknown parent {part.parent_id!r}")
        for joint in self.joints:
            if joint.node_id not in ids:
                raise ValueError(f"KinematicJoint references unknown part {joint.node_id!r}")
        for pair in self.clearance_pairs:
            if pair.part_a not in ids or pair.part_b not in ids:
                raise ValueError(f"ClearancePair ({pair.part_a!r}, {pair.part_b!r}) references unknown part")
        return self
```

### 3.4 `MassCgModel`（质量结构与重心包线）

```python
class MassItem(Strict):
    id: str = Field(min_length=1, max_length=64)
    category: Literal["structure", "propulsion", "systems", "energy_battery", "energy_fuel", "payload", "crew"]
    mass_kg: Nonnegative
    cg_xyz_m: list[float] = Field(min_length=3, max_length=3)
    geom_id: str | None = None
    method: Literal["native_comp_mass", "beam_bending_first_order", "regression_prior", "user_fixed", "mission_closure"]
    source: str = Field(min_length=1, max_length=300)
    consumable: bool = False
    droppable: bool = False

class CGEnvelopePoint(Strict):
    case: Literal["empty", "mtow", "zero_fuel", "payload_dropped", "fwd_most", "aft_most"]
    mass_kg: Positive
    cg_xyz_m: list[float] = Field(min_length=3, max_length=3)
    inertia_body_kg_m2: list[list[float]] | None = None

class MassCgModel(Strict):
    snapshot_sha256: str | None = None
    items: list[MassItem] = Field(min_length=1)
    envelope: list[CGEnvelopePoint] = Field(default_factory=list)
    structural_penalty_applied: bool = False
```

### 3.5 逐图多模态视觉合同：`ReferenceVisualSpec` 与 `VisualDiffReport`

每张参考图单独保存其视图类型、相机假设、二维标志点、尺度锚点、不确定性与对齐变换；同时允许无尺度草图先产出**无量纲比例模型**，在人工确认绝对尺度后再解锁物理/气动分析：

```python
class ScaleAnchor(Strict):
    point_a_uv: list[float] = Field(min_length=2, max_length=2)   # 归一化图像坐标 [0..1]
    point_b_uv: list[float] = Field(min_length=2, max_length=2)
    axis: Literal["length", "span", "height", "diameter", "chord"]
    value_m: Positive | None = None
    source: Literal["user_dimension", "three_view_bar", "two_point_annotation", "existing_vsp3", "multi_view_calibrated"]
    confirmed_by_human: bool = False

class ReferenceImageObservation(Strict):
    attachment_id: str = Field(min_length=1, max_length=128)
    view_type: Literal["top_ortho", "side_ortho", "front_ortho", "three_view_sheet", "perspective_photo", "sketch"]
    camera_assumptions: str = Field(min_length=1, max_length=300)
    landmarks_uv: dict[str, list[float]] = Field(default_factory=dict)  # {name: [u, v]}，严格归属本图
    scale_anchors: list[ScaleAnchor] = Field(default_factory=list)
    alignment_transform: dict[str, float] = Field(default_factory=dict) # rotation_deg, crop_box, flip 等
    measurement_uncertainty: dict[str, float] = Field(default_factory=dict)

    @model_validator(mode="after")
    def check_uv_bounds(self):
        for name, uv in self.landmarks_uv.items():
            if len(uv) != 2 or not all(0.0 <= c <= 1.0 for c in uv):
                raise ValueError(f"Landmark {name!r} must be normalized [u, v] in [0, 1]")
        return self

class ReferenceVisualSpec(Strict):
    images: list[ReferenceImageObservation] = Field(min_length=1, max_length=8)
    scale_status: Literal["confirmed_metric", "assumed_metric", "unscaled_proportional"]
    normalized_geometry: dict[str, float] = Field(default_factory=dict)  # 无量纲比例（span_to_length, le_sweep_deg 等）
    visible_features: list[str] = Field(default_factory=list)
    suggested_traits: list[str] = Field(default_factory=list)
    semantic_confidence: dict[str, Literal["high", "medium", "low"]] = Field(default_factory=dict)
    human_confirmed_fields: list[str] = Field(default_factory=list)
    unobservable_items: list[str] = Field(default_factory=list)

class PerViewVisualDiff(Strict):
    attachment_id: str
    view_type: Literal["top_ortho", "side_ortho", "front_ortho", "perspective_matched"]
    silhouette_iou: float = Field(ge=0.0, le=1.0)     # 外接框归一化后的轮廓 IoU
    scale_error_frac: float | None = None             # 与轮廓 IoU 严格分开报告的尺度误差
    proportion_deltas: dict[str, float] = Field(default_factory=dict)
    overlay_artifact_ref: str | None = None

class VisualDiffReport(Strict):
    iteration: int = Field(ge=1, le=3)
    budget_limit: int = Field(default=3, ge=1, le=5)
    snapshot_sha256: str
    render_artifact_ref: str
    views: list[PerViewVisualDiff] = Field(min_length=1)
    geometry_confidence: Literal["high", "medium", "low"]
    recommended_edits: list[str] = Field(default_factory=list)
    converged: bool = False
    stop_reason: Literal["converged", "budget_exhausted_best_kept", "no_improvement", "in_progress"]
```

### 3.6 按证据项逐条绑定的 `EvidenceBundle`

不再在整份证据上只挂一个 `ValidityAssessment`，而是**每条分析/视觉/审计证据独立记录适用性、工况、姿态、收敛状态与缺项**，允许同一候选清晰表达“外形已对齐 + 巡航 VLM 已收敛 + 过渡段仍依赖假设”：

```python
class ItemValidity(Strict):
    fidelity: Literal[
        "unscaled_concept", "visual_aligned", "native_reopen_verified",
        "analytical_polar", "vlm_potential", "panel_potential",
        "bem_geometry_only", "wave_drag_area_rule", "ducted_1d_momentum",
        "point_mass_closed", "hybrid_network_closed", "prescribed_transition",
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
    validity: ItemValidity

class EvidenceBundle(Strict):
    bundle_id: str
    snapshot_sha256: str
    locked_packs: list[dict[str, str]]
    blueprint_id: str | None = None
    items: list[EvidenceItem] = Field(min_length=1)
    unknowns: list[str] = Field(default_factory=list)
    overall_confidence: Literal["L0_assumption", "L1_geometry", "L2_conceptual_closed", "L3_trimmed_comparative"]
```

---

## 4. Layer 2：Capability Registry 与原生/物理/视觉能力现状

### 4.1 能力注册表契约

所有可执行能力在 `agent/backend/app/engineering/capabilities.py` 统一注册，必须声明：
`capability_id`、`version`（SemVer）、`input_schema`、`output_schema`、`permissions`、`cost_class`、`project_scoped` 与 `validity_contract`。启动时校验所有已安装 Pack 声明的 `required_capabilities` 均存在且版本兼容。

### 4.2 OpenVSP 通用几何与审计能力成熟度表（严格区分三态）

> **成熟度三态说明**：`原生已有` = OpenVSP 3.55.0 C++ 源码具备；`工具已接通` = 已桥接 WASM 并由 `vspkit`/`vsp_inspect`/`vsp_analyze` 封装；`复开已验证` = 已有冻结 `.vsp3` 独立重开端到端回归测试。

| Capability ID | OpenVSP 底座与源码实证 | 原生已有 | 工具已接通 | 复开已验证 | 工程边界与注意事项 |
| --- | --- | :---: | :---: | :---: | --- |
| `geometry.loft_body` | `FUSELAGE` / `STACK` / `COBRA`；截面含 `XS_ELLIPSE`、`XS_SUPER_ELLIPSE`、`XS_GENERAL_FUSE`、`XS_EDIT_CURVE`（[XSecSurf.cpp:143](../../src/geom_core/XSecSurf.cpp)） | 是 | 部分（仅 `add_fuselage`/`add_pod`） | 部分（仅椭圆机身） | 需在 `vspkit_components` 补齐超椭圆、`GeneralFuse` 与 `EditCurve` 放样及读回 |
| `geometry.multi_wing` | `WING` + `BlendWingSect`（[WingGeom.h:37](../../src/geom_core/WingGeom.h)）+ NACA4/5/6、`Biconvex`、`Wedge`、`CST` + `SS_CONTROL` | 是 | 部分（缺 `BlendWingSect` 与超薄双弧/菱形便捷封装） | 部分（常规翼与舵面已验证） | `WingSect` 继承自 `BlendWingSect`，整翼属单一 `WING` 部件，**不可拆入不同几何集** |
| `geometry.flow_duct` | `BODYOFREVOLUTION`（[BORGeom.cpp:16-52](../../src/geom_core/BORGeom.cpp)，`BOR_FLOWTHROUGH` + 原生 `A0`/`Amin`/`Ae`/`AminW`，已桥接 [live_api_table.inc:306](../../web/wasm/engine/live_api_table.inc)）；`STACK` + `GeomEngine`（[GeomEngine.cpp:18](../../src/geom_core/GeomEngine.cpp)，已桥接 `live_api_table.inc:479`） | 是 | 否（`vspkit` 与 `inspectionSummary` 尚未封装） | 否 | **严格区分**：仅 `BOR` 支持原生直接读回 `A0`/`Amin`/`Ae` 与**流道几何扩张比** $\sigma_{\text{geom}} = A_e / A_{\min}$；`STACK` 仅提供进排气站位，非圆流道面积须经 `PlanarSlice` 或截面积分估算并标明方法 |
| `geometry.rotor_unit` | `PROP`（`PROP_BLADES`/`PROP_DISK`）+ `ActuatorDisk`（[VSPAEROMgr.h:231](../../src/geom_core/VSPAEROMgr.h)）+ `BladeElement` | 是 | 部分（`add_prop`、`configure_actuator_disk` 已有） | 部分（孤立旋翼/激励盘已验证） | 缺涵道内同轴安装、桨尖间隙校验及与 `BOR` 联动封装 |
| `geometry.joint` & `geometry.bay` | `HINGE`（`JointRole`，[HingeGeom.h:16](../../src/geom_core/HingeGeom.h)）+ `CONFORMAL` + `GEAR` + `CLONE`（[Vehicle.cpp:442](../../src/geom_core/Vehicle.cpp)） | 是 | 否（仅支持底层 `AddGeom`） | 否 | 需在 `vspkit` 封装关节姿态切换与 `CONFORMAL` 保形腔体，并在 `inspectionSummary.ts` 补齐读回 |
| `geometry.audit` | `GeometryAnalysis` + `SurfaceIntersection` + `PlanarSlice` + `WaveDrag` | 是 | 部分（单姿态分析已有） | 部分 | 多姿态净距审计按 `ClearancePair.sample_poses`（离散采样姿态集）与显式部件对范围执行，**不声称连续运动包络无碰撞** |

### 4.3 通用物理能力清单（统一符号，消除歧义）

| Capability ID | 核心职责、符号约定与适用域边界 |
| --- | --- |
| `physics.mission` | 积分 `MissionSpec` + `PropulsionNetwork` 多航段质量/能量闭合；早期筛选接受有来源的解析极曲线，原生证据闭合强制消费已验证的气动回执（对齐 [multidisciplinary.py:85-104](../../agent/backend/app/agent3/design/multidisciplinary.py)）。放宽 `altitude_m` 校验至 `50,000 m`（复用现有 `atmosphere.py`） |
| `physics.ducted_fan` | 独立于几何的 1D 动量涵道模型：明确使用**涵道动量扩散比** $\sigma_{\text{duct}} = A_e / A_{\text{disk}}$（区分于 `BOR` 几何扩张比 $\sigma_{\text{geom}} = A_e / A_{\min}$），计算 $P_{\text{ideal,duct}} = T^{3/2}/\sqrt{4\sigma_{\text{duct}}\rho A_{\text{disk}}}$，叠加显式 `figure_of_merit` 与桨尖间隙折损；明确标注不含唇口分离与内部粘性 CFD |
| `physics.mass_cg` | 汇总 `comp_mass`、能源/载荷与一阶载荷驱动结构重量惩罚（翼根弯矩/展弦比/过载），输出多角点 `CGEnvelopePoint` 与惯性张量 |
| `physics.control_allocation` | 广义 $6\times m$ 执行器控制分配（气动舵面 + 差动推力 + 推力矢量 + 倾转角），输出力/力矩残差、舵偏饱和余量、配平阻力代价，并区分自然静稳定与放宽静稳定（RSS/开环倍幅时间） |
| `physics.vortex_lift` | 大后掠翼/边条翼一阶 Polhamus 前缘吸力类比涡升力修正，明确声明不含涡破裂与失速分离 |
| `physics.validity` | 按单个 `EvidenceItem` 结合已激活 Trait 的 `validity.yaml` 生成 `ItemValidity` |

### 4.4 通用视觉闭环能力（`vision.*`）与新增依赖

基于现有 [media.py](../../agent/backend/app/agent3/media.py) 与 [render_tool.py](../../agent/backend/app/agent3/design/render_tool.py) 扩展：

1. **新增后端依赖**：[pyproject.toml](../../agent/backend/pyproject.toml) 当前仅包含 `numpy`，不含图像编解码库。实施 Slice A 时需显式向 `pyproject.toml` 与 `uv.lock` 添加 `pillow`（用于安全读取 PNG/JPEG 像素矩阵、确定性轮廓提取与红蓝叠加图生成），严禁在未锁依赖下隐式导入。
2. **Vision Router**：扩展 [capabilities.py](../../agent/backend/app/models/capabilities.py)，支持主模型自带视觉（`WEBVSP_AGENT_VISION=1`）或独立配置视觉子模型（`WEBVSP_VISION_MODEL` / `WEBVSP_VISION_BASE_URL`），向纯文本主模型返回结构化 `ReferenceVisualSpec` 与 `VisualDiffReport`。
3. **`vision.reference_extract`**：逐图构建 `ReferenceImageObservation`；正交三视图走确定性轮廓比例量测，透视照片/草图走 VLM 语义提取；无尺度草图允许先生成 `unscaled_proportional` 比例模型，在人工确认尺度后再解锁物理分析。
4. **`vision.visual_diff`**：`vsp_render` 输出无透视畸变的正交轮廓图；后端按图归一化外接框计算 `silhouette_iou`，并**分开报告 `scale_error_frac`**；默认预算为 **3 轮**，达到预算时自动交付历史最优已验证候选并如实报告剩余误差，绝不陷入死循环。

---

## 5. Layer 3：可插拔声明式扩展层（分类合并、版本锁定与部署打包）

### 5.1 目录结构、部署打包与评测冻结

```text
agent/packs/
  registry.py                      # 启动自动扫描、Schema 校验、能力版本与冲突检查
  traits/<trait_id>/
    pack.yaml                      # id, version, summary, required_capabilities, required_user_decisions
    schema.json                    # 扩展配置 Schema
    rules.yaml                     # 按规则类型分类声明（numeric_bounds / set_policy / method_assumptions / failure_modes）
    checks.yaml                    # 确定性审计断言清单
    validity.yaml                  # 适用域边界与缺失证据模板
    guidance.md                    # 极简工程方法卡（<= 2,000 B）
    eval-cases/                    # 独立回归夹具
  blueprints/<blueprint_id>.yaml   # 严格分列 traits + capabilities + topology_skeleton + eval_case
```

**部署与评测同步纳入（缺一不可）**：
- 更新 [agent.Dockerfile:12-14](../../deploy/docker/agent.Dockerfile)，新增 `COPY --chown=webvsp:webvsp agent/packs/ /app/packs/` 并赋权 `chmod -R a+rX /app/packs`，后端通过与 `_builtin_source()` 相同的双路径解析支持宿主机与容器。
- 更新 [evaluation_source.py:13,27](../../agent/evals/evaluation_source.py)，将 `'agent/packs'` 加入 `source_digest` 与 `freeze_source` 目录元组，保证评测摘要与冻结快照覆盖全部 Pack。

### 5.2 按规则类型定义的确定性合并策略（禁止静默覆盖）

当任务同时激活多个 Trait Pack 时，`PackRegistry.compose(trait_ids)` 按规则类别执行确定性合并，并将 `locked_packs: [{id, version, sha256}]` 持久化写入 `EngineeringTaskStore`（保障检查点续跑完全可复现）：

| 规则类别 | 合并策略 | 冲突处理 |
| --- | --- | --- |
| 数值约束区间（如静裕度、最大马赫数、净距上下限） | **区间交集**（取最大下界、最小上界） | 若交集为空，抛出 `PACK_RULE_CONFLICT`，列出双方 `pack_id@version` 与冲突字段 |
| 适用域边界（按 `(method, axis)` 索引） | **取最窄有效域** | 若有效域为空，标记该方法在当前组合下不可用并列出出处 |
| 审计检查项、必问清单、失效模式、缺失证据模板 | **按规则 ID 去重并集** | 同 ID 定义不同时抛出 `PACK_RULE_CONFLICT` |
| 几何集合策略（`set_policy`）与互斥方法前提 | **必须一致，禁止静默覆盖** | 冲突时拒绝静默合并，返回双方出处，要求 Blueprint 显式裁决或由用户确认 |

### 5.3 初始正交 Trait Pack 与合规集合规则

| Trait ID | 正交工程维度 | 关键规则与 OpenVSP 合规约束 |
| --- | --- | --- |
| `image_reference_alignment` | 多模态看图参考建模 | 逐图记录坐标与不确定度；允许无尺度先出比例模型；激活 Stage 2 内 `visual_diff` 预算（≤3 轮） |
| `wing_body_blending` | 边条翼 LERX / 翼身融合 | **OpenVSP 集合合规规则**：同一 `WING`（含 `BlendWingSect`）不可拆入两个几何集；须采用（a）独立机身/融合体（`FUSELAGE`/`STACK`）进 `GeomSet` + 独立升力面（`WING`）进 `ThinGeomSet`，或（b）整翼统一走单一 Panel/VLM 集合 |
| `vtol_rotor_duct` | 旋翼/涵道垂直起降 | 盘载荷、悬停与 OEI 约束；区分 $\sigma_{\text{geom}}$ 与 $\sigma_{\text{duct}}$；强制挂接 `physics.ducted_fan`；校验桨尖间隙上下限 |
| `tilt_kinematics` | 倾转机构多姿态 | 声明 `HINGE` 姿态表并在 `sample_poses` 执行净距扫描；过渡段标注假设来源 |
| `supersonic_area_rule` | 跨/超声速高速气动 | 薄翼型、`PlanarSlice`/`WaveDrag` 面积律；军推/加力双态推进；跨声速激波发散强制标红 |
| `vortex_lift_delta` | 大后掠三角翼/边条涡升力 | 可选 Polhamus 一阶修正；强制声明不含涡破裂与失速分离 |
| `low_observable_shaping` | 低可观测外形特征 | 棱线截面、升力面边缘平行度检查、内置 `CONFORMAL` 腔体包络；强制声明非电磁 RCS 仿真 |
| `relaxed_static_stability` | 放宽静稳定与多舵面混控 | 亚/超声速焦移对比；多执行器控制分配饱和裕度与开环倍幅时间 |
| `hybrid_energy_closure` | 混动与多能源任务闭合 | `power_split` 守恒、电池 C-rate 热限制、燃油与电池质量同步迭代 |

### 5.4 Blueprint 规范与 Schema 预算约束

Blueprint 严格分列 `traits`、`capabilities` 与 `topology_skeleton`（`"like"` 仅表示公开资料或参考图下的概念外形参考）。

```yaml
id: j20-like-concept
label: Canard-delta stealth concept (public-reference shaping baseline)
traits:
  - wing_body_blending
  - supersonic_area_rule
  - vortex_lift_delta
  - low_observable_shaping
  - relaxed_static_stability
capabilities:
  - geometry.loft_body
  - geometry.multi_wing
  - geometry.flow_duct
  - geometry.bay
  - geometry.audit
  - analysis.vspaero
  - analysis.wave_drag
  - physics.control_allocation
```

**Schema 预算护栏（当前余量 230 B）**：[tools_impl.py:122-123](../../agent/backend/app/agent3/tools_impl.py) 的 `knowledge(action="skill_load")` 已具备 `name`、`section`、`reference` 字段。引入 Pack 加载时，优先采用极简设计（例如 `knowledge` 新增 `pack_load` 复用 `name`/`reference` 字段，仅增少量枚举字节，或同步压缩冗余描述），确保 `measure_tool_schemas.py` 始终通过 `15 tools` 与 `<= 28,000 B` 门禁。

---

## 6. Layer 4：阶段门控通用状态机与验收边界

### 6.1 四阶段门控流程（明确“早期解析筛选”与“原生证据闭合”分离）

```text
Stage 1 [定题与初筛]
  需求解析 → (有参考图时) vision.reference_extract 逐图提取与尺度确认
  → 约束缺口与假设账本 → Trait 组合与冲突校验(锁定 pack 版本/SHA)
  → (多候选时) 使用有来源解析极曲线做一阶约束与任务筛选

Stage 2 [几何定型闭环]
  原语参数化建模 → geometry.audit(离散采样姿态净距/干涉/面积律/包络)
  ↔ (有参考图时) vision.visual_diff 校准(预算≤3轮，分开报告 IoU 与尺度误差)
  → 锁定冻结快照 SHA（若仅做无尺度比例外形，可在此诚实交付 L1）

Stage 3 [原生多学科定性]  ← 严格遵守先气动后原生任务闭合
  MassCgModel(原生质量 + 结构惩罚 + CG 包线)
  → 原生分析(vspaero_sweep / stability / wave_drag / parasite_drag / bem)
  → ControlAllocator 多舵面配平与操稳评估
  → 原生证据耦合任务闭合(couple_mission → close_mission)
  （若任一几何或工况变更，按依赖图仅重算受影响证据项）

Stage 4 [逐项适用域审查与交付]
  按 EvidenceItem 逐条运行 ValidityEngine
  → 输出外形相似度/尺度误差/几何置信度 + 逐项工程证据与残差 + 缺失高保真项
```

### 6.2 验收策略划分（外形参考 vs 通用工程物理）

- **公开战机概念参考（F-16 / 幻影 2000 / J-20 风格）**：验收范围严格限定为**公开外廓对齐、关键比例误差、原生部件读回（如融合翼、进气道站位、内置腔体、控制面）与合法集合配置**，不伪造真实军机气动/隐身/推力数据。
- **气动、推进与控制物理能力**：统一用**具有独立可复现参考数据的通用工程夹具**验收（如标准常规翼 VLM 独立复算、已知扩散比涵道 1D 动量解析基准、已知导数矩阵的多舵面控制分配基准、标准电池/燃油任务积分闭环）。

---

## 7. 收窄后的分阶段实施顺序

遵循“先稳底座 → 两条最小垂直切片验真 → 再横向铺开”的务实顺序：

| 阶段 | 前置条件 | 核心范围与关键验证 |
| --- | --- | --- |
| **Stage 0（底座收口）** | 进行中 | 完成 [FIXED_WING_EXECUTION_PLAN.md](FIXED_WING_EXECUTION_PLAN.md) Batch 1（已通过）→ Batch 2 → Batch 3，确保工具契约、防复读、预算熔断、VSPAERO 集合诊断与沙箱稳定 |
| **Slice A（视觉闭环最小端到端切片）** | Stage 0 完成 | 引入 `pillow` 依赖；落地逐图 `ReferenceVisualSpec`、`PerViewVisualDiff`、Vision Router 与确定性正交三视图量测；用**一张带比例尺的正交参考图**完整贯通：`上传 → 量测 → 建模 → 同视角叠加(IoU 与尺度误差分报) → 冻结 → 独立复开` |
| **Slice B（零蓝图可插拔最小切片）** | Stage 0 完成 | 落地 `CapabilityRegistry`、`PackRegistry`（含分类合并冲突报错、`locked_packs` 持久化、Docker 与 `evaluation_source.py` 打包冻结）、`knowledge` 轻量加载（守住 `<= 28,000 B`）与逐项 `EvidenceBundle`；用**一个无预设 Blueprint 的构型**验证纯 Trait 组合 + 通用原语建模 + 独立复开 |
| **Stage 1（通用几何原语与全类型读回）** | Slice A + B 通过 | 落地 `vspkit_components.py`（`loft_body`/`multi_wing`/`flow_duct`/`rotor_unit`/`joint`/`bay`/`audit`）与 `inspectionSummary.ts` 全类型深读（如实区分 `BOR` 面积读回与 `STACK` 进排气站位）；补齐冻结模型独立复开回归 |
| **Stage 2（通用物理引擎与跨构型持续评测）** | Stage 1 通过 | 落地 `MissionSpec`/`PropulsionNetwork` DAG（含 `physics.ducted_fan`、混动、双态喷推、50 km 校验放宽与旧 `MissionInput` 适配层）、一阶结构重量惩罚、广义 $6\times m$ `ControlAllocator`（含 RSS）与 Polhamus 涡升力；建立**通用物理夹具 + 多构型/公开外形参考**持续评测矩阵 |
