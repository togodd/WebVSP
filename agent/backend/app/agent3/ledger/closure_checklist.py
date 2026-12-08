"""Ledger report assembly, recommendation gating, and non-blocking closure checklist builder."""
from __future__ import annotations

from app.engineering.performance import classify_applicability


def build_closure_checklist(ledger: dict, applicability: dict) -> list[dict]:
    """Non-blocking DAG status checklist derived from current ledger state."""
    not_app = not applicability.get("applicable", True)
    has_baseline = bool(ledger.get("baseline"))
    has_specs = bool(ledger.get("specs"))
    has_mission = bool(ledger.get("mission"))
    has_buildup = isinstance(ledger.get("buildup"), dict)

    def _sec_state(key: str, *, requires_applicable: bool = False, deps_ok: bool = True, missing_msg: str = "") -> tuple[str, str]:
        if requires_applicable and not_app:
            return "not_applicable", "; ".join(applicability.get("reasons") or ["Out of validated scope"])
        obj = ledger.get(key)
        if isinstance(obj, dict):
            st = str(obj.get("status") or "")
            if st == "not_applicable":
                return "not_applicable", str(obj.get("reason") or "Not applicable")
            if st == "stale":
                return "stale", str(obj.get("reason") or "Upstream input changed")
            if st == "fail":
                return "fail", str(obj.get("reason") or "Verification failed")
            if st == "unverified":
                return "unverified", str(obj.get("reason") or "Incomplete inputs or unverified")
            if st in {"pass", "verified", ""}:
                return "verified", ""
            return "unverified", str(obj.get("reason") or f"Status: {st}")
        if not deps_ok:
            return "missing_input", missing_msg
        return "ready", ""

    items: list[dict] = []
    if has_specs:
        ev = ledger.get("evidence") or {}
        if any((ev.get(k) or {}).get("status") == "stale" for k in ledger["specs"]):
            items.append({"domain": "specs", "status": "stale", "reason": "One or more specs stale"})
        elif all((ev.get(k) or {}).get("status") == "pass" for k in ledger["specs"]):
            items.append({"domain": "specs", "status": "verified", "reason": ""})
        else:
            items.append({"domain": "specs", "status": "ready", "reason": "Awaiting evidence or failing bound"})
    else:
        items.append({"domain": "specs", "status": "missing_input", "reason": "No requirements declared yet"})

    if not_app:
        items.append({"domain": "mission", "status": "not_applicable", "reason": "; ".join(applicability.get("reasons") or [])})
    elif has_mission:
        mc_st, mc_rsn = _sec_state("mission_closure", requires_applicable=True, deps_ok=has_buildup, missing_msg="Run aerodynamic buildup to close mission")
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
    return {
        **ledger,
        "blocking": blocking,
        "stale": stale,
        "recommendation_blocked": bool(blocking),
        "applicability": applicability,
        "closure_checklist": checklist,
    }
