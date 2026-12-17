"""Run frozen analyses (single or parallel multi-modality batch) and persist immutable evidence."""
from __future__ import annotations

import contextvars
import hashlib
import json
import math
import time
from concurrent.futures import ThreadPoolExecutor
from typing import Any

from app.compute.export_verify import verify_export_product as _verify_export_product

from .analysis_codecs import get_codec
from .analysis_options import AnalyzeInput, NativeOptions, NativeReceipt
from .analysis_summary import _THIN_SWEEP_REPAIR
from .common import ScopeError, _descriptor, _result


def _batch_scope_error(analysis: str, error: ScopeError) -> dict[str, Any]:
    entry = {"analysis": analysis, "code": error.code, "error": str(error), "next_action": error.next_action}
    diagnostic = error.details.get("diagnostic")
    if isinstance(diagnostic, dict):
        entry["diagnostic"] = diagnostic
    return entry


def _extract_cg_triplet(raw_cg) -> list[float] | None:
    if isinstance(raw_cg, list) and len(raw_cg) == 3 and all(isinstance(v, (int, float)) for v in raw_cg):
        return [float(raw_cg[0]), float(raw_cg[1]), float(raw_cg[2])]
    return None


def _mass_cg(item: dict | None) -> list[float] | None:
    digest = (item or {}).get("digest") or {}
    return _extract_cg_triplet((digest.get("mass_properties") or {}).get("cg"))


def _reconcile_stability_cg(digest: dict, mass_cg: list[float] | None) -> str | None:
    if not isinstance(digest, dict) or mass_cg is None:
        return None
    setup = digest.get("effective_setup") or digest.get("reference") or {}
    if not all(isinstance(setup.get(k), (int, float)) for k in ("Xcg", "Ycg", "Zcg")):
        return None
    vsp_cg = [float(setup["Xcg"]), float(setup["Ycg"]), float(setup["Zcg"])]
    mismatch = any(abs(a - b) > max(1e-4, 1e-3 * max(abs(a), abs(b))) for a, b in zip(mass_cg, vsp_cg, strict=False))
    rows = digest.get("rows") or []
    first = rows[0] if rows and isinstance(rows[0], dict) else {}
    xnp = first.get("X_np")
    cref = setup.get("cref")
    cl_alpha = first.get("CL_alpha")
    recon: dict = {
        "comp_mass_cg": [round(v, 5) for v in mass_cg],
        "vspaero_cg": [round(v, 5) for v in vsp_cg],
        "cg_mismatch": mismatch,
    }
    if isinstance(xnp, (int, float)) and isinstance(cref, (int, float)) and cref > 1e-6:
        sm_true = (float(xnp) - mass_cg[0]) / float(cref)
        recon["X_np"] = round(float(xnp), 5)
        recon["cref"] = round(float(cref), 5)
        recon["static_margin_at_mass_cg"] = round(sm_true, 4)
        recon["static_margin_at_mass_cg_pct"] = round(sm_true * 100.0, 2)
        recon["statically_stable_about_mass_cg"] = bool(sm_true > 0)
        if isinstance(cl_alpha, (int, float)):
            recon["cmm_alpha_at_mass_cg"] = round(-float(cl_alpha) * sm_true, 4)
    digest["mass_cg_reconciliation"] = recon
    sm_clause = ""
    if "static_margin_at_mass_cg_pct" in recon:
        stable = recon["statically_stable_about_mass_cg"]
        verdict = "STATICALLY STABLE (X_np > Xcg)" if stable else "STATICALLY UNSTABLE (X_np <= Xcg)"
        sm_clause = (
            f" Exact Python-computed static margin about CompMass CG: "
            f"SM = (X_np - Xcg_mass)/cref = ({recon['X_np']:.4f} - {mass_cg[0]:.4f})/{recon['cref']:.4f} "
            f"= {recon['static_margin_at_mass_cg']:+.4f} ({recon['static_margin_at_mass_cg_pct']:+.2f}% MAC, {verdict}"
            + (f", true CMm_alpha≈{recon['cmm_alpha_at_mass_cg']:+.3f}/rad" if "cmm_alpha_at_mass_cg" in recon else "")
            + ")."
        )
    if mismatch:
        return (
            f"CG mismatch: vspaero_stability ran about {recon['vspaero_cg']} while comp_mass CG is {recon['comp_mass_cg']}.{sm_clause} "
            f"Re-run vspaero_stability with Xcg={mass_cg[0]:.5f}, Ycg={mass_cg[1]:.5f}, Zcg={mass_cg[2]:.5f} for derivatives about the mass CG."
        )
    if "statically_stable_about_mass_cg" in recon and not recon["statically_stable_about_mass_cg"]:
        return (
            f"Non-positive static margin about mass CG:{sm_clause} "
            "Sign convention: static_margin = (X_np - X_cg) / MAC (positive when X_np is aft of X_cg); "
            "report negative margin honestly for relaxed-stability designs."
        )
    return None


