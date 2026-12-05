"""Project-level 5-object engineering ledger service with coupled invalidation."""
from __future__ import annotations

import json
from math import isclose
from typing import Any

from app.agent3.analysis.buildup import BuildupInput, build as build_analysis
from app.engineering.screening import constraint_envelope as run_screening, mission_closure as run_mission_closure
from app.engineering.units import convert
from .contracts import ExternalCurveInput, LedgerBind, LedgerUpdate, ScreenInput
from .csv_import import parse_external_csv
from .dependencies import DEPENDENCIES, evaluate, invalidate, validate_units
from .loading import combine_cases, weight_balance
from .repo import LedgerRepo
from .snapshots import SNAPSHOT_TYPES, baseline_from, owned_artifact


def _condition_matches(spec_condition: dict, actual: dict | None) -> bool:
    if not actual:
        return False
    for key, expected in spec_condition.items():
        observed = actual.get(key)
        if not isinstance(observed, (int, float)) or not isclose(observed, expected, rel_tol=2e-2, abs_tol=1e-4):
            return False
    return True


def _eval_envelope(spec: dict, values: list[float], source_unit: str, **provenance) -> dict:
    evaluated = [evaluate(spec, v, source_unit, **provenance) for v in values]
    worst = min(evaluated, key=lambda row: min(row["margins"].values()))
    worst["envelope"] = {"min": min(row["value"] for row in evaluated), "max": max(row["value"] for row in evaluated)}
    return worst


