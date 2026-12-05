"""DAG energy bookkeeping with explicit terminal demand and source split.

Demands are aggregate shaft W (all non-jet terminals) or N (jet nozzles).
At a mixed terminal power_split describes delivered-output shares. A source must
have one active path to that terminal; ambiguous routing needs an explicit design
change, never an implicit dispatch prior. BSFC refers to converter shaft output.
"""
from .physics_models import NetworkInput
from .physics import evidence
from app.engineering.atmosphere import standard_atmosphere
import itertools
import networkx as nx


def active_paths(network,terminal,failed):
    graph=nx.DiGraph()
    graph.add_nodes_from(item.id for item in [*network.sources,*network.nodes,*network.propulsors] if item.id not in failed)
    edges={(edge.from_id,edge.to_id):edge for edge in network.edges
           if edge.from_id not in failed and edge.to_id not in failed}
    graph.add_edges_from(edges.keys())
    result={}
    for source in network.sources:
        if source.id==terminal and source.id in graph:
            result[source.id]=[[]]
        elif source.id not in graph or terminal not in graph:
            result[source.id]=[]
        else:
            # A second simple path is enough to prove ambiguity; stop enumerating.
            result[source.id]=[[edges[(a,b)] for a,b in zip(path,path[1:])]
                               for path in itertools.islice(nx.all_simple_paths(graph,source.id,terminal),2)]
    return result


def failed_nodes(network,case_id):
    if case_id is None: return set()
    case=next((c for c in network.failure_cases if c.id==case_id),None)
    if case is None: raise ValueError('Unknown failure case')
    return set(case.failed_node_ids)


