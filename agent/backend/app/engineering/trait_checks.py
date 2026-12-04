"""Finite data-only Pack checks. No expressions, imports or code are read from Packs.

The registry validates handler names and JSON Schemas; the evidence/report consumer
runs exactly that Schema before a handler can see runtime parameters.
"""
from __future__ import annotations

import math
import json
from itertools import combinations

from jsonschema import Draft202012Validator


def outcome(status='verified', *, missing=(), errors=(), evidence=None):
    return {'status': 'failed' if errors else 'pending' if missing else status,
            'missing': list(missing), 'errors': list(errors), 'evidence': evidence or {}}


def wing_sets(p, rules):
    if not p.get('memberships') or not p.get('wings'):
        return outcome(missing=['frozen_native_wing_memberships'])
    if rules['set_policy']['same_wing'] != 'one_native_geom_one_representation':
        return outcome(errors=['Unsupported WING representation policy'])
    errors = []
    sets = p['memberships']
    for wing in p['wings']:
        entities = {wing['geom_id'], *wing['blend_entity_ids']}
        owners = [name for name, members in sets.items() if entities.intersection(members)]
        for a, b in combinations(owners, 2):
            # Named geometry sets outside these aerodynamic representations may overlap.
            if {'thin_lifting', 'thick_body'} == {a.removeprefix('stage2_'), b.removeprefix('stage2_')}:
                errors.append(f"WING {wing['geom_id']} entities {sorted(entities)} conflict: {a} versus {b}")
    return outcome(errors=errors, evidence={'memberships': sets, 'wings': p['wings']})


def image_scales(p, rules):
    images = p.get('images', [])
    missing = []
    # A conflict concerns a shared physical reference, not different images' pixel scale.
    refs = {}
    tolerance = p.get('scale_relative_tolerance', 0.)
    for image in images:
        ref = image.get('reference_id')
        if ref and 'reference_length_m' in image:
            refs.setdefault(ref, []).append((image['id'], image['reference_length_m']))
    conflicts = [f'conflicting_image_scale:{ref}:{values}' for ref, values in refs.items()
                 if any(not math.isclose(a[1], b[1], rel_tol=tolerance, abs_tol=0.)
                        for a, b in combinations(values, 2))]
    ready = bool(images) and not conflicts and all(
        i['confirmed'] and (i['projection'] == 'orthographic' or i.get('camera_calibration_ref'))
        and i.get('scale_m_per_px') and i.get('scale_source') for i in images)
    if p.get('absolute_dimensions_requested') and not ready:
        missing = ['absolute_dimensions', 'engineering_conclusions', *conflicts]
    if not images:
        missing.append('per_image_shape_evidence')
    return outcome(missing=missing, evidence={'images': images, 'absolute_dimensions_verified': ready,
                                             'proportional_geometry_allowed': True,
                                             'visual_budget': rules['numeric_bounds']['visual_iterations']})


def duct_areas(p, rules):
    areas = {key: p[key]['value'] for key in ('A0_m2', 'Amin_m2', 'Ae_m2', 'Adisk_m2') if key in p}
    missing = [key for key in ('A0_m2', 'Amin_m2', 'Ae_m2') if key not in areas]
    evidence = {'geometry_areas': p, 'geometry_scope': 'native_or_measured_geometry',
                'ratio_definition': rules['method_assumptions']['duct_ratios'], 'static_estimate_verified': False}
    if 'Ae_m2' in areas and 'Amin_m2' in areas:
        evidence['sigma_geom'] = areas['Ae_m2'] / areas['Amin_m2']
    if 'Ae_m2' in areas and 'Adisk_m2' in areas:
        evidence['sigma_duct'] = areas['Ae_m2'] / areas['Adisk_m2']
    if p.get('static_estimate_requested'):
        if 'Adisk_m2' not in areas:
            missing.append('Adisk_m2_for_static_estimate')
        if not p.get('duct_correction_ref'):
            missing.append('installed_duct_correction_not_open_prop_curve')
        missing.append('separate_physics.ducted_fan_receipt')
    return outcome(missing=missing, evidence=evidence)


