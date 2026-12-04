"""Strict data-only pack discovery and deterministic, attributed rule composition.

Only safe YAML constructors and JSON-compatible data are accepted; no scripts or evaluation.
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
import re
import yaml

from jsonschema import Draft202012Validator

ALLOWED = {'.json', '.yaml', '.yml', '.md', '.txt', '.csv'}
class DataLoader(yaml.SafeLoader):
    def compose_node(self, parent, index):
        if self.check_event(yaml.AliasEvent):
            raise PackError('PACK_INVALID', 'YAML aliases are not allowed')
        return super().compose_node(parent, index)

    def construct_mapping(self, node, deep=False):
        result = {}
        for key_node, value_node in node.value:
            key = self.construct_object(key_node, deep=deep)
            if not isinstance(key, str) or key in result:
                raise PackError('PACK_INVALID', 'Mapping keys must be unique strings')
            result[key] = self.construct_object(value_node, deep=deep)
        return result


MANIFEST_KEYS = {'id', 'version', 'summary', 'required_capabilities', 'required_user_decisions'}
RULE_KEYS = {'numeric_bounds', 'set_policy', 'method_assumptions', 'failure_modes'}


_UNIT_SUFFIXES = {'deg': 'deg', 'rad': 'rad', 'm': 'm', 'kg': 'kg', 's': 's',
                  'n': 'N', 'w': 'W', 'pa': 'Pa', 'k': 'K', 'hz': 'Hz',
                  'frac': 'fraction'}


def _axis_unit(axis):
    """Keep engineering units next to every applicability interval."""
    if axis.endswith('_m_s'):
        return 'm/s'
    suffix = axis.rsplit('_', 1)[-1] if '_' in axis else ''
    return _UNIT_SUFFIXES.get(suffix, 'dimensionless')


def _applicability(validity):
    """Flatten declared validity domains into complete interval records.

    Numbers stay numbers so no projection can truncate one endpoint into a
    plausible but wrong residual value.
    """
    rows = []
    for rule in validity:
        method = rule.get('method', rule['kind'])
        for axis, interval in rule.get('domains', {}).items():
            rows.append({'method': method, 'axis': axis,
                         'min': interval[0], 'max': interval[1], 'unit': _axis_unit(axis)})
    return sorted(rows, key=lambda row: (row['method'], row['axis']))


def _missing(validity):
    return sorted({item for rule in validity for item in rule.get('missing', [])})


def _next_action(decisions, missing):
    if decisions:
        ids = ', '.join(str(item.get('id')) for item in decisions[:3])
        return f'Check triggers for {ids}; reuse existing answers, measurements or sourced assumptions. Ask only unresolved relevant decisions.'
    if missing:
        return f'Apply this method only inside its declared domains; report {missing[0]} as missing evidence.'
    return 'Apply this method and check its declared rules before modeling.'


class PackError(ValueError):
    def __init__(self, code, message):
        self.code = code
        super().__init__(code + ': ' + message)


def _read(path):
    if path.stat().st_size > 128_000:
        raise PackError('PACK_INVALID', 'Data file exceeds 128 KB')
    try:
        value = yaml.load(path.read_text(), Loader=DataLoader)
        json.dumps(value, allow_nan=False)
        return value
    except (ValueError, TypeError, OSError, yaml.YAMLError) as error:
        raise PackError('PACK_INVALID', f'{path.name}: expected JSON-compatible safe declarative YAML') from error


class PackRegistry:
    def __init__(self, root, capabilities, *, include_blueprints=True):
        self.root, self.capabilities = Path(root), capabilities
        self.traits, self.blueprints = {}, {}
        for path in sorted((self.root / 'traits').iterdir()):
            if not path.is_dir() or path.is_symlink():
                raise PackError('PACK_INVALID', 'Trait entries must be regular directories')
            self._trait(path)
        if not include_blueprints:
            return
        for path in (self.root / 'blueprints').rglob('*'):
            if path.is_symlink() or (path.is_file() and (path.suffix not in ALLOWED or path.stat().st_mode & 0o111)):
                raise PackError('PACK_EXECUTABLE_REJECTED', path.name)
        for path in sorted((self.root / 'blueprints').glob('*.yaml')):
            value = _read(path)
            if set(value) != {'id', 'version', 'traits', 'capabilities', 'topology_skeleton', 'eval_case'}:
                raise PackError('PACK_INVALID', 'Blueprint requires separate traits/capabilities/topology_skeleton')
            if not isinstance(value['topology_skeleton'], dict):
                raise PackError('PACK_INVALID', 'topology_skeleton must be declarative data')
            self.compose(value['traits'])
            for dep in value['capabilities']:
                self.capabilities.require(dep)
            from app.engineering.domain.topology import TopologyGraph
            TopologyGraph.model_validate({'locked_packs':[],**value['topology_skeleton']})
            if value['id'] in self.blueprints or value['id'] != path.stem or not re.fullmatch(r'\d+\.\d+\.\d+',value['version']):
                raise PackError('PACK_INVALID','Blueprint identity/version differs or is duplicated')
            self.blueprints[value['id']] = {**value,'sha256':hashlib.sha256(path.read_bytes()).hexdigest()}

    def _trait(self, directory):
        files = sorted(directory.rglob('*'))
        digest = hashlib.sha256()
        for path in files:
            if path.is_symlink() or (path.is_file() and (path.suffix not in ALLOWED or path.stat().st_mode & 0o111)):
                raise PackError('PACK_EXECUTABLE_REJECTED', path.name)
            if not path.is_file():
                continue
            if path.stat().st_size > 128_000:
                raise PackError('PACK_INVALID', 'Pack resource exceeds 128 KB')
            relative, data = path.relative_to(directory).as_posix().encode(), path.read_bytes()
            digest.update(len(relative).to_bytes(8, 'big') + relative + len(data).to_bytes(8, 'big') + data)
        manifest = _read(directory / 'pack.yaml')
        if set(manifest) != MANIFEST_KEYS or manifest['id'] != directory.name or not re.fullmatch(r'[a-z][a-z0-9_]*', manifest['id']):
            raise PackError('PACK_INVALID', 'Manifest fields/identity differ')
        if not re.fullmatch(r'\d+\.\d+\.\d+', manifest['version']):
            raise PackError('PACK_INVALID', 'Version must be SemVer')
        try:
            Draft202012Validator({'type':'object', 'properties': {
                'id':{'type':'string'}, 'version':{'type':'string'}, 'summary':{'type':'string'},
                'required_capabilities':{'type':'object','additionalProperties':{'type':'string'}},
                'required_user_decisions':{'type':'array','items':{'type':'object','required':['id'],'properties':{'id':{'type':'string'}}}},
            }}).validate(manifest)
        except Exception as error:
            raise PackError('PACK_INVALID', 'Invalid manifest field types') from error
        for name, version in manifest['required_capabilities'].items():
            self.capabilities.require(name, version)
        schema = _read(directory / 'schema.json')
        Draft202012Validator.check_schema(schema)
        rules, checks, validity = (_read(directory / name) for name in ('rules.yaml', 'checks.yaml', 'validity.yaml'))
        if set(rules) - RULE_KEYS or not isinstance(checks, list) or not isinstance(validity, list):
            raise PackError('PACK_INVALID', 'Unknown rule category or invalid audit/validity list')
        interval = {'type':'array','minItems':2,'maxItems':2,'items':{'type':'number'}}
        try:
            Draft202012Validator({'type':'object','properties':{
                'numeric_bounds':{'type':'object','additionalProperties':interval},
                'set_policy':{'type':'object'},'method_assumptions':{'type':'object'},
                'failure_modes':{'type':'array','items':{'type':'object','required':['id']}},
            }}).validate(rules)
            for values in (checks, validity):
                if any(not isinstance(v, dict) or not isinstance(v.get('id'), str) for v in values):
                    raise ValueError('Audit and validity entries require string IDs')
            from app.engineering.trait_checks import HANDLERS
            for check in checks:
                if 'handler' in check and check['handler'] not in HANDLERS:
                    raise ValueError('Unknown controlled check handler')
            for bounds in rules.get('numeric_bounds', {}).values():
                if bounds[0] > bounds[1]:
                    raise ValueError('Invalid numeric interval')
            for rule in validity:
                if any(bounds[0] > bounds[1] for bounds in rule.get('domains', {}).values()):
                    raise ValueError('Invalid validity interval')
                Draft202012Validator({'type':'object','required':['id','kind','domains','missing'],
                    'additionalProperties':False,'properties':{
                        'id':{'type':'string'},'kind':{'type':'string'},'method':{'type':'string'},
                        'domains':{'type':'object','additionalProperties':interval},
                        'domain_basis':{'enum':['implementation_screening_envelope','evidence_scope_only','sourced_calibration','method_admission_policy']},
                        'missing':{'type':'array','items':{'type':'string'}},
                    }}).validate(rule)
        except Exception as error:
            raise PackError('PACK_INVALID', 'Invalid declarative rule schema') from error
        guidance_path = directory / 'guidance.md'
        if guidance_path.stat().st_size > 2000:
            raise PackError('PACK_INVALID', 'Guidance exceeds 2000 B')
        self.traits[manifest['id']] = {**manifest, 'sha256': digest.hexdigest(),
            'schema': schema, 'rules': rules, 'checks': checks, 'validity': validity,
            'guidance': guidance_path.read_text()}

    def catalog(self):
        return [{'id': p['id'], 'version': p['version'], 'sha256': p['sha256'], 'summary': p['summary']}
                for p in self.traits.values()]

    def blueprint_catalog(self):
        return [{'id': b['id'], 'traits': b['traits'], 'capabilities': b['capabilities'],
                 'part_count': len(b['topology_skeleton'].get('parts') or [])}
                for _, b in sorted(self.blueprints.items())]

    def details(self, trait_ids):
        """Full guidance and rules for one composition, in stable pack order."""
        cards = []
        for name in sorted(set(trait_ids)):
            pack = self.traits.get(name)
            if pack is None:
                raise PackError('PACK_NOT_FOUND', name)
            cards.append({
                'id': pack['id'], 'version': pack['version'], 'sha256': pack['sha256'],
                'summary': pack['summary'], 'guidance': pack['guidance'],
                'schema': pack['schema'],
                'required_user_decisions': pack['required_user_decisions'],
                'rules': pack['rules'], 'checks': pack['checks'], 'validity': pack['validity'],
                'applicability': _applicability(pack['validity']),
                'missing': _missing(pack['validity']),
                'next_action': _next_action(pack['required_user_decisions'], _missing(pack['validity'])),
            })
        return cards

    def compose(self, trait_ids):
        result = {'locked_packs': [], 'numeric_bounds': {}, 'validity': [], 'checks': [],
                  'set_policy': {}, 'method_assumptions': {}, 'failure_modes': [], 'required_user_decisions': [],
                  'validity_domains': {}, 'unavailable_methods': [], 'trait_guidance': [],
                  'applicability': [], 'missing': [], 'next_action': ''}
        provenance = {}
        def conflict(field, owner, other):
            raise PackError('PACK_RULE_CONFLICT', f'{field}: {owner} versus {other}')
        def union(category, values, owner):
            for value in values:
                key = (category, value['id'])
                old = next((v for v in result[category] if v['id'] == value['id']), None)
                if old is not None and old != value:
                    conflict(str(key), provenance[key], owner)
                if old is None:
                    result[category].append(value)
                    provenance[key] = owner
        for name in sorted(set(trait_ids)):
            if name not in self.traits:
                raise PackError('PACK_NOT_FOUND', name)
            pack = self.traits[name]
            owner = f"{name}@{pack['version']}"
            result['locked_packs'].append({key: pack[key] for key in ('id', 'version', 'sha256')})
            decisions = pack['required_user_decisions']
            missing = _missing(pack['validity'])
            result['trait_guidance'].append({
                'id': pack['id'], 'version': pack['version'], 'guidance': pack['guidance'],
                'schema': pack['schema'], 'checks': pack['checks'],
                'required_user_decisions': decisions, 'applicability': _applicability(pack['validity']),
                'missing': missing, 'next_action': _next_action(decisions, missing),
            })
            for category in ('set_policy', 'method_assumptions'):
                for field, value in pack['rules'].get(category, {}).items():
                    key = (category, field)
                    if field in result[category] and result[category][field] != value:
                        conflict(str(key), provenance[key], owner)
                    result[category][field] = value
                    provenance.setdefault(key, owner)
            for field, interval in pack['rules'].get('numeric_bounds', {}).items():
                if not isinstance(interval, list) or len(interval) != 2 or interval[0] > interval[1]:
                    raise PackError('PACK_INVALID', 'Invalid numeric interval ' + field)
                old = result['numeric_bounds'].get(field)
                value = [max(old[0], interval[0]), min(old[1], interval[1])] if old else interval
                if value[0] > value[1]:
                    side = 'upper' if interval[0] > old[1] else 'lower'
                    conflict(field, provenance[('numeric_bounds', field, side)], owner)
                for index, side in enumerate(('lower', 'upper')):
                    if old is None or value[index] != old[index]:
                        provenance[('numeric_bounds', field, side)] = owner
                result['numeric_bounds'][field] = value
            union('checks', pack['checks'], owner)
            union('validity', pack['validity'], owner)
            for rule in pack['validity']:
                method = rule.get('method', rule['kind'])
                for axis, interval in rule.get('domains', {}).items():
                    key = method + '.' + axis
                    old = result['validity_domains'].get(key)
                    if key in result['validity_domains'] and old is None:
                        continue
                    value = [max(old[0], interval[0]), min(old[1], interval[1])] if old else interval
                    if value[0] > value[1]:
                        result['validity_domains'][key] = None
                        result['unavailable_methods'].append({'method': method, 'axis': axis,
                            'sources': [provenance[('validity_domains', key)], owner]})
                    else:
                        result['validity_domains'][key] = value
                    provenance.setdefault(('validity_domains', key), owner)
            for category in ('failure_modes', 'required_user_decisions'):
                union(category, pack['rules'].get(category, []) if category == 'failure_modes' else pack[category], owner)
        result['applicability'] = [
            {'method': key.rsplit('.', 1)[0], 'axis': key.rsplit('.', 1)[1],
             'min': interval[0], 'max': interval[1], 'unit': _axis_unit(key.rsplit('.', 1)[1])}
            for key, interval in sorted(result['validity_domains'].items()) if interval is not None]
        result['missing'] = sorted({item for card in result['trait_guidance'] for item in card['missing']})
        result['next_action'] = _next_action(result['required_user_decisions'], result['missing'])
        return result

    def load(self,names):
        traits=set(); selected=[]
        for name in sorted(set(names)):
            if name in self.blueprints:
                blueprint=self.blueprints[name]
                selected.append(blueprint)
                traits.update(blueprint['traits'])
            else:
                traits.add(name)
        result=self.compose(traits)
        result['blueprints']=selected
        result['locked_packs'].extend({key:b[key] for key in ('id','version','sha256')} for b in selected)
        result['locked_packs'].sort(key=lambda p:p['id'])
        return result

    def verify_locks(self, locks):
        for lock in locks:
            current = self.traits.get(lock['id']) or self.blueprints.get(lock['id'])
            if current is None or any(current[key] != lock[key] for key in ('version', 'sha256')):
                raise PackError('PACK_LOCK_MISMATCH', lock['id'])
