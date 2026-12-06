"""Design tree lineage tracking, branch metric updates, and candidate node comparison."""
from __future__ import annotations

from typing import Any

from app.agent3.models import utcnow


def upsert_tree_node(
    ledger: dict[str, Any],
    *,
    candidate_ref: str,
    snapshot_sha256: str,
    length_unit: str,
    label: str | None = None,
    parent_candidate_id: str | None = None,
    decision_note: str | None = None,
) -> dict[str, Any]:
    tree: list[dict[str, Any]] = list(ledger.get("design_tree") or [])
    existing = next((n for n in tree if n.get("candidate_ref") == candidate_ref), None)
    if existing is not None:
        if label:
            existing["label"] = label
        if parent_candidate_id and parent_candidate_id != candidate_ref and not existing.get("parent_candidate_id"):
            existing["parent_candidate_id"] = parent_candidate_id
        if decision_note:
            existing["decision_note"] = decision_note
        existing["length_unit"] = length_unit
        ledger["design_tree"] = tree
        return existing

    # Avoid self-parent cycles.
    parent = parent_candidate_id if parent_candidate_id != candidate_ref else None
    node = {
        "candidate_ref": candidate_ref,
        "parent_candidate_id": parent,
        "label": label or candidate_ref[:12],
        "decision_note": decision_note,
        "snapshot_sha256": snapshot_sha256,
        "length_unit": length_unit,
        "created_at": utcnow().isoformat(),
        "metrics": {},
    }
    tree.append(node)
    ledger["design_tree"] = tree[-64:]
    return node


def update_active_node_metrics(ledger: dict[str, Any]) -> None:
    baseline = ledger.get("baseline") or {}
    ref = baseline.get("snapshot_ref")
    if not ref:
        return
    tree = ledger.get("design_tree") or []
    node = next((n for n in tree if n.get("candidate_ref") == ref), None)
    if node is None:
        node = upsert_tree_node(
            ledger,
            candidate_ref=ref,
            snapshot_sha256=baseline.get("snapshot_sha256", ""),
            length_unit=baseline.get("length_unit", "m"),
            parent_candidate_id=baseline.get("parent_candidate_id"),
            decision_note=baseline.get("decision_note"),
        )
    buildup = ledger.get("buildup") or {}
    wb = ledger.get("weight_balance") or {}
    dyn = ledger.get("dynamics") or {}
    mc = ledger.get("mission_closure") or {}
    metrics = dict(node.get("metrics") or {})
    if buildup.get("snapshot_sha256") == baseline.get("snapshot_sha256"):
        drag = buildup.get("drag") or {}
        cl = buildup.get("lift")
        cd_tot = drag.get("total")
        ld = round(cl / cd_tot, 4) if (isinstance(cl, (int, float)) and isinstance(cd_tot, (int, float)) and cd_tot > 0) else None
        metrics.update({
            "status": buildup.get("status"),
            "mass_kg": (buildup.get("mass") or {}).get("mass_kg"),
            "cd0": drag.get("parasite"),
            "cdi": drag.get("induced"),
            "cd_total": cd_tot,
            "cl": cl,
            "ld": ld,
            "sref": (buildup.get("reference") or {}).get("sref"),
            "bref": (buildup.get("reference") or {}).get("bref"),
        })
    if wb.get("min_static_margin") is not None:
        metrics["static_margin"] = wb["min_static_margin"]
    if dyn.get("overall_mil_level") is not None:
        metrics["mil_level"] = dyn["overall_mil_level"]
    if mc.get("status"):
        metrics["mission_status"] = mc["status"]
    node["metrics"] = {k: v for k, v in metrics.items() if v is not None}


def compare_tree_nodes(ledger: dict[str, Any], candidate_a: str, candidate_b: str) -> dict[str, Any]:
    tree = ledger.get("design_tree") or []
    by_ref = {n["candidate_ref"]: n for n in tree if isinstance(n, dict) and n.get("candidate_ref")}
    node_a = by_ref.get(candidate_a)
    node_b = by_ref.get(candidate_b)
    if not node_a or not node_b:
        missing = [r for r in (candidate_a, candidate_b) if r not in by_ref]
        raise ValueError(f"Unknown design tree node(s): {', '.join(missing)}")
    ma, mb = node_a.get("metrics") or {}, node_b.get("metrics") or {}
    numeric_keys = ("mass_kg", "sref", "bref", "cd0", "cdi", "cd_total", "cl", "ld", "static_margin")
    deltas: dict[str, dict[str, float | None]] = {}
    for key in numeric_keys:
        va, vb = ma.get(key), mb.get(key)
        if isinstance(va, (int, float)) or isinstance(vb, (int, float)):
            diff = round(float(vb) - float(va), 6) if (isinstance(va, (int, float)) and isinstance(vb, (int, float))) else None
            rel = round((diff / abs(float(va))) * 100.0, 2) if (diff is not None and abs(float(va)) > 1e-12) else None
            deltas[key] = {"a": va, "b": vb, "delta": diff, "delta_pct": rel}
    return {
        "candidate_a": node_a,
        "candidate_b": node_b,
        "deltas": deltas,
        "same_snapshot": node_a.get("snapshot_sha256") == node_b.get("snapshot_sha256"),
    }
