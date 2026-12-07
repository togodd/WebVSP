"""Self-contained Markdown + HTML (with pure inline SVG charts) Design Review Report builders."""
from __future__ import annotations

import html
import math
from typing import Any


def _fmt(val: Any, digits: int = 4) -> str:
    if isinstance(val, bool) or val is None:
        return "—"
    if isinstance(val, (int, float)) and math.isfinite(val):
        return f"{val:.{digits}g}"
    return str(val)


def _svg_polyline(pts: list[tuple[float, float]], color: str, width: float = 2.0, dash: str = "") -> str:
    if len(pts) < 2:
        return ""
    coords = " ".join(f"{x:.1f},{y:.1f}" for x, y in pts)
    d_attr = f' stroke-dasharray="{dash}"' if dash else ""
    return f'<polyline points="{coords}" fill="none" stroke="{color}" stroke-width="{width}"{d_attr}/>'


def _svg_spanwise(buildup: dict[str, Any] | None) -> str:
    prof = (buildup or {}).get("spanwise_profile") or []
    if len(prof) < 2:
        return ""
    w, h, pad = 420, 170, 34
    etas = [float(p["eta"]) for p in prof]
    vals = [float(p["cl_c_cref"]) for p in prof]
    x_min, x_max = min(etas), max(etas)
    y_max = max(max(vals), 0.1) * 1.15
    sx = lambda x: pad + ((x - x_min) / max(x_max - x_min, 1e-6)) * (w - 2 * pad)
    sy = lambda y: h - pad - (max(y, 0.0) / y_max) * (h - 2 * pad)
    pts = [(sx(e), sy(v)) for e, v in zip(etas, vals)]
    peak = max(vals)
    ellip = [(sx(e), sy(peak * math.sqrt(max(0.0, 1.0 - min(abs(e), 1.0) ** 2)))) for e in etas]
    return (
        f'<svg viewBox="0 0 {w} {h}" class="chart">'
        f'<text x="{pad}" y="16" class="ctitle">Spanwise Lift Distribution (cl·c/cref vs Elliptic)</text>'
        f'<line x1="{pad}" y1="{h-pad}" x2="{w-pad}" y2="{h-pad}" stroke="#94a3b8"/>'
        f'<line x1="{pad}" y1="{pad}" x2="{pad}" y2="{h-pad}" stroke="#94a3b8"/>'
        f'{_svg_polyline(ellip, "#94a3b8", 1.5, "4,3")}'
        f'{_svg_polyline(pts, "#0284c7", 2.2)}'
        f'</svg>'
    )


def _svg_vn(loads_weight: dict[str, Any] | None) -> str:
    vn = (loads_weight or {}).get("vn_envelope") or {}
    pos = vn.get("maneuver_positive") or []
    neg = vn.get("maneuver_negative") or []
    gpos = vn.get("gust_positive") or []
    if len(pos) < 2:
        return ""
    w, h, pad = 420, 170, 34
    all_pts = [*pos, *neg, *gpos]
    vmax = max(float(p["v_m_s"]) for p in all_pts) * 1.08
    nmin = min(-1.5, min(float(p["n"]) for p in all_pts) * 1.15)
    nmax = max(2.0, max(float(p["n"]) for p in all_pts) * 1.15)
    sx = lambda v: pad + (v / max(vmax, 1.0)) * (w - 2 * pad)
    sy = lambda n: h - pad - ((n - nmin) / max(nmax - nmin, 1e-6)) * (h - 2 * pad)
    p_pts = [(sx(float(p["v_m_s"])), sy(float(p["n"]))) for p in pos]
    n_pts = [(sx(float(p["v_m_s"])), sy(float(p["n"]))) for p in neg]
    g_pts = [(sx(float(p["v_m_s"])), sy(float(p["n"]))) for p in gpos]
    y0 = sy(0.0)
    return (
        f'<svg viewBox="0 0 {w} {h}" class="chart">'
        f'<text x="{pad}" y="16" class="ctitle">V-n Flight Envelope ({html.escape(str(vn.get("category", "")))})</text>'
        f'<line x1="{pad}" y1="{y0:.1f}" x2="{w-pad}" y2="{y0:.1f}" stroke="#94a3b8"/>'
        f'<line x1="{pad}" y1="{pad}" x2="{pad}" y2="{h-pad}" stroke="#94a3b8"/>'
        f'{_svg_polyline(p_pts, "#0284c7", 2.2)}'
        f'{_svg_polyline(n_pts, "#0284c7", 1.8)}'
        f'{_svg_polyline(g_pts, "#f59e0b", 1.6, "4,3")}'
        f'</svg>'
    )


