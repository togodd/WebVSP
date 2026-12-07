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


def _svg_glider_polar(perf: dict[str, Any] | None) -> str:
    gp = (perf or {}).get("glider_polar") or {}
    pts = gp.get("points") or []
    if len(pts) < 2:
        return ""
    w, h, pad = 420, 195, 42
    vs = [float(p["v_m_s"]) for p in pts]
    ss = [float(p["sink_m_s"]) for p in pts]
    vmin, vmax = min(vs) * 0.95, max(vs) * 1.05
    smax = max(max(ss), 0.5) * 1.12
    sx = lambda v: pad + ((v - vmin) / max(vmax - vmin, 1e-6)) * (w - 2 * pad)
    sy = lambda s: pad + (s / smax) * (h - 2 * pad)  # sink increases downward
    poly = [(sx(v), sy(s)) for v, s in zip(vs, ss)]
    v_bg = float(gp.get("v_best_glide_m_s") or 0.0)
    s_bg = float(gp.get("sink_at_best_glide_m_s") or 0.0)
    v_ms = float(gp.get("v_min_sink_m_s") or 0.0)
    s_ms = float(gp.get("min_sink_m_s") or 0.0)
    markers = ""
    if v_bg > 0:
        markers += f'<circle cx="{sx(v_bg):.1f}" cy="{sy(s_bg):.1f}" r="4" fill="#0284c7"/>'
    if v_ms > 0:
        markers += f'<circle cx="{sx(v_ms):.1f}" cy="{sy(s_ms):.1f}" r="4" fill="#16a34a"/>'
    return (
        f'<svg viewBox="0 0 {w} {h}" class="chart"><rect width="{w}" height="{h}" fill="#fff"/>'
        f'<text x="{w/2:.0f}" y="18" text-anchor="middle" class="ctitle">Sailplane Glide Polar (Sink m/s vs Speed m/s)</text>'
        f'<line x1="{pad}" y1="{pad}" x2="{w-pad}" y2="{pad}" stroke="#64748b"/>'
        f'<line x1="{pad}" y1="{pad}" x2="{pad}" y2="{h-pad}" stroke="#64748b"/>'
        f'{_svg_polyline(poly, "#0284c7", 2.2)}{markers}'
        f'<text x="{w-pad}" y="{h-12}" text-anchor="end" font-size="9" fill="#475569">Best L/D={_fmt(gp.get("best_ld"), 3)} @ {v_bg:.1f} m/s · Min Sink={s_ms:.2f} m/s</text>'
        f'</svg>'
    )


def _svg_heli_power(perf: dict[str, Any] | None) -> str:
    hp = (perf or {}).get("helicopter_power") or {}
    pts = hp.get("power_curve") or []
    if len(pts) < 2:
        return ""
    w, h, pad = 420, 195, 42
    vs = [float(p["v_m_s"]) for p in pts]
    ptot = [float(p["p_total_kw"]) for p in pts]
    pind = [float(p["p_induced_kw"]) for p in pts]
    ppar = [float(p["p_parasite_kw"]) for p in pts]
    p_av = float(hp.get("power_sl_kw") or max(ptot))
    vmax = max(max(vs), 1.0) * 1.05
    pmax = max(max(ptot), p_av, 1.0) * 1.12
    sx = lambda v: pad + (v / vmax) * (w - 2 * pad)
    sy = lambda p: h - pad - (p / pmax) * (h - 2 * pad)
    return (
        f'<svg viewBox="0 0 {w} {h}" class="chart"><rect width="{w}" height="{h}" fill="#fff"/>'
        f'<text x="{w/2:.0f}" y="18" text-anchor="middle" class="ctitle">Helicopter Forward-Flight Power Bucket (kW vs m/s)</text>'
        f'<line x1="{pad}" y1="{h-pad}" x2="{w-pad}" y2="{h-pad}" stroke="#64748b"/>'
        f'<line x1="{pad}" y1="{pad}" x2="{pad}" y2="{h-pad}" stroke="#64748b"/>'
        f'<line x1="{pad}" y1="{sy(p_av):.1f}" x2="{w-pad}" y2="{sy(p_av):.1f}" stroke="#ef4444" stroke-dasharray="4,3"/>'
        f'{_svg_polyline([(sx(v), sy(p)) for v, p in zip(vs, pind)], "#64748b", 1.3, "3,2")}'
        f'{_svg_polyline([(sx(v), sy(p)) for v, p in zip(vs, ppar)], "#f59e0b", 1.3, "3,2")}'
        f'{_svg_polyline([(sx(v), sy(p)) for v, p in zip(vs, ptot)], "#0284c7", 2.3)}'
        f'<text x="{w-pad}" y="{h-12}" text-anchor="end" font-size="9" fill="#475569">Hover={_fmt(hp.get("p_hover_oge_kw"), 4)} kW · Pmin={_fmt(hp.get("p_min_kw"), 4)} kW · Vbr={_fmt(hp.get("v_best_range_m_s"), 3)} m/s</text>'
        f'</svg>'
    )


def _collect_fidelity_cards(ledger: dict[str, Any]) -> list[dict[str, Any]]:
    """Aggregate unique structured fidelity & validity boundary cards across all active ledger sections."""
    cards: list[dict[str, Any]] = []
    seen: set[str] = set()

    def _add(card: Any) -> None:
        if isinstance(card, dict) and card.get("domain") and card["domain"] not in seen:
            seen.add(str(card["domain"]))
            cards.append(card)

    for key in ("buildup", "constraint_envelope", "tradeoff", "dynamics", "performance"):
        obj = ledger.get(key)
        if isinstance(obj, dict):
            _add(obj.get("fidelity"))
    lw = ledger.get("loads_weight")
    if isinstance(lw, dict):
        _add((lw.get("class2_weights") or {}).get("fidelity"))
        _add((lw.get("vn_envelope") or {}).get("fidelity"))
        _add(lw.get("fidelity"))
    for st in ledger.get("airfoil_studies") or []:
        if isinstance(st, dict):
            _add(st.get("fidelity"))
    return cards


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
