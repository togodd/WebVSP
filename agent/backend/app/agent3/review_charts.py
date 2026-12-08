"""Pure inline SVG engineering chart builders and fidelity card aggregation for Design Review Packages."""
from __future__ import annotations

import html
import math
from typing import Any


def _is_finite_num(val: Any) -> bool:
    return not isinstance(val, bool) and isinstance(val, (int, float)) and math.isfinite(val)


def fmt_num(val: Any, digits: int = 4) -> str:
    if isinstance(val, bool) or val is None:
        return "—"
    if isinstance(val, (int, float)) and math.isfinite(val):
        return f"{val:.{digits}g}"
    return str(val)


def _svg_num(val: Any, digits: int = 4) -> str:
    return html.escape(fmt_num(val, digits))


def svg_polyline(pts: list[tuple[float, float]], color: str, width: float = 2.0, dash: str = "") -> str:
    if len(pts) < 2:
        return ""
    coords = " ".join(f"{x:.1f},{y:.1f}" for x, y in pts)
    d_attr = f' stroke-dasharray="{dash}"' if dash else ""
    return f'<polyline points="{coords}" fill="none" stroke="{color}" stroke-width="{width}"{d_attr}/>'


def svg_spanwise(buildup: dict[str, Any] | None) -> str:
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
    pts = [(sx(e), sy(v)) for e, v in zip(etas, vals, strict=False)]
    peak = max(vals)
    ellip = [(sx(e), sy(peak * math.sqrt(max(0.0, 1.0 - min(abs(e), 1.0) ** 2)))) for e in etas]
    return (
        f'<svg viewBox="0 0 {w} {h}" class="chart">'
        f'<text x="{pad}" y="16" class="ctitle">Spanwise Lift Distribution (cl·c/cref vs Elliptic)</text>'
        f'<line x1="{pad}" y1="{h-pad}" x2="{w-pad}" y2="{h-pad}" stroke="#94a3b8"/>'
        f'<line x1="{pad}" y1="{pad}" x2="{pad}" y2="{h-pad}" stroke="#94a3b8"/>'
        f'{svg_polyline(ellip, "#94a3b8", 1.5, "4,3")}'
        f'{svg_polyline(pts, "#0284c7", 2.2)}'
        f'</svg>'
    )


def svg_vn(loads_weight: dict[str, Any] | None) -> str:
    vn = (loads_weight or {}).get("vn_envelope") or {}
    pos = vn.get("maneuver_positive") or []
    neg = vn.get("maneuver_negative") or []
    gpos = vn.get("gust_positive") or []
    gneg = vn.get("gust_negative") or []
    if len(pos) < 2:
        return ""
    w, h, pad = 420, 170, 34
    all_pts = [*pos, *neg, *gpos, *gneg]
    vmax = max(float(p["v_m_s"]) for p in all_pts) * 1.08
    nmin = min(-1.5, min(float(p["n"]) for p in all_pts) * 1.15)
    nmax = max(2.0, max(float(p["n"]) for p in all_pts) * 1.15)
    sx = lambda v: pad + (v / max(vmax, 1.0)) * (w - 2 * pad)
    sy = lambda n: h - pad - ((n - nmin) / max(nmax - nmin, 1e-6)) * (h - 2 * pad)
    p_pts = [(sx(float(p["v_m_s"])), sy(float(p["n"]))) for p in pos]
    n_pts = [(sx(float(p["v_m_s"])), sy(float(p["n"]))) for p in neg]
    gp_pts = [(sx(float(p["v_m_s"])), sy(float(p["n"]))) for p in gpos]
    gn_pts = [(sx(float(p["v_m_s"])), sy(float(p["n"]))) for p in gneg]
    y0 = sy(0.0)
    return (
        f'<svg viewBox="0 0 {w} {h}" class="chart">'
        f'<text x="{pad}" y="16" class="ctitle">V-n Flight Envelope ({html.escape(str(vn.get("category", "")))})</text>'
        f'<line x1="{pad}" y1="{y0:.1f}" x2="{w-pad}" y2="{y0:.1f}" stroke="#94a3b8"/>'
        f'<line x1="{pad}" y1="{pad}" x2="{pad}" y2="{h-pad}" stroke="#94a3b8"/>'
        f'{svg_polyline(p_pts, "#0284c7", 2.2)}'
        f'{svg_polyline(n_pts, "#0284c7", 1.8)}'
        f'{svg_polyline(gp_pts, "#f59e0b", 1.6, "4,3")}'
        f'{svg_polyline(gn_pts, "#f59e0b", 1.6, "4,3")}'
        f'</svg>'
    )


