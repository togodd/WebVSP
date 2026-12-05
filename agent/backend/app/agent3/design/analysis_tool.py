"""Run frozen analyses and persist immutable evidence and verified products."""
from __future__ import annotations
from concurrent.futures import ThreadPoolExecutor
import contextvars
import json
import hashlib
from app.agent3.engineering_tools import _descriptor, _result
from app.agent3.engineering.contracts import ScopeError
from .analysis_options import AnalyzeInput, NativeOptions, NativeReceipt
from .analysis_summary import _THIN_SWEEP_REPAIR
from .analysis_products import _verify_export_product
from .analysis_codecs import get_codec

def _analyze_one(tools, source, options: NativeOptions):
    codec = get_codec(options.analysis)
    options = codec.prepare(options)
    from .validation import _invalid_host
    from .receipt_schemas import SolverBuild
    build = (tools.browser("solver_build", {}, SolverBuild).solver_build
             if codec.uses_solver else None)
    cache_key = hashlib.sha256(json.dumps({'configuration_contract': 1, 'snapshot':source.content_hash,'build':build,
        'options':options.model_dump(mode='json')},sort_keys=True).encode()).hexdigest()
    if build is not None:
        for item in tools.state.database.list_artifacts(tools.project_id):
            if item.type != 'native_analysis_json' or item.metadata.get('cache_key') != cache_key:
                continue
            raw = tools.state.artifacts.read_bytes(item.content_hash)
            if len(raw) != item.size_bytes or hashlib.sha256(raw).hexdigest() != item.content_hash:
                continue
            cached = json.loads(raw)
            products = item.metadata.get('products', [])
            if any(tools.state.database.get_artifact(p['artifact_ref']) is None for p in products):
                continue
            descriptor = _descriptor(item)
            payload = {
                'analysis': cached['analysis'], 'snapshot_sha256': cached['snapshot_sha256'], 'solver_build': cached.get('solver_build'), 'evidence': descriptor, 'products': products, 'solver_launches': 0, 'cache_hit': True,
                'digest': codec.summarize({**cached, 'evidence': descriptor}, products),
            }
            payload['snapshot_label'] = tools.snapshot_label(source)
            return 'Reused the identical frozen-model native analysis', payload, 'no_change'
    try:
        receipt = tools.browser("native_analysis", {
            **tools.payload(source), "model_name": tools.snapshot_label(source),
            "options": options.model_dump(exclude_none=True),
        }, NativeReceipt)
    except ScopeError as error:
        if (options.analysis == 'vspaero_sweep' and error.effect == 'no_change'
                and 'vspaero' in str(error).lower() and 'non-finite' in str(error).lower()):
            error.next_action = 'The returned coefficients are unusable. ' + _THIN_SWEEP_REPAIR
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
        tools, source, evidence, {product.name: data for product, data in decoded}, cache_key=cache_key)
    digest = codec.summarize({**evidence, "evidence": evidence_descriptor}, products)
    convergence = digest.get("convergence")
    hint = digest.get("convergence_hint") or {}
    guidance = (
        'The returned coefficients are unusable. ' + _THIN_SWEEP_REPAIR
        if hint.get('nonfinite_cases')
        else "The standard residual gate passed. Check applicability and requested accuracy before using this evidence."
        if isinstance(convergence, dict) and convergence.get("standard_converged") is True
        else "Follow convergence_hint before using coefficients; do not infer convergence from solver exit."
        if convergence is not None
        else (
            "Exported native CAD products are verified non-empty with SHA-256 and geometry counts in products[].verification; "
            "do not re-export or parse them in vsp_python."
            if receipt.analysis == "export_cad" and products
            else "Use the BEM product receipt for bytes, hash and header. It describes geometry only. The file lives in the artifact, outside vsp_python."
            if receipt.analysis == "blade_element" and products
            else "This analysis has no aerodynamic convergence grade."
        )
    )
    return 'Completed native analysis on the frozen model', {
        "analysis": receipt.analysis, "snapshot_sha256": receipt.snapshot_sha256,
        "snapshot_label": tools.snapshot_label(source),
        "solver_launches": receipt.solver_launches, "solver_build": build,
        "digest": digest, "convergence": convergence, "next_action": guidance,
        "evidence": evidence_descriptor, "products": products,
    }, 'committed'


