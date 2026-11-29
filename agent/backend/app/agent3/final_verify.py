"""Deterministic checks on completion claims that have a tool receipt.

This is deliberately narrower than a natural-language grader: a save/apply claim is
checked only when the answer uses an explicit success phrase, and only a successful
tool receipt with the matching durability/effect can support it.
"""
from __future__ import annotations

import re
from typing import Any

_SAVE_CLAIM = re.compile(r"(已保存|保存成功|saved\s+(?:to|as)|durability_status\s*=\s*verified)", re.I)
_AERO_CLAIM = re.compile(r"已验证[^。\n]{0,30}(?:升阻比|气动|L/D|收敛)|(?:已收敛|convergence verified|verified\s+(?:aerodynamic|L/D))", re.I)
_NEGATIVE = re.compile(r"未|不|无法|不能|缺少|尚|not\s|no\s|cannot|without", re.I)
_APPLY_CLAIM = re.compile(r"(已应用|应用成功|applied\s+to\s+the\s+live\s+model)", re.I)


def _successful(results: list[dict[str, Any]], tool: str) -> list[dict[str, Any]]:
    return [item for item in results
            if item.get("tool") == tool and item.get("ok") is True and isinstance(item.get("data"), dict)]


def audit_final_answer(answer: str, tool_results: list[dict[str, Any]]) -> list[str]:
    warnings: list[str] = []
    if _SAVE_CLAIM.search(answer):
        verified = [item for item in _successful(tool_results, "workspace_save_candidate")
                    if item["data"].get("durability_status") == "verified"
                    and item["data"].get("effect_state") == "committed"]
        if not verified:
            warnings.append("The answer claims a saved .vsp3, but this run has no workspace_save_candidate "
                            "receipt with durability_status=verified and effect_state=committed.")
    if _APPLY_CLAIM.search(answer):
        applied = [item for item in _successful(tool_results, "design_candidate_apply")
                   if item["data"].get("effect_state") == "committed"]
        if not applied:
            warnings.append("The answer claims a candidate was applied, but this run has no successful "
                            "design_candidate_apply receipt with effect_state=committed.")
    clauses = re.split(r"[。\n;；]", answer)
    claimed = any(_AERO_CLAIM.search(clause) and not _NEGATIVE.search(clause[:_AERO_CLAIM.search(clause).end()]) for clause in clauses)
    if claimed:
        verified_aero = [item for item in _successful(tool_results, "analysis_get_run")
                         if (item["data"].get("quality") or {}).get("grade") == "verified"
                         and (item["data"].get("metrics") or {}).get("reference_is_verified_effective_config") is True]
        if not verified_aero:
            warnings.append("The answer claims verified aerodynamic/convergence evidence, but no analysis_get_run receipt "
                            "has both verified quality and verified effective reference values. This check does not validate individual numeric claims.")
    return warnings
