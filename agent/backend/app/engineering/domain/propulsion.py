from typing import Literal
from pydantic import Field, model_validator
from . import Strict, Positive, Nonnegative, Efficiency


class EnergySource(Strict):
    id: str = Field(min_length=1, max_length=64)
    kind: Literal["battery", "jet_fuel", "avgas", "hydrogen_tank", "solar_array"]
    mass_kg: Nonnegative | None = None
    specific_energy_wh_kg: Positive | None = None
    usable_fraction: Efficiency = 0.85
    max_c_rate: Positive | None = None
    peak_c_rate: Positive | None = None
    max_peak_duration_s: Positive | None = None
    continuous_power_w: Positive | None = None
    reserve_fraction: float = Field(default=0.1, ge=0, le=0.5)
    source: str = Field(min_length=1, max_length=300)


    @model_validator(mode='after')
    def energy_limits(self):
        if self.peak_c_rate is not None and (self.max_c_rate is None or self.peak_c_rate < self.max_c_rate or self.max_peak_duration_s is None):
            raise ValueError('Peak C-rate requires a continuous rate, a greater/equal peak rate and peak duration')
        if self.kind != 'battery' and any(v is not None for v in (self.max_c_rate,self.peak_c_rate,self.max_peak_duration_s)):
            raise ValueError('C-rate is a battery quantity')
        return self


class PowertrainNode(Strict):
    id: str = Field(min_length=1, max_length=64)
    kind: Literal[
        "electric_motor", "piston_engine", "turboshaft", "turbofan",
        "turbojet", "fuel_cell", "generator", "gearbox", "inverter",
    ]
    rated_power_w: Positive | None = None
    continuous_power_w: Positive | None = None
    max_peak_duration_s: Positive | None = None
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
        if (self.afterburner_thrust_n is None) != (self.afterburner_tsfc_kg_n_s is None):
            raise ValueError('Afterburner requires both thrust and TSFC')
        if self.afterburner_thrust_n and self.rated_thrust_n is None:
            raise ValueError('Afterburner requires dry rated thrust')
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
    sources: list[EnergySource] = Field(min_length=1,max_length=16)
    nodes: list[PowertrainNode] = Field(min_length=1,max_length=64)
    propulsors: list[PropulsorUnit] = Field(min_length=1,max_length=64)
    edges: list[PowerEdge] = Field(min_length=1,max_length=128)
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
        reachable = set(source_ids)
        pending = list(source_ids)
        while pending:
            for target in adjacency[pending.pop()]:
                if target not in reachable:
                    reachable.add(target)
                    pending.append(target)
        if known - reachable:
            raise ValueError(f'Nodes not supplied by an energy source: {sorted(known-reachable)}')
        if len({(e.from_id,e.to_id) for e in self.edges}) != len(self.edges):
            raise ValueError('Duplicate power edges')
        if len({c.id for c in self.failure_cases}) != len(self.failure_cases):
            raise ValueError('Failure case IDs must be unique')
        jets = {n.id for n in self.nodes if n.kind in {'turbojet','turbofan'}}
        nozzles = {p.id for p in self.propulsors if p.kind=='jet_nozzle'}
        fuel = {s.id for s in self.sources if s.kind in {'jet_fuel','avgas','hydrogen_tank'}}
        for edge in self.edges:
            if edge.to_id in jets and edge.from_id not in fuel:
                raise ValueError('Jet engines require direct fuel sources')
            if edge.from_id in jets and edge.to_id not in nozzles:
                raise ValueError('Jet thrust cannot feed a shaft-power node')
            if edge.to_id in nozzles and edge.from_id not in jets:
                raise ValueError('Jet nozzles require a thrust-rated jet engine')
        for case in self.failure_cases:
            missing = [nid for nid in case.failed_node_ids if nid not in known]
            if missing:
                raise ValueError(f"FailureCase {case.id!r} references unknown nodes: {missing}")
        return self
