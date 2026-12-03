"""Per-item applicability from active traits; no bundle-wide green badge."""
from .domain.evidence import EvidenceItem, ItemValidity


class ValidityEngine:
    def __init__(self, composition):
        self.rules = composition['validity']
        self.domains = composition['validity_domains']

    def assess(self, item: EvidenceItem) -> EvidenceItem:
        validity = item.validity.model_dump()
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
                if not isinstance(actual, (int, float)) or not limits[0] <= actual <= limits[1]:
                    validity['out_of_domain_warnings'].append(f"{rule['id']}: {axis} outside {limits}")
        return item.model_copy(update={'validity': ItemValidity.model_validate(validity)})
