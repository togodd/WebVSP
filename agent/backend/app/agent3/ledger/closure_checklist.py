"""Ledger report assembly, recommendation gating, and non-blocking closure checklist builder."""
from __future__ import annotations

from app.engineering.performance import classify_applicability

from .closure_provenance import (
    mission_closure_input_fingerprint,
    spec_evidence_input_fingerprint,
    spec_requirement_fingerprint,
)


def _has_evidence_source(row: dict) -> bool:
    def present(value) -> bool:
        if isinstance(value, str):
            return bool(value.strip())
        if isinstance(value, dict):
            return any(present(item) for item in value.values())
        if isinstance(value, (list, tuple, set)):
            return any(present(item) for item in value)
        return False

    for key in ("source", "sources", "evidence_ref", "source_artifact"):
        if present(row.get(key)):
            return True
    return False


def _spec_evidence_state(
    spec: dict,
    row: dict | None,
    baseline_sha: str | None,
    ledger: dict,
) -> tuple[str, str]:
    if not isinstance(row, dict):
        return "ready", "No evidence bound"
    status = str(row.get("status") or "")
    if status == "stale":
        return "stale", str(row.get("reason") or "Evidence was invalidated by changed inputs")
    if status not in {"pass", "fail", "verified"}:
        return "unverified", str(row.get("reason") or f"Evidence status is {status or 'missing'}")
    if not baseline_sha:
        return "unverified", "No active model snapshot is available"
    result_sha = row.get("snapshot_sha256")
    if not result_sha:
        return "unverified", "Evidence is not bound to a model file hash"
    if result_sha != baseline_sha:
        return "stale", "Evidence belongs to a different model file"
    requirement_fingerprint = row.get("requirement_fingerprint_sha256")
    if not isinstance(requirement_fingerprint, str) or not requirement_fingerprint:
        return "unverified", "Evidence is not bound to this requirement revision"
    if requirement_fingerprint != spec_requirement_fingerprint(spec):
        return "stale", "Requirement changed after this evidence was recorded"
    if not isinstance(spec.get("source_text"), str) or not spec["source_text"].strip():
        return "unverified", "The original requirement wording is missing"
    if not isinstance(row.get("method"), str) or not row["method"].strip():
        return "unverified", "The verification method is missing"
    if not _has_evidence_source(row):
        return "unverified", "The measurement source is missing"
    input_fingerprint = row.get("input_fingerprint_sha256")
    if not isinstance(input_fingerprint, str) or not input_fingerprint:
        return "unverified", "Evidence is missing the inputs used for this measurement"
    if input_fingerprint != spec_evidence_input_fingerprint(spec, ledger, row):
        return "stale", "Analysis condition, loading, or result inputs changed after measurement"
    if status == "fail":
        return "fail", str(row.get("reason") or "The measured result is outside the requirement")
    return "verified", ""


