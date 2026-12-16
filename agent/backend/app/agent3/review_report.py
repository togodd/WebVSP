"""Self-contained Markdown + HTML (with pure inline SVG charts) Design Review Report builders."""
from __future__ import annotations

import html
from typing import Any

from .review_charts import (
    collect_fidelity_cards as _collect_fidelity_cards,
)
from .review_charts import (
    fmt_num as _fmt,
)
from .review_charts import (
    svg_cg as _svg_cg,
)
from .review_charts import (
    svg_climb_ceiling as _svg_climb_ceiling,
)
from .review_charts import (
    svg_flight_envelope as _svg_flight_envelope,
)
from .review_charts import (
    svg_glider_polar as _svg_glider_polar,
)
from .review_charts import (
    svg_heli_power as _svg_heli_power,
)
from .review_charts import (
    svg_pareto as _svg_pareto,
)
from .review_charts import (
    svg_payload_range as _svg_payload_range,
)
from .review_charts import (
    svg_spanwise as _svg_spanwise,
)
from .review_charts import (
    svg_vn as _svg_vn,
)


def render_markdown_report(
    project_name: str,
    project_id: str,
    ledger: dict[str, Any],
    manifest_entries: list[dict[str, Any]],
) -> str:
    baseline = ledger.get("baseline") or {}
    buildup = ledger.get("buildup") or {}
    wb = ledger.get("weight_balance") or {}
    mc = ledger.get("mission_closure") or {}
    lw = ledger.get("loads_weight") or {}
    dyn = ledger.get("dynamics") or {}
    trade = ledger.get("tradeoff") or {}
    tree = ledger.get("design_tree") or []
    specs = ledger.get("specs") or {}
    ev = ledger.get("evidence") or {}

    lines = [
        f"# Aircraft Concept Design Review Package — {project_name}",
        "",
        f"- **Project ID**: `{project_id}`",
        f"- **Ledger Version**: `v{ledger.get('version', 0)}`",
        f"- **Hard-Requirement Gate**: `{'BLOCKED' if ledger.get('recommendation_blocked') else 'NO HARD-SPEC BLOCKS'}`",
        f"- **Baseline Snapshot**: `{baseline.get('snapshot_ref', '—')}` (`sha256:{baseline.get('snapshot_sha256', '—')}`, unit: `{baseline.get('length_unit', 'm')}`)",
    ]
    if baseline.get("decision_note"):
        lines.append(f"- **Decision Note**: {baseline['decision_note']}")
    lines.append("")

    closure_checklist = ledger.get("closure_checklist") or []
    spec_checklist = next(
        (item for item in closure_checklist if item.get("domain") == "specs"),
        {},
    )
    spec_results = {
        item.get("spec_id"): item
        for item in spec_checklist.get("items", [])
        if item.get("spec_id")
    }
    if closure_checklist:
        lines.extend(["## Engineering Closure Checklist", "", "| Domain | Status | Finding |", "| --- | --- | --- |"])
        for item in closure_checklist:
            lines.append(f"| {item.get('domain', '—')} | `{item.get('status', 'unverified')}` | {item.get('reason') or '—'} |")
        lines.append("")

    if specs:
        lines.extend([
            "## 1. Requirements & Hard/Soft Constraint Gate",
            "",
            "| Requirement / Source wording | Qty / Condition | Bounds | Value | Evidence method / source | Status |",
            "| --- | --- | --- | --- | --- | --- |",
        ])
        for sid, s in specs.items():
            row = ev.get(sid) or {}
            closure_row = spec_results.get(sid) or {}
            b = " ".join(x for x in (f">={s['lower']}" if s.get("lower") is not None else "", f"<={s['upper']}" if s.get("upper") is not None else "") if x)
            source_text = html.escape(str(s.get("source_text") or "Original user wording not recorded"), quote=False)
            source_text = source_text.replace("|", "\\|").replace("\r\n", "\n").replace("\n", "<br>")
            condition = s.get("condition") or row.get("condition") or {}
            condition_text = ", ".join(f"{key}={value}" for key, value in condition.items()) or "—"
            evidence_sources = row.get("sources")
            source_kinds = ", ".join(str(key) for key in evidence_sources) if isinstance(evidence_sources, dict) else ""
            evidence_source = row.get("source") or ""
            evidence_label = str(row.get("method") or "method not recorded")
            if source_kinds:
                evidence_label += f"; native records: {source_kinds}"
            if evidence_source:
                evidence_label += f"; {evidence_source}"
            state = closure_row.get("status") or "unverified"
            lines.append(
                f"| {s.get('name', sid)} (`{sid}`)<br>{source_text} | `{s.get('quantity')}`<br>`{condition_text}` | "
                f"`{b} {s.get('unit', '')}` | `{_fmt(row.get('value'))}` | {evidence_label} | `{state}` |"
            )
        lines.append("")

    if mc:
        mc_prop = mc.get("propulsion_type", "electric")
        lines.extend(["## 2. Mission Closure", "", f"- **Status**: `{mc.get('status')}` ({mc_prop}{' / ' + str(mc.get('engine_type')) if mc.get('engine_type') else ''})"])
        if mc_prop == "fuel":
            lines.append(f"- **Fuel Required / Usable**: `{_fmt(mc.get('fuel_required_kg'))} / {_fmt(mc.get('fuel_available_after_reserve_kg'))} kg` (Margin: `{_fmt(mc.get('fuel_margin_kg'))} kg`, Range: `{_fmt(mc.get('range_km'))} km`)")
        elif mc_prop == "hybrid":
            lines.append(f"- **Fuel Required / Usable**: `{_fmt(mc.get('fuel_required_kg'))} / {_fmt(mc.get('fuel_available_after_reserve_kg'))} kg` (Margin: `{_fmt(mc.get('fuel_margin_kg'))} kg`)")
            lines.append(f"- **Battery Energy Required / Usable**: `{_fmt(mc.get('energy_wh'))} / {_fmt(mc.get('available_after_reserve_wh'))} Wh` (Margin: `{_fmt(mc.get('margin_wh'))} Wh`, H_P=`{_fmt(mc.get('hybrid_power_ratio'))}`, Range: `{_fmt(mc.get('range_km'))} km`)")
        elif mc_prop == "unpowered":
            lines.append(f"- **Release Altitude / Loss / Margin**: `{_fmt(mc.get('release_altitude_m'))} / {_fmt(mc.get('altitude_loss_m'))} / {_fmt(mc.get('altitude_margin_m'))} m` (Glide Range: `{_fmt(mc.get('range_km'))} km`)")
        else:
            lines.append(f"- **Energy Required / Usable**: `{_fmt(mc.get('energy_wh'))} / {_fmt(mc.get('available_after_reserve_wh'))} Wh` (Margin: `{_fmt(mc.get('margin_wh'))} Wh`, Range: `{_fmt(mc.get('range_km'))} km`)")
        lines.append("")

    env = ledger.get("constraint_envelope") or {}
    if env:
        ws_list = env.get("wing_loading_pa") or []
        feas = env.get("feasible") or []
        feas_ws = [ws for ws, ok in zip(ws_list, feas, strict=False) if ok]
        ws_span = f"`{min(feas_ws):.1f}..{max(feas_ws):.1f} Pa`" if feas_ws else "`none feasible`"
        lines.extend([
            "## 2.5 Constraint Screening Envelope (T/W – W/S)",
            "",
            f"- **Status**: `{env.get('status')}` ({env.get('propulsion_type', 'electric')}) | `CD0={_fmt(env.get('cd0'))}` ({env.get('cd0_source', '—')}) | Feasible W/S: {ws_span}",
        ])
        if env.get("hover"):
            hv = env["hover"]
            lines.append(f"- **Hover**: `DL={_fmt(hv.get('disk_loading_pa'))} Pa`, `FM={_fmt(hv.get('figure_of_merit'))}`, `P/W={_fmt(hv.get('hover_power_weight_w_n'))} W/N` (feasible=`{hv.get('hover_feasible')}`)")
        lines.append("")

    af_studies = ledger.get("airfoil_studies") or []
    if af_studies:
        lines.extend(["## 2.8 2D Airfoil Viscous Screening (NeuralFoil) & Kulfan CST", "", "| Airfoil | Re | Mach | Sweep (°) | Clmax (2D / 3D) | Cdmin | Mdd (3D) |", "| --- | --- | --- | --- | --- | --- | --- |"])
        for st in af_studies:
            sm = st.get("summary") or {}
            cd = st.get("condition") or {}
            lines.append(
                f"| `{st.get('airfoil', '—')}` | `{_fmt(cd.get('reynolds'), 3)}` | `{_fmt(cd.get('mach'), 3)}` | `{_fmt(cd.get('sweep_c4_deg'), 3)}` | "
                f"`{_fmt(sm.get('cl_max'), 4)} / {_fmt(sm.get('cl_max_3d_est'), 4)}` | `{_fmt(sm.get('cd_min'), 4)}` | `{_fmt(sm.get('mach_dd_3d', sm.get('mach_dd')), 4)}` |"
            )
        lines.append("")

    if buildup:
        drag = buildup.get("drag") or {}
        ref = buildup.get("reference") or {}
        mass = buildup.get("mass") or {}
        lines.extend([
            "## 3. Multi-Analysis Aerodynamic & Mass Buildup",
            "",
            f"- **Status**: `{buildup.get('status')}` | `log10(MaxRes)` = `{_fmt(buildup.get('log10_max_residual'), 3)}`",
            f"- **Reference**: `Sref={_fmt(ref.get('sref'))}`, `bref={_fmt(ref.get('bref'))}`, `cref={_fmt(ref.get('cref'))}` ({buildup.get('length_unit', 'm')})",
            f"- **Drag**: `CD0={_fmt(drag.get('parasite'))}`, `CDi={_fmt(drag.get('induced'))}`, `CDw={_fmt(drag.get('wave'))}`, `CD_total={_fmt(drag.get('total'))}` | `CL={_fmt(buildup.get('lift'))}` | `Cm={_fmt(buildup.get('pitching_moment'))}`",
            f"- **MassProp**: `mass={_fmt(mass.get('mass_kg'))} kg`, `CG={mass.get('cg')}`",
            "",
        ])

    if wb or lw:
        lines.extend(["## 4. Class II Weights, CG Excursion & FAR V-n Envelope", ""])
        if wb:
            sm = wb.get("min_static_margin")
            sm_s = f"{sm * 100:.2f}%" if isinstance(sm, (int, float)) else "—"
            lines.append(f"- **CG Envelope**: Fwd=`{_fmt(wb.get('forward_cg_m'))} m`, Aft=`{_fmt(wb.get('aft_cg_m'))} m`, `Xnp={_fmt(wb.get('neutral_point_m'))} m`, Min SM=`{sm_s}`")
        c2 = lw.get("class2_weights") or {}
        if c2.get("breakdown_kg"):
            lines.extend(["", "| Component | Mass (kg) |", "| --- | --- |"])
            for k, v in c2["breakdown_kg"].items():
                lines.append(f"| {k} | `{_fmt(v)}` |")
        vn = lw.get("vn_envelope") or {}
        if vn.get("speeds_m_s"):
            sp = vn["speeds_m_s"]
            lf = vn.get("load_factors") or {}
            lines.append(f"\n- **V-n ({vn.get('category')})**: `VS1={_fmt(sp.get('V_S1'))}`, `VA={_fmt(sp.get('V_A'))}`, `VC={_fmt(sp.get('V_C'))}`, `VD={_fmt(sp.get('V_D'))}` m/s | `n_pos={_fmt(lf.get('n_design_pos'))}`, `n_ult={_fmt(lf.get('n_ultimate_pos'))}`")
        lines.append("")

    if dyn:
        lines.extend([
            "## 5. 4-DOF Dynamic Modes (MIL-F-8785C) & Trim",
            "",
            f"- **Status**: `{dyn.get('status')}` | Overall MIL Level: `{dyn.get('overall_mil_level', '—')}`",
            "",
            "| Mode | ω_n (rad/s) | ζ | Stable | MIL Level |",
            "| --- | --- | --- | --- | --- |",
        ])
        for group_key in ("longitudinal", "lateral_directional"):
            for mname, mdata in (dyn.get(group_key) or {}).items():
                if isinstance(mdata, dict):
                    lines.append(f"| {mname} | `{_fmt(mdata.get('omega_n_rad_s'))}` | `{_fmt(mdata.get('zeta'))}` | `{mdata.get('stable')}` | `L{mdata.get('mil_level', '—')}` |")
        trim = dyn.get("trim") or {}
        if trim:
            lines.append("")
            lines.append(
                f"- **Longitudinal Trim**: `{trim.get('status', '—')}` | Control: `{trim.get('control_surface', '—')}` | "
                f"Peak |δ|: `{_fmt(trim.get('peak_abs_deflection_deg'), 3)}°` (limit `{_fmt(trim.get('max_deflection_deg'), 3)}°`)"
            )
        lines.append("")

    if trade.get("top_candidates") or trade.get("verified_candidates"):
        lines.extend(["## 6. Pareto Tradeoff Matrix", "", "| Role / Label | Span (m) | Sref (m²) | MTOW (kg) | L/D | CD |", "| --- | --- | --- | --- | --- | --- |"])
        for row in trade.get("top_candidates") or []:
            lines.append(f"| {row.get('role')} (IPOPT) | `{_fmt(row.get('span_m'))}` | `{_fmt(row.get('sref_m2'))}` | `{_fmt(row.get('mtow_kg'))}` | `{_fmt(row.get('ld'))}` | `{_fmt(row.get('cd'))}` |")
        for row in trade.get("verified_candidates") or []:
            lines.append(f"| {row.get('label')} (OpenVSP 3D) | `{_fmt(row.get('native_span'))}` | `{_fmt(row.get('native_sref'))}` | `{_fmt(row.get('native_mass_kg'))}` | `{_fmt(row.get('native_ld'))}` | `{_fmt(row.get('native_cd_total'))}` |")
        lines.append("")

    if tree:
        lines.extend(["## 7. Design Tree Lineage", "", "| Node | Parent | SHA-256 | L/D | Mass (kg) | Note |", "| --- | --- | --- | --- | --- | --- |"])
        for n in tree:
            m = n.get("metrics") or {}
            lines.append(f"| `{n.get('label')}` (`{str(n.get('candidate_ref', ''))[:8]}`) | `{str(n.get('parent_candidate_id') or 'root')[:8]}` | `{str(n.get('snapshot_sha256', ''))[:12]}` | `{_fmt(m.get('ld'))}` | `{_fmt(m.get('mass_kg'))}` | {n.get('decision_note') or '—'} |")
        lines.append("")

    perf = ledger.get("performance") or {}
    if perf:
        lines.extend(["## 7.5 Conceptual Performance (Cross-Configuration Suite)", ""])
        if perf.get("status") == "not_applicable":
            reasons = "; ".join(((perf.get("applicability") or {}).get("reasons")) or ["Out of scope"])
            lines.append(f"- **Status**: `not_applicable` — {reasons}")
        else:
            gp = perf.get("glider_polar") or {}
            hp = perf.get("helicopter_power") or {}
            hyb = perf.get("hybrid_summary") or {}
            sup = perf.get("supersonic_summary") or {}
            pr = perf.get("payload_range") or {}
            fp = perf.get("field_performance") or {}
            cc = perf.get("climb_ceiling") or {}
            fe = perf.get("flight_envelope") or {}
            if gp:
                lines.extend([
                    f"- **Sailplane Glide Polar**: Best `L/D={_fmt(gp.get('best_ld'), 3)}` @ `{_fmt(gp.get('v_best_glide_m_s'), 3)} m/s`, Min Sink=`{_fmt(gp.get('min_sink_m_s'), 3)} m/s` @ `{_fmt(gp.get('v_min_sink_m_s'), 3)} m/s`",
                    f"- **Still-Air Glide**: Range=`{_fmt(gp.get('still_air_glide_range_km'), 3)} km` from `{_fmt(gp.get('release_altitude_m'), 4)} m`, Max Endurance=`{_fmt(gp.get('max_glide_endurance_min'), 3)} min`, `V_stall={_fmt(gp.get('v_stall_m_s'), 3)} m/s`, `V_NE={_fmt(gp.get('v_ne_m_s'), 3)} m/s`",
                ])
            if hp:
                lines.extend([
                    f"- **Helicopter Power Bucket**: Rotor `D={_fmt(hp.get('rotor_diameter_m'), 3)} m`, `DL={_fmt(hp.get('disk_loading_pa'), 4)} Pa`, Hover OGE=`{_fmt(hp.get('p_hover_oge_kw'), 4)} kW` (Margin `{_fmt(hp.get('hover_power_margin'), 3)}`, OGE Ceiling=`{_fmt(hp.get('hover_ceiling_oge_m'), 4)} m`)",
                    f"- **Forward Flight**: `P_min={_fmt(hp.get('p_min_kw'), 4)} kW` @ `V_be={_fmt(hp.get('v_best_endurance_m_s'), 3)} m/s`, `V_br={_fmt(hp.get('v_best_range_m_s'), 3)} m/s`, `V_NE={_fmt(hp.get('v_ne_m_s'), 3)} m/s`, Equiv `L/D={_fmt(hp.get('equivalent_ld_cruise'), 3)}`",
                ])
            if hyb:
                lines.append(
                    f"- **Hybrid Energy Split**: `H_P={_fmt(hyb.get('power_hybridization_hp'), 3)}`, `H_E={_fmt(hyb.get('energy_hybridization_he'), 3)}`, Battery=`{_fmt(hyb.get('battery_mass_kg'), 4)} kg`, Fuel=`{_fmt(hyb.get('fuel_mass_kg'), 4)} kg`, Electric-Only Harmonic=`{_fmt(hyb.get('electric_only_harmonic_km'), 3)} km`"
                )
            if sup:
                lines.append(
                    f"- **Supersonic Aerodynamics**: `CD_wave(cr)={_fmt(sup.get('cd_wave_cruise'), 4)}` (`{sup.get('cd_wave_source')}`), `K(cr)={_fmt(sup.get('k_induced_cruise'), 3)}`, Max Dry Mach=`{_fmt(sup.get('max_dry_mach'), 3)}`, Max AB Mach=`{_fmt(sup.get('max_ab_mach'), 3)}`, Subsonic Ferry=`{_fmt(sup.get('subsonic_ferry_range_km'), 4)} km`"
                )
            if pr:
                lines.append(f"- **Payload–Range**: Harmonic=`{_fmt(pr.get('harmonic_range_km'), 4)} km`, Ferry=`{_fmt(pr.get('ferry_range_km'), 4)} km`, Cruise `L/D={_fmt(pr.get('ld_cruise'), 3)}`")
            if fp:
                lines.append(f"- **Field Performance ({fp.get('mode', 'ctol')})**: TOFL=`{_fmt(fp.get('takeoff_total_m'), 4)} m`, LFL=`{_fmt(fp.get('landing_total_m'), 4)} m`, `Vs_TO={_fmt(fp.get('v_stall_to_m_s'), 3)} m/s`")
            if cc:
                lines.append(f"- **Climb & Ceiling**: SL `ROC_max={_fmt(cc.get('sea_level_roc_m_s'), 3)} m/s` (`Vy={_fmt(cc.get('sea_level_vy_m_s'), 3)} m/s`), Service Ceiling=`{_fmt(cc.get('service_ceiling_m'), 5)} m`, Abs Ceiling=`{_fmt(cc.get('absolute_ceiling_m'), 5)} m`")
            if fe:
                lines.append(f"- **Flight Envelope**: `VMO={_fmt(fe.get('v_mo_m_s'), 4)} m/s`, `MMO={_fmt(fe.get('m_mo'), 3)}`, Max Level Mach=`{_fmt(fe.get('max_level_mach'), 3)}`, Max Alt=`{_fmt(fe.get('max_envelope_altitude_m'), 5)} m`")
            cost = perf.get("cost_dapca_iv")
            if isinstance(cost, dict) and cost.get("status") == "estimated":
                lines.append(f"- **DAPCA-IV Estimate (explicit_assumption)**: Unit Flyaway ≈ `${cost.get('unit_flyaway_usd', 0):,.0f}` (Q={cost.get('production_qty')})")
        lines.append("")

    fid_cards = _collect_fidelity_cards(ledger)
    lines.extend(["## 8. Physics Fidelity & Validity Boundaries", ""])
    if fid_cards:
        lines.extend(["| Domain | Fidelity Level | Method | Valid Regime | Primary Limitations |", "| --- | --- | --- | --- | --- |"])
        for fc in fid_cards:
            lim = "; ".join(str(x) for x in (fc.get("limitations") or [])[:2])
            lines.append(
                f"| {fc.get('title', fc.get('domain'))} | `{fc.get('level', '—')}` | {fc.get('method', '—')} | {fc.get('regime', '—')} | {lim or '—'} |"
            )
    else:
        app_bound = ((ledger.get("applicability") or {}).get("fidelity_boundary")) or "Conceptual design screening only; native solver evidence required before detail design."
        lines.append(f"- **Applicability Boundary**: {app_bound}")
    lines.append("")

    lines.extend(["## 9. SHA-256 Artifact Evidence Provenance", "", "| Path / Artifact | Kind | SHA-256 | Size (B) |", "| --- | --- | --- | --- |"])
    for item in manifest_entries:
        lines.append(f"| `{item.get('archive_path') or item.get('artifact_ref')}` | `{item.get('kind')}` | `{item.get('sha256')}` | `{item.get('size_bytes', '—')}` |")
    lines.append("")
    return "\n".join(lines)


