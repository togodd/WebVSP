"""Per-item applicability from active traits; no bundle-wide green badge."""
from .domain.evidence import EvidenceItem, ItemValidity


class ValidityEngine:
    def __init__(self, composition):
        self.composition = composition
        self.rules = composition['validity']
        self.domains = composition['validity_domains']

    def assess(self, item: EvidenceItem) -> EvidenceItem:
        from .trait_checks import run_checks
        selected = {pin['id'] for pin in self.composition['locked_packs']}
        forbidden = []
        if 'low_observable_shaping' in selected and item.kind == 'geometry_audit':
            forbidden.extend(key for key in ('rcs_m2', 'electromagnetic_RCS', 'RCS')
                             if key in item.summary_metrics and item.summary_metrics[key] != 'unknown')
        if 'relaxed_static_stability' in selected:
            forbidden.extend(key for key in ('closed_loop_safety_claim', 'closed_loop_safe')
                             if item.summary_metrics.get(key) is True)
        if 'supersonic_area_rule' in selected:
            forbidden.extend(key for key in ('full_aircraft_performance_claim',)
                             if item.summary_metrics.get(key) is True)
        if forbidden:
            raise ValueError('TRAIT_EVIDENCE_CLAIM_REJECTED: unsupported performance claims: '+', '.join(forbidden))
        checks = run_checks(self.composition, item.trait_parameters, kind=item.kind)
        validity = item.validity.model_dump()
        for check in checks:
            validity['missing_evidence'] = sorted(set(validity['missing_evidence']) | set(check['missing']))
            validity['out_of_domain_warnings'].extend(check['errors'])
        for rule in self.rules:
            if rule['kind'] != item.kind or rule.get('method', item.method) != item.method:
                continue
            validity['missing_evidence'] = sorted(set(validity['missing_evidence']) | set(rule.get('missing', [])))
            for axis in rule.get('domains', {}):
                limits = self.domains[rule.get('method', rule['kind']) + '.' + axis]
                if limits is None:
                    validity['out_of_domain_warnings'].append(f"{rule['id']}: {axis} has empty active validity domain")
                    continue
                validity['validity_domain'][axis] = f'{limits[0]}..{limits[1]}'
                actual = item.operating_condition.get(axis)
                if isinstance(actual, bool) or not isinstance(actual, (int, float)) or not limits[0] <= actual <= limits[1]:
                    validity['out_of_domain_warnings'].append(f"{rule['id']}: {axis} outside {limits}")
        return item.model_copy(update={'validity': ItemValidity.model_validate(validity), 'trait_checks': checks})