def build_closure_checklist(ledger: dict, applicability: dict) -> list[dict]:
    """Non-blocking DAG status checklist derived from current ledger state."""
    not_app = not applicability.get("applicable", True)
    baseline_sha = (ledger.get("baseline") or {}).get("snapshot_sha256")
    has_baseline = bool(baseline_sha)
    has_specs = bool(ledger.get("specs"))
    has_mission = bool(ledger.get("mission"))
    buildup = ledger.get("buildup")
    has_buildup = bool(
        isinstance(buildup, dict)
        and baseline_sha
        and buildup.get("snapshot_sha256") == baseline_sha
    )

    def _sec_state(
        key: str,
        *,
        requires_applicable: bool = False,
        deps_ok: bool = True,
        missing_msg: str = "",
        require_snapshot_binding: bool = False,
        require_mission_provenance: bool = False,
    ) -> tuple[str, str]:
        if requires_applicable and not_app:
            return "not_applicable", "; ".join(applicability.get("reasons") or ["Out of validated scope"])
        obj = ledger.get(key)
        if isinstance(obj, dict):
            st = str(obj.get("status") or "")
            if st == "not_applicable":
                return "not_applicable", str(obj.get("reason") or "Not applicable")
            if st == "stale":
                return "stale", str(obj.get("reason") or "Upstream input changed")
            if st == "unverified":
                return "unverified", str(obj.get("reason") or "Incomplete inputs or unverified")
            if st in {"pass", "verified", "fail"} and require_snapshot_binding:
                if not baseline_sha:
                    return "unverified", "No active model snapshot is available to verify this result"
                result_sha = obj.get("snapshot_sha256")
                if not result_sha:
                    return "unverified", "Mission result is not bound to a model snapshot"
                if result_sha != baseline_sha:
                    return "stale", "Mission result belongs to a different model snapshot"
                if require_mission_provenance:
                    cl_max = obj.get("cl_max_used")
                    fingerprint = obj.get("input_fingerprint_sha256")
                    if not isinstance(cl_max, (int, float)) or not isinstance(fingerprint, str) or not fingerprint:
                        return "unverified", "Mission result is missing its condition and loading input fingerprint"
                    current_fingerprint = mission_closure_input_fingerprint(
                        baseline=ledger.get("baseline"),
                        mission=ledger.get("mission"),
                        load_cases=ledger.get("load_cases"),
                        buildup=ledger.get("buildup"),
                        cl_max=cl_max,
                    )
                    if fingerprint != current_fingerprint:
                        return "stale", "Mission, loading, or flight-condition inputs changed"
                    fidelity = obj.get("fidelity")
                    if (
                        not isinstance(fidelity, dict)
                        or not isinstance(fidelity.get("method"), str)
                        or not fidelity["method"].strip()
                        or not isinstance(obj.get("segments"), list)
                        or not obj["segments"]
                        or not isinstance(obj.get("assumption_source"), str)
                        or not obj["assumption_source"].strip()
                    ):
                        return "unverified", "Mission result is missing its method, segment results, or assumption source"
            if st in {"pass", "verified"}:
                return "verified", ""
            if st == "fail":
                return "fail", str(obj.get("reason") or "Verification failed")
            return "unverified", str(obj.get("reason") or "Result has no verification status")
        if not deps_ok:
            return "missing_input", missing_msg
        return "ready", ""

    items: list[dict] = []
    if has_specs:
        ev = ledger.get("evidence") or {}
        spec_rows = []
        for spec_id, spec in ledger["specs"].items():
            evidence_row = ev.get(spec_id)
            status, reason = _spec_evidence_state(spec, evidence_row, baseline_sha, ledger)
            spec_rows.append({
                "spec_id": spec_id,
                "name": spec.get("name"),
                "source_text": spec.get("source_text"),
                "hard": spec.get("hard", True),
                "status": status,
                "reason": reason,
                "value": (evidence_row or {}).get("value"),
                "unit": (evidence_row or {}).get("unit"),
                "method": (evidence_row or {}).get("method"),
                "source": (evidence_row or {}).get("source"),
                "sources": (evidence_row or {}).get("sources"),
                "condition": (evidence_row or {}).get("condition"),
                "margins": (evidence_row or {}).get("margins"),
            })
        statuses = {row["status"] for row in spec_rows}
        if "stale" in statuses:
            status, reason = "stale", "One or more requirement results belong to an earlier input"
        elif "fail" in statuses:
            status, reason = "fail", "One or more measured results fail a hard or stated requirement"
        elif "unverified" in statuses:
            status, reason = "unverified", "One or more results lack complete source provenance"
        elif "ready" in statuses:
            status, reason = "ready", "Awaiting evidence for one or more requirements"
        else:
            status, reason = "verified", ""
        items.append({"domain": "specs", "status": status, "reason": reason, "items": spec_rows})
    else:
        items.append({"domain": "specs", "status": "missing_input", "reason": "No requirements declared yet"})

    if not_app:
        items.append({"domain": "mission", "status": "not_applicable", "reason": "; ".join(applicability.get("reasons") or [])})
    elif has_mission:
        mc_st, mc_rsn = _sec_state(
            "mission_closure",
            requires_applicable=True,
            deps_ok=has_buildup,
            missing_msg="Run aerodynamic buildup to close mission",
            require_snapshot_binding=True,
            require_mission_provenance=True,
        )
        items.append({"domain": "mission", "status": mc_st, "reason": mc_rsn})
    else:
        items.append({"domain": "mission", "status": "missing_input", "reason": "Define mission profile"})

    domain_defs = [
        ("constraints", "constraint_envelope", True, has_baseline and has_buildup, "Requires frozen baseline + ParasiteDrag buildup"),
        ("airfoil", "airfoil_studies", False, True, ""),
        ("loads_weight", "loads_weight", True, True, ""),
        ("dynamics", "dynamics", False, has_buildup, "Requires MassProp + VSPAERO stability buildup"),
        ("performance", "performance", True, True, ""),
        ("tradeoff", "tradeoff", True, True, ""),
    ]
    for domain, key, req_app, deps_ok, msg in domain_defs:
        if key == "airfoil_studies":
            studies = ledger.get("airfoil_studies") or []
            items.append({"domain": domain, "status": "verified" if studies else "ready", "reason": "" if studies else "Optional 2D airfoil study"})
        else:
            st, rsn = _sec_state(key, requires_applicable=req_app, deps_ok=deps_ok, missing_msg=msg)
            items.append({"domain": domain, "status": st, "reason": rsn})
    return items


