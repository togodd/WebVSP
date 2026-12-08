"""3D native verification and lineage reconciliation for Pareto tradeoff candidates."""
from __future__ import annotations

import json
from typing import Any

from app.agent3.analysis.buildup import BuildupInput
from app.agent3.analysis.buildup import build as build_analysis
from app.engineering.units import convert

from .lineage import upsert_tree_node
from .loading import combine_cases, weight_balance
from .snapshots import SNAPSHOT_TYPES, owned_artifact


def reconcile_tradeoff_candidates(
    state: Any,
    project_id: str,
    current: dict,
    existing: dict,
    candidates: list[Any],
) -> list[dict[str, Any]]:
    verified = list(existing.get("verified_candidates") or [])
    by_ref = {row["candidate_ref"]: row for row in verified if isinstance(row, dict) and row.get("candidate_ref")}
    top_by_role = {row.get("role"): row for row in (existing.get("top_candidates") or []) if isinstance(row, dict)}
    unit = (current.get("baseline") or {}).get("length_unit") or "m"
    for cand in candidates:
        snap_item, _ = owned_artifact(state, project_id, cand.candidate_ref, SNAPSHOT_TYPES)
        records = {}
        adb_ref = None
        cases_ref = None
        polar_ref = None
        for kind, ref in cand.evidence.items():
            art, raw = owned_artifact(state, project_id, ref, {"native_analysis_json"})
            rec = json.loads(raw.decode("utf-8"))
            if rec.get("analysis") != kind or art.metadata.get("analysis") != kind:
                raise ValueError(f"Artifact {ref} is not a {kind} native analysis")
            if rec.get("snapshot_sha256") != snap_item.content_hash:
                raise ValueError(f"Artifact {ref} belongs to a different snapshot than {cand.candidate_ref}")
            records[kind] = rec
            if adb_ref is None:
                prods = art.metadata.get("products") or []
                adb_prod = next((p for p in prods if str(p.get("name", "")).endswith(".adb")), None)
                if adb_prod:
                    adb_ref = adb_prod.get("artifact_ref")
                    base_name = str(adb_prod["name"])[:-4]
                    cases_ref = next((p.get("artifact_ref") for p in prods if p.get("name") == f"{base_name}.adb.cases"), None)
                    polar_ref = next((p.get("artifact_ref") for p in prods if p.get("name") == f"{base_name}.polar"), None)
        mass_data = (records.get("comp_mass") or {}).get("data") or {}
        mp = mass_data.get("mass_properties") or {}
        loaded = []
        if mp.get("mass_kg") and isinstance(mp.get("cg"), list) and len(mp["cg"]) == 3:
            loaded = combine_cases(
                {"mass_kg": mp["mass_kg"], "cg": mp["cg"], "length_unit": mass_data.get("length_unit", unit)},
                current.get("load_cases", []),
            )
        valid_cgs = [[convert(c, "m", unit) for c in row["cg_m"]] for row in loaded]
        aft_cg = max(valid_cgs, key=lambda cg: cg[0]) if valid_cgs else None
        built = build_analysis(
            snap_item.content_hash, unit, records, dict(cand.evidence),
            BuildupInput(version=0, evidence=cand.evidence, alpha_deg=cand.alpha_deg),
            aft_cg, valid_cgs=valid_cgs,
            airfoil_studies=current.get("airfoil_studies"),
            mission=current.get("mission"),
        )
        wb = weight_balance(built, current.get("load_cases", []))
        ref_dims = built.get("reference") or {}
        native_cd = (built.get("drag") or {}).get("total")
        native_cl = built.get("lift")
        native_ld = (native_cl / native_cd) if (native_cl is not None and native_cd and native_cd > 0) else None
        screen_ref = top_by_role.get(cand.role)
        cd_delta = (native_cd - screen_ref["cd"]) if (screen_ref and native_cd is not None) else None
        ld_delta = (native_ld - screen_ref["ld"]) if (screen_ref and native_ld is not None) else None
        by_ref[cand.candidate_ref] = {
            "candidate_ref": cand.candidate_ref,
            "label": cand.label,
            "role": cand.role,
            "geometry_id": cand.geometry_id,
            "snapshot_sha256": snap_item.content_hash,
            "adb_artifact_ref": adb_ref,
            "cases_artifact_ref": cases_ref,
            "polar_artifact_ref": polar_ref,
            "status": built.get("status"),
            "native_span": ref_dims.get("bref"),
            "native_sref": ref_dims.get("sref"),
            "native_mass_kg": (built.get("mass") or {}).get("mass_kg"),
            "native_cd0": (built.get("drag") or {}).get("parasite"),
            "native_cdi": (built.get("drag") or {}).get("induced"),
            "native_cd_total": native_cd,
            "native_cl": native_cl,
            "native_ld": round(native_ld, 4) if native_ld is not None else None,
            "native_static_margin": wb.get("min_static_margin"),
            "screening_cd": screen_ref.get("cd") if screen_ref else None,
            "screening_ld": screen_ref.get("ld") if screen_ref else None,
            "cd_delta": round(cd_delta, 6) if cd_delta is not None else None,
            "ld_delta": round(ld_delta, 4) if ld_delta is not None else None,
            "sources": dict(cand.evidence),
        }
    return list(by_ref.values())


def sync_verified_candidates_to_tree(ledger: dict, verified_candidates: list[dict[str, Any]]) -> None:
    for vc in verified_candidates:
        if isinstance(vc, dict) and vc.get("candidate_ref"):
            node = upsert_tree_node(
                ledger,
                candidate_ref=vc["candidate_ref"],
                snapshot_sha256=vc.get("snapshot_sha256", ""),
                length_unit=(ledger.get("baseline") or {}).get("length_unit") or "m",
                label=vc.get("label"),
                parent_candidate_id=(ledger.get("baseline") or {}).get("snapshot_ref"),
                decision_note=f"Tradeoff candidate ({vc.get('role', 'candidate')})",
            )
            node["metrics"] = {
                k: v for k, v in {
                    "status": vc.get("status"),
                    "mass_kg": vc.get("native_mass_kg"),
                    "cd0": vc.get("native_cd0"),
                    "cdi": vc.get("native_cdi"),
                    "cd_total": vc.get("native_cd_total"),
                    "cl": vc.get("native_cl"),
                    "ld": vc.get("native_ld"),
                    "static_margin": vc.get("native_static_margin"),
                    "sref": vc.get("native_sref"),
                    "bref": vc.get("native_span"),
                }.items() if v is not None
            }
