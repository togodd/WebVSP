"""Run frozen analyses (single or parallel multi-modality batch) and persist immutable evidence."""
from __future__ import annotations

import contextvars
import hashlib
import json
import time
from concurrent.futures import ThreadPoolExecutor

from app.compute.export_verify import verify_export_product as _verify_export_product

from .analysis_codecs import get_codec
from .analysis_options import AnalyzeInput, NativeOptions, NativeReceipt
from .analysis_summary import _THIN_SWEEP_REPAIR
from .common import ScopeError, _descriptor, _result
from .limits import _CANDIDATE_TYPE


def _extract_cg_triplet(raw_cg) -> list[float] | None:
    if isinstance(raw_cg, list) and len(raw_cg) == 3 and all(isinstance(v, (int, float)) for v in raw_cg):
        return [float(raw_cg[0]), float(raw_cg[1]), float(raw_cg[2])]
    return None


def _find_snapshot_mass_cg(tools, snapshot_sha256: str, batch_items: list[dict] | None = None) -> list[float] | None:
    if batch_items:
        mass_item = next((i for i in batch_items if i.get("analysis") == "comp_mass"), None)
        if mass_item:
            cg = _extract_cg_triplet(((mass_item.get("digest") or {}).get("mass_properties") or {}).get("cg"))
            if cg is not None:
                return cg
    for item in reversed(tools.state.database.list_artifacts(tools.project_id)):
        if item.type != "native_analysis_json":
            continue
        meta = item.metadata or {}
        if meta.get("analysis") != "comp_mass" or meta.get("snapshot_sha256") != snapshot_sha256:
            continue
        try:
            raw = tools.state.artifacts.read_bytes(item.content_hash)
            doc = json.loads(raw)
        except Exception:
            continue
        cg = _extract_cg_triplet(((doc.get("data") or {}).get("mass_properties") or {}).get("cg"))
        if cg is not None:
            return cg
    return None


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
            f"CG MISMATCH WARNING: vspaero_stability ran with moment center {recon['vspaero_cg']} instead of "
            f"native comp_mass CG {recon['comp_mass_cg']}.{sm_clause} "
            f"Do NOT report raw VSPAERO SM/CMm_alpha computed about Xcg={vsp_cg[0]:.3f} as true stability! "
            f"Pass settings Xcg={mass_cg[0]:.5f}, Ycg={mass_cg[1]:.5f}, Zcg={mass_cg[2]:.5f} on vspaero_stability "
            f"(with alpha_points=1 at your operating AoA for fast convergence) to confirm true native CMm_alpha and SM."
        )
    if "statically_stable_about_mass_cg" in recon and not recon["statically_stable_about_mass_cg"]:
        return (
            f"STABILITY VERDICT:{sm_clause} "
            "To make the aircraft statically stable (SM > 0, e.g. +5%..+22% MAC), X_np MUST be greater (more aft) than Xcg: "
            "shift mass CG FORWARD (smaller Xcg; note set_mass_props CGx is in each component's LOCAL frame, so world_x = X_Rel_Location + CGx!) "
            "and/or shift MainWing/HTail AFT (larger X_np). Do NOT claim positive stability while X_np <= Xcg."
        )
    return None


def _stale_snapshot_hint(tools, source) -> str | None:
    latest = next(
        (
            item
            for item in reversed(tools.state.database.list_artifacts(tools.project_id))
            if item.type == _CANDIDATE_TYPE
        ),
        None,
    )
    if latest is None or latest.id == source.id or latest.content_hash == source.content_hash:
        return None
    label = (latest.metadata or {}).get("label") or latest.id[:8]
    return (
        f" STALE SNAPSHOT WARNING: you ran vsp_analyze on older snapshot '{source.id}', NOT your latest candidate "
        f"'{latest.id}' ('{label}'). If you already edited geometry or geometry sets, pass snapshot_ref='{latest.id}'!"
    )