def svg_pareto(tradeoff: dict[str, Any] | None) -> str:
    front = (tradeoff or {}).get("pareto_front") or []
    if len(front) < 2:
        return ""
    w, h, pad = 420, 170, 34
    xs = [float(p["span_m"]) for p in front]
    ys = [float(p.get("objective_value", p.get("fuel_mass_kg", p.get("energy_wh", 0.0)))) for p in front]
    xmin, xmax = min(xs), max(xs)
    ymin, ymax = min(ys), max(ys)
    dx = max(xmax - xmin, 1e-6)
    dy = max(ymax - ymin, 1e-6)
    sx = lambda x: pad + ((x - xmin) / dx) * (w - 2 * pad)
    sy = lambda y: h - pad - ((y - ymin) / dy) * (h - 2 * pad)
    pts = [(sx(x), sy(y)) for x, y in zip(xs, ys, strict=False)]
    dots = "".join(f'<circle cx="{x:.1f}" cy="{y:.1f}" r="3.5" fill="#16a34a"/>' for x, y in pts)
    prop = (tradeoff or {}).get("propulsion_type")
    ylabel = "Fuel (kg)" if prop in {"fuel", "hybrid"} else ("Sink (m/s)" if prop == "unpowered" else "Energy (Wh)")
    return (
        f'<svg viewBox="0 0 {w} {h}" class="chart">'
        f'<text x="{pad}" y="16" class="ctitle">IPOPT Pareto Front: Span (m) vs {ylabel}</text>'
        f'<line x1="{pad}" y1="{h-pad}" x2="{w-pad}" y2="{h-pad}" stroke="#94a3b8"/>'
        f'<line x1="{pad}" y1="{pad}" x2="{pad}" y2="{h-pad}" stroke="#94a3b8"/>'
        f'{svg_polyline(pts, "#16a34a", 2.0)}{dots}'
        f'</svg>'
    )


def svg_cg(wb: dict[str, Any] | None, loads_weight: dict[str, Any] | None) -> str:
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
        f'{xnp_line}{svg_polyline(pts, "#0284c7", 1.8)}{dots}'
        f'</svg>'
    )


def svg_payload_range(perf: dict[str, Any] | None) -> str:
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
    poly = " ".join(f"{sx(x):.1f},{sy(y):.1f}" for x, y in zip(xs, ys, strict=False))
    fill_poly = f"{sx(0):.1f},{sy(0):.1f} {poly} {sx(xs[-1]):.1f},{sy(0):.1f}"
    dots = "".join(
        f'<circle cx="{sx(x):.1f}" cy="{sy(y):.1f}" r="3.5" fill="#0f766e"/>'
        f'<text x="{sx(x) + 4:.1f}" y="{sy(y) - 5:.1f}" font-size="9" fill="#334155">{html.escape(str(p.get("id", "")))}</text>'
        for p, x, y in zip(pts, xs, ys, strict=False)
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


def svg_glider_polar(perf: dict[str, Any] | None) -> str:
    gp = (perf or {}).get("glider_polar") or {}
    pts = gp.get("points") or []
    if len(pts) < 2:
        return ""
    w, h, pad = 420, 195, 42
    vs = [float(p["v_m_s"]) for p in pts]
    ss = [float(p["sink_m_s"]) for p in pts]
    vmin, vmax = 0.0, max(vs) * 1.05
    smax = max(max(ss), 0.5) * 1.12
    sx = lambda v: pad + ((v - vmin) / max(vmax - vmin, 1e-6)) * (w - 2 * pad)
    sy = lambda s: pad + (s / smax) * (h - 2 * pad)
    poly = [(sx(v), sy(s)) for v, s in zip(vs, ss, strict=False)]
    v_bg = float(gp.get("v_best_glide_m_s") or 0.0)
    s_bg = float(gp.get("sink_at_best_glide_m_s") or 0.0)
    v_ms = float(gp.get("v_min_sink_m_s") or 0.0)
    s_ms = float(gp.get("min_sink_m_s") or 0.0)
    markers = ""
    if v_bg > 0:
        markers += f'<line x1="{sx(0):.1f}" y1="{sy(0):.1f}" x2="{sx(v_bg):.1f}" y2="{sy(s_bg):.1f}" stroke="#0284c7" stroke-width="1" stroke-dasharray="3,2"/>'
        markers += f'<circle cx="{sx(v_bg):.1f}" cy="{sy(s_bg):.1f}" r="4" fill="#0284c7"/>'
    if v_ms > 0:
        markers += f'<circle cx="{sx(v_ms):.1f}" cy="{sy(s_ms):.1f}" r="4" fill="#16a34a"/>'
    return (
        f'<svg viewBox="0 0 {w} {h}" class="chart"><rect width="{w}" height="{h}" fill="#fff"/>'
        f'<text x="{w/2:.0f}" y="18" text-anchor="middle" class="ctitle">Sailplane Glide Polar (Sink m/s vs Speed m/s)</text>'
        f'<line x1="{pad}" y1="{pad}" x2="{w-pad}" y2="{pad}" stroke="#64748b"/>'
        f'<line x1="{pad}" y1="{pad}" x2="{pad}" y2="{h-pad}" stroke="#64748b"/>'
        f'{svg_polyline(poly, "#0284c7", 2.2)}{markers}'
        f'<text x="{w-pad}" y="{h-12}" text-anchor="end" font-size="9" fill="#475569">Best L/D={_svg_num(gp.get("best_ld"), 3)} @ {v_bg:.1f} m/s · Min Sink={s_ms:.2f} m/s</text>'
        f'</svg>'
    )


def svg_heli_power(perf: dict[str, Any] | None) -> str:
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
        f'{svg_polyline([(sx(v), sy(p)) for v, p in zip(vs, pind, strict=False)], "#64748b", 1.3, "3,2")}'
        f'{svg_polyline([(sx(v), sy(p)) for v, p in zip(vs, ppar, strict=False)], "#f59e0b", 1.3, "3,2")}'
        f'{svg_polyline([(sx(v), sy(p)) for v, p in zip(vs, ptot, strict=False)], "#0284c7", 2.3)}'
        f'<text x="{w-pad}" y="{h-12}" text-anchor="end" font-size="9" fill="#475569">Hover={_svg_num(hp.get("p_hover_oge_kw"), 4)} kW · Pmin={_svg_num(hp.get("p_min_kw"), 4)} kW · Vbr={_svg_num(hp.get("v_best_range_m_s"), 3)} m/s</text>'
        f'</svg>'
    )