def _cg_skipped_message(target_label: str, excluded: list[dict[str, Any]]) -> str:
    excl_names = ", ".join(f"{e['name']}={e['total_mass_stored']:g}" for e in excluded[:4])
    return (
        f"WARNING: Skipped auto-injecting comp_mass CG into {target_label} because "
        f"{len(excluded)} geometry/geometries with PointMass > 0 were outside mass_set "
        f"({excl_names}). Re-run with reference.mass_set=0 (SET_ALL) so internal packaging mass is included in CG."
    )


def _analyze_one(tools, source, options: NativeOptions, *, extra_warnings: list[str] | None = None):
    codec = get_codec(options.analysis)
    options = codec.prepare(options)
    clean_extra = [w.strip() for w in (extra_warnings or []) if isinstance(w, str) and w.strip()]
    from .receipt_schemas import SolverBuild
    from .validation import _invalid_host

    build = tools.browser("solver_build", {}, SolverBuild).solver_build if codec.uses_solver else None
    cache_payload: dict[str, Any] = {
        "configuration_contract": 2 if options.analysis in {"parasite_drag", "comp_mass"} else 1,
        "snapshot": source.content_hash,
        "build": build,
        "options": options.model_dump(mode="json"),
    }
    if clean_extra:
        cache_payload["extra_warnings"] = clean_extra
    cache_key = hashlib.sha256(
        json.dumps(cache_payload, sort_keys=True).encode()
    ).hexdigest()
    for item in tools.state.database.list_artifacts(tools.project_id):
        if item.type != "native_analysis_json" or item.metadata.get("cache_key") != cache_key:
            continue
        raw = tools.state.artifacts.read_bytes(item.content_hash)
        if len(raw) != item.size_bytes or hashlib.sha256(raw).hexdigest() != item.content_hash:
            continue
        cached = json.loads(raw)
        products = item.metadata.get("products", [])
        if any(tools.state.database.get_artifact(p["artifact_ref"]) is None for p in products):
            continue
        descriptor = _descriptor(item)
        payload = {
            "analysis": cached["analysis"],
            "snapshot_ref": source.id,
            "snapshot_sha256": cached["snapshot_sha256"],
            "solver_build": cached.get("solver_build"),
            "evidence": descriptor,
            "products": products,
            "solver_launches": 0,
            "cache_hit": True,
            "digest": codec.summarize({**cached, "evidence": descriptor}, products),
            "metrics": _extract_metric_summary(options.analysis, cached),
            "snapshot_label": tools.snapshot_label(source),
        }
        cache_summary = (
            "Reused the identical frozen-model native analysis (with warnings — see digest.warnings)"
            if clean_extra
            else "Reused the identical frozen-model native analysis"
        )
        return cache_summary, payload, "no_change"
    try:
        receipt = tools.browser(
            "native_analysis",
            {
                **tools.payload(source),
                "model_name": tools.snapshot_label(source),
                "options": options.model_dump(exclude_none=True),
            },
            NativeReceipt,
        )
    except ScopeError as error:
        if (
            options.analysis == "vspaero_sweep"
            and error.effect == "no_change"
            and "vspaero" in str(error).lower()
            and "non-finite" in str(error).lower()
        ):
            error.next_action = "The returned coefficients are unusable. " + _THIN_SWEEP_REPAIR
        raise
    if receipt.snapshot_sha256 != source.content_hash or receipt.analysis != options.analysis:
        raise _invalid_host(detail="Native analysis did not bind to the requested frozen model")
    if sum(product.snapshot_size for product in receipt.products) > 32 * 1024 * 1024:
        raise _invalid_host(detail="Native products exceed the transport bound")
    if len({product.name for product in receipt.products}) != len(receipt.products):
        raise _invalid_host(detail="Native products have duplicate names")
    decoded = [(product, tools._snapshot_bytes(product)) for product in receipt.products]
    if any(len(data) != product.snapshot_size for product, data in decoded):
        raise _invalid_host(detail="Native product size differs")
    evidence = receipt.model_dump(exclude={"products"})
    if build is not None:
        evidence["solver_build"] = build
    if clean_extra:
        existing_warnings = list(evidence.get("warnings") or [])
        for warn in clean_extra:
            if warn not in existing_warnings:
                existing_warnings.append(warn)
        evidence["warnings"] = existing_warnings
    evidence_descriptor, products = _save_evidence(
        tools, source, evidence, {product.name: data for product, data in decoded}, cache_key=cache_key
    )
    digest = codec.summarize({**evidence, "evidence": evidence_descriptor}, products)
    convergence = digest.get("convergence")
    hint = digest.get("convergence_hint") or {}
    guidance = (
        "The returned coefficients are unusable. " + _THIN_SWEEP_REPAIR
        if hint.get("nonfinite_cases")
        else "The standard residual gate passed. Check applicability and requested accuracy before using this evidence."
        if isinstance(convergence, dict) and convergence.get("standard_converged") is True
        else "Follow convergence_hint before using coefficients; do not infer convergence from solver exit."
        if convergence is not None
        else (
            "Exported native CAD products are verified non-empty with SHA-256 and geometry counts in products[].verification."
            if receipt.analysis == "export_cad" and products
            else "Use the BEM product receipt for bytes, hash and header."
            if receipt.analysis == "blade_element" and products
            else "This analysis has no aerodynamic convergence grade."
        )
    )
    done_summary = (
        "Completed native analysis on the frozen model (with warnings — see digest.warnings)"
        if clean_extra
        else "Completed native analysis on the frozen model"
    )
    return done_summary, {
        "analysis": receipt.analysis,
        "snapshot_ref": source.id,
        "snapshot_sha256": receipt.snapshot_sha256,
        "snapshot_label": tools.snapshot_label(source),
        "solver_launches": receipt.solver_launches,
        "solver_build": build,
        "digest": digest,
        "metrics": _extract_metric_summary(options.analysis, evidence),
        "convergence": convergence,
        "next_action": guidance,
        "evidence": evidence_descriptor,
        "products": products,
    }, "committed"