def _svg_pareto(tradeoff: dict[str, Any] | None) -> str:
    front = (tradeoff or {}).get("pareto_front") or []
    if len(front) < 2:
        return ""
    w, h, pad = 420, 170, 34
    xs = [float(p["span_m"]) for p in front]
    ys = [float(p.get("fuel_mass_kg", p["energy_wh"])) for p in front]
    xmin, xmax = min(xs), max(xs)
    ymin, ymax = min(ys), max(ys)
    dx = max(xmax - xmin, 1e-6)
    dy = max(ymax - ymin, 1e-6)
    sx = lambda x: pad + ((x - xmin) / dx) * (w - 2 * pad)
    sy = lambda y: h - pad - ((y - ymin) / dy) * (h - 2 * pad)
    pts = [(sx(x), sy(y)) for x, y in zip(xs, ys)]
    dots = "".join(f'<circle cx="{x:.1f}" cy="{y:.1f}" r="3.5" fill="#16a34a"/>' for x, y in pts)
    ylabel = "Fuel (kg)" if (tradeoff or {}).get("propulsion_type") == "fuel" else "Energy (Wh)"
    return (
        f'<svg viewBox="0 0 {w} {h}" class="chart">'
        f'<text x="{pad}" y="16" class="ctitle">IPOPT Pareto Front: Span (m) vs {ylabel}</text>'
        f'<line x1="{pad}" y1="{h-pad}" x2="{w-pad}" y2="{h-pad}" stroke="#94a3b8"/>'
        f'<line x1="{pad}" y1="{pad}" x2="{pad}" y2="{h-pad}" stroke="#94a3b8"/>'
        f'{_svg_polyline(pts, "#16a34a", 2.0)}{dots}'
        f'</svg>'
    )


def _svg_cg(wb: dict[str, Any] | None, loads_weight: dict[str, Any] | None) -> str:
    potato = (loads_weight or {}).get("cg_potato") or {}
    points = potato.get("points") or [
        {"name": c["name"], "xcg_m": c["cg_m"][0], "mass_kg": c["mass_kg"]}
        for c in ((wb or {}).get("cases") or [])
        if isinstance(c.get("cg_m"), list) and len(c["cg_m"]) >= 1
    ]
    if not points:
        return ""
    w, h, pad = 420, 150, 34
    xnp = (wb or {}).get("neutral_point_m") or potato.get("neutral_point_m")
    xs = [float(p["xcg_m"]) for p in points] + ([float(xnp)] if isinstance(xnp, (int, float)) else [])
    ms = [float(p["mass_kg"]) for p in points]
    xmin, xmax = min(xs) - 0.05, max(xs) + 0.05
    mmin, mmax = min(ms) * 0.9, max(ms) * 1.1
    sx = lambda x: pad + ((x - xmin) / max(xmax - xmin, 1e-6)) * (w - 2 * pad)
    sy = lambda m: h - pad - ((m - mmin) / max(mmax - mmin, 1e-6)) * (h - 2 * pad)
    pts = [(sx(float(p["xcg_m"])), sy(float(p["mass_kg"]))) for p in points]
    xnp_line = ""
    if isinstance(xnp, (int, float)):
        x = sx(float(xnp))
        xnp_line = f'<line x1="{x:.1f}" y1="{pad}" x2="{x:.1f}" y2="{h-pad}" stroke="#ef4444" stroke-dasharray="4,3"/>'
    dots = "".join(f'<circle cx="{x:.1f}" cy="{y:.1f}" r="3.5" fill="#0284c7"/>' for x, y in pts)
    return (
        f'<svg viewBox="0 0 {w} {h}" class="chart">'
        f'<text x="{pad}" y="16" class="ctitle">CG Excursion vs Neutral Point Xnp (m)</text>'
        f'<line x1="{pad}" y1="{h-pad}" x2="{w-pad}" y2="{h-pad}" stroke="#94a3b8"/>'
        f'{xnp_line}{_svg_polyline(pts, "#0284c7", 1.8)}{dots}'
        f'</svg>'
    )