def _analyze_one(tools, source, options: NativeOptions):
    codec = get_codec(options.analysis)
    options = codec.prepare(options)
    from .receipt_schemas import SolverBuild
    from .validation import _invalid_host

    build = tools.browser("solver_build", {}, SolverBuild).solver_build if codec.uses_solver else None
    cache_key = hashlib.sha256(
        json.dumps(
            {"configuration_contract": 1, "snapshot": source.content_hash, "build": build, "options": options.model_dump(mode="json")},
            sort_keys=True,
        ).encode()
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
            "snapshot_sha256": cached["snapshot_sha256"],
            "solver_build": cached.get("solver_build"),
            "evidence": descriptor,
            "products": products,
            "solver_launches": 0,
            "cache_hit": True,
            "digest": codec.summarize({**cached, "evidence": descriptor}, products),
            "snapshot_label": tools.snapshot_label(source),
        }
        return "Reused the identical frozen-model native analysis", payload, "no_change"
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
        err_upper = f"{error.code} {error}".upper()
        if any(tag in err_upper for tag in ("EMPTY_GEOM_SET", "OVERLAPPING_GEOM_SETS", "VSPGEOM_INVALID")):
            stale = _stale_snapshot_hint(tools, source)
            if stale:
                error.args = (str(error) + stale,)
                error.next_action = (error.next_action or "") + stale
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
    return "Completed native analysis on the frozen model", {
        "analysis": receipt.analysis,
        "snapshot_sha256": receipt.snapshot_sha256,
        "snapshot_label": tools.snapshot_label(source),
        "solver_launches": receipt.solver_launches,
        "solver_build": build,
        "digest": digest,
        "convergence": convergence,
        "next_action": guidance,
        "evidence": evidence_descriptor,
        "products": products,
    }, "committed"