def _finite_scalar(val: Any) -> float | None:
    if isinstance(val, (list, tuple)) and len(val) == 1:
        val = val[0]
    if isinstance(val, bool) or not isinstance(val, (int, float)):
        return None
    fval = float(val)
    return fval if math.isfinite(fval) else None


def _extract_metric_summary(analysis: str, evidence: dict[str, Any]) -> dict[str, Any]:
    """Extract compact read-only headline metrics for lock-free candidate tiering."""
    data = evidence.get("data") if isinstance(evidence.get("data"), dict) else {}
    out: dict[str, Any] = {}
    if analysis == "comp_mass":
        mp = data.get("mass_properties") if isinstance(data.get("mass_properties"), dict) else {}
        mval = _finite_scalar(mp.get("mass_kg"))
        if mval is not None:
            out["mass_kg"] = mval
        cg = mp.get("cg")
        if isinstance(cg, list) and len(cg) == 3:
            parsed = [_finite_scalar(v) for v in cg]
            if all(v is not None for v in parsed):
                out["cg"] = parsed
    elif analysis == "parasite_drag":
        drag = data.get("drag") if isinstance(data.get("drag"), dict) else {}
        cd0 = _finite_scalar(drag.get("total_cd0") if drag.get("total_cd0") is not None else drag.get("cd0"))
        if cd0 is None:
            res_objs = (evidence.get("results") or {}).get("objects") if isinstance(evidence.get("results"), dict) else None
            if isinstance(res_objs, list):
                # Prefer the top-level Parasite_Drag result object first; scan real results.objects[].fields lists.
                ordered_objs = sorted(
                    (o for o in res_objs if isinstance(o, dict)),
                    key=lambda o: 0 if str(o.get("name") or "") == "Parasite_Drag" else 1,
                )
                for obj in ordered_objs:
                    fld_list = obj.get("fields")
                    if isinstance(fld_list, list):
                        for fld in fld_list:
                            if isinstance(fld, dict) and fld.get("name") in {"Total_CD_Total", "Total_CD0", "CD0"}:
                                cand = _finite_scalar(fld.get("value"))
                                if cand is not None:
                                    cd0 = cand
                                    break
                    if cd0 is not None:
                        break
                    dmap = obj.get("data") if isinstance(obj.get("data"), dict) else obj
                    for key in ("Total_CD_Total", "Total_CD0", "CD0"):
                        cand = _finite_scalar(dmap.get(key))
                        if cand is not None:
                            cd0 = cand
                            break
                    if cd0 is not None:
                        break
        if cd0 is not None:
            out["cd0"] = round(cd0, 6)
    elif analysis == "vspaero_stability":
        stab = data.get("stability")
        rows = stab if isinstance(stab, list) else []
        if rows and isinstance(rows[0], dict):
            row0 = rows[0]
            derivs = row0.get("derivatives") if isinstance(row0.get("derivatives"), dict) else {}
            static_derivs = derivs.get("static") if isinstance(derivs.get("static"), dict) else {}
            fields = row0.get("fields") if isinstance(row0.get("fields"), dict) else {}
            for src in (static_derivs, derivs, fields, row0):
                for key, out_key in (("SM", "sm"), ("Static_Margin", "sm"), ("X_np", "x_np")):
                    if out_key in out:
                        continue
                    v = _finite_scalar(src.get(key))
                    if v is not None:
                        out[out_key] = round(v, 5)
            if "x_np" not in out:
                ac = fields.get("AerodynamicCenter")
                if isinstance(ac, (list, tuple)) and ac:
                    x_ac = _finite_scalar(ac[0])
                    if x_ac is not None:
                        out["x_np"] = round(x_ac, 5)
    return out


