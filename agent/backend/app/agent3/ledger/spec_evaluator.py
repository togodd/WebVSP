"""Constraint spec evaluation, geometry readback binding, and derived-spec refresh for the engineering ledger."""
from __future__ import annotations

import json
from math import isclose
from typing import Any

from .closure_provenance import bind_spec_evidence_provenance
from .dependencies import DEPENDENCIES, evaluate
from .snapshots import SNAPSHOT_TYPES, owned_artifact


def condition_matches(spec_condition: dict, actual: dict | None) -> bool:
    if not actual:
        return False
    for key, expected in spec_condition.items():
        observed = actual.get(key)
        if not isinstance(observed, (int, float)) or not isclose(observed, expected, rel_tol=2e-2, abs_tol=1e-4):
            return False
    return True


def eval_envelope(spec: dict, values: list[float], source_unit: str, **provenance) -> dict:
    evaluated = [evaluate(spec, v, source_unit, **provenance) for v in values]
    worst = min(evaluated, key=lambda row: min(row["margins"].values()))
    worst["envelope"] = {"min": min(row["value"] for row in evaluated), "max": max(row["value"] for row in evaluated)}
    return worst


def resolve_cl_max(ledger: dict) -> float | None:
    mission = ledger.get("mission") or {}
    if mission.get("cl_max") is not None:
        return mission["cl_max"]
    envelope = ledger.get("constraint_envelope") or {}
    if (envelope.get("assumptions") or {}).get("cl_max") is not None:
        return envelope["assumptions"]["cl_max"]
    studies = ledger.get("airfoil_studies") or []
    if studies and isinstance(studies[-1], dict):
        return (studies[-1].get("summary") or {}).get("cl_max_3d_est")
    return None


def bind_geometry(
    state: Any,
    runtime: Any,
    project_id: str | None,
    baseline: dict,
    spec: dict,
    evidence_ref: str | None,
    base_prov: dict,
    buildup: dict | None,
) -> dict:
    parm_name = "TotalSpan" if spec["quantity"] == "span" else "TotalArea"
    src_unit = baseline["length_unit"] if spec["quantity"] == "span" else f"{baseline['length_unit']}**2"
    geom_id = spec.get("geometry_id")
    measured = None
    source = None
    executor = getattr(runtime, "executor", None) or getattr(runtime, "engine_executor", None) if runtime else None
    has_live_browser = bool(runtime and getattr(runtime, "_browser_session", None) and getattr(runtime, "_browser_run", None))
    can_native_inspect = bool(
        executor is not None
        and (has_live_browser or (hasattr(executor, "handles_offline") and executor.handles_offline("candidate_inspect", {})))
    )
    if geom_id and (can_native_inspect or has_live_browser):
        snap_item, _ = owned_artifact(state, project_id, baseline["snapshot_ref"], SNAPSHOT_TYPES)
        inspect_args = {
            "snapshot_sha256": snap_item.content_hash,
            "snapshot_artifact": snap_item.id,
            "model_name": snap_item.metadata.get("model_name") or snap_item.id,
            "query": {"geometry_id": geom_id, "parameter_names": [parm_name, "TotalProjectedSpan"]},
        }
        if executor is not None:
            reply = executor.inspect("candidate_inspect", inspect_args)
        else:
            reply = runtime.browser_call("engineering_design_candidate_inspect", inspect_args)
        if reply.get("snapshot_sha256") != baseline["snapshot_sha256"]:
            raise ValueError("Browser inspection snapshot hash differs from baseline")
        for parm in reply.get("parameters") or []:
            if parm.get("name") == parm_name and isinstance(parm.get("value"), (int, float)):
                measured = float(parm["value"])
                source = f"native:{baseline['snapshot_ref']}:{parm_name}"
                break
    if measured is None and evidence_ref and project_id:
        item, raw = owned_artifact(state, project_id, evidence_ref, {"native_analysis_json"})
        rec = json.loads(raw.decode("utf-8"))
        if rec.get("snapshot_sha256") != baseline["snapshot_sha256"]:
            raise ValueError("Evidence artifact belongs to a different snapshot")
        ref_data = (rec.get("data") or {}).get("reference") or {}
        sweep_in = (rec.get("data") or {}).get("sweepInputs") or (rec.get("effective_inputs") or {}).get("sweep") or {}
        wing_id = sweep_in.get("WingID")
        if geom_id and wing_id and wing_id != geom_id:
            raise ValueError("Reference wing ID does not match constraint geometry_id")
        key = "bref" if spec["quantity"] == "span" else "sref"
        if isinstance(ref_data.get(key), (int, float)):
            measured = float(ref_data[key])
            source = f"artifact:{evidence_ref}:{key}"
            if not geom_id and wing_id:
                geom_id = wing_id
    if measured is None and buildup and buildup.get("snapshot_sha256") == baseline["snapshot_sha256"] and buildup.get("reference"):
        key = "bref" if spec["quantity"] == "span" else "sref"
        if isinstance(buildup["reference"].get(key), (int, float)):
            measured = float(buildup["reference"][key])
            source = f"buildup:{key}"
    if measured is None:
        if not geom_id:
            raise ValueError(
                f"Geometry constraint {spec['id']!r} has no geometry_id yet; update the spec with the wing's "
                "geometry_id or run buildup / pass evidence_ref on the baseline snapshot."
            )
        raise ValueError(f"Could not read native {parm_name} for geometry {geom_id}")
    return evaluate(
        spec,
        measured,
        src_unit,
        **base_prov,
        geometry_id=geom_id,
        source=source,
        sources=(buildup or {}).get("sources"),
        evidence_ref=evidence_ref,
    )