def propulsion_network(a: NetworkInput):
    sources={s.id:s for s in a.network.sources}; nodes={n.id:n for n in a.network.nodes}; props={p.id:p for p in a.network.propulsors}
    if a.demands.keys()-props.keys(): raise ValueError('Unknown propulsion terminal')
    if a.power_split and (a.power_split.keys()-sources.keys() or abs(sum(a.power_split.values())-1)>1e-6):
        raise ValueError('power_split must use known sources and sum to 1')
    failed=failed_nodes(a.network,a.failure_case_id)
    node_load={name:0. for name in nodes}; source_power={name:0. for name in sources}; fuel={name:0. for name in sources}
    unmet={}; violations=[]
    for terminal,demand in a.demands.items():
        paths=active_paths(a.network,terminal,failed)
        reachable=[name for name,p in paths.items() if p]
        split=a.power_split or ({reachable[0]:1.} if len(reachable)==1 else {})
        if not split and demand:
            if not reachable: unmet[terminal]=demand; continue
            raise ValueError('Multiple sources require explicit delivered-output power_split')
        if any(len(paths.get(name,[]))>1 for name in split): raise ValueError('Ambiguous parallel source path; provide an unambiguous network')
        for source_id,fraction in split.items():
            if not paths.get(source_id): unmet[terminal]=unmet.get(terminal,0)+demand*fraction; continue
            flow=demand*fraction
            path=paths[source_id][0]
            jet=props[terminal].kind=='jet_nozzle'
            fuel_converters=[]
            path_burn=0.
            for edge in reversed(path):
                flow/=edge.transmission_efficiency
                if path_burn: path_burn/=edge.transmission_efficiency
                if edge.from_id in nodes:
                    node=nodes[edge.from_id]
                    node_load[node.id]+=flow
                    if node.kind in {'turbojet','turbofan'}:
                        tsfc=node.afterburner_tsfc_kg_n_s if a.afterburner else node.tsfc_kg_n_s
                        if tsfc is None: raise ValueError('Jet mode requires an explicit matching TSFC')
                        path_burn+=flow*tsfc*a.duration_s
                        fuel_converters.append(node.id)
                    elif node.bsfc_kg_kwh is not None:
                        path_burn+=flow/1000*node.bsfc_kg_kwh*a.duration_s/3600
                        fuel_converters.append(node.id)
                    flow/=node.efficiency
            fuel[source_id]+=path_burn
            if fuel_converters and path[0].to_id!=fuel_converters[0]: raise ValueError('Fuel consumption converter must directly follow its fuel source')
            if jet and sources[source_id].kind=='battery': raise ValueError('Battery cannot supply fuel mass to a jet nozzle')
            if len(fuel_converters)>1: raise ValueError('A source path may contain only one fuel-consumption converter')
            if not jet: source_power[source_id]+=flow
            if sources[source_id].kind not in {'battery','solar_array'} and not fuel_converters:
                specific=sources[source_id].specific_energy_wh_kg
                if specific is None: raise ValueError('Fuel path requires BSFC or a sourced specific energy')
                fuel[source_id]+=flow*a.duration_s/(3600*specific)
            if sources[source_id].kind in {'battery','solar_array'} and fuel_converters:
                raise ValueError('Electrical source cannot acquire fuel consumption')
    atmosphere=standard_atmosphere(a.altitude_m); rho0=standard_atmosphere(0)['density_kg_m3']
    ratings={}
    for name,node in nodes.items():
        if name in failed: continue
        lapse=(atmosphere['density_kg_m3']/rho0)**node.density_lapse_exp*max(0,1-node.mach_lapse_coeff*a.mach)
        jet=node.kind in {'turbojet','turbofan'}
        if jet:
            rating=node.afterburner_thrust_n if a.afterburner else node.rated_thrust_n
        else:
            rating=(node.rated_power_w if a.use_peak_power else node.continuous_power_w or node.rated_power_w)
            if a.use_peak_power and node.continuous_power_w is not None and node_load[name]>node.continuous_power_w:
                if node.max_peak_duration_s is None or a.duration_s>node.max_peak_duration_s: violations.append(name+': peak duration exceeded')
        if rating is None and node_load[name]>0: raise ValueError('Active converter requires an explicit power/thrust rating: '+name)
        ratings[name]=(rating or 0)*lapse
        if node_load[name]>ratings[name]+1e-8: violations.append(name+': rating exceeded')
    energy={}; source_limits={}
    for name,source in sources.items():
        energy[name]=source_power[name]*a.duration_s/3600 if source.kind=='battery' else 0.
        if source.kind=='battery' and source_power[name]>0:
            if source.mass_kg is None or source.specific_energy_wh_kg is None or source.max_c_rate is None:
                raise ValueError('Battery demand requires mass, specific energy and continuous C-rate')
            peak=a.use_peak_power and source.peak_c_rate is not None
            rate=source.peak_c_rate if peak else source.max_c_rate
            limit=source.mass_kg*source.specific_energy_wh_kg*rate
            source_limits[name]=limit
            if peak and source_power[name]>source.mass_kg*source.specific_energy_wh_kg*source.max_c_rate and a.duration_s>source.max_peak_duration_s:
                violations.append(name+': peak C-rate duration exceeded')
            if energy[name]>source.mass_kg*source.specific_energy_wh_kg*source.usable_fraction*(1-source.reserve_fraction)+1e-8:
                violations.append(name+': battery usable energy exceeded')
            if source_power[name]>limit+1e-8: violations.append(name+': battery C-rate exceeded')
        if source.continuous_power_w is not None and source_power[name]>source.continuous_power_w+1e-8:
            violations.append(name+': source continuous power exceeded')
        if source.kind=='solar_array' and source.continuous_power_w is None and source_power[name]>0:
            raise ValueError('Solar input requires an explicit continuous power bound')
        if fuel[name]>0 and source.mass_kg is None: raise ValueError('Fuel inventory mass is required for capacity verification')
        if source.mass_kg is not None and fuel[name]>source.mass_kg*(1-source.reserve_fraction)+1e-8:
            violations.append(name+': fuel inventory exceeded')
    metrics={'feasible':not violations and not any(v>1e-8 for v in unmet.values()),
        'electrical_energy_wh':sum(energy.values()),'fuel_burn_kg':sum(fuel.values())}
    return {**metrics,'source_energy_wh':energy,'source_fuel_kg':fuel,'source_input_power_w':source_power,
        'source_power_limits_w':source_limits,'node_output_demand':node_load,'node_effective_ratings':ratings,
        'unmet_terminal_demand':unmet,'violations':violations,'failed_node_ids':sorted(failed),
        'density_kg_m3':atmosphere['density_kg_m3'],
        'evidence_item':evidence(a,'propulsion','propulsion_network','hybrid_network_closed',metrics,
            ['thermal_transients','installed_engine_maps','energy_management_dynamics'],
            {'network':'unique active source path per terminal; supplied output fractions; rated shaft BSFC or thrust TSFC; no regeneration'})}