def _save_evidence(tools, source, evidence, files, *, cache_key=None):
    analysis = evidence['analysis']
    evidence_bytes = json.dumps(evidence, allow_nan=False, ensure_ascii=False).encode()
    provenance = {key: evidence[key] for key in ('source',) if key in evidence}
    metadata = {'source_ref': source.id, 'snapshot_sha256': source.content_hash, 'analysis': analysis, **provenance}
    products = []
    for name, data in files.items():
        verification = _verify_export_product(name, data) if (
            analysis == 'export_cad' or analysis == 'blade_element' and name.endswith('.bem')
        ) else None
        product_metadata = {'name': name, **({'verification': verification} if verification is not None else {})}
        item = tools.save('native_analysis_product', data, {**metadata, **product_metadata}, source.id)
        products.append({**_descriptor(item), **product_metadata})
    artifact = tools.save('native_analysis_json', evidence_bytes, {
        **metadata, 'products': products, **({'cache_key': cache_key} if cache_key else {}),
    }, source.id)
    return _descriptor(artifact), products


def execute(tools, args: AnalyzeInput):
    source = tools.project_snapshot(args.snapshot_ref)
    if args.polar_path is not None:
        codec = get_codec('vspaero_sweep')
        evidence, files = codec.import_workspace(tools, source, args.polar_path)
        descriptor, products = _save_evidence(tools, source, evidence, files)
        digest = codec.summarize({**evidence, 'evidence': descriptor}, products)
        return _result('Imported traditional VSPAERO files as immutable evidence', {
            'analysis': evidence['analysis'], 'source': evidence['source'], 'snapshot_sha256': source.content_hash,
            'solver_launches': 0, 'analysis_launches': 0, 'analysis_usage_verified': True,
            'solver_build': evidence['solver_build'], 'digest': digest, 'convergence': digest.get('convergence'),
            'evidence': descriptor, 'products': products,
        }, effect='committed')
    options_list = args.resolved()
    if args.analyses is None:
        summary, payload, effect = _analyze_one(tools, source, options_list[0])
        return _result(summary, payload, effect=effect)
    items = []
    committed = False
    launches = 0
    if len(options_list) > 1:
        def _run_in_ctx(ctx, opt):
            return ctx.run(_analyze_one, tools, source, opt)
        max_workers = min(len(options_list), 4)
        with ThreadPoolExecutor(max_workers=max_workers) as pool:
            futures = [pool.submit(_run_in_ctx, contextvars.copy_context(), opt) for opt in options_list]
            results = [(opt, fut.result()) for opt, fut in zip(options_list, futures)]
    else:
        results = [(opt, _analyze_one(tools, source, opt)) for opt in options_list]
    for options, (summary, payload, effect) in results:
        committed = committed or effect == 'committed'
        launches += payload.get('solver_launches') or 0
        items.append({
            'summary': summary, 'effect': effect, 'analysis': options.analysis,
            'digest': payload.get('digest'), 'evidence': payload.get('evidence'),
            'snapshot_sha256': payload['snapshot_sha256'], 'snapshot_label': payload['snapshot_label'],
            'products': payload.get('products', []),
            'convergence': (payload.get('digest') or {}).get('convergence'),
            'next_action': payload.get('next_action'),
            'solver_launches': payload.get('solver_launches'),
            **({'cache_hit': True} if payload.get('cache_hit') else {}),
        })
    return _result(
        'Completed a native analysis batch on one frozen model',
        {'batch': items, 'analysis_count': len(items), 'solver_launches': launches},
        effect='committed' if committed else 'no_change',
    )