def joint_following(p, rules):
    if p.get('layout') == 'fixed':
        return outcome('not_applicable', evidence={'layout': 'fixed', 'joint_decision_required': False})
    if not p.get('joints'):
        return outcome(missing=['native_joint_descendants_and_pose_readbacks'])
    errors, missing = [], []
    tol = p.get('readback_tolerance', 1e-7)  # Numerical readback test tolerance, never a design gap limit.
    for joint in p['joints']:
        poses = joint['poses']
        if len(poses) < 2 or len({pose['angle_deg'] for pose in poses}) < 2:
            missing.append(f"{joint['id']}:two_distinct_native_poses")
            continue
        if not joint['children']:
            errors.append(f"{joint['id']}: no declared following child")
        for child in joint['children']:
            if any(child not in pose['children'] for pose in poses):
                errors.append(f"{joint['id']}: missing declared child {child}")
                continue
            read = [pose['children'][child] for pose in poses]
            changed = any(any(abs(a-b) > tol for key in ('position_m', 'direction')
                              for a, b in zip(read[0][key], row[key])) for row in read[1:])
            if not changed:
                errors.append(f"{joint['id']}: declared child {child} did not follow native hinge")
            gaps = [r['clearance_m'] for r in read if 'clearance_m' in r]
            if gaps and (len(gaps) != len(read) or max(gaps)-min(gaps) > tol):
                errors.append(f"{joint['id']}: relative gap changed for {child}")
    return outcome(errors=errors, missing=missing, evidence={'joints': p['joints'],
        'scope': rules['method_assumptions']['kinematic_audit'], 'test_tolerance': tol})


def mission_energy(p, rules):
    if not p.get('mission_input'):
        return outcome(missing=['mission_input_when_closure_requested'])
    from .physics_models import NetworkMissionInput
    a = NetworkMissionInput.model_validate(p['mission_input'])
    # Source adoption and integration remain owned by prior_adoption/network_mission.
    # This preflight never resolves or trusts a caller's prior lock by itself.
    missing = []
    discharge_segments = []
    for segment in a.mission.segments:
        model = a.segment_models[segment.id]
        for source in a.network.sources:
            if source.kind != 'battery':
                continue
            # Zero prescribed load or explicit zero allocation cannot demand C-rate.
            split = segment.power_split.get(source.id, 1. if len(a.network.sources) == 1 else None)
            if split == 0 or model.prescribed_shaft_power_w == 0:
                continue
            discharge_segments.append(segment.id)
            if source.max_c_rate is None:
                missing.append(f'{segment.id}:{source.id}:continuous_C_rate')
    for binding in a.prior_bindings:
        if binding.mode == 'cell_to_pack' and (not binding.assembly or binding.assembly.assembled_pack_mass_kg is None):
            missing.append(f'{binding.target_source_id}:measured_pack_mass_kg')
    return outcome(missing=missing, evidence={'source_count': len(a.network.sources),
        'discharge_segments': sorted(set(discharge_segments)), 'prior_bindings': [b.model_dump(mode='json') for b in a.prior_bindings],
        'prior_level_rule': rules['method_assumptions']['battery_prior_level'],
        'adoption_and_integration': 'separate_trusted_prior_adoption_required'})


def stability_scope(p, rules):
    if p.get('purpose') == 'geometry_only' or not p:
        if p.get('closed_loop_safety_claim'):
            return outcome(errors=['Geometry cannot establish closed-loop safety'])
        return outcome('not_applicable', evidence={'control_questions_required': False, 'closed_loop_safety': 'unknown'})
    if p.get('closed_loop_safety_claim'):
        # Even an unverified caller label cannot promote a local receipt to safety certification.
        return outcome(errors=[rules['method_assumptions']['rss_evidence_boundary']])
    return outcome(missing=[key for key in ('pose', 'evidence_level', 'evidence_ref') if not p.get(key)] +
                   ['independent_closed_loop_validation'], evidence={**p, 'closed_loop_safety': 'unknown'})