class LedgerService:
    def __init__(self, repo: LedgerRepo, state: Any, runtime: Any = None):
        self.repo, self.state, self.runtime = repo, state, runtime

    def read(self, project_id: str) -> dict:
        return self.report(project_id)

    def update(self, project_id: str, payload: dict) -> dict:
        update = LedgerUpdate.model_validate(payload)
        current = self.repo.read(project_id)
        if update.version != current["version"]:
            raise ValueError("Ledger version changed. Read the project ledger before updating.")
        for spec in update.specs or []:
            validate_units(spec)

        changes: set[str] = set()
        next_baseline = None
        if update.baseline_ref:
            item, _ = owned_artifact(self.state, project_id, update.baseline_ref, SNAPSHOT_TYPES)
            next_baseline = baseline_from(
                item, update.length_unit, item.metadata.get("configuration"),
                des_path=update.des_path, des_sha256=item.metadata.get("des_sha256"),
            )

        def edit(ledger: dict) -> None:
            if next_baseline is not None:
                old = ledger.get("baseline")
                if (not old or old.get("snapshot_sha256") != next_baseline["snapshot_sha256"]
                        or old.get("length_unit") != next_baseline["length_unit"]
                        or old.get("des_sha256") != next_baseline.get("des_sha256")):
                    changes.add("geometry")
                ledger["baseline"] = next_baseline
            if update.load_cases is not None:
                cases = [case.model_dump(mode="json") for case in update.load_cases]
                if cases != ledger.get("load_cases", []):
                    changes.add("loading")
                ledger["load_cases"] = cases
            if update.mission is not None:
                mission = update.mission.model_dump(mode="json")
                if mission != ledger.get("mission"):
                    changes.add("mission")
                ledger["mission"] = mission
            if update.specs is not None:
                old_specs = ledger.get("specs", {})
                new_specs = {item.id: item.model_dump(mode="json") for item in update.specs}
                ledger["specs"] = new_specs
                evidence = ledger.setdefault("evidence", {})
                for key in list(evidence):
                    if key not in new_specs:
                        del evidence[key]
                    elif old_specs.get(key) != new_specs[key]:
                        evidence[key].update(status="stale", reason="Constraint specification changed")
            invalidate(ledger, changes)
            if "loading" in changes and "geometry" not in changes:
                buildup = ledger.get("buildup")
                if buildup and buildup.get("mass"):
                    wb = weight_balance({**buildup, "stability": None}, ledger.get("load_cases", []))
                    wb.update(status="stale", reason="Changed project inputs: loading")
                    ledger["weight_balance"] = wb

        self.repo.change(project_id, edit)
        return {**self.report(project_id), "changed_domains": sorted(changes)}

    def buildup(self, project_id: str, payload: dict) -> dict:
        request = BuildupInput.model_validate(payload)
        current = self.repo.read(project_id)
        if request.version != current["version"]:
            raise ValueError("Ledger version changed. Read the project ledger before running buildup.")
        baseline = current.get("baseline")
        if not baseline:
            raise ValueError("Set a frozen ModelBaseline before creating a multi-analysis buildup")

        records = {}
        for kind, ref in request.evidence.items():
            item, raw = owned_artifact(self.state, project_id, ref, {"native_analysis_json"})
            record = json.loads(raw.decode("utf-8"))
            if record.get("analysis") != kind or item.metadata.get("analysis") != kind:
                raise ValueError(f"Artifact {ref} is not a {kind} native analysis")
            if record.get("snapshot_sha256") != baseline["snapshot_sha256"]:
                raise ValueError(f"Artifact {ref} belongs to a different frozen snapshot")
            records[kind] = record

        unit = baseline["length_unit"]
        mass_record = (records.get("comp_mass") or {}).get("data") or {}
        measured_mp = mass_record.get("mass_properties") or {}
        loaded = []
        if measured_mp.get("mass_kg") and isinstance(measured_mp.get("cg"), list) and len(measured_mp["cg"]) == 3:
            loaded = combine_cases(
                {"mass_kg": measured_mp["mass_kg"], "cg": measured_mp["cg"], "length_unit": mass_record.get("length_unit", unit)},
                current.get("load_cases", []),
            )
        valid_cgs = [[convert(c, "m", unit) for c in row["cg_m"]] for row in loaded]
        aft_cg = max(valid_cgs, key=lambda cg: cg[0]) if valid_cgs else None

        built = build_analysis(
            baseline["snapshot_sha256"], unit, records, dict(request.evidence), request, aft_cg, valid_cgs=valid_cgs,
        )
        wb = weight_balance(built, current.get("load_cases", []))
        mission = current.get("mission")
        cl_max = self._resolve_cl_max(current)
        closure = None
        if mission:
            if cl_max is None:
                closure = {"status": "unverified", "reason": "Declare CLmax on MissionSpec or run constraint screening"}
            else:
                closure = run_mission_closure(mission, built, loaded, cl_max)

        def edit(ledger: dict) -> None:
            ledger["buildup"] = built
            ledger["weight_balance"] = wb
            if closure is not None:
                ledger["mission_closure"] = closure
            self._refresh_derived_specs(ledger)

        self.repo.change(project_id, edit)
        return self.report(project_id)

    def screen(self, project_id: str, payload: dict) -> dict:
        request = ScreenInput.model_validate(payload)
        current = self.repo.read(project_id)
        if request.version != current["version"]:
            raise ValueError("Ledger version changed. Read the project ledger before screening.")
        baseline = current.get("baseline")
        buildup = current.get("buildup")
        if not baseline or not buildup or buildup.get("snapshot_sha256") != baseline["snapshot_sha256"]:
            raise ValueError("Run a current-baseline multi-analysis buildup with ParasiteDrag before screening")
        envelope = run_screening(request, buildup)
        envelope["snapshot_sha256"] = baseline["snapshot_sha256"]

        closure = None
        if current.get("mission"):
            loaded = combine_cases(buildup.get("mass"), current.get("load_cases", []))
            closure = run_mission_closure(current["mission"], buildup, loaded, request.cl_max)

        def edit(ledger: dict) -> None:
            ledger["constraint_envelope"] = envelope
            if closure is not None:
                ledger["mission_closure"] = closure
                self._refresh_derived_specs(ledger)

        self.repo.change(project_id, edit)
        return self.report(project_id)

    def bind(self, project_id: str, payload: dict) -> dict:
        request = LedgerBind.model_validate(payload)
        current = self.repo.read(project_id)
        if request.version != current["version"]:
            raise ValueError("Ledger version changed. Read the project ledger before binding evidence.")
        spec = current.get("specs", {}).get(request.spec_id)
        if not spec:
            raise ValueError(f"Unknown constraint spec_id: {request.spec_id}")
        baseline = current.get("baseline")
        if not baseline:
            raise ValueError("Set a frozen ModelBaseline before binding evidence")

        record = self._evaluate_spec(project_id, current, spec, request.evidence_ref)

        def edit(ledger: dict) -> None:
            ledger.setdefault("evidence", {})[request.spec_id] = record

        self.repo.change(project_id, edit)
        return self.report(project_id)

    def import_csv(self, project_id: str, payload: dict) -> dict:
        request = ExternalCurveInput.model_validate(payload)
        current = self.repo.read(project_id)
        if request.version != current["version"]:
            raise ValueError("Ledger version changed. Read the project ledger before importing CSV.")
        curve = parse_external_csv(request, current.get("buildup"))

        def edit(ledger: dict) -> None:
            curves = [c for c in ledger.get("external_curves", []) if c.get("name") != curve["name"]]
            curves.append(curve)
            ledger["external_curves"] = curves

        self.repo.change(project_id, edit)
        return self.report(project_id)

    def report(self, project_id: str) -> dict:
        ledger = self.repo.read(project_id)
        evidence = ledger.get("evidence", {})
        blocking = []
        for spec_id, spec in ledger.get("specs", {}).items():
            row = evidence.get(spec_id)
            if not row or row.get("status") != "pass":
                if spec.get("hard", True):
                    reason = (row.get("reason") or row.get("stale_reason") or row.get("status")) if row else "missing evidence"
                    blocking.append({"spec_id": spec_id, "name": spec.get("name"), "status": row.get("status") if row else "unverified", "reason": reason})
        stale = [{"kind": "spec", "spec_id": key, **row} for key, row in evidence.items() if row.get("status") == "stale"]
        for section in ("buildup", "weight_balance", "constraint_envelope", "mission_closure"):
            obj = ledger.get(section)
            if isinstance(obj, dict) and obj.get("status") == "stale":
                stale.append({"kind": section, "reason": obj.get("reason")})
        buildup = ledger.get("buildup")
        if isinstance(buildup, dict) and isinstance(buildup.get("stability"), dict) and buildup["stability"].get("status") == "stale":
            stale.append({"kind": "buildup.stability", "reason": buildup["stability"].get("reason")})
        return {**ledger, "blocking": blocking, "stale": stale, "recommendation_blocked": bool(blocking)}

    def _resolve_cl_max(self, ledger: dict) -> float | None:
        mission = ledger.get("mission") or {}
        if mission.get("cl_max") is not None:
            return mission["cl_max"]
        envelope = ledger.get("constraint_envelope") or {}
        return (envelope.get("assumptions") or {}).get("cl_max")

    def _refresh_derived_specs(self, ledger: dict) -> None:
        evidence = ledger.setdefault("evidence", {})
        for spec_id, spec in ledger.get("specs", {}).items():
            if spec["quantity"] in {"span", "area"}:
                continue
            try:
                evidence[spec_id] = self._evaluate_spec(None, ledger, spec, None)
            except ValueError:
                continue

    def _evaluate_spec(self, project_id: str | None, ledger: dict, spec: dict, evidence_ref: str | None) -> dict:
        baseline = ledger["baseline"]
        qty = spec["quantity"]
        base_prov = {"spec_id": spec["id"], "snapshot_sha256": baseline["snapshot_sha256"],
                     "dependencies": sorted(DEPENDENCIES[qty])}
        if qty in {"span", "area"}:
            return self._bind_geometry(project_id, baseline, spec, evidence_ref, base_prov, ledger.get("buildup"))
        buildup = ledger.get("buildup")
        wb = ledger.get("weight_balance")
        mc = ledger.get("mission_closure")
        if qty == "drag":
            if not buildup or buildup.get("status") == "stale" or buildup.get("snapshot_sha256") != baseline["snapshot_sha256"]:
                raise ValueError("Current multi-analysis buildup is missing or stale")
            total = (buildup.get("drag") or {}).get("total")
            if total is None:
                raise ValueError("Complete drag buildup (ParasiteDrag + VSPAERO CDi) is required")
            if not _condition_matches(spec["condition"], buildup.get("condition")):
                raise ValueError("Buildup flight condition does not match the drag constraint")
            return evaluate(spec, total, "1", **base_prov, sources=buildup.get("sources"), condition=buildup.get("condition"))
        if qty in {"mass", "xcg", "ycg", "zcg"}:
            if not wb or wb.get("status") == "stale" or not wb.get("cases") or wb.get("snapshot_sha256") != baseline["snapshot_sha256"]:
                raise ValueError("Current weight-and-balance envelope is missing or stale")
            if qty == "mass":
                vals = [c["mass_kg"] for c in wb["cases"]]
                return _eval_envelope(spec, vals, "kg", **base_prov, sources=(buildup or {}).get("sources"))
            axis = {"xcg": 0, "ycg": 1, "zcg": 2}[qty]
            vals = [c["cg_m"][axis] for c in wb["cases"]]
            return _eval_envelope(spec, vals, "m", **base_prov, sources=(buildup or {}).get("sources"))
        if qty == "static_margin":
            if not wb or wb.get("status") != "pass" or wb.get("min_static_margin") is None:
                raise ValueError("Verified weight-and-balance stability envelope is required")
            if not _condition_matches(spec["condition"], wb.get("condition")):
                raise ValueError("Stability flight condition does not match the static margin constraint")
            return evaluate(spec, wb["min_static_margin"], "1", **base_prov, sources=(buildup or {}).get("sources"), condition=wb.get("condition"))
        if qty == "mission_energy":
            if not mc or mc.get("status") in {"stale", "unverified"}:
                raise ValueError((mc or {}).get("reason") or "Verified mission energy closure is required")
            if mc.get("status") == "fail" and mc.get("energy_wh") is None:
                return {**base_prov, "status": "fail", "value": None, "unit": spec["unit"],
                        "margins": {}, "reason": mc.get("reason")}
            row = evaluate(spec, mc["energy_wh"], "Wh", **base_prov, method="aerosandbox-mission-closure")
            if mc.get("status") == "fail":
                row.update(status="fail", reason=mc.get("reason") or "Mission energy exceeds available pack capacity")
            return row
        raise ValueError(f"Unsupported constraint quantity: {qty}")

    def _bind_geometry(self, project_id: str | None, baseline: dict, spec: dict, evidence_ref: str | None, base_prov: dict, buildup: dict | None) -> dict:
        parm_name = "TotalSpan" if spec["quantity"] == "span" else "TotalArea"
        src_unit = baseline["length_unit"] if spec["quantity"] == "span" else f"{baseline['length_unit']}**2"
        measured = None
        source = None
        if self.runtime and getattr(self.runtime, "_browser_session", None) and getattr(self.runtime, "_browser_run", None):
            snap_item, _ = owned_artifact(self.state, project_id, baseline["snapshot_ref"], SNAPSHOT_TYPES)
            reply = self.runtime.browser_call("engineering_design_candidate_inspect", {
                "snapshot_sha256": snap_item.content_hash,
                "snapshot_artifact": snap_item.id,
                "model_name": snap_item.metadata.get("model_name") or snap_item.id,
                "query": {"geometry_id": spec["geometry_id"], "parameter_names": [parm_name, "TotalProjectedSpan"]},
            })
            if reply.get("snapshot_sha256") != baseline["snapshot_sha256"]:
                raise ValueError("Browser inspection snapshot hash differs from baseline")
            for parm in reply.get("parameters") or []:
                if parm.get("name") == parm_name and isinstance(parm.get("value"), (int, float)):
                    measured = float(parm["value"])
                    source = f"native:{baseline['snapshot_ref']}:{parm_name}"
                    break
        if measured is None and evidence_ref and project_id:
            item, raw = owned_artifact(self.state, project_id, evidence_ref, {"native_analysis_json"})
            rec = json.loads(raw.decode("utf-8"))
            if rec.get("snapshot_sha256") != baseline["snapshot_sha256"]:
                raise ValueError("Evidence artifact belongs to a different snapshot")
            ref_data = (rec.get("data") or {}).get("reference") or {}
            sweep_in = (rec.get("data") or {}).get("sweepInputs") or (rec.get("effective_inputs") or {}).get("sweep") or {}
            wing_id = sweep_in.get("WingID")
            if wing_id and wing_id != spec["geometry_id"]:
                raise ValueError("Reference wing ID does not match constraint geometry_id")
            key = "bref" if spec["quantity"] == "span" else "sref"
            if isinstance(ref_data.get(key), (int, float)):
                measured = float(ref_data[key])
                source = f"artifact:{evidence_ref}:{key}"
        if measured is None and buildup and buildup.get("snapshot_sha256") == baseline["snapshot_sha256"] and buildup.get("reference"):
            key = "bref" if spec["quantity"] == "span" else "sref"
            if isinstance(buildup["reference"].get(key), (int, float)):
                measured = float(buildup["reference"][key])
                source = f"buildup:{key}"
        if measured is None:
            raise ValueError(f"Could not read native {parm_name} for geometry {spec['geometry_id']}")
        return evaluate(spec, measured, src_unit, **base_prov, geometry_id=spec["geometry_id"], source=source)