def _save_evidence(tools, source, evidence, files, *, cache_key=None):
    analysis = evidence["analysis"]
    evidence_bytes = json.dumps(evidence, allow_nan=False, ensure_ascii=False).encode()
    provenance = {key: evidence[key] for key in ("source",) if key in evidence}
    metric_summary = _extract_metric_summary(analysis, evidence)
    metadata = {
        "source_ref": source.id,
        "snapshot_sha256": source.content_hash,
        "analysis": analysis,
        **({"metric_summary": metric_summary} if metric_summary else {}),
        **provenance,
    }
    products = []
    for name, data in files.items():
        verification = (
            _verify_export_product(name, data)
            if (analysis == "export_cad" or (analysis == "blade_element" and name.endswith(".bem")))
            else None
        )
        product_metadata = {"name": name, **({"verification": verification} if verification is not None else {})}
        item = tools.save("native_analysis_product", data, {**metadata, **product_metadata}, source.id)
        products.append({**_descriptor(item), **product_metadata})
    artifact = tools.save(
        "native_analysis_json",
        evidence_bytes,
        {**metadata, "products": products, **({"cache_key": cache_key} if cache_key else {})},
        source.id,
    )
    return _descriptor(artifact), products


def execute(tools, args: AnalyzeInput):
    source = tools.project_snapshot(args.snapshot_ref)
    return _execute_native(tools, source, args)


