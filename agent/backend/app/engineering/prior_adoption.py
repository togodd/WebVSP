"""Whitelisted mission-input adoption and auditable deterministic derivations."""
from __future__ import annotations

from collections import Counter
import math
from typing import Callable, Literal

from pydantic import BaseModel, Field

from .domain import Strict, Positive, Digest, StableID


class PriorConditions(Strict):
    object_level: Literal['pack', 'cell', 'open_prop_static', 'aircraft_class', 'airfoil_2d', 'method']
    operating_mode: Literal['nominal_energy', 'static', 'cruise', 'hover', 'transition']
    installation: Literal['unspecified', 'open_prop', 'ducted'] = 'unspecified'
    temperature_k: Positive | None = None
    state_of_charge: float | None = Field(default=None, ge=0, le=1)


class PackAssembly(Strict):
    cell_count: int | None = Field(default=None, ge=1, le=100000)
    assembled_pack_mass_kg: Positive | None = None
    user_input_ref: str | None = Field(default=None, min_length=1, max_length=300)


class PriorSelection(Strict):
    value: Positive
    reason: str = Field(min_length=1, max_length=500)


class PriorOverride(Strict):
    value: Positive
    reason: str = Field(min_length=1, max_length=500)
    user_input_ref: str = Field(min_length=1, max_length=300)
    previous_artifact_ref: str | None = Field(default=None, min_length=1, max_length=160)


class PriorBinding(Strict):
    card_id: StableID
    source_id: StableID
    version: str = Field(pattern=r'^\d+\.\d+\.\d+$')
    card_sha256: Digest
    original_sha256: Digest
    release_sha256: Digest
    mode: Literal['direct', 'cell_to_pack']
    target_source_id: str = Field(min_length=1, max_length=64)
    target_field: Literal['specific_energy_wh_kg']
    conditions: PriorConditions
    assembly: PackAssembly | None = None
    selection: PriorSelection | None = None
    override: PriorOverride | None = None


class ExplicitAssumption(Strict):
    parameter_path: str = Field(min_length=1, max_length=500)
    reason: str = Field(min_length=1, max_length=500)
    user_input_ref: str | None = Field(default=None, min_length=1, max_length=300)


class PriorAdoptionError(ValueError):
    def __init__(self, code, path, reason, next_action):
        super().__init__(reason)
        self.code = code
        self.report = {'parameter_path': path, 'reason': reason, 'next_action': next_action,
                       'validation_status': 'unverified', 'integration_performed': False}


def _reject(code, path, reason, next_action='Query the exact built-in card ID and supply its current complete lock and matching conditions.'):
    raise PriorAdoptionError(code, path, reason, next_action)


def input_ledger(parsed) -> list[dict]:
    """model_fields_set preserves supplied values even when they equal defaults."""
    rows = []

    def walk(value, path='', default=False):
        if isinstance(value, BaseModel):
            for name in type(value).model_fields:
                if not path and name in {'prior_bindings', 'assumptions'}:
                    continue
                walk(getattr(value, name), f'{path}.{name}' if path else name,
                     default or name not in value.model_fields_set)
        elif isinstance(value, dict):
            for name, child in value.items():
                walk(child, f'{path}.{name}', default)
        elif isinstance(value, list) and any(isinstance(child, BaseModel) for child in value):
            for index, child in enumerate(value):
                address = f'id={child.id}' if hasattr(child, 'id') else str(index)
                walk(child, f'{path}[{address}]', default)
        elif value is not None:
            rows.append({'parameter_path': path, 'classification': 'contract_default' if default else 'user_input',
                         'value': value})

    walk(parsed)
    by_path = {row['parameter_path']: row for row in rows}
    for assumption in parsed.assumptions:
        row = by_path.get(assumption.parameter_path)
        if row is None or row['classification'] == 'contract_default':
            _reject('ASSUMPTION_INPUT_REQUIRED', assumption.parameter_path,
                    'An explicit assumption must annotate an explicitly supplied input.',
                    'Supply the parameter value and its assumption reason.')
        row.update(classification='explicit_assumption', reason=assumption.reason,
                   user_input_ref=assumption.user_input_ref)
    return rows