def render_html_report(
    project_name: str,
    project_id: str,
    ledger: dict[str, Any],
    manifest_entries: list[dict[str, Any]],
    markdown_text: str,
) -> str:
    svgs = [
        _svg_spanwise(ledger.get("buildup")),
        _svg_vn(ledger.get("loads_weight")),
        _svg_cg(ledger.get("weight_balance"), ledger.get("loads_weight")),
        _svg_pareto(ledger.get("tradeoff")),
        _svg_payload_range(ledger.get("performance")),
        _svg_climb_ceiling(ledger.get("performance")),
        _svg_flight_envelope(ledger.get("performance")),
        _svg_glider_polar(ledger.get("performance")),
        _svg_heli_power(ledger.get("performance")),
    ]
    charts_html = "\n".join(s for s in svgs if s)
    fid_cards = _collect_fidelity_cards(ledger)
    fid_rows = "\n".join(
        f"<tr><td><strong>{html.escape(str(fc.get('title', fc.get('domain'))))}</strong><br/><code>{html.escape(str(fc.get('level', '')))}</code></td>"
        f"<td>{html.escape(str(fc.get('method', '')))}</td>"
        f"<td>{html.escape(str(fc.get('regime', '')))}</td>"
        f"<td>{html.escape('; '.join(str(x) for x in (fc.get('limitations') or [])))}</td></tr>"
        for fc in fid_cards
    )
    fid_section = (
        f"<h2>Physics Fidelity &amp; Validity Boundaries</h2>"
        f"<table><thead><tr><th>Domain / Level</th><th>Method</th><th>Valid Regime</th><th>Known Limitations</th></tr></thead>"
        f"<tbody>{fid_rows}</tbody></table>"
        if fid_rows
        else ""
    )
    prov_rows = "\n".join(
        f"<tr><td><code>{html.escape(str(e.get('archive_path') or e.get('artifact_ref')))}</code></td>"
        f"<td>{html.escape(str(e.get('kind', '')))}</td>"
        f"<td><code>{html.escape(str(e.get('sha256', '')))}</code></td>"
        f"<td>{html.escape(str(e.get('size_bytes', '—')))}</td></tr>"
        for e in manifest_entries
    )
    return f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8"/>