def vortex_calibration(p, rules):
    if not p.get('selected'):
        return outcome('not_applicable', evidence={'coefficient_questions_required': False})
    from .physics import vortex_lift
    from .physics_models import VortexLiftInput
    missing = [key for key in ('physics_input', 'coefficient_source', 'calibration', 'speed_m_s') if key not in p]
    if missing:
        return outcome(missing=missing)
    a = VortexLiftInput.model_validate({**p['physics_input'], 'coefficient_source': p['coefficient_source'],
                                      'calibration': p['calibration'], 'speed_m_s': p['speed_m_s']})
    result = vortex_lift(a)
    cal = p['calibration']
    for key, actual in (('alpha_deg', a.alpha_deg), ('mach', a.mach), ('speed_m_s', p['speed_m_s'])):
        if cal[key][0] > cal[key][1]:
            return outcome(errors=[f'Empty calibration domain {key}'])
        if not cal[key][0] <= actual <= cal[key][1]:
            missing.append(f'outside_sourced_calibration:{key}')
    missing.extend(result['evidence_item']['validity']['out_of_domain_warnings'])
    return outcome(missing=missing, evidence={'first_order_result': result, 'calibration': cal,
        'coefficient_source': p['coefficient_source'], 'domain_class': rules['method_assumptions']['vortex_domain_class'],
        'high_alpha_stall_verified': False})


def wave_scope(p, rules):
    errors = ['Area distribution or area-rule estimate is not full-aircraft performance measurement'] if p.get('full_aircraft_performance_claim') else []
    if p.get('purpose', 'geometry_only') == 'geometry_only':
        return outcome('not_applicable', errors=errors, evidence={'scope': 'area_distribution_geometry_only'})
    missing = [key for key in ('method', 'mach', 'area_distribution_ref', 'wave_drag_ref') if key not in p]
    if p.get('mach', 0) < rules['method_assumptions']['wave_mach_min']:
        missing.append('Mach>=1.2_supersonic_method_admission')
    return outcome(errors=errors, missing=missing, evidence={**p, 'scope': 'condition_specific_estimate'})


def appearance_metadata(p, rules):
    return outcome(errors=['Outline cannot supply numeric electromagnetic_RCS'] if 'rcs_m2' in p else [],
                   missing=[] if p.get('public_sources') and p.get('observable_features') else ['public_appearance_provenance'],
                   evidence={**{k: v for k, v in p.items() if k != 'rcs_m2'},
                             'electromagnetic_RCS': rules['method_assumptions']['shaping_electromagnetic_RCS'],
                             'endpoint': rules['method_assumptions']['shaping_endpoint']})


HANDLERS = {'wing_sets': wing_sets, 'image_scales': image_scales, 'duct_areas': duct_areas,
            'joint_following': joint_following, 'mission_energy': mission_energy,
            'stability_scope': stability_scope, 'vortex_calibration': vortex_calibration,
            'wave_scope': wave_scope, 'appearance_metadata': appearance_metadata}


def run_checks(composition, parameters, *, kind=None):
    try:
        json.dumps(parameters, allow_nan=False)
    except (ValueError, TypeError) as error:
        raise ValueError('PACK_PARAMETER_INVALID: parameters must be finite JSON') from error
    results = []
    known = {card['id'] for card in composition.get('trait_guidance', [])}
    if parameters.keys() - known:
        raise ValueError('PACK_PARAMETER_INVALID: inputs reference an unlocked Trait')
    for card in composition.get('trait_guidance', []):
        data = parameters.get(card['id'], {})
        # The exact on-disk Schema is used here, not a parallel handwritten approximation.
        try:
            Draft202012Validator(card['schema']).validate(data)
        except Exception as error:
            raise ValueError(f"PACK_PARAMETER_INVALID {card['id']}@{card['version']}: {error}") from error
        for check in card['checks']:
            if 'handler' not in check:  # Compatible historical assertion-only metadata.
                continue
            if kind and kind not in check.get('kinds', [kind]) and card['id'] not in parameters:
                continue
            result = HANDLERS[check['handler']](data, composition)
            result.update(check_id=check['id'], pack_id=f"{card['id']}@{card['version']}")
            result['pending_decisions'] = [d['id'] for d in card['required_user_decisions']] if result['status'] == 'pending' and data else []
            results.append(result)
    return results