def _card_value(card, binding, path):
    if card['kind'] == 'method':
        _reject('PRIOR_KIND_MISMATCH', path, 'A method record cannot supply a numerical energy input.')
    if card['kind'] == 'range':
        bounds = card['value']
        if binding.selection is None:
            _reject('PRIOR_RANGE_SELECTION_REQUIRED', path + '.selection',
                    'A range requires an explicit point and selection reason.',
                    'Supply selection.value within both endpoints and selection.reason, or evaluate both endpoints separately.')
        value = binding.selection.value
        if not bounds[0] <= value <= bounds[1]:
            _reject('PRIOR_SELECTION_OUT_OF_RANGE', path + '.selection.value', 'Selected value is outside the verified range.')
    else:
        if binding.selection is not None:
            _reject('PRIOR_SELECTION_FORBIDDEN', path + '.selection',
                    'Point values and class means retain their recorded statistic.',
                    'Use the recorded point; provide a separate evidenced uncertainty model for any distribution.')
        value = card['value']
    return value


def _locked_card(binding, lookup, path):
    card = lookup(binding.card_id)
    if card is None:
        _reject('PRIOR_NOT_BUILTIN', path + '.card_id', 'No exact verified built-in card has this ID.')
    expected = {key: card[key] for key in ('card_id', 'source_id', 'version', 'card_sha256', 'release_sha256')}
    expected['original_sha256'] = card['source']['original_sha256']
    for name, value in expected.items():
        if getattr(binding, name) != value:
            _reject('PRIOR_LOCK_MISMATCH', path + '.' + name, f'Prior lock differs at {name}.')
    return card