def _execute_native(tools, source, args: AnalyzeInput):
    if args.polar_path is not None:
        codec = get_codec("vspaero_sweep")
        evidence, files = codec.import_workspace(tools, source, args.polar_path)
        descriptor, products = _save_evidence(tools, source, evidence, files)
        digest = codec.summarize({**evidence, "evidence": descriptor}, products)
        return _result(
            "Imported traditional VSPAERO files as immutable evidence",
            {
                "analysis": evidence["analysis"],
                "source": evidence["source"],
                "snapshot_ref": source.id,
                "snapshot_sha256": source.content_hash,
                "solver_launches": 0,
                "analysis_launches": 0,
                "analysis_usage_verified": True,
                "solver_build": evidence["solver_build"],
                "digest": digest,
                "convergence": digest.get("convergence"),
                "evidence": descriptor,
                "products": products,
            },
            effect="committed",
        )
    def _auto_comp_mass_options(ref: Any) -> NativeOptions:
        from .comp_mass import CompMassOptions

        cm_cfg = CompMassOptions.model_validate({
            "length_unit": ref.length_unit,
            "mass_mode": ref.mass_mode,
            "stored_mass_unit": ref.stored_mass_unit,
            **({"geom_set": ref.oml_set} if ref.oml_set is not None else {}),
            **({"mass_set": ref.mass_set} if ref.mass_set is not None else ({"mass_set": 0} if ref.oml_set is not None else {})),
            **({"densities_kg_m3": dict(ref.densities_kg_m3)} if ref.densities_kg_m3 else {}),
        })
        return NativeOptions(analysis="comp_mass", mass=cm_cfg)

    options_list = args.resolved()
    auto_cg_requested = args.reference is not None and args.reference.cg == "auto_from_mass"
    if args.analyses is None:
        opt0 = options_list[0]
        cm_cg: list[float] | None = None
        cm_payload = None
        cg_skipped_reason: str | None = None
        if auto_cg_requested and opt0.analysis in {"vspaero_sweep", "vspaero_stability"}:
            _, cm_payload, _ = _analyze_one(tools, source, _auto_comp_mass_options(args.reference))
            cm_mp = (cm_payload.get("digest") or {}).get("mass_properties") or {}
            if cm_mp.get("excluded_point_mass_geoms"):
                cg_skipped_reason = _cg_skipped_message(opt0.analysis, cm_mp["excluded_point_mass_geoms"])
            else:
                cm_cg = _mass_cg(cm_payload)
                if cm_cg is not None:
                    s0 = dict(opt0.settings or {})
                    s0["Xcg"], s0["Ycg"], s0["Zcg"] = cm_cg[0], cm_cg[1], cm_cg[2]
                    opt0 = opt0.model_copy(update={"settings": s0})
        if cg_skipped_reason:
            summary, payload, effect = _analyze_one(tools, source, opt0, extra_warnings=[cg_skipped_reason])
        else:
            summary, payload, effect = _analyze_one(tools, source, opt0)
        if cg_skipped_reason:
            payload["cg_skipped_reason"] = cg_skipped_reason
            payload["next_action"] = cg_skipped_reason
            if "warning" not in summary.lower():
                summary = f"{summary} (WARNING: auto_from_mass CG skipped — incomplete mass_set)"
        elif payload.get("analysis") == "vspaero_stability":
            mass_cg = _mass_cg(cm_payload)
            stab_warn = _reconcile_stability_cg(payload.get("digest"), mass_cg)
            if stab_warn:
                payload["next_action"] = stab_warn
        elif payload.get("analysis") == "comp_mass":
            mp_d = (payload.get("digest") or {}).get("mass_properties") or {}
            approx = str(mp_d.get("approximation") or "")
            if approx.startswith("WARNING: This model ALREADY stores PointMass"):
                payload["next_action"] = approx
            elif mp_d.get("excluded_point_mass_geoms"):
                excl = mp_d["excluded_point_mass_geoms"]
                excl_names = ", ".join(f"{e['name']}={e['total_mass_stored']:g}" for e in excl[:4])
                payload["next_action"] = (
                    f"WARNING: {len(excl)} geometry/geometries with PointMass > 0 were outside mass_set "
                    f"({excl_names}). Re-run with reference.mass_set=0 (SET_ALL) so internal packaging mass is included in CG."
                )
        headlines = {}
        for item in (cm_payload, payload):
            if not item:
                continue
            digest = item.get("digest") or {}
            if ref_id := digest.get("artifact_ref"):
                headline = {"artifact_ref": ref_id, **(item.get("metrics") or {})}
                if digest.get("effective_setup"):
                    headline["effective_setup"] = digest["effective_setup"]
                headlines[item["analysis"]] = headline
        if headlines:
            payload["results_by_analysis"] = headlines
        return _result(summary, payload, effect=effect)

    started = time.perf_counter()
    items = []
    errors: list[dict] = []
    first_error: BaseException | None = None
    evidence_map: dict[str, str] = {}
    committed = False
    launches = 0
    results: list[tuple[NativeOptions, tuple[str, dict, str], float]] = []
    dag_injected: dict[str, Any] = {}

    def _run_parallel_wave(
        wave_opts: list[NativeOptions],
        *,
        extra_warnings_by_analysis: dict[str, list[str]] | None = None,
    ) -> list[tuple[NativeOptions, tuple[str, dict, str], float]]:
        nonlocal first_error
        wave_results: list[tuple[NativeOptions, tuple[str, dict, str], float]] = []
        extra_map = extra_warnings_by_analysis or {}
        if len(wave_opts) == 1:
            opt = wave_opts[0]
            t0 = time.perf_counter()
            try:
                opt_warns = extra_map.get(opt.analysis)
                res = _analyze_one(tools, source, opt, extra_warnings=opt_warns) if opt_warns else _analyze_one(tools, source, opt)
                wave_results.append((opt, res, round((time.perf_counter() - t0) * 1000, 1)))
            except ScopeError as err:
                if first_error is None:
                    first_error = err
                errors.append(_batch_scope_error(opt.analysis, err))
            except Exception as err:  # noqa: BLE001 - preserve completed sibling analyses
                if first_error is None:
                    first_error = err
                errors.append({"analysis": opt.analysis, "code": getattr(err, "code", "ANALYSIS_FAILED"), "error": str(err)})
            return wave_results

        def _run_in_ctx(ctx, opt):
            t0 = time.perf_counter()
            opt_warns = extra_map.get(opt.analysis)
            if opt_warns:
                res = ctx.run(lambda: _analyze_one(tools, source, opt, extra_warnings=opt_warns))
            else:
                res = ctx.run(_analyze_one, tools, source, opt)
            return res, round((time.perf_counter() - t0) * 1000, 1)

        max_workers = min(len(wave_opts), 5)
        with ThreadPoolExecutor(max_workers=max_workers) as pool:
            futures = [(opt, pool.submit(_run_in_ctx, contextvars.copy_context(), opt)) for opt in wave_opts]
            for opt, fut in futures:
                try:
                    res, elapsed = fut.result()
                    wave_results.append((opt, res, elapsed))
                except ScopeError as err:
                    if first_error is None:
                        first_error = err
                    errors.append(_batch_scope_error(opt.analysis, err))
                except Exception as err:  # noqa: BLE001 - preserve completed sibling analyses
                    if first_error is None:
                        first_error = err
                    errors.append({
                        "analysis": opt.analysis,
                        "code": getattr(err, "code", "ANALYSIS_FAILED"),
                        "error": str(err),
                    })
        return wave_results

    has_vspaero = any(opt.analysis in {"vspaero_sweep", "vspaero_stability"} for opt in options_list)
    if auto_cg_requested and has_vspaero and not any(opt.analysis == "comp_mass" for opt in options_list):
        # Always prepend comp_mass with exact args.reference settings; _analyze_one reuses its exact-options
        # cache when identical settings already ran on this snapshot SHA, and recomputes fresh if mass_set/mode changed.
        options_list = [_auto_comp_mass_options(args.reference), *options_list]

    phase1_opts = [opt for opt in options_list if opt.analysis in {"comp_mass", "parasite_drag"}]
    phase2_opts = [opt for opt in options_list if opt.analysis not in {"comp_mass", "parasite_drag"}]
    needs_dag = bool(
        phase1_opts
        and phase2_opts
        and any(opt.analysis in {"vspaero_sweep", "vspaero_stability", "wave_drag"} for opt in phase2_opts)
    )

    if needs_dag:
        # Phase 1: run comp_mass and/or parasite_drag in parallel, then inject exact native CG & ISA flow
        # into Phase 2 (vspaero_sweep, vspaero_stability, wave_drag) so 1 call closes with zero CG mismatch.
        p1_results = _run_parallel_wave(phase1_opts)
        results.extend(p1_results)

        p1_cg: list[float] | None = None
        p1_flow: dict[str, float] = {}
        for opt, (_, payload, _), _ in p1_results:
            digest = payload.get("digest") or {}
            if opt.analysis == "comp_mass":
                mp_d = digest.get("mass_properties") or {}
                if mp_d.get("excluded_point_mass_geoms"):
                    dag_injected["cg_skipped_reason"] = _cg_skipped_message(
                        "Phase-2 VSPAERO", mp_d["excluded_point_mass_geoms"]
                    )
                else:
                    p1_cg = _extract_cg_triplet(mp_d.get("cg"))
            elif opt.analysis == "parasite_drag":
                fs = digest.get("freestream") if isinstance(digest.get("freestream"), dict) else {}
                eff = digest.get("effective_inputs") if isinstance(digest.get("effective_inputs"), dict) else {}
                lu_raw = eff.get("LengthUnit")
                vu_raw = eff.get("VelocityUnit")
                lu_v = lu_raw[0] if isinstance(lu_raw, list) and lu_raw else lu_raw
                vu_v = vu_raw[0] if isinstance(vu_raw, list) and vu_raw else vu_raw
                # Propagate ParasiteDrag freestream into VSPAERO for both SI (m, m/s) and Imperial (ft, ft/s).
                is_si_pd = (lu_v in (None, 2)) and (vu_v in (None, 1))
                is_ft_pd = (lu_v == 4) and (vu_v == 0)
                if is_si_pd or is_ft_pd:
                    ref_is_ft = bool(args.reference is not None and args.reference.length_unit == "ft")
                    target_is_ft = ref_is_ft if args.reference is not None else is_ft_pd
                    ft_to_m = 0.3048
                    slug_ft3_to_kg_m3 = 14.5939029372 / (ft_to_m ** 3)
                    # Convert to target model length units if ParasiteDrag unit system differs from reference.length_unit.
                    l_conv = 1.0 if (is_ft_pd == target_is_ft) else (ft_to_m if is_ft_pd else 1.0 / ft_to_m)
                    rho_conv = 1.0 if (is_ft_pd == target_is_ft) else (slug_ft3_to_kg_m3 if is_ft_pd else 1.0 / slug_ft3_to_kg_m3)
                    scale_by_key = {
                        "Vinf": l_conv,
                        "MachStart": 1.0,
                        "Rho": rho_conv,
                        "Re_L": 1.0 / l_conv,
                        "Sref": l_conv * l_conv,
                    }
                    for src_key, dst_key in (("vinf", "Vinf"), ("mach", "MachStart"), ("rho", "Rho"), ("re_per_length", "Re_L"), ("sref", "Sref")):
                        val = fs.get(src_key)
                        if isinstance(val, (int, float)) and not isinstance(val, bool) and val > 0:
                            p1_flow[dst_key] = float(val) * scale_by_key[dst_key]
                    for eff_key, dst_key in (("Vinf", "Vinf"), ("Mach", "MachStart"), ("Density", "Rho"), ("Re_L", "Re_L"), ("Sref", "Sref")):
                        if dst_key not in p1_flow and eff_key in eff:
                            raw_v = eff[eff_key]
                            v0 = raw_v[0] if isinstance(raw_v, list) and raw_v else raw_v
                            if isinstance(v0, (int, float)) and not isinstance(v0, bool) and v0 > 0:
                                p1_flow[dst_key] = float(v0) * scale_by_key[dst_key]

        auto_cg_requested = args.reference is not None and args.reference.cg == "auto_from_mass"
        updated_phase2: list[NativeOptions] = []
        for opt in phase2_opts:
            if opt.analysis in {"vspaero_sweep", "vspaero_stability"}:
                s = dict(opt.settings or {})
                changed = False
                if p1_cg is not None and (auto_cg_requested or not any(k in s for k in ("Xcg", "Ycg", "Zcg"))):
                    s["Xcg"], s["Ycg"], s["Zcg"] = p1_cg[0], p1_cg[1], p1_cg[2]
                    dag_injected["cg"] = [round(v, 5) for v in p1_cg]
                    changed = True
                if p1_flow:
                    flow_added: dict[str, float] = {}
                    for k in ("Vinf", "MachStart", "Rho"):
                        if k not in s and k in p1_flow:
                            s[k] = round(p1_flow[k], 6)
                            flow_added[k] = s[k]
                            changed = True
                    if "ReCref" not in s and "Re_L" in p1_flow and isinstance(s.get("cref"), (int, float)) and s["cref"] > 0:
                        s["ReCref"] = round(p1_flow["Re_L"] * float(s["cref"]), 2)
                        flow_added["ReCref"] = s["ReCref"]
                        changed = True
                    if flow_added:
                        dag_injected.setdefault("flow", {}).update(flow_added)
                updated_phase2.append(opt.model_copy(update={"settings": s}) if changed else opt)
            elif opt.analysis == "wave_drag" and p1_flow:
                wd_in = dict(opt.inputs or {})
                changed = False
                from .analysis_options import NativeInput

                if "Mach" not in wd_in and p1_flow.get("MachStart", 0.0) > 1.0:
                    wd_in["Mach"] = NativeInput(type="double", values=[round(p1_flow["MachStart"], 6)])
                    changed = True
                if "Sref" not in wd_in and p1_flow.get("Sref", 0.0) > 0.0:
                    wd_in["Sref"] = NativeInput(type="double", values=[round(p1_flow["Sref"], 6)])
                    changed = True
                updated_phase2.append(opt.model_copy(update={"inputs": wd_in}) if changed else opt)
            else:
                updated_phase2.append(opt)

        phase2_warnings: dict[str, list[str]] = {}
        if dag_injected.get("cg_skipped_reason"):
            skip_msg = str(dag_injected["cg_skipped_reason"])
            for opt in updated_phase2:
                if opt.analysis in {"vspaero_sweep", "vspaero_stability"}:
                    s_cur = opt.settings or {}
                    if auto_cg_requested or not any(k in s_cur for k in ("Xcg", "Ycg", "Zcg")):
                        phase2_warnings[opt.analysis] = [skip_msg]
        results.extend(_run_parallel_wave(updated_phase2, extra_warnings_by_analysis=phase2_warnings or None))
        if not results and first_error is not None:
            raise first_error
        order = {opt.analysis: idx for idx, opt in enumerate(options_list)}
        results.sort(key=lambda row: order.get(row[0].analysis, 999))
    elif len(options_list) > 1:
        results = _run_parallel_wave(options_list)
        if not results and first_error is not None:
            raise first_error
    else:
        t0 = time.perf_counter()
        results = [(options_list[0], _analyze_one(tools, source, options_list[0]), round((time.perf_counter() - t0) * 1000, 1))]

    for options, (summary, payload, effect), elapsed_ms in results:
        committed = committed or effect == "committed"
        launches += payload.get("solver_launches") or 0
        ev = payload.get("evidence") or {}
        if ev.get("artifact_ref"):
            evidence_map[options.analysis] = ev["artifact_ref"]
        items.append({
            "summary": summary,
            "effect": effect,
            "analysis": options.analysis,
            "metrics": payload.get("metrics", {}),
            "duration_ms": elapsed_ms,
            "digest": payload.get("digest"),
            "evidence": ev,
            "snapshot_sha256": payload["snapshot_sha256"],
            "snapshot_label": payload["snapshot_label"],
            "products": payload.get("products", []),
            "convergence": (payload.get("digest") or {}).get("convergence"),
            "next_action": payload.get("next_action"),
            "solver_launches": payload.get("solver_launches"),
            **({"cache_hit": True} if payload.get("cache_hit") else {}),
        })
    wall_ms = round((time.perf_counter() - started) * 1000, 1)
    cg_notes: list[str] = []
    mass_item = next((i for i in items if i["analysis"] == "comp_mass"), None)
    if mass_item:
        mp_d = (mass_item.get("digest") or {}).get("mass_properties") or {}
        approx = str(mp_d.get("approximation") or "")
        if approx.startswith("WARNING: This model ALREADY stores PointMass"):
            mass_item["next_action"] = approx
            cg_notes.append(approx)
        elif mp_d.get("excluded_point_mass_geoms"):
            excl = mp_d["excluded_point_mass_geoms"]
            excl_names = ", ".join(f"{e['name']}={e['total_mass_stored']:g}" for e in excl[:4])
            excl_msg = (
                f"WARNING: {len(excl)} geometry/geometries with PointMass > 0 were outside mass_set "
                f"({excl_names}) and excluded from MassProp/CG! Re-run with reference.mass_set=0 (SET_ALL) "
                "or a combined OML+Packaging set."
            )
            mass_item["next_action"] = excl_msg
            cg_notes.append(excl_msg)
    mass_cg = _mass_cg(mass_item)
    stab_item = next((i for i in items if i["analysis"] == "vspaero_stability"), None)
    if stab_item and mass_cg is not None:
        stab_warn = _reconcile_stability_cg(stab_item.get("digest"), mass_cg)
        if stab_warn:
            stab_item["next_action"] = stab_warn
            cg_notes.append(stab_warn)
    sweep_item = next((i for i in items if i["analysis"] == "vspaero_sweep"), None)
    if sweep_item and mass_cg is not None:
        sweep_ref = (sweep_item.get("digest") or {}).get("reference") or {}
        if all(isinstance(sweep_ref.get(k), (int, float)) for k in ("xcg", "ycg", "zcg")):
            sweep_cg = [float(sweep_ref["xcg"]), float(sweep_ref["ycg"]), float(sweep_ref["zcg"])]
            if any(abs(a - b) > max(1e-6, 1e-4 * max(abs(a), abs(b))) for a, b in zip(mass_cg, sweep_cg, strict=False)):
                cg_notes.append(
                    f"CG alignment check: vspaero_sweep moment center {sweep_cg} differs from native comp_mass CG "
                    f"[{mass_cg[0]:.6f}, {mass_cg[1]:.6f}, {mass_cg[2]:.6f}]."
                )
    if errors:
        failed_names = ", ".join(f"{e['analysis']} ({e['code']})" for e in errors)
        cg_notes.append(
            f"Partial batch failure: {len(errors)} analysis(es) failed [{failed_names}], while {len(items)} succeeded "
            f"and are preserved in evidence_map."
        )
    cg_note = " ".join(cg_notes) if cg_notes else None
    summary_text = (
        f"Completed {len(items)}/{len(options_list)} parallel native analyses on one frozen snapshot in {wall_ms:.0f} ms "
        f"({len(errors)} failed)"
        if errors
        else f"Completed {len(items)} parallel native analyses on one frozen snapshot in {wall_ms:.0f} ms"
    )
    if dag_injected.get("cg_skipped_reason"):
        summary_text = f"{summary_text} (WARNING: auto_from_mass CG skipped — incomplete mass_set)"
    fresh_analyses = sum(1 for item in items if not item.get("cache_hit"))
    analysis_launches = fresh_analyses + len(errors)
    all_cached = bool(items) and fresh_analyses == 0 and not errors
    results_by_analysis = {}
    for item in items:
        analysis = item["analysis"]
        headline = {"artifact_ref": evidence_map.get(analysis), **item["metrics"]}
        if analysis == "parasite_drag":
            digest = item["digest"] or {}
            drag = digest.get("drag") or {}
            flow = digest.get("freestream") or {}
            if "parasite_force_n" in drag:
                headline.update(
                    parasite_force_n=drag["parasite_force_n"],
                    dynamic_pressure_pa=flow.get("dynamic_pressure_pa"),
                    sref_m2=flow.get("sref"),
                    vinf_m_s=flow.get("vinf"),
                )
                if drag.get("equivalent_flat_plate_area_unit") == "f (m^2)":
                    headline["equivalent_flat_plate_area_m2"] = drag.get("equivalent_flat_plate_area")
        if analysis in {"vspaero_sweep", "vspaero_stability"}:
            setup = (item.get("digest") or {}).get("effective_setup")
            if setup:
                headline["effective_setup"] = setup
        results_by_analysis[analysis] = headline
    return _result(
        summary_text,
        {
            "results_by_analysis": results_by_analysis,
            "batch": items,
            "evidence_map": evidence_map,
            "snapshot_ref": source.id,
            "snapshot_sha256": source.content_hash,
            "analysis_count": len(items),
            "analysis_launches": analysis_launches,
            "analysis_usage_verified": True,
            "wall_ms": wall_ms,
            "solver_launches": launches,
            **({"cache_hit": True} if all_cached else {}),
            **({"dag_injected": dag_injected} if dag_injected else {}),
            **({"errors": errors, "partial": True} if errors else {}),
            **({"next_action": cg_note} if cg_note else {}),
        },
        effect="committed" if committed else "no_change",
    )