def svg_climb_ceiling(perf: dict[str, Any] | None) -> str:
    cc = (perf or {}).get("climb_ceiling") or {}
    profile = cc.get("profile") or []
    if len(profile) < 2:
        return ""
    w, h, pad = 420, 195, 42
    rocs = [max(0.0, float(p["roc_max_m_s"])) if _is_finite_num(p.get("roc_max_m_s")) else 0.0 for p in profile]
    alts = [float(p["altitude_m"]) if _is_finite_num(p.get("altitude_m")) else 0.0 for p in profile]
    svc = cc.get("service_ceiling_m")
    svc_val = float(svc) if _is_finite_num(svc) and float(svc) > 0 else 0.0
    rmax = max(max(rocs), 1.0) * 1.12
    amax = max(max(alts), svc_val, 1000.0) * 1.08
    sx = lambda r: pad + (r / rmax) * (w - 2 * pad)
    sy = lambda a: h - pad - (a / amax) * (h - 2 * pad)
    svc_line = ""
    if svc_val > 0:
        svc_line = (
            f'<line x1="{pad}" y1="{sy(svc_val):.1f}" x2="{w-pad}" y2="{sy(svc_val):.1f}" '
            f'stroke="#f59e0b" stroke-dasharray="4,3"/>'
        )
    return (
        f'<svg viewBox="0 0 {w} {h}" class="chart"><rect width="{w}" height="{h}" fill="#fff"/>'
        f'<text x="{w/2:.0f}" y="18" text-anchor="middle" class="ctitle">Rate of Climb vs Altitude (m/s vs m)</text>'
        f'<line x1="{pad}" y1="{h-pad}" x2="{w-pad}" y2="{h-pad}" stroke="#64748b"/>'
        f'<line x1="{pad}" y1="{pad}" x2="{pad}" y2="{h-pad}" stroke="#64748b"/>'
        f'{svc_line}'
        f'{svg_polyline([(sx(r), sy(a)) for r, a in zip(rocs, alts, strict=False)], "#10b981", 2.3)}'
        f'<text x="{w-pad}" y="{h-12}" text-anchor="end" font-size="9" fill="#475569">SL ROC={_svg_num(cc.get("sea_level_roc_m_s"), 3)} m/s · Service Ceiling={_svg_num(svc, 4)} m</text>'
        f'</svg>'
    )