def build_ledger_report(ledger: dict) -> dict:
    evidence = ledger.get("evidence", {})
    blocking = []
    for spec_id, spec in ledger.get("specs", {}).items():
        row = evidence.get(spec_id)
        if not row or row.get("status") != "pass":
            if spec.get("hard", True):
                reason = (row.get("reason") or row.get("stale_reason") or row.get("status")) if row else "missing evidence"
                blocking.append({"spec_id": spec_id, "name": spec.get("name"), "status": row.get("status") if row else "unverified", "reason": reason})
    stale = [{"kind": "spec", "spec_id": key, **row} for key, row in evidence.items() if row.get("status") == "stale"]
    for section in ("buildup", "weight_balance", "constraint_envelope", "mission_closure", "loads_weight", "dynamics", "tradeoff", "performance", "parameter_sweep"):
        obj = ledger.get(section)
        if isinstance(obj, dict) and obj.get("status") == "stale":
            stale.append({"kind": section, "reason": obj.get("reason")})
    buildup = ledger.get("buildup")
    if isinstance(buildup, dict) and isinstance(buildup.get("stability"), dict) and buildup["stability"].get("status") == "stale":
        stale.append({"kind": "buildup.stability", "reason": buildup["stability"].get("reason")})
    profile = ledger.get("vehicle_profile") or {}
    mission = ledger.get("mission") or {}
    lw_inputs = (ledger.get("loads_weight") or {}).get("class2_weights") or {}
    ac_class = profile.get("aircraft_class") or lw_inputs.get("aircraft_class") or "ga"
    prop_type = profile.get("propulsion_type") or mission.get("propulsion_type") or "electric"
    cruise_mach = float(profile.get("cruise_mach", 0.18))
    has_wave = bool(((buildup or {}).get("drag") or {}).get("wave"))
    applicability = classify_applicability(ac_class, prop_type, cruise_mach, has_wave_drag=has_wave)
    checklist = build_closure_checklist(ledger, applicability)
    listed_stale_specs = {
        row.get("spec_id")
        for section in checklist if section.get("domain") == "specs"
        for row in section.get("items", []) if row.get("status") == "stale"
    }
    existing_stale_specs = {row.get("spec_id") for row in stale if row.get("kind") == "spec"}
    for spec_id in sorted(listed_stale_specs - existing_stale_specs):
        spec_row = next(row for section in checklist if section.get("domain") == "specs"
                        for row in section.get("items", []) if row.get("spec_id") == spec_id)
        stale.append({"kind": "spec", "spec_id": spec_id, "reason": spec_row.get("reason")})
    return {
        **ledger,
        "blocking": blocking,
        "stale": stale,
        "recommendation_blocked": bool(blocking),
        "applicability": applicability,
        "closure_checklist": checklist,
    }