def resolve_bindings(parsed, lookup: Callable, ledger: list[dict]):
    """Resolve all candidates before mutating any actual solver input."""
    resolved = parsed.model_copy(deep=True)
    records, missing, candidates = [], [], []
    sources = {source.id: source for source in parsed.network.sources}
    for index, binding in enumerate(parsed.prior_bindings):
        path = f'prior_bindings[{index}]'
        card = _locked_card(binding, lookup, path)
        source = sources.get(binding.target_source_id)
        target = f'network.sources[id={binding.target_source_id}].{binding.target_field}'
        if source is None or source.kind != 'battery':
            _reject('PRIOR_TARGET_MISMATCH', path + '.target_source_id', 'Specific-energy adoption requires an existing battery source ID.')
        actual_cruise = any(segment.mode in {'wing_cruise', 'wing_climb', 'wing_loiter', 'dash_supersonic', 'maneuver'}
                            for segment in parsed.mission.segments)
        actual_ducted = any(prop.kind == 'ducted_fan' for prop in parsed.network.propulsors)
        if card['object_level'] == 'open_prop_static' and (
                actual_cruise or actual_ducted or binding.conditions.operating_mode != 'static'
                or binding.conditions.installation == 'ducted'):
            _reject('PRIOR_OUT_OF_DOMAIN', path + '.conditions',
                    'The verified open-propeller static measurement is outside cruise/ducted conditions.',
                    'Provide a measurement for the target installation and inflow; keep the input unresolved.')
        if binding.conditions.object_level != 'pack':
            _reject('PRIOR_OBJECT_LEVEL_MISMATCH', path + '.conditions.object_level', 'Battery specific energy is an assembled-pack input.')
        if binding.conditions.operating_mode != 'nominal_energy':
            _reject('PRIOR_CONDITION_MISMATCH', path + '.conditions.operating_mode', 'This target adopts nominal stored energy.',
                    'Specify nominal_energy and provide separate power/thermal evidence for operating limits.')
        domain = card['applicability']
        for name in ('operating_mode', 'installation'):
            declared = domain.get(name)
            if declared is not None and declared != getattr(binding.conditions, name):
                _reject('PRIOR_OUT_OF_DOMAIN', path + '.conditions.' + name, 'Declared use differs from the verified card domain.')
        for name, axis in [('temperature_k', 'temperature_K'), ('state_of_charge', 'soc_fraction')]:
            bounds = domain.get(axis, domain.get(name))
            if isinstance(bounds, list):
                if len(bounds) != 2 or bounds[0] > bounds[1]:
                    _reject('PRIOR_DOMAIN_INVALID', path + '.card_id', 'The card operating interval requires two ordered endpoints.')
                condition = getattr(binding.conditions, name)
                if condition is None:
                    _reject('PRIOR_CONDITIONS_REQUIRED', path + '.conditions.' + name,
                            'The verified card requires this operating condition.', 'Supply the measured condition within the recorded endpoints and units.')
                if not bounds[0] <= condition <= bounds[1]:
                    _reject('PRIOR_OUT_OF_DOMAIN', path + '.conditions.' + name, 'The requested condition is outside the verified interval.')
        value = _card_value(card, binding, path)
        if not math.isfinite(value) or value <= 0:
            _reject('PRIOR_VALUE_INVALID', path + '.card_id', 'Stored-energy adoption requires a finite positive value.')
        if card['unit'] in {'Wh', 'Wh/kg'}:
            original, si = card['value'], card['si_value']
            pairs = zip(original, si) if isinstance(original, list) else [(original, si)]
            if any(not math.isclose(a * 3600., b, rel_tol=1e-10, abs_tol=1e-8) for a, b in pairs):
                _reject('PRIOR_SI_MISMATCH', path + '.card_id', 'Original and SI energy normalization differ.')
        parent_fact = {'parameter_path': path + '.card_value', 'classification': 'verified_prior',
                       'value': card['value'], 'unit': card['unit'], 'card_id': card['card_id'],
                       'card_sha256': card['card_sha256']}
        ledger.append(parent_fact)
        record = {'target_source_id': source.id, 'target_field': binding.target_field,
                  'parameter_path': target, 'binding_index': index, 'mode': binding.mode, 'adoption_status': 'pending',
                  'frozen_prior': card, 'conditions': binding.conditions.model_dump(),
                  'parents': [parent_fact], 'selection': binding.selection.model_dump() if binding.selection else None}
        for name in ('temperature_k', 'state_of_charge'):
            condition = getattr(binding.conditions, name)
            if condition is not None:
                parent = {'parameter_path': path + '.conditions.' + name, 'classification': 'user_input', 'value': condition}
                ledger.append(parent)
                record['parents'].append(parent)
        if binding.selection:
            parent = {'parameter_path': path + '.selection', 'classification': 'user_input', **binding.selection.model_dump()}
            ledger.append(parent)
            record['parents'].append(parent)
        if binding.mode == 'direct':
            if card['object_level'] != 'pack':
                _reject('PRIOR_OBJECT_LEVEL_MISMATCH', path + '.mode',
                        'Direct adoption requires a pack-level specific-energy card.',
                        'For a cell-energy card use cell_to_pack with explicit cell count and measured assembled mass.')
            if binding.assembly is not None:
                _reject('PRIOR_MODE_ARGUMENT_MISMATCH', path + '.assembly', 'Direct pack-card adoption uses the pack-level fact.',
                        'Remove assembly inputs or use cell_to_pack with a verified cell-energy card.')
            if card['applicability'].get('energy_basis') != 'nominal':
                _reject('PRIOR_DEFINITION_MISMATCH', path + '.card_id', 'Direct adoption requires an explicitly nominal pack-energy basis.',
                        'Provide a pack specific-energy card with a verified nominal energy_basis.')
            supported = {'energy_basis', 'operating_mode', 'installation', 'temperature_k', 'temperature_K',
                         'state_of_charge', 'soc_fraction', 'model', 'basis', 'test_conditions', 'definition'}
            if card['applicability'].keys() - supported:
                _reject('PRIOR_CONDITIONS_UNSUPPORTED', path + '.card_id', 'Direct adoption has operating axes outside this typed binding contract.',
                        'Provide a matching nominal-pack fact whose operating conditions can be verified by this contract.')
            if card['unit'] != 'Wh/kg' or card['si_unit'] != 'J/kg':
                _reject('PRIOR_UNIT_MISMATCH', path + '.card_id', 'Direct pack specific energy requires Wh/kg and J/kg.')
            record.update(classification='verified_prior', value=value, unit='Wh/kg', formula='value = verified card point or explicit range selection')
        else:
            if card['object_level'] != 'cell':
                _reject('PRIOR_OBJECT_LEVEL_MISMATCH', path + '.mode', 'Cell-to-pack derivation requires a cell-level energy fact.')
            if card['unit'] != 'Wh' or card['si_unit'] != 'J':
                _reject('PRIOR_UNIT_MISMATCH', path + '.card_id', 'Cell-to-pack energy requires Wh and J.')
            assembly = binding.assembly or PackAssembly()
            parents = {'cell_count': assembly.cell_count, 'assembled_pack_mass_kg': assembly.assembled_pack_mass_kg}
            for name, parent in parents.items():
                if parent is not None:
                    parent_row = {'parameter_path': path + '.assembly.' + name, 'classification': 'user_input',
                                  'value': parent, 'user_input_ref': assembly.user_input_ref}
                    ledger.append(parent_row)
                    record['parents'].append(parent_row)
            energy = assembly.cell_count * value if assembly.cell_count is not None else None
            record.update(nominal_pack_energy_wh=energy, assembled_pack_mass_kg=assembly.assembled_pack_mass_kg,
                          formula='nominal_pack_energy_wh = cell_count * card.value; specific_energy_wh_kg = nominal_pack_energy_wh / assembled_pack_mass_kg')
            absent = [name for name, parent in parents.items() if parent is None]
            if absent:
                for name in absent:
                    missing.append({'parameter_path': path + '.assembly.' + name,
                                    'code': 'PACK_MASS_REQUIRED' if name == 'assembled_pack_mass_kg' else 'CELL_COUNT_REQUIRED',
                                    'reason': 'Deterministic pack derivation requires explicit assembly inputs.',
                                    'next_action': 'Ask for measured assembled pack mass in kg.' if name == 'assembled_pack_mass_kg' else 'Ask for the number of identical cells.'})
                record['adoption_status'] = 'incomplete'
                records.append(record)
                continue
            mass = assembly.assembled_pack_mass_kg
            for name, supplied in [('mass_kg', source.mass_kg), ('initial_energy_masses_kg', parsed.initial_energy_masses_kg.get(source.id))]:
                if supplied is not None and not math.isclose(supplied, mass, rel_tol=1e-9, abs_tol=1e-9):
                    _reject('PRIOR_PACK_MASS_CONFLICT', target.rsplit('.', 1)[0] + '.' + name,
                            'Target source mass and measured assembly mass differ.',
                            'Reconcile measured pack mass with source.mass_kg and initial_energy_masses_kg before recomputing.')
            value = energy / mass
            if not math.isfinite(value) or not math.isfinite(energy):
                _reject('PRIOR_VALUE_INVALID', path + '.assembly', 'Derived pack energy and specific energy must be finite.')
            record.update(classification='derived_from_verified_prior', value=value, unit='Wh/kg')
        if binding.override:
            record.update(derived_value=value, value=binding.override.value, classification='user_input',
                          user_override=binding.override.model_dump())
            value = binding.override.value
        record['adoption_status'] = 'validated'
        records.append(record)
        candidates.append((binding, record))
    conflicts = []
    grouped = {}
    for binding, record in candidates:
        grouped.setdefault(binding.target_source_id, []).append(record)
    for source_id, alternatives in grouped.items():
        values = [row['value'] for row in alternatives]
        if any(not math.isclose(values[0], value, rel_tol=1e-9) for value in values[1:]):
            conflicts.append({'target_source_id': source_id, 'parameter_path': alternatives[0]['parameter_path'],
                              'alternatives': [{'card_id': row['frozen_prior']['card_id'], 'value': row['value'], 'unit': row['unit']}
                                               for row in alternatives],
                              'difference_wh_kg': max(values) - min(values),
                              'next_action': 'Choose one applicable source or request separate scenarios; retain both locked facts.'})
    if missing or conflicts:
        for record in records:
            if record['adoption_status'] == 'validated':
                record['adoption_status'] = 'not_applied'
        return None, records, missing, conflicts
    for binding, record in candidates:
        supplied = sources[binding.target_source_id].specific_energy_wh_kg
        if supplied is not None and not math.isclose(supplied, record['value'], rel_tol=1e-9):
            _reject('PRIOR_VALUE_CONFLICT', record['parameter_path'], 'Supplied specific energy conflicts with the adopted value.',
                    'Remove the conflicting hand-entered value or provide an explicit override with reason and user_input_ref.')
    by_path = {row['parameter_path']: row for row in ledger}
    for binding, record in candidates:
        target_source = next(source for source in resolved.network.sources if source.id == binding.target_source_id)
        target_source.specific_energy_wh_kg = record['value']
        if binding.mode == 'cell_to_pack':
            target_source.mass_kg = binding.assembly.assembled_pack_mass_kg
            mass_path = f'network.sources[id={target_source.id}].mass_kg'
            mass_row = {'parameter_path': mass_path, 'classification': 'user_input', 'value': target_source.mass_kg,
                        'parent_input': f"prior_bindings[{record['binding_index']}].assembly.assembled_pack_mass_kg"}
            by_path[mass_path] = mass_row
        record['adoption_status'] = 'adopted'
        by_path[record['parameter_path']] = {'parameter_path': record['parameter_path'], 'classification': record['classification'],
                                          'value': record['value'], 'unit': 'Wh/kg', 'prior_record': f"prior_provenance[{record['binding_index']}]"}
    ledger[:] = list(by_path.values())
    # Raw bindings are retained in the saved receipt. The solver receives resolved values only.
    resolved.prior_bindings = []
    return resolved, records, [], []


def ledger_summary(rows):
    return dict(Counter(row['classification'] for row in rows))