def _svg_payload_range(perf: dict[str, Any] | None) -> str:
    pr = (perf or {}).get("payload_range") or {}
    pts = pr.get("points") or []
    if len(pts) < 2:
        return ""
    xs = [float(p.get("range_km", 0.0)) for p in pts]
    ys = [float(p.get("payload_kg", 0.0)) for p in pts]
    xmax = max(max(xs), 1.0) * 1.1
    ymax = max(max(ys), 1.0) * 1.15
    sx = lambda x: 54 + (x / xmax) * 340
    sy = lambda y: 175 - (y / ymax) * 135
    poly = " ".join(f"{sx(x):.1f},{sy(y):.1f}" for x, y in zip(xs, ys))
    fill_poly = f"{sx(0):.1f},{sy(0):.1f} {poly} {sx(xs[-1]):.1f},{sy(0):.1f}"
    dots = "".join(
        f'<circle cx="{sx(x):.1f}" cy="{sy(y):.1f}" r="3.5" fill="#0f766e"/>'
        f'<text x="{sx(x) + 4:.1f}" y="{sy(y) - 5:.1f}" font-size="9" fill="#334155">{html.escape(str(p.get("id", "")))}</text>'
        for p, x, y in zip(pts, xs, ys)
    )
    return (
        '<svg viewBox="0 0 420 205" class="chart"><rect width="420" height="205" fill="#fff"/>'
        '<text x="210" y="18" text-anchor="middle" class="ctitle">Payload–Range Envelope (kg vs km)</text>'
        f'<polygon points="{fill_poly}" fill="#ccfbf1" opacity="0.55"/>'
        f'<polyline points="{poly}" fill="none" stroke="#0f766e" stroke-width="2.2"/>{dots}'
        '<line x1="54" y1="175" x2="396" y2="175" stroke="#64748b"/>'
        '<line x1="54" y1="35" x2="54" y2="175" stroke="#64748b"/>'
        f'<text x="396" y="192" text-anchor="end" font-size="9" fill="#475569">Range: 0 .. {xmax:.0f} km</text>'
        f'<text x="54" y="30" font-size="9" fill="#475569">Max PL: {max(ys):.0f} kg</text></svg>'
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
        f"- **Recommendation Gate**: `{'BLOCKED' if ledger.get('recommendation_blocked') else 'READY'}`",
        f"- **Baseline Snapshot**: `{baseline.get('snapshot_ref', '—')}` (`sha256:{baseline.get('snapshot_sha256', '—')}`, unit: `{baseline.get('length_unit', 'm')}`)",
    ]
    if baseline.get("decision_note"):
        lines.append(f"- **Decision Note**: {baseline['decision_note']}")
    lines.append("")

    if specs:
        lines.extend(["## 1. Requirements & Hard/Soft Constraint Gate", "", "| Spec | Qty | Bounds | Value | Status |", "| --- | --- | --- | --- | --- |"])
        for sid, s in specs.items():
            row = ev.get(sid) or {}
            b = " ".join(x for x in (f">={s['lower']}" if s.get("lower") is not None else "", f"<={s['upper']}" if s.get("upper") is not None else "") if x)
            lines.append(f"| {s.get('name', sid)} (`{sid}`) | `{s.get('quantity')}` | `{b} {s.get('unit', '')}` | `{_fmt(row.get('value'))}` | `{row.get('status', 'unverified')}` |")
        lines.append("")

    if mc:
        lines.extend(["## 2. Mission Closure", "", f"- **Status**: `{mc.get('status')}` ({mc.get('propulsion_type', 'electric')}{' / ' + str(mc.get('engine_type')) if mc.get('engine_type') else ''})"])
        if mc.get("propulsion_type") == "fuel":
            lines.append(f"- **Fuel Required / Usable**: `{_fmt(mc.get('fuel_required_kg'))} / {_fmt(mc.get('fuel_available_after_reserve_kg'))} kg` (Margin: `{_fmt(mc.get('fuel_margin_kg'))} kg`, Range: `{_fmt(mc.get('range_km'))} km`)")
        else:
            lines.append(f"- **Energy Required / Usable**: `{_fmt(mc.get('energy_wh'))} / {_fmt(mc.get('available_after_reserve_wh'))} Wh` (Margin: `{_fmt(mc.get('margin_wh'))} Wh`)")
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
        lines.extend(["## 7.5 Conceptual Performance (Payload–Range, Field, Climb & Flight Envelope)", ""])
        if perf.get("status") == "not_applicable":
            reasons = "; ".join(((perf.get("applicability") or {}).get("reasons")) or ["Out of scope"])
            lines.append(f"- **Status**: `not_applicable` — {reasons}")
        else:
            pr = perf.get("payload_range") or {}
            fp = perf.get("field_performance") or {}
            cc = perf.get("climb_ceiling") or {}
            fe = perf.get("flight_envelope") or {}
            lines.extend([
                f"- **Payload–Range**: Harmonic=`{_fmt(pr.get('harmonic_range_km'), 1)} km`, Ferry=`{_fmt(pr.get('ferry_range_km'), 1)} km`, Cruise `L/D={_fmt(pr.get('ld_cruise'), 2)}`",
                f"- **Field Performance ({fp.get('mode', 'ctol')})**: TOFL=`{_fmt(fp.get('takeoff_total_m'), 1)} m`, LFL=`{_fmt(fp.get('landing_total_m'), 1)} m`, `Vs_TO={_fmt(fp.get('v_stall_to_m_s'), 1)} m/s`",
                f"- **Climb & Ceiling**: SL `ROC_max={_fmt(cc.get('sea_level_roc_m_s'), 2)} m/s` (`Vy={_fmt(cc.get('sea_level_vy_m_s'), 1)} m/s`), Service Ceiling=`{_fmt(cc.get('service_ceiling_m'), 0)} m`, Abs Ceiling=`{_fmt(cc.get('absolute_ceiling_m'), 0)} m`",
                f"- **Flight Envelope**: `VMO={_fmt(fe.get('v_mo_m_s'), 1)} m/s`, `MMO={_fmt(fe.get('m_mo'), 2)}`, Max Level Mach=`{_fmt(fe.get('max_level_mach'), 3)}`, Max Alt=`{_fmt(fe.get('max_envelope_altitude_m'), 0)} m`",
            ])
            cost = perf.get("cost_dapca_iv")
            if isinstance(cost, dict) and cost.get("status") == "estimated":
                lines.append(f"- **DAPCA-IV Estimate (explicit_assumption)**: Unit Flyaway ≈ `${cost.get('unit_flyaway_usd', 0):,.0f}` (Q={cost.get('production_qty')})")
        lines.append("")

    lines.extend(["## 8. SHA-256 Artifact Evidence Provenance", "", "| Path / Artifact | Kind | SHA-256 | Size (B) |", "| --- | --- | --- | --- |"])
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
    ]
    charts_html = "\n".join(s for s in svgs if s)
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
  th, td {{ border: 1px solid #cbd5e1; padding: 6px 8px; text-align: left; }}
  th {{ background: #f1f5f9; }}
  pre {{ background: #ffffff; border: 1px solid #cbd5e1; border-radius: 8px; padding: 14px; overflow-x: auto; font-size: 12.5px; white-space: pre-wrap; }}
  code {{ font-family: ui-monospace, SFMono-Regular, monospace; font-size: 12px; }}
</style>
</head>
<body>
  <h1>Design Review Report — {html.escape(project_name)}</h1>
  <p>Project <code>{html.escape(project_id)}</code> · Ledger <code>v{ledger.get('version', 0)}</code> · Zero-recomputation immutable evidence bundle.</p>
  {'<h2>Engineering Decision Charts</h2><div class="charts">' + charts_html + '</div>' if charts_html else ''}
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
