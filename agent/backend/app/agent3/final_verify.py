"""High precision final-draft checks, not a natural-language engineering judge.

Rules require explicit claims, equations or attributable receipts. Unknown physics
is left to review; absence of a match never certifies an aircraft or its report.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass
import math
import re
from typing import Any

from app.agent3.convergence import standard_convergence

NUMBER = r"[-+]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][-+]?\d+)?"
_SAVE = re.compile(r"已保存|保存成功|saved\s+(?:to|as)|durability_status\s*=\s*verified", re.I)
_APPLY = re.compile(r"已应用|应用成功|applied\s+to\s+the\s+live\s+model", re.I)
_AERO = re.compile(r"已验证[^。\n]{0,30}(?:升阻比|气动|L/D|收敛)|已收敛|convergence verified|verified\s+(?:aerodynamic|L/D)", re.I)
_NEGATIVE = re.compile(r"尚未|未能|未|不能|无法|不应|不得|不代表|不证明|并非|not\b|cannot\b|without\b|no\s+", re.I)
_UNITS = {'Pa': ('pressure', 1.), 'N/m²': ('pressure', 1.), 'kg/m²': ('pressure', 9.80665),
          'N': ('weight', 1.), 'kg': ('weight', 9.80665), 'm/s': ('speed', 1.),
          'km/h': ('speed', 1/3.6), 'kt': ('speed', 1852/3600), 'knots': ('speed', 1852/3600),
          'W': ('power', 1.), 'kW': ('power', 1000.), 'MW': ('power', 1e6)}
_UNIT = '|'.join(re.escape(unit) for unit in sorted(_UNITS, key=len, reverse=True))
_CONVERSION = re.compile(rf"(?P<a>{NUMBER})\s*(?P<ua>{_UNIT})(?![\w/²])\s*(?:=|≈|≃|即|相当于|等于|equals)\s*(?P<b>{NUMBER})\s*(?P<ub>{_UNIT})(?![\w/²])")


@dataclass(frozen=True)
class Finding:
    code: str
    detail: str
    severity: str = 'hard'

    def as_dict(self):
        return asdict(self)


def record(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def _clauses(text):
    return re.split(r'[。\n;；!?！？]', text)


def _claim(text, pattern):
    return any((match := pattern.search(clause)) and not _NEGATIVE.search(clause[:match.end()]) for clause in _clauses(text))


def _successful(results, tool=None):
    return [r for r in results if r.get('ok') is True and isinstance(r.get('data'), dict)
            and (tool is None or r.get('tool') == tool)]


def _near(a, b, tolerance=.015):
    return math.isfinite(a) and math.isfinite(b) and abs(a-b) <= tolerance*max(abs(a), abs(b), 1e-12)


def _native_items(data):
    batch = data.get('batch')
    if isinstance(batch, list):
        return [record(item) for item in batch]
    return [data]


def _native_body(data):
    body = data.get('data')
    if isinstance(body, dict) and body:
        return body
    digest = data.get('digest')
    if isinstance(digest, dict) and digest:
        return digest
    return data if isinstance(data, dict) else {}


def _native_aero(result):
    if result.get('tool') != 'vsp_analyze':
        return False
    return any(item.get('analysis') in {'vspaero_sweep', 'vspaero_stability'}
               for item in _native_items(result.get('data') or {}))


def _native_rows(data):
    body = _native_body(data)
    for key in ('cases', 'convergence', 'rows', 'stability'):
        value = body.get(key)
        if isinstance(value, list):
            return value
    return []


def _native_item_verified(data):
    body = _native_body(data)
    rows = _native_rows(data)
    summary = record(body.get('convergence'))
    # A bounded digest can carry the already-computed convergence summary without
    # duplicating every history row. Prefer that explicit standard gate.
    converged = summary.get('standard_converged') is True or (
        bool(rows) and all(isinstance(row, dict) and not row.get('invalid') and
                           standard_convergence(row.get('log10_max_residual', row.get('max_log10_residual')))
                           for row in rows))
    if not converged:
        return False
    ref = body.get('reference')
    if isinstance(ref, dict):
        return all(type(ref.get(key)) in (float, int) and ref[key] > 0 for key in ('sref', 'bref', 'cref'))
    # Stability returns effective history reference fields, not sweep's reference object.
    stability = body.get('stability') or []
    return bool(stability) and all(all(isinstance(row.get('fields', {}).get(key), list) and
                                     len(row['fields'][key]) == 1 and row['fields'][key][0] > 0
                                     for key in ('FC_Sref_', 'FC_Bref_', 'FC_Cref_')) for row in stability)


def _native_verified(data):
    return any(_native_item_verified(item) for item in _native_items(data))


def _latest_stability(data):
    for item in reversed(_native_items(data)):
        if item.get('analysis') == 'vspaero_stability':
            return item
    return None


def _named(text, label, units=False):
    match = re.search(rf"(?:{label})\s*(?:=|:|：|为)\s*({NUMBER})\s*(MW|kW|W)?", text, re.I)
    if match is None or units and match[2] is None:
        return None
    return float(match[1])*{'mw':1e6, 'kw':1e3, 'w':1., '':1.}[(match[2] or '').lower()]


def _table_pairs(text):
    """Compare only columns explicitly labelled steady level flight, never climb."""
    if not re.search(r'定常平飞|稳态平飞|steady\s+level\s+flight', text, re.I):
        return []
    rows = [line.strip().strip('|').split('|') for line in text.splitlines() if '|' in line]
    pairs = []
    headers = None
    for row in rows:
        compact = [re.sub(r'\s+', '', cell) for cell in row]
        if 'T/W' in compact and 'L/D' in compact:
            headers = compact
            continue
        if headers and len(row) == len(headers):
            try:
                tw = float(row[headers.index('T/W')].strip())
                ld = float(row[headers.index('L/D')].strip())
            except ValueError:
                continue
            pairs.append((tw, ld))
    return pairs


def _coefficient_ratio_findings(text, results):
    # Compare a same-line CL/L/D claim with deterministic CL,CD variable pairs.
    # Suffix groups preserve separate design points; ambiguous equal-CL evidence is skipped.
    pairs=[]
    for result in _successful(results,'calculate'):
        assigned=result['data'].get('assigned') or {}
        for name,cl in assigned.items():
            match=re.fullmatch(r'CL(?P<suffix>_[A-Za-z0-9_]+)?',name)
            if not match or type(cl) not in (int,float) or not math.isfinite(cl):continue
            cd=assigned.get('CD'+(match['suffix'] or ''))
            if type(cd) in (int,float) and math.isfinite(cd) and cd>0:pairs.append((cl,cl/cd))
    findings=[]
    for line in text.splitlines():
        if _NEGATIVE.search(line) or re.search(r'错误|incorrect|wrong',line,re.I):continue
        cl_match=re.search(rf'(?<![A-Za-z_])C_?L(?:_cruise)?\s*=\s*(?:(?![-+\d.])[^=。;；|，,\n]{{1,60}}=\s*)?({NUMBER})(?![\d.])',line)
        ld=_named(line,'L/D')
        if cl_match is None or ld is None:continue
        cl=float(cl_match[1]); expected=[ratio for known,ratio in pairs if _near(cl,known,.015)]
        if not expected:continue
        if not all(_near(expected[0],other,.03) for other in expected):continue
        if not _near(ld,expected[0],.03):
            findings.append(Finding('COEFFICIENT_RATIO',f'At CL={cl:g}, recorded CL/CD gives L/D≈{expected[0]:.6g}, not {ld:g}. Keep different design points separate.'))
    return findings


def review_final_answer(answer: str, tool_results: list[dict[str, Any]]) -> list[Finding]:
    # Remove formatting but retain wording/context: quoted claims are not approvals.
    text = answer.replace('**', '').replace('`', '').replace('$', '').replace('N/m^2', 'N/m²').replace('kg/m^2', 'kg/m²')
    findings = _coefficient_ratio_findings(text,tool_results)
    for match in _CONVERSION.finditer(text):
        clause = next((part for part in _clauses(text) if match[0] in part), '')
        if _NEGATIVE.search(clause) or re.search(r'错误|incorrect|wrong', clause, re.I):
            continue
        da, sa = _UNITS[match['ua']]; db, sb = _UNITS[match['ub']]
        if da == db and not _near(float(match['a'])*sa, float(match['b'])*sb):
            findings.append(Finding('UNIT_CONVERSION', 'Inconsistent explicit conversion: '+match[0]))
    for paragraph in text.split('\n\n'):
        # P values without units are not compared; only one power chain per paragraph.
        powers = []
        for label in ('P_aero|气动功率', 'P_shaft|轴功率', 'P_elec|电输入功率|电池功率'):
            value = _named(paragraph, label, units=True)
            powers.append(value)
        if any(a is not None and b is not None and a > b*1.015 for a, b in zip(powers, powers[1:])):
            findings.append(Finding('POWER_CHAIN', 'Explicit power chain violates P_aero <= P_shaft <= P_elec. State units and efficiencies.'))
        if re.search(r'定常平飞|稳态平飞|steady\s+level\s+flight', paragraph, re.I) and not re.search(r'装机|裕度|installed|margin', paragraph, re.I):
            tw, ld = _named(paragraph, 'T/W'), _named(paragraph, 'L/D')
            if tw is not None and ld is not None and not _near(tw*ld, 1., .03):
                findings.append(Finding('LEVEL_FLIGHT', 'Steady level flight requires (T/W)*(L/D)=1 for required thrust, excluding installed margins.'))
    for tw, ld in _table_pairs(text):
        if not _near(tw*ld, 1., .03):
            findings.append(Finding('LEVEL_FLIGHT', f'Steady level flight table has T/W={tw:g}, L/D={ld:g}; product differs from 1.'))
    for clause in _clauses(text):
        # Claim must be explicit: sign alone is not an error, nor a negated example.
        if _NEGATIVE.search(clause):
            continue
        if re.search(r'(?:正\s*C_?m0|C_?m0\s*>\s*0|C_?m0\s*为正)[^。\n]{0,32}(?:低头|nose.down)', clause, re.I):
            findings.append(Finding('MOMENT_SIGN', 'Positive nose-up Cm0 is a nose-up moment; do not confuse it with moment about another CG.'))
        if re.search(r'C_?m(?:alpha|α|_α)\s*<\s*0[^。\n]{0,24}(?:纵向静不稳定|longitudinally\s+unstable)', clause, re.I):
            findings.append(Finding('STATIC_SIGN', 'With positive-up lift and nose-up Cm, Cmalpha<0 means longitudinal static stability.'))
    successful = _successful(tool_results)
    aero = [r for r in successful if _native_aero(r)]
    if _claim(text, _AERO):
        legacy = any((r['data'].get('quality') or {}).get('grade') == 'verified' and
                     (r['data'].get('metrics') or {}).get('reference_is_verified_effective_config') is True
                     for r in _successful(tool_results, 'analysis_get_run'))
        if not legacy and not any(_native_verified(r['data']) for r in aero):
            findings.append(Finding('AERO_UNVERIFIED', 'Claimed verified aerodynamics/convergence has no successful same-run receipt with converged samples and effective reference dimensions.'))
    # Compare an explicit present-aircraft claim with the latest attributed native derivatives.
    latest_stability = _latest_stability(aero[-1]['data']) if aero else None
    if latest_stability and _native_verified(latest_stability):
        body = _native_body(latest_stability)
        rows = body.get('stability') or []
        derivative = None
        if len(rows) == 1:
            fields = rows[0].get('fields') or {}
            derivative = fields.get('CMy_Alpha') or fields.get('CMm_Alpha')
        if derivative is None:
            digest_rows = body.get('rows') or []
            if len(digest_rows) == 1:
                derivative = digest_rows[0].get('CMy_alpha')
        if isinstance(derivative, list) and len(derivative) == 1:
            derivative = derivative[0]
        if isinstance(derivative, (int, float)) and derivative >= 0 and _claim(text, re.compile(r'(?:该机|当前构型|此构型|已验证)[^。\n]{0,20}纵向静稳定')):
            findings.append(Finding('NATIVE_STATIC_SIGN', 'The latest converged native Cmalpha is nonnegative; it does not support the claimed longitudinal static stability.'))
    lateral = any(r['data'].get('analysis') == 'vspaero_stability' and _native_verified(r['data']) for r in aero)
    if not lateral and _claim(text, re.compile(r'(?:无垂尾|no\s+vertical\s+tail)[^。\n]{0,40}(?:航向不稳定|航向负稳定|directionally\s+unstable)', re.I)):
        findings.append(Finding('LATERAL_EVIDENCE', 'A missing vertical tail does not establish directional instability; no converged lateral derivative evidence was supplied.'))
    if _claim(text, re.compile(r'已(?:实现|验证|完成)[^。\n]{0,16}(?:可控配平|舵面配平)|controlled\s+trim\s+verified', re.I)):
        trim = _successful(tool_results, 'vsp_trim')
        if not any((r['data'].get('report') or {}).get('converged') is True and
                   standard_convergence(((r['data'].get('report') or {}).get('best') or {}).get('log10_max_residual'))
                   for r in trim):
            findings.append(Finding('TRIM_EVIDENCE', 'Verified controlled trim requires a successful control-surface solve and standard native flow convergence at the selected point.'))
    if _claim(text, _SAVE):
        saved = [r['data'] for r in _successful(tool_results, 'workspace_save_candidate')
                 if r['data'].get('durability_status') == 'verified' and r['data'].get('effect_state') == 'committed']
        if not saved:
            findings.append(Finding('SAVE_UNVERIFIED', 'No workspace(action=\"save_candidate\") receipt has durability_status=verified and effect_state=committed.'))
        else:
            paths = {r['path'].removeprefix('/work/') for r in saved if isinstance(r.get('path'), str)}
            hashes = {r['durable_sha256'] for r in saved if isinstance(r.get('durable_sha256'), str)}
            for clause in _clauses(text):
                if not _SAVE.search(clause) or _NEGATIVE.search(clause):
                    continue
                for path in re.findall(r'(?:/work/)?[\w./-]+\.vsp3\b', clause):
                    if paths and path.removeprefix('/work/').removeprefix('work/') not in {p.removeprefix('work/') for p in paths}:
                        findings.append(Finding('SAVE_PATH', 'Claimed saved path differs from the durable receipt: '+path))
            # A checksum label must be attributable to a save, not a different artifact.
            for value in re.findall(r'(?:durable[_ -]?)?SHA-?256\s*(?:=|:|：)?\s*([a-f0-9]{64})\b', text, re.I):
                if hashes and value.lower() not in hashes:
                    findings.append(Finding('SAVE_HASH', 'Claimed durable SHA-256 differs from this run\'s verified saves.'))
    if _claim(text, _APPLY) and not any(r['data'].get('effect_state') == 'committed'
                                      for r in _successful(tool_results, 'design_candidate_apply')):
        findings.append(Finding('APPLY_UNVERIFIED', 'No workspace(action=\"apply_live\") receipt has effect_state=committed.'))
    # Compare named geometry totals only, using the saved candidate's exact identity.
    saved_refs = {r['data'].get('candidate_ref') for r in _successful(tool_results, 'workspace_save_candidate')
                  if r['data'].get('durability_status') == 'verified'} - {None}
    candidates = [r['data'] for r in successful if r['data'].get('candidate_ref') in saved_refs and r['data'].get('totals')]
    if candidates:
        for geometry in candidates[-1]['totals']:
            name = geometry.get('name')
            if not isinstance(name, str):
                continue
            for key, actual in (geometry.get('totals') or {}).items():
                for match in re.finditer(rf'{re.escape(name)}[ .:：]+{re.escape(key)}\s*(?:=|:|：)\s*({NUMBER})(?![\d.])', text):
                    if type(actual) in (int, float) and not _near(float(match[1]), actual, .001):
                        findings.append(Finding('SAVED_GEOMETRY', f'{name}.{key} differs from the saved candidate readback ({actual:g} native units).'))
    return list(dict.fromkeys(findings))


def audit_final_answer(answer: str, tool_results: list[dict[str, Any]]) -> list[str]:
    """Historical public helper: callers expecting warning strings remain supported."""
    return [finding.detail for finding in review_final_answer(answer, tool_results)]
