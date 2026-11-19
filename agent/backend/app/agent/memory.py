"""Project memory: what the user confirmed, what was decided, what was rejected.

Memory is derived from the domain state rather than from chat history, so a reload
or a new conversation cannot rewrite the engineering facts.
"""
from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field


class MemoryFact(BaseModel):
    kind: str
    text: str
    source: str
    revision_id: str | None = None


class Memory(BaseModel):
    facts: list[MemoryFact] = Field(default_factory=list)
    decisions: list[MemoryFact] = Field(default_factory=list)
    rejected: list[MemoryFact] = Field(default_factory=list)
    assumptions: list[MemoryFact] = Field(default_factory=list)
    risks: list[MemoryFact] = Field(default_factory=list)


def build_memory(
    requirements: dict[str, Any] | None,
    approvals: list[dict[str, Any]],
    concepts: list[dict[str, Any]],
    sizing: dict[str, Any] | None,
    progress_risks: list[str],
) -> Memory:
    memory = Memory()

    if requirements:
        for path, label in (
            (("aircraft", "mtow"), "最大起飞重量"),
            (("mission", "cruise_speed"), "巡航速度"),
            (("mission", "endurance"), "续航"),
            (("aircraft", "layout"), "布局"),
            (("propulsion", "type"), "推进方式"),
        ):
            node: Any = requirements
            for key in path:
                node = (node or {}).get(key) if isinstance(node, dict) else None
            if isinstance(node, dict) and node.get("normalized_value") is not None:
                memory.facts.append(MemoryFact(
                    kind="requirement",
                    text=f"{label}：{node['normalized_value']} {node.get('normalized_unit', '')}".strip(),
                    source=node.get("source", "user"),
                    revision_id=requirements.get("_revision_id"),
                ))
            elif isinstance(node, str):
                memory.facts.append(MemoryFact(kind="requirement", text=f"{label}：{node}",
                                               source="user"))

    concept_names = {concept.get("id"): concept.get("name") for concept in concepts}
    for approval in approvals:
        target = (approval.get("payload") or {}).get("concept_id") or approval.get("revision_id")
        name = concept_names.get(target, target or "")
        text = f"{approval.get('summary', '')} {name}".strip()
        if approval.get("status") == "approved":
            memory.decisions.append(MemoryFact(
                kind="decision", text=text, source="user",
                revision_id=approval.get("revision_id"),
            ))
        elif approval.get("status") == "rejected":
            memory.rejected.append(MemoryFact(
                kind="rejected", text=text, source="user",
                revision_id=approval.get("revision_id"),
            ))

    if sizing:
        for key, value in (sizing.get("assumptions") or {}).items():
            if isinstance(value, (int, float)) and key.startswith(("eta", "battery", "motor")):
                memory.assumptions.append(MemoryFact(
                    kind="assumption", text=f"{key} = {value}", source="sizing defaults",
                ))

    for risk in progress_risks:
        memory.risks.append(MemoryFact(kind="risk", text=risk, source="progress ledger"))

    return memory
