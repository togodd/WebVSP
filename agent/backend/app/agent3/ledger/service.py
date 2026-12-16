"""Project-level 5-object engineering ledger service with coupled invalidation."""
from __future__ import annotations

import json
from typing import Any

from app.agent3.analysis.buildup import BuildupInput
from app.agent3.analysis.buildup import build as build_analysis
from app.engineering.loads_weight import analyze_loads_weight
from app.engineering.sizing import (
    constraint_envelope as run_screening,
)
from app.engineering.sizing import (
    mission_closure as run_mission_closure,
)
from app.engineering.sizing_opti import pareto_tradeoff as run_pareto_tradeoff
from app.engineering.stability_dynamics import analyze_dynamics
from app.engineering.units import convert

from .closure_checklist import build_closure_checklist, build_ledger_report
from .closure_provenance import (
    bind_mission_closure_inputs,
    mission_computation_inputs,
    mission_profile_computation_inputs,
)
from .contracts import (
    ExternalCurveInput,
    HttpLedgerUpdate,
    LedgerBind,
    ScreenInput,
    TradeoffInput,
)
from .contracts_physics import DynamicsSpec, LoadsWeightSpec
from .csv_import import parse_external_csv
from .dependencies import invalidate, validate_units
from .lineage import compare_tree_nodes, update_active_node_metrics, upsert_tree_node
from .loading import combine_cases, weight_balance
from .repo import LedgerRepo
from .service_physics import (
    merge_profile_taxonomy,
    run_airfoil_action,
    run_dynamics_action,
    run_loads_weight_action,
    run_performance_action,
)
from .snapshots import SNAPSHOT_TYPES, baseline_from, owned_artifact
from .spec_evaluator import (
    evaluate_spec,
    refresh_derived_specs,
    resolve_cl_max,
)
from .tradeoff_verifier import (
    reconcile_tradeoff_candidates,
    sync_verified_candidates_to_tree,
)