<title>Design Review Package — {html.escape(project_name)}</title>
<style>
  body {{ font-family: system-ui, -apple-system, sans-serif; max-width: 980px; margin: 24px auto; padding: 0 20px; color: #0f172a; background: #f8fafc; line-height: 1.5; }}
  h1, h2 {{ color: #0f172a; border-bottom: 1px solid #cbd5e1; padding-bottom: 4px; }}
  .charts {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(380px, 1fr)); gap: 14px; margin: 16px 0; }}
  .chart {{ width: 100%; background: #ffffff; border: 1px solid #cbd5e1; border-radius: 8px; padding: 6px; box-sizing: border-box; }}
  .ctitle {{ font-size: 11px; font-weight: 600; fill: #334155; }}
  table {{ width: 100%; border-collapse: collapse; margin: 12px 0; background: #ffffff; font-size: 13px; }}
  th, td {{ border: 1px solid #cbd5e1; padding: 6px 8px; text-align: left; vertical-align: top; }}
  th {{ background: #f1f5f9; }}
  pre {{ background: #ffffff; border: 1px solid #cbd5e1; border-radius: 8px; padding: 14px; overflow-x: auto; font-size: 12.5px; white-space: pre-wrap; }}
  code {{ font-family: ui-monospace, SFMono-Regular, monospace; font-size: 12px; }}
</style>
</head>
<body>
  <h1>Design Review Report — {html.escape(project_name)}</h1>
  <p>Project <code>{html.escape(project_id)}</code> · Ledger <code>v{ledger.get('version', 0)}</code> · Zero-recomputation immutable evidence bundle.</p>
  {'<h2>Engineering Decision Charts</h2><div class="charts">' + charts_html + '</div>' if charts_html else ''}
  {fid_section}
  <h2>Full Engineering Summary (Markdown Source)</h2>
  <pre>{html.escape(markdown_text)}</pre>
  <h2>SHA-256 Evidence Provenance</h2>
  <table>
    <thead><tr><th>Path / Artifact</th><th>Kind</th><th>SHA-256</th><th>Bytes</th></tr></thead>
    <tbody>{prov_rows}</tbody>
  </table>
</body>
</html>
"""