def svg_flight_envelope(perf: dict[str, Any] | None) -> str:
    fe = (perf or {}).get("flight_envelope") or {}
    pts = fe.get("points") or []
    if len(pts) < 2:
        return ""
    w, h, pad = 420, 195, 42
    alts = [float(p["altitude_m"]) if _is_finite_num(p.get("altitude_m")) else 0.0 for p in pts]
    feas_m: list[float] = []
    for p in pts:
        for k in ("m_min_feasible", "m_max_feasible", "m_mmo"):
            if _is_finite_num(p.get(k)):
                feas_m.append(float(p[k]))
    mmo = float(fe["m_mo"]) if _is_finite_num(fe.get("m_mo")) and float(fe["m_mo"]) > 0 else max(feas_m or [0.5])
    # Clamp infeasible high-altitude stall spikes so the MMO line & feasible envelope stay readable.
    mmax = max(max(feas_m or [0.5]), mmo, 0.2) * 1.12
    amax = max(max(alts), 1000.0) * 1.08
    sx = lambda m: pad + (min(max(m, 0.0), mmax) / mmax) * (w - 2 * pad)
    sy = lambda a: h - pad - (a / amax) * (h - 2 * pad)
    feas = [p for p in pts if _is_finite_num(p.get("m_min_feasible")) and _is_finite_num(p.get("m_max_feasible"))]
    poly_svg = ""
    if len(feas) >= 2:
        left = [(sx(float(p["m_min_feasible"])), sy(float(p["altitude_m"]) if _is_finite_num(p.get("altitude_m")) else 0.0)) for p in feas]
        right = [(sx(float(p["m_max_feasible"])), sy(float(p["altitude_m"]) if _is_finite_num(p.get("altitude_m")) else 0.0)) for p in reversed(feas)]
        poly_pts = " ".join(f"{x:.1f},{y:.1f}" for x, y in left + right)
        poly_svg = f'<polygon points="{poly_pts}" fill="#0284c7" fill-opacity="0.16" stroke="#0284c7" stroke-width="1.8"/>'
    elif len(feas) == 1:
        p0 = feas[0]
        y0 = sy(float(p0["altitude_m"]) if _is_finite_num(p0.get("altitude_m")) else 0.0)
        poly_svg = (
            f'<line x1="{sx(float(p0["m_min_feasible"])):.1f}" y1="{y0:.1f}" '
            f'x2="{sx(float(p0["m_max_feasible"])):.1f}" y2="{y0:.1f}" stroke="#0284c7" stroke-width="3.0"/>'
        )
    stall_pts = [
        (
            sx(float(p["m_stall"]) if _is_finite_num(p.get("m_stall")) else 0.0),
            sy(float(p["altitude_m"]) if _is_finite_num(p.get("altitude_m")) else 0.0),
        )
        for p in pts
    ]
    return (
        f'<svg viewBox="0 0 {w} {h}" class="chart"><rect width="{w}" height="{h}" fill="#fff"/>'
        f'<text x="{w/2:.0f}" y="18" text-anchor="middle" class="ctitle">Altitude–Mach Flight Envelope (m vs Mach)</text>'
        f'<line x1="{pad}" y1="{h-pad}" x2="{w-pad}" y2="{h-pad}" stroke="#64748b"/>'
        f'<line x1="{pad}" y1="{pad}" x2="{pad}" y2="{h-pad}" stroke="#64748b"/>'
        f'{poly_svg}'
        f'{svg_polyline(stall_pts, "#f59e0b", 1.6, "4,3")}'
        f'<line x1="{sx(mmo):.1f}" y1="{pad}" x2="{sx(mmo):.1f}" y2="{h-pad}" stroke="#ef4444" stroke-dasharray="4,3"/>'
        f'<text x="{w-pad}" y="{h-12}" text-anchor="end" font-size="9" fill="#475569">Mmax={_svg_num(fe.get("max_level_mach"), 3)} · MMO={_svg_num(mmo, 3)} · Hmax={_svg_num(fe.get("max_envelope_altitude_m"), 4)} m</text>'
        f'</svg>'
    )


def collect_fidelity_cards(ledger: dict[str, Any]) -> list[dict[str, Any]]:
    """Aggregate unique structured fidelity & validity boundary cards across all active ledger sections."""
    cards: list[dict[str, Any]] = []
    seen: set[str] = set()

    def _add(card: Any) -> None:
        if isinstance(card, dict) and card.get("domain") and card["domain"] not in seen:
            seen.add(str(card["domain"]))
            cards.append(card)

    for key in ("buildup", "constraint_envelope", "mission_closure", "tradeoff", "dynamics", "performance", "parameter_sweep"):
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