class LedgerService:
    def __init__(self, repo: LedgerRepo, state: Any, runtime: Any = None):
        self.repo, self.state, self.runtime = repo, state, runtime

    def read(self, project_id: str) -> dict:
        return self.report(project_id)

    @staticmethod
    def validate_screen_input(payload: dict) -> ScreenInput:
        return ScreenInput.model_validate(payload)

    @staticmethod
    def validate_sweep_input(payload: dict) -> dict[str, Any]:
        from .contracts_physics import SweepSpec

        return SweepSpec.model_validate(payload).model_dump(mode="json", exclude_none=True)

    def update(self, project_id: str, payload: dict) -> dict:
        update = HttpLedgerUpdate.model_validate(payload)
        current = self.repo.read(project_id)
        if update.version is not None and update.version != current["version"]:
            raise ValueError("Ledger version changed. Read the project ledger before updating.")
        for spec in update.specs or []:
            validate_units(spec)

        changes: set[str] = set()
        next_baseline = None
        baseline_label = None
        if update.baseline_ref:
            item, _ = owned_artifact(self.state, project_id, update.baseline_ref, SNAPSHOT_TYPES)
            eff_length_unit = (
                update.length_unit
                or (current.get("baseline") or {}).get("length_unit")
                or "m"
            )
            next_baseline = baseline_from(
                item, eff_length_unit, item.metadata.get("configuration"),
                des_path=update.des_path, des_sha256=item.metadata.get("des_sha256"),
            )
            baseline_label = item.metadata.get("label") or item.metadata.get("model_name")
            inferred_parent = (
                update.parent_candidate_id
                or item.metadata.get("parent_candidate_id")
                or item.metadata.get("derived_from")
            )
            note = update.decision_note or item.metadata.get("decision_note")
            if inferred_parent:
                next_baseline["parent_candidate_id"] = inferred_parent
            if note:
                next_baseline["decision_note"] = note

        def edit(ledger: dict) -> None:
            if next_baseline is not None:
                old = ledger.get("baseline")
                if (not old or old.get("snapshot_sha256") != next_baseline["snapshot_sha256"]
                        or old.get("length_unit") != next_baseline["length_unit"]
                        or old.get("des_sha256") != next_baseline.get("des_sha256")):
                    changes.add("geometry")
                parent_id = next_baseline.get("parent_candidate_id") or (
                    old.get("snapshot_ref") if old and old.get("snapshot_ref") != next_baseline["snapshot_ref"] else None
                )
                if parent_id:
                    next_baseline["parent_candidate_id"] = parent_id
                ledger["baseline"] = next_baseline
                upsert_tree_node(
                    ledger,
                    candidate_ref=next_baseline["snapshot_ref"],
                    snapshot_sha256=next_baseline["snapshot_sha256"],
                    length_unit=next_baseline["length_unit"],
                    label=baseline_label,
                    parent_candidate_id=parent_id,
                    decision_note=next_baseline.get("decision_note"),
                )
            if update.load_cases is not None:
                cases = [case.model_dump(mode="json") for case in update.load_cases]
                if cases != ledger.get("load_cases", []):
                    changes.add("loading")
                ledger["load_cases"] = cases
            if update.mission is not None:
                mission = update.mission.model_dump(mode="json")
                if mission_computation_inputs(mission) != mission_computation_inputs(ledger.get("mission")):
                    changes.add("mission")
                ledger["mission"] = mission
                if "mission" not in changes and isinstance(ledger.get("mission_closure"), dict):
                    ledger["mission_closure"]["assumption_source"] = mission.get("assumption_source") or ""
            if update.vehicle_profile is not None:
                profile = update.vehicle_profile.model_dump(mode="json")
                if mission_profile_computation_inputs(profile) != mission_profile_computation_inputs(ledger.get("vehicle_profile")):
                    changes.add("mission")
                ledger["vehicle_profile"] = profile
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
            if getattr(update, "clear_selected_design_point", False):
                env = ledger.get("constraint_envelope")
                if isinstance(env, dict):
                    env.pop("selected_design_point", None)
            elif update.selected_design_point is not None:
                env = ledger.get("constraint_envelope")
                if not isinstance(env, dict):
                    raise ValueError("Run constraint screening before selecting a design point.")
                if env.get("status") == "stale" or (changes & {"geometry", "loading", "mission"}):
                    raise ValueError("Constraint envelope is stale; re-run screening before selecting a design point.")
                env["selected_design_point"] = update.selected_design_point.model_dump(mode="json")
            invalidate(ledger, changes)
            if "loading" in changes and "geometry" not in changes:
                buildup = ledger.get("buildup")
                if buildup and buildup.get("mass"):
                    wb = weight_balance({**buildup, "stability": None}, ledger.get("load_cases", []))
                    wb.update(status="stale", reason="Changed project inputs: loading")
                    ledger["weight_balance"] = wb
            update_active_node_metrics(ledger)

        self.repo.change(project_id, edit, expected_version=update.version)
        return {**self.report(project_id), "changed_domains": sorted(changes)}

    def buildup(self, project_id: str, payload: dict) -> dict:
        from app.agent3.analysis.buildup import KINDS as _BUILDUP_KINDS

        request = BuildupInput.model_validate(payload)
        current = self.repo.read(project_id)
        if request.version is not None and request.version != current["version"]:
            raise ValueError("Ledger version changed. Read the project ledger before running buildup.")
        baseline = current.get("baseline")
        auto_baseline: dict[str, Any] | None = None
        auto_baseline_label: str | None = None
        if request.snapshot_ref:
            snap_item, _ = owned_artifact(self.state, project_id, request.snapshot_ref, SNAPSHOT_TYPES)
            if not baseline or baseline.get("snapshot_sha256") != snap_item.content_hash:
                length_unit = (baseline or {}).get("length_unit") or "m"
                auto_baseline = baseline_from(
                    snap_item,
                    length_unit,
                    snap_item.metadata.get("configuration"),
                    des_path=snap_item.metadata.get("des_path"),
                    des_sha256=snap_item.metadata.get("des_sha256"),
                )
                auto_baseline_label = snap_item.metadata.get("label") or snap_item.metadata.get("model_name")
                parent_id = (
                    snap_item.metadata.get("parent_candidate_id")
                    or snap_item.metadata.get("derived_from")
                    or ((baseline or {}).get("snapshot_ref") if baseline and baseline.get("snapshot_ref") != snap_item.id else None)
                )
                if parent_id:
                    auto_baseline["parent_candidate_id"] = parent_id
                if snap_item.metadata.get("decision_note"):
                    auto_baseline["decision_note"] = snap_item.metadata["decision_note"]
                baseline = auto_baseline
        if not baseline:
            raise ValueError("Set a frozen ModelBaseline or pass snapshot_ref before creating a multi-analysis buildup")

        evidence_map: dict[str, str]
        if request.evidence is not None:
            evidence_map = dict(request.evidence)
        else:
            evidence_map = {}
            target_sha = baseline["snapshot_sha256"]
            for art in reversed(self.state.database.list_artifacts(project_id)):
                if art.type != "native_analysis_json":
                    continue
                meta = art.metadata or {}
                kind = meta.get("analysis")
                if kind in _BUILDUP_KINDS and kind not in evidence_map and meta.get("snapshot_sha256") == target_sha:
                    evidence_map[kind] = art.id
                if len(evidence_map) == len(_BUILDUP_KINDS):
                    break
            if not evidence_map:
                raise ValueError(
                    f"No native analysis evidence found for snapshot {baseline.get('snapshot_ref')!r}. "
                    "Run vsp_analyze on this snapshot first or pass evidence={...} explicitly."
                )

        records = {}
        product_refs: dict[str, str] = {}
        for kind, ref in evidence_map.items():
            item, raw = owned_artifact(self.state, project_id, ref, {"native_analysis_json"})
            record = json.loads(raw.decode("utf-8"))
            if record.get("analysis") != kind or item.metadata.get("analysis") != kind:
                raise ValueError(f"Artifact {ref} is not a {kind} native analysis")
            if record.get("snapshot_sha256") != baseline["snapshot_sha256"]:
                art_snap = (
                    (item.metadata or {}).get("source_ref")
                    or (item.metadata or {}).get("snapshot_ref")
                    or getattr(item, "parent_artifact_id", None)
                )
                raise ValueError(
                    f"Artifact {ref} ({kind}) belongs to snapshot {art_snap!r} "
                    f"(sha256={str(record.get('snapshot_sha256'))[:12]}), whereas ledger baseline_ref is "
                    f"{baseline.get('snapshot_ref')!r} (sha256={str(baseline.get('snapshot_sha256'))[:12]}). "
                    f"Call al.ledger.update(baseline_ref={art_snap!r}, length_unit={baseline['length_unit']!r}) "
                    "inside run_python(runtime='engineering') first so the "
                    "ledger baseline matches the analyzed candidate."
                )
            records[kind] = record
            for prod in (item.metadata or {}).get("products") or []:
                pname = str(prod.get("name") or "")
                pref = prod.get("artifact_ref")
                if not pref:
                    continue
                if pname.endswith(".polar") and "polar_artifact_ref" not in product_refs:
                    product_refs["polar_artifact_ref"] = pref
                elif pname.endswith(".history") and "history_artifact_ref" not in product_refs:
                    product_refs["history_artifact_ref"] = pref
                elif pname.endswith(".adb") and "adb_artifact_ref" not in product_refs:
                    product_refs["adb_artifact_ref"] = pref
                elif pname.endswith(".adb.cases") and "cases_artifact_ref" not in product_refs:
                    product_refs["cases_artifact_ref"] = pref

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
            baseline["snapshot_sha256"],
            unit,
            records,
            dict(evidence_map),
            request,
            aft_cg,
            valid_cgs=valid_cgs,
            airfoil_studies=current.get("airfoil_studies"),
            mission=current.get("mission"),
        )
        if product_refs:
            built.update(product_refs)
        wb = weight_balance(built, current.get("load_cases", []))
        mission = current.get("mission")
        cl_max = resolve_cl_max(current)
        closure = None
        if mission:
            if cl_max is None:
                closure = {"status": "unverified", "reason": "Declare CLmax on MissionSpec or run constraint screening"}
            else:
                closure = run_mission_closure(mission, built, loaded, cl_max, baseline=baseline)
                bind_mission_closure_inputs(
                    closure,
                    baseline=baseline,
                    mission=mission,
                    load_cases=current.get("load_cases", []),
                    buildup=built,
                    cl_max=cl_max,
                )
        auto_dyn = None
        if request.include_dynamics and built.get("mass") and built.get("stability"):
            dyn_opts = DynamicsSpec.model_validate(request.dynamics).model_dump(mode="json", exclude_none=True) if request.dynamics else {}
            dyn_try = analyze_dynamics(built, wb, dyn_opts)
            dyn_try["snapshot_sha256"] = baseline["snapshot_sha256"]
            auto_dyn = dyn_try
        auto_loads = None
        if request.loads is not None:
            merged_loads = merge_profile_taxonomy(request.loads, current.get("vehicle_profile"))
            loads_spec = LoadsWeightSpec.model_validate(merged_loads).model_dump(mode="json", exclude_none=True)
            auto_loads = analyze_loads_weight(loads_spec, built, wb)
            auto_loads["snapshot_sha256"] = baseline["snapshot_sha256"]

        def edit(ledger: dict) -> None:
            if auto_baseline is not None:
                ledger["baseline"] = auto_baseline
                invalidate(ledger, {"geometry"})
                upsert_tree_node(
                    ledger,
                    candidate_ref=auto_baseline["snapshot_ref"],
                    snapshot_sha256=auto_baseline["snapshot_sha256"],
                    length_unit=auto_baseline["length_unit"],
                    label=auto_baseline_label,
                    parent_candidate_id=auto_baseline.get("parent_candidate_id"),
                    decision_note=auto_baseline.get("decision_note"),
                )
            ledger["buildup"] = built
            ledger["weight_balance"] = wb
            if closure is not None:
                ledger["mission_closure"] = closure
            if auto_dyn is not None:
                ledger["dynamics"] = auto_dyn
            elif ledger.get("dynamics"):
                ledger["dynamics"].update(status="stale", reason="Buildup refreshed; re-run dynamics")
            if auto_loads is not None:
                ledger["loads_weight"] = auto_loads
            elif ledger.get("loads_weight"):
                ledger["loads_weight"].update(status="stale", reason="Buildup refreshed; re-run loads/weight")
            for sec in ("constraint_envelope", "performance", "tradeoff", "parameter_sweep"):
                if isinstance(ledger.get(sec), dict) and ledger[sec].get("status") != "not_applicable":
                    ledger[sec].update(status="stale", reason="Buildup refreshed; re-run dependent screening")
            refresh_derived_specs(self.state, self.runtime, ledger)
            update_active_node_metrics(ledger)

        self.repo.change(project_id, edit, expected_version=request.version)
        return self.report(project_id)

    def screen(self, project_id: str, payload: dict) -> dict:
        request = ScreenInput.model_validate(payload)
        current = self.repo.read(project_id)
        if request.version is not None and request.version != current["version"]:
            raise ValueError("Ledger version changed. Read the project ledger before screening.")
        baseline = current.get("baseline")
        buildup = current.get("buildup")
        has_current_buildup = bool(baseline and buildup and buildup.get("snapshot_sha256") == baseline["snapshot_sha256"])
        if not has_current_buildup:
            opts_cd0 = request.options.cd0 if request.options is not None else None
            if opts_cd0 is None:
                raise ValueError(
                    "Provide conceptual options.cd0 for top-down screening, or run a current-baseline "
                    "multi-analysis buildup with ParasiteDrag first."
                )
            buildup = None
        envelope = run_screening(request, buildup)
        if baseline and has_current_buildup:
            envelope["snapshot_sha256"] = baseline["snapshot_sha256"]

        closure = None
        if has_current_buildup and current.get("mission"):
            loaded = combine_cases(buildup.get("mass"), current.get("load_cases", []))
            closure = run_mission_closure(current["mission"], buildup, loaded, request.cl_max, baseline=baseline)
            bind_mission_closure_inputs(
                closure,
                baseline=baseline,
                mission=current["mission"],
                load_cases=current.get("load_cases", []),
                buildup=buildup,
                cl_max=request.cl_max,
            )

        def edit(ledger: dict) -> None:
            ledger["constraint_envelope"] = envelope
            if closure is not None:
                ledger["mission_closure"] = closure
                refresh_derived_specs(self.state, self.runtime, ledger)

        self.repo.change(project_id, edit, expected_version=request.version)
        return self.report(project_id)

    def bind(self, project_id: str, payload: dict) -> dict:
        request = LedgerBind.model_validate(payload)
        current = self.repo.read(project_id)
        if request.version is not None and request.version != current["version"]:
            raise ValueError("Ledger version changed. Read the project ledger before binding evidence.")
        spec = current.get("specs", {}).get(request.spec_id)
        if not spec:
            raise ValueError(f"Unknown constraint spec_id: {request.spec_id}")
        if not current.get("baseline"):
            raise ValueError("Set a frozen ModelBaseline before binding evidence")

        record = evaluate_spec(self.state, self.runtime, project_id, current, spec, request.evidence_ref)

        def edit(ledger: dict) -> None:
            ledger.setdefault("evidence", {})[request.spec_id] = record

        self.repo.change(project_id, edit, expected_version=request.version)
        return self.report(project_id)

    def import_csv(self, project_id: str, payload: dict) -> dict:
        request = ExternalCurveInput.model_validate(payload)
        current = self.repo.read(project_id)
        if request.version is not None and request.version != current["version"]:
            raise ValueError("Ledger version changed. Read the project ledger before importing CSV.")
        curve = parse_external_csv(request, current.get("buildup"))

        def edit(ledger: dict) -> None:
            curves = [c for c in ledger.get("external_curves", []) if c.get("name") != curve["name"]]
            curves.append(curve)
            ledger["external_curves"] = curves

        self.repo.change(project_id, edit, expected_version=request.version)
        return self.report(project_id)

    def tradeoff(self, project_id: str, payload: dict) -> dict:
        request = TradeoffInput.model_validate(payload)
        current = self.repo.read(project_id)
        if request.version is not None and request.version != current["version"]:
            raise ValueError("Ledger version changed. Read the project ledger before updating tradeoff.")

        existing = dict(current.get("tradeoff") or {})
        if request.study is not None:
            existing.update(run_pareto_tradeoff(request.study.model_dump(mode="json"), current.get("buildup")))
        if request.candidates:
            existing["verified_candidates"] = reconcile_tradeoff_candidates(
                self.state, project_id, current, existing, request.candidates
            )

        def edit(ledger: dict) -> None:
            ledger["tradeoff"] = existing
            sync_verified_candidates_to_tree(ledger, existing.get("verified_candidates") or [])

        self.repo.change(project_id, edit, expected_version=request.version)
        return self.report(project_id)

    def rollback(self, project_id: str, payload: dict) -> dict:
        """Switch active ModelBaseline back to any historical candidate in the design tree."""
        candidate_ref = str(payload.get("candidate_ref") or "").strip()
        if not candidate_ref:
            raise ValueError("candidate_ref is required to rollback or switch branch")
        current = self.repo.read(project_id)
        if "version" in payload and payload["version"] is not None and int(payload["version"]) != current["version"]:
            raise ValueError("Ledger version changed. Refresh before rolling back.")
        item, _ = owned_artifact(self.state, project_id, candidate_ref, SNAPSHOT_TYPES)
        tree = current.get("design_tree") or []
        node = next((n for n in tree if n.get("candidate_ref") == candidate_ref), None)
        length_unit = payload.get("length_unit") or (node.get("length_unit") if node else None) or (current.get("baseline") or {}).get("length_unit") or "m"
        if length_unit not in {"m", "ft"}:
            raise ValueError("length_unit must be 'm' or 'ft'")
        note = str(payload.get("decision_note") or "").strip()[:400] or f"Switched active baseline to {candidate_ref[:12]}"
        next_baseline = baseline_from(
            item, length_unit, item.metadata.get("configuration"),
            des_path=item.metadata.get("des_path"), des_sha256=item.metadata.get("des_sha256"),
        )
        parent_id = (node.get("parent_candidate_id") if node else None) or item.metadata.get("parent_candidate_id") or item.metadata.get("derived_from")
        if parent_id:
            next_baseline["parent_candidate_id"] = parent_id
        next_baseline["decision_note"] = note

        def edit(ledger: dict) -> None:
            old = ledger.get("baseline")
            changed = not old or old.get("snapshot_sha256") != next_baseline["snapshot_sha256"]
            ledger["baseline"] = next_baseline
            upsert_tree_node(
                ledger,
                candidate_ref=candidate_ref,
                snapshot_sha256=next_baseline["snapshot_sha256"],
                length_unit=length_unit,
                label=(node.get("label") if node else None) or item.metadata.get("label") or item.metadata.get("model_name"),
                parent_candidate_id=parent_id,
                decision_note=note,
            )
            if changed:
                invalidate(ledger, {"geometry"})

        expected_ver = int(payload["version"]) if ("version" in payload and payload["version"] is not None) else None
        self.repo.change(project_id, edit, expected_version=expected_ver)
        return self.report(project_id)

    def compare_nodes(self, project_id: str, candidate_a: str, candidate_b: str) -> dict:
        return compare_tree_nodes(self.repo.read(project_id), candidate_a, candidate_b)

    def airfoil(self, project_id: str, payload: dict) -> dict:
        run_airfoil_action(self.repo, project_id, payload)
        return self.report(project_id)

    def loads_weight(self, project_id: str, payload: dict) -> dict:
        run_loads_weight_action(self.repo, project_id, payload)
        return self.report(project_id)

    def dynamics(self, project_id: str, payload: dict) -> dict:
        run_dynamics_action(self.repo, project_id, payload)
        return self.report(project_id)

    def performance(self, project_id: str, payload: dict) -> dict:
        run_performance_action(self.repo, project_id, payload)
        return self.report(project_id)

    def sweep(self, project_id: str, payload: dict) -> dict:
        from app.agent3.ledger.contracts_physics import ParameterSweepInput
        from app.engineering.parameter_sweep import run_parameter_sweep

        request = ParameterSweepInput.model_validate(payload)
        current = self.repo.read(project_id)
        if request.version is not None and request.version != current["version"]:
            raise ValueError("Ledger version changed. Read the project ledger before running parameter sweep.")
        result = run_parameter_sweep(request.model_dump(mode="json", exclude={"version"}))

        def edit(ledger: dict) -> None:
            ledger["parameter_sweep"] = result

        self.repo.change(project_id, edit, expected_version=request.version)
        return self.report(project_id)

    def _build_closure_checklist(self, ledger: dict, applicability: dict) -> list[dict]:
        return build_closure_checklist(ledger, applicability)

    def report(self, project_id: str) -> dict:
        return build_ledger_report(self.repo.read(project_id))
