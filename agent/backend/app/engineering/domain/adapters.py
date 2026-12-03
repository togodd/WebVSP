"""Lossless legacy projection with an explicit compatibility context, never guessed priors.

Old aerodynamic/mass-closure settings have no fields in MissionSpec. They are kept
as a sourced JSON assumption; unsupported network changes are rejected on reverse
projection rather than silently dropping hybrid/failure or afterburner semantics.
"""
import hashlib
import json

from .mission import MissionSpec, MissionSegmentSpec, SourcedAssumption
from .propulsion import EnergySource, PowertrainNode, PropulsorUnit, PowerEdge, PropulsionNetwork


def _digest(network):
    return hashlib.sha256(network.model_dump_json().encode()).hexdigest()


def from_legacy(value):
    from app.engineering.mission import MissionInput
    legacy=MissionInput.model_validate(value) if isinstance(value,dict) else value
    sources,nodes,props,edges=[],[],[],[]
    for key,model in legacy.propulsion.items():
        electric=model.kind=='electric'; jet=model.kind=='jet_fuel'
        source,engine,prop='source_'+key,'engine_'+key,'prop_'+key
        sources.append(EnergySource(id=source,kind='battery' if electric else 'jet_fuel' if jet else 'avgas',
            specific_energy_wh_kg=legacy.battery_specific_energy_wh_kg if electric else None,
            usable_fraction=legacy.battery_usable_fraction if electric else 1.,reserve_fraction=0.,source=model.source))
        nodes.append(PowertrainNode(id=engine,kind='electric_motor' if electric else 'turbojet' if jet else 'piston_engine',
            efficiency=model.efficiency, rated_power_w=model.rated_power_w, rated_thrust_n=model.rated_thrust_n,
            bsfc_kg_kwh=model.bsfc_kg_kwh,tsfc_kg_n_s=model.tsfc_kg_n_s,
            density_lapse_exp=model.density_lapse_exponent,mach_lapse_coeff=model.mach_lapse_coefficient,source=model.source))
        props.append(PropulsorUnit(id=prop,kind='jet_nozzle' if jet else 'open_prop'))
        edges.extend([PowerEdge(from_id=source,to_id=engine,transmission_efficiency=1.),PowerEdge(from_id=engine,to_id=prop,transmission_efficiency=1.)])
    network=PropulsionNetwork(sources=sources,nodes=nodes,propulsors=props,edges=edges)
    segments=[MissionSegmentSpec(id='segment_'+str(i),mode={'wing':'wing_cruise','hover':'hover','prescribed':'prescribed'}[s.mode],
        duration_s=s.duration_s,altitude_start_m=s.altitude_m,speed_mps=s.speed_mps,climb_rate_mps=s.climb_rate_mps,
        load_factor=s.load_factor,power_split={'source_'+s.propulsion_ref:1.}) for i,s in enumerate(legacy.segments)]
    spec=MissionSpec(objective=legacy.aircraft_class,payload_kg=legacy.payload_kg,
        takeoff_mode='vtol' if any(s.mode=='hover' for s in legacy.segments) else 'ctol',segments=segments,
        assumptions=[SourcedAssumption(key='legacy_mission_input',value=legacy.model_dump_json(),source='computed',note='Lossless old aerodynamic and sizing settings; explicit compatibility context.'),
                     SourcedAssumption(key='legacy_network_sha256',value=_digest(network),source='computed',note='Refuse unsupported network changes on reverse projection.')])
    return spec,network


def to_legacy(spec: MissionSpec,network: PropulsionNetwork):
    from app.engineering.mission import MissionInput
    context={a.key:a.value for a in spec.assumptions}
    if context.get('legacy_network_sha256')!=_digest(network) or 'legacy_mission_input' not in context:
        raise ValueError('Legacy adapter requires its original network and explicit legacy sizing/aero context')
    raw=json.loads(context['legacy_mission_input'])
    if len(raw['segments'])!=len(spec.segments): raise ValueError('Legacy projection cannot discard/add segment semantics')
    if spec.constraints or spec.crew_or_pax:
        raise ValueError('Legacy projection cannot represent constraints or crew count')
    raw['aircraft_class']=spec.objective
    raw['payload_kg']=spec.payload_kg
    for i,(old,new) in enumerate(zip(raw['segments'],spec.segments)):
        if new.id!='segment_'+str(i) or new.mode not in {'wing_cruise','hover','prescribed'} or new.distance_m or new.mach or new.payload_drop_kg or new.afterburner or new.failure_case_id or new.use_peak_power or new.reserve or new.kinematic_state!='cruise' or new.altitude_end_m is not None:
            raise ValueError('Mission has semantics not representable by legacy MissionInput')
        if new.power_split!={'source_'+old['propulsion_ref']:1.}: raise ValueError('Legacy propulsion cannot represent hybrid power_split')
        old.update(duration_s=new.duration_s,altitude_m=new.altitude_start_m,speed_mps=new.speed_mps or 0.,
                   climb_rate_mps=new.climb_rate_mps,load_factor=new.load_factor,mode={'wing_cruise':'wing','hover':'hover','prescribed':'prescribed'}[new.mode])
    return MissionInput.model_validate(raw)