def evaluate_spec(
    state: Any,
    runtime: Any,
    project_id: str | None,
    ledger: dict,
    spec: dict,
    evidence_ref: str | None,
) -> dict:
    baseline = ledger["baseline"]
    qty = spec["quantity"]
    base_prov = {
        "spec_id": spec["id"],
        "snapshot_sha256": baseline["snapshot_sha256"],
        "dependencies": sorted(DEPENDENCIES[qty]),
    }

    def bind(result: dict, method: str | None = None) -> dict:
        if method:
            result.setdefault("method", method)
        return bind_spec_evidence_provenance(result, spec, ledger)

    if qty in {"span", "area"}:
        result = bind_geometry(
            state, runtime, project_id, baseline, spec, evidence_ref, base_prov, ledger.get("buildup")
        )
        geometry_source = str(result.get("source") or "")
        geometry_method = (
            "openvsp-native-parameter-readback" if geometry_source.startswith("native:")
            else "native-analysis-artifact-reference" if geometry_source.startswith("artifact:")
            else "native-buildup-reference"
        )
        return bind(result, geometry_method)
    buildup = ledger.get("buildup")
    wb = ledger.get("weight_balance")
    mc = ledger.get("mission_closure")
    if qty == "drag":
        if not buildup or buildup.get("status") == "stale" or buildup.get("snapshot_sha256") != baseline["snapshot_sha256"]:
            raise ValueError("Current multi-analysis buildup is missing or stale")
        total = (buildup.get("drag") or {}).get("total")
        if total is None:
            raise ValueError("Complete drag buildup (ParasiteDrag + VSPAERO CDi) is required")
        if not condition_matches(spec["condition"], buildup.get("condition")):
            raise ValueError("Buildup flight condition does not match the drag constraint")
        return bind(evaluate(
            spec,
            total,
            "1",
            **base_prov,
            source="ledger:buildup.drag.total",
            sources=buildup.get("sources"),
            condition=buildup.get("condition"),
        ), "native-parasite-and-induced-drag-buildup")
    if qty == "l_d":
        if not buildup or buildup.get("status") == "stale" or buildup.get("snapshot_sha256") != baseline["snapshot_sha256"]:
            raise ValueError("Current multi-analysis buildup is missing or stale")
        total = (buildup.get("drag") or {}).get("total")
        lift = buildup.get("lift")
        if not isinstance(lift, (int, float)) or not isinstance(total, (int, float)) or total <= 0:
            raise ValueError("Complete lift and drag buildup (ParasiteDrag + VSPAERO sweep) is required for L/D")
        if not condition_matches(spec.get("condition") or {}, buildup.get("condition")):
            raise ValueError("Buildup flight condition does not match the L/D constraint")
        return bind(evaluate(
            spec,
            float(lift) / float(total),
            "1",
            **base_prov,
            source="ledger:buildup.lift/drag.total",
            sources=buildup.get("sources"),
            condition=buildup.get("condition"),
        ), "native-vspaero-and-parasitedrag-buildup")
    if qty in {"mass", "xcg", "ycg", "zcg"}:
        if not wb or wb.get("status") == "stale" or not wb.get("cases") or wb.get("snapshot_sha256") != baseline["snapshot_sha256"]:
            raise ValueError("Current weight-and-balance envelope is missing or stale")
        if qty == "mass":
            vals = [c["mass_kg"] for c in wb["cases"]]
            return bind(eval_envelope(
                spec,
                vals,
                "kg",
                **base_prov,
                source="ledger:weight_balance.cases.mass_kg",
                sources=(buildup or {}).get("sources"),
                load_cases=ledger.get("load_cases") or [],
            ), "native-massprop-with-declared-loading")
        axis = {"xcg": 0, "ycg": 1, "zcg": 2}[qty]
        vals = [c["cg_m"][axis] for c in wb["cases"]]
        return bind(eval_envelope(
            spec,
            vals,
            "m",
            **base_prov,
            source=f"ledger:weight_balance.cases.cg_m[{axis}]",
            sources=(buildup or {}).get("sources"),
            load_cases=ledger.get("load_cases") or [],
        ), "native-massprop-with-declared-loading")
    if qty == "static_margin":
        if not wb or wb.get("status") != "pass" or wb.get("min_static_margin") is None:
            raise ValueError("Verified weight-and-balance stability envelope is required")
        if not condition_matches(spec["condition"], wb.get("condition")):
            raise ValueError("Stability flight condition does not match the static margin constraint")
        return bind(evaluate(
            spec,
            wb["min_static_margin"],
            "1",
            **base_prov,
            source="ledger:weight_balance.min_static_margin",
            sources=(buildup or {}).get("sources"),
            condition=wb.get("condition"),
        ), "native-massprop-and-vspaero-stability")
    if qty == "mission_energy":
        if not mc or mc.get("status") in {"stale", "unverified"}:
            raise ValueError((mc or {}).get("reason") or "Verified mission energy closure is required")
        if mc.get("energy_wh") is None:
            if mc.get("status") == "fail":
                return bind({**base_prov, "status": "fail", "value": None, "unit": spec["unit"],
                             "margins": {}, "reason": mc.get("reason"),
                             "source": "ledger:mission_closure.energy_wh",
                             "sources": (buildup or {}).get("sources")}, "aerosandbox-mission-closure")
            raise ValueError(
                "Mission closure produced fuel/glide metrics rather than electrical energy_wh; "
                "declare a 'mission_fuel' (kg) or 'range' (km) constraint instead."
            )
        row = evaluate(
            spec,
            mc["energy_wh"],
            "Wh",
            **base_prov,
            method="aerosandbox-mission-closure",
            source="ledger:mission_closure.energy_wh",
            sources=(buildup or {}).get("sources"),
            condition=(buildup or {}).get("condition"),
        )
        if mc.get("status") == "fail":
            row.update(status="fail", reason=mc.get("reason") or "Mission energy exceeds available pack capacity")
        return bind(row)
    if qty == "mission_fuel":
        if not mc or mc.get("status") in {"stale", "unverified"}:
            raise ValueError((mc or {}).get("reason") or "Verified mission fuel closure is required")
        if mc.get("fuel_required_kg") is None:
            raise ValueError("Mission closure did not produce fuel_required_kg (requires fuel or hybrid mission)")
        row = evaluate(
            spec,
            mc["fuel_required_kg"],
            "kg",
            **base_prov,
            method="aerosandbox-mission-closure",
            source="ledger:mission_closure.fuel_required_kg",
            sources=(buildup or {}).get("sources"),
            condition=(buildup or {}).get("condition"),
        )
        if mc.get("status") == "fail":
            row.update(status="fail", reason=mc.get("reason") or "Mission fuel exceeds usable tank capacity")
        return bind(row)
    if qty == "range":
        perf = ledger.get("performance")
        range_val = None
        method_name = "aerosandbox-mission-closure"
        mc_failed = False
        if mc and mc.get("status") not in {"stale", "unverified"} and mc.get("range_km") is not None:
            range_val = mc["range_km"]
            mc_failed = mc.get("status") == "fail"
        elif isinstance(perf, dict) and perf.get("status") == "verified":
            pr = perf.get("payload_range") or {}
            gp = perf.get("glider_polar") or {}
            range_val = (
                pr.get("harmonic_range_km")
                or pr.get("ferry_range_km")
                or gp.get("still_air_glide_range_km")
            )
            method_name = "conceptual-performance"
        if range_val is None:
            raise ValueError("Verified mission closure or performance range_km is required")
        range_source = (
            "ledger:mission_closure.range_km"
            if method_name == "aerosandbox-mission-closure"
            else "ledger:performance.payload_range-or-glider_polar"
        )
        row = evaluate(
            spec,
            range_val,
            "km",
            **base_prov,
            method=method_name,
            source=range_source,
            sources=(buildup or {}).get("sources"),
            condition=(buildup or {}).get("condition"),
        )
        if mc_failed:
            row.update(status="fail", reason=mc.get("reason") or "Mission closure failed")
        return bind(row)
    raise ValueError(f"Unsupported constraint quantity: {qty}")


def refresh_derived_specs(state: Any, runtime: Any, ledger: dict) -> None:
    evidence = ledger.setdefault("evidence", {})
    for spec_id, spec in ledger.get("specs", {}).items():
        if spec["quantity"] in {"span", "area"}:
            continue
        try:
            evidence[spec_id] = evaluate_spec(state, runtime, None, ledger, spec, None)
        except ValueError:
            continue