def _save_evidence(tools, source, evidence, files, *, cache_key=None):
    analysis = evidence["analysis"]
    evidence_bytes = json.dumps(evidence, allow_nan=False, ensure_ascii=False).encode()
    provenance = {key: evidence[key] for key in ("source",) if key in evidence}
    metadata = {"source_ref": source.id, "snapshot_sha256": source.content_hash, "analysis": analysis, **provenance}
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
    options_list = args.resolved()
    if args.analyses is None:
        summary, payload, effect = _analyze_one(tools, source, options_list[0])
        if payload.get("analysis") == "vspaero_stability":
            mass_cg = _find_snapshot_mass_cg(tools, source.content_hash)
            stab_warn = _reconcile_stability_cg(payload.get("digest"), mass_cg)
            if stab_warn:
                payload["next_action"] = stab_warn
        elif payload.get("analysis") == "comp_mass":
            approx = str(((payload.get("digest") or {}).get("mass_properties") or {}).get("approximation") or "")
            if approx.startswith("WARNING: This model ALREADY stores PointMass"):
                payload["next_action"] = approx
        return _result(summary, payload, effect=effect)

    started = time.perf_counter()
    items = []
    errors: list[dict] = []
    first_error: BaseException | None = None
    evidence_map: dict[str, str] = {}
    committed = False
    launches = 0
    results: list[tuple[NativeOptions, tuple[str, dict, str], float]] = []
    if len(options_list) > 1:
        def _run_in_ctx(ctx, opt):
            t0 = time.perf_counter()
            res = ctx.run(_analyze_one, tools, source, opt)
            return res, round((time.perf_counter() - t0) * 1000, 1)

        max_workers = min(len(options_list), 5)
        with ThreadPoolExecutor(max_workers=max_workers) as pool:
            futures = [(opt, pool.submit(_run_in_ctx, contextvars.copy_context(), opt)) for opt in options_list]
            for opt, fut in futures:
                try:
                    res, elapsed = fut.result()
                    results.append((opt, res, elapsed))
                except ScopeError as err:
                    if first_error is None:
                        first_error = err
                    errors.append({
                        "analysis": opt.analysis,
                        "code": err.code,
                        "error": str(err),
                        "next_action": err.next_action,
                    })
                except Exception as err:  # noqa: BLE001 - preserve completed sibling analyses
                    if first_error is None:
                        first_error = err
                    errors.append({
                        "analysis": opt.analysis,
                        "code": getattr(err, "code", "ANALYSIS_FAILED"),
                        "error": str(err),
                    })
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
        approx = str(((mass_item.get("digest") or {}).get("mass_properties") or {}).get("approximation") or "")
        if approx.startswith("WARNING: This model ALREADY stores PointMass"):
            mass_item["next_action"] = approx
            cg_notes.append(approx)
    mass_cg = _find_snapshot_mass_cg(tools, source.content_hash, batch_items=items)
    stab_item = next((i for i in items if i["analysis"] == "vspaero_stability"), None)
    if stab_item and mass_cg is not None:
        stab_warn = _reconcile_stability_cg(stab_item.get("digest"), mass_cg)
        if stab_warn:
            stab_item["next_action"] = stab_warn
            cg_notes.append(stab_warn)
    sweep_item = next((i for i in items if i["analysis"] == "vspaero_sweep"), None)
    pd_item = next((i for i in items if i["analysis"] == "parasite_drag"), None)
    if pd_item:
        pd_in = (pd_item.get("digest") or {}).get("effective_inputs") or {}
        lu = pd_in.get("LengthUnit")
        vu = pd_in.get("VelocityUnit")
        lu_val = lu[0] if isinstance(lu, list) and lu else lu
        vu_val = vu[0] if isinstance(vu, list) and vu else vu
        if (lu_val is not None and lu_val != 2) or (vu_val is not None and vu_val != 1):
            cg_notes.append(
                f"SI unit check: parasite_drag ran with LengthUnit={lu_val}, VelocityUnit={vu_val}. "
                "For SI meter design_ledger buildup, re-run parasite_drag with LengthUnit=2 (m), VelocityUnit=1 (m/s), "
                "AltLengthUnit=1 (m), FreestreamPropChoice=0 (ISA), and match vspaero_sweep Vinf, MachStart, Rho, ReCref=Re_L*cref to it."
            )
    if sweep_item and mass_cg is not None:
        sweep_ref = (sweep_item.get("digest") or {}).get("reference") or {}
        if all(isinstance(sweep_ref.get(k), (int, float)) for k in ("xcg", "ycg", "zcg")):
            sweep_cg = [float(sweep_ref["xcg"]), float(sweep_ref["ycg"]), float(sweep_ref["zcg"])]
            if any(abs(a - b) > max(1e-6, 1e-4 * max(abs(a), abs(b))) for a, b in zip(mass_cg, sweep_cg, strict=False)):
                cg_notes.append(
                    f"CG alignment check: vspaero_sweep moment center {sweep_cg} differs from native comp_mass CG "
                    f"[{mass_cg[0]:.6f}, {mass_cg[1]:.6f}, {mass_cg[2]:.6f}] (including Zcg). Before calling ledger buildup "
                    f"on the empty/baseline CG, re-run ONLY vsp_analyze(analyses=['vspaero_sweep', 'vspaero_stability']) on this "
                    f"SAME snapshot_ref with settings Xcg={mass_cg[0]:.6f}, Ycg={mass_cg[1]:.6f}, Zcg={mass_cg[2]:.6f} "
                    f"(or pass a declared load_case whose CG matches {sweep_cg}); no need to edit geometry or re-run comp_mass/parasite_drag."
                )
    if errors:
        failed_names = ", ".join(f"{e['analysis']} ({e['code']})" for e in errors)
        cg_notes.append(
            f"Partial batch failure: {len(errors)} analysis(es) failed [{failed_names}], while {len(items)} succeeded "
            f"and are preserved in evidence_map. Inspect errors[] and rerun only the failed modality if needed."
        )
    cg_note = " ".join(cg_notes) if cg_notes else None
    summary_text = (
        f"Completed {len(items)}/{len(options_list)} parallel native analyses on one frozen snapshot in {wall_ms:.0f} ms "
        f"({len(errors)} failed)"
        if errors
        else f"Completed {len(items)} parallel native analyses on one frozen snapshot in {wall_ms:.0f} ms"
    )
    return _result(
        summary_text,
        {
            "batch": items,
            "evidence_map": evidence_map,
            "snapshot_sha256": source.content_hash,
            "analysis_count": len(items),
            "wall_ms": wall_ms,
            "solver_launches": launches,
            **({"errors": errors, "partial": True} if errors else {}),
            **({"next_action": cg_note} if cg_note else {}),
        },
        effect="committed" if committed else "no_change",
    )
