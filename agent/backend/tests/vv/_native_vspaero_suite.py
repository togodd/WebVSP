"""D1 Native 3D OpenVSP 3.55.0 + VSPAERO Wind-Tunnel Polar V&V Suite.

Stdlib-only runner (runs both inside the slim `agent` container in Docker CI without
pytest/httpx and via pytest wrapper `test_vv_native_vspaero.py`) that drives the real
Linux headless `vsp-worker` sidecar (`/execute`) through three classical 3D aerodynamic
benchmarks against published wind-tunnel / lifting-surface reference data:

  1. NACA 0012 Unswept Rectangular Wing (AR = 6, M = 0.15, Re = 3e6):
     - Helmbold / lifting-surface dCL/dalpha ≈ 4.49 /rad (vs thin-airfoil 2*pi / (1 + 2/AR))
     - Symmetric zero-lift CL(0) ≈ 0, CMy(0) ≈ 0, aerodynamic center x_ac/c ≈ 0.25
     - Parabolic induced drag scaling CDi ∝ CL^2 / (pi * AR * e) with 0.78 <= e <= 1.04
     - Native OpenVSP ParasiteDrag CD0 in physical turbulent flat-plate + form-factor bracket
  2. ONERA M6 Swept Tapered Wing (AR = 3.80, Lambda_LE = 30 deg, taper = 0.560):
     - Subsonic M = 0.262 (Re = 11.7e6): lower lift slope than unswept AR=6 wing;
       CL(alpha = 3.06 deg) matches AGARD AR-138 / Schmitt & Charpin low-Mach linear slope
     - Prandtl-Glauert compressibility scaling: CL_alpha(M = 0.50) > CL_alpha(M = 0.262) * 1.03
  3. Swept Tailless Flying Wing + Elevon (Lambda_LE = 28 deg, -4 deg tip washout):
     - Positive zero-lift pitching moment from sweep + washout (self-trimming reflex effect)
     - Native CompGeom+MassProp stored inertia + VSPAERO 6-DOF stability derivatives
       (CMm_alpha < 0, positive static margin, negative pitch/roll damping, elevon authority)
     - End-to-end handoff into `app.engineering.stability_dynamics.analyze_dynamics` when
       `app` is importable on PYTHONPATH.
"""
from __future__ import annotations

import json
import math
import os
import urllib.error
import urllib.request
from typing import Any

DEFAULT_WORKER_URL = "http://vsp-worker:8099"


def _post_execute(base_url: str, operation: str, args: dict[str, Any], timeout_s: int = 240) -> dict[str, Any]:
    url = f"{base_url.rstrip('/')}/execute"
    payload = json.dumps({"operation": operation, "args": args, "timeout_s": timeout_s}).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=payload,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout_s + 15) as resp:
            body = json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="replace")[:500]
        raise RuntimeError(f"Native worker HTTP {exc.code} at {url}: {detail}") from exc
    except urllib.error.URLError as exc:
        raise RuntimeError(f"Failed to reach native worker at {url}: {exc}") from exc
    if body.get("ok") is False:
        raise RuntimeError(
            f"Native worker {operation} failed ({body.get('code')}): {body.get('message')}"
        )
    return body


def _build_model_from_python(base_url: str, code: str) -> tuple[str, str, dict[str, Any]]:
    blank = _post_execute(base_url, "blank_base", {}, timeout_s=60)
    built = _post_execute(
        base_url,
        "python",
        {
            "snapshot_sha256": blank["snapshot_sha256"],
            "snapshot_base64": blank["snapshot_base64"],
            "code": code,
            "max_solver_launches": 0,
        },
        timeout_s=120,
    )
    return built["snapshot_sha256"], built["snapshot_base64"], built


def _extract_parasite_cd0(pd_res: dict[str, Any]) -> float:
    results = pd_res.get("results") or {}
    if isinstance(results, dict):
        if isinstance(results.get("Total_CD_Total"), list) and results["Total_CD_Total"]:
            return float(results["Total_CD_Total"][0])
        for obj in results.get("objects") or []:
            if obj.get("name") == "Parasite_Drag":
                for fld in obj.get("fields") or []:
                    if fld.get("name") == "Total_CD_Total" and fld.get("index", 0) == 0:
                        vals = fld.get("value")
                        if isinstance(vals, list) and vals:
                            return float(vals[0])
    raise RuntimeError(f"Could not extract Total_CD_Total from ParasiteDrag result: {list(results)}")


def _linear_slope(xs: list[float], ys: list[float]) -> tuple[float, float]:
    """Return least-squares (slope, intercept) for y = slope * x + intercept."""
    n = len(xs)
    mx = sum(xs) / n
    my = sum(ys) / n
    num = sum((x - mx) * (y - my) for x, y in zip(xs, ys, strict=False))
    den = sum((x - mx) ** 2 for x in xs)
    if den <= 0.0:
        raise ValueError("Zero variance in x for linear fit")
    slope = num / den
    return slope, my - slope * mx


def run_benchmark_naca0012_ar6(base_url: str) -> dict[str, Any]:
    """Benchmark 1: NACA 0012 unswept rectangular wing (AR = 6, b = 6 m, c = 1 m)."""
    code = """
import openvsp as vsp
import vspkit as vk
w = vk.add_wing("NACA0012_AR6", span=6.0, area=6.0, taper=1.0, sweep_le_deg=0.0, airfoil="0012")
vsp.Update()
"""
    sha, b64, _ = _build_model_from_python(base_url, code)
    base_args = {"snapshot_sha256": sha, "snapshot_base64": b64}

    sw = _post_execute(
        base_url,
        "native_analysis",
        {
            **base_args,
            "options": {
                "analysis": "vspaero_sweep",
                "conditions": {"alpha_start_deg": 0.0, "alpha_end_deg": 8.0, "alpha_points": 5},
                "settings": {
                    "GeomSet": -1,
                    "ThinGeomSet": 0,
                    "RefFlag": 0,
                    "Sref": 6.0,
                    "bref": 6.0,
                    "cref": 1.0,
                    "Xcg": 0.25,
                    "Ycg": 0.0,
                    "Zcg": 0.0,
                    "Vinf": 51.0,
                    "Rho": 1.225,
                    "MachStart": 0.15,
                    "ReCref": 3.0e6,
                    "WakeNumIter": 16,
                    "FarDistToggle": 1,
                    "FarDist": 30.0,
                },
            },
        },
        timeout_s=180,
    )
    pd = _post_execute(
        base_url,
        "native_analysis",
        {
            **base_args,
            "options": {
                "analysis": "parasite_drag",
                "settings": {
                    "LengthUnit": 2,
                    "VelocityUnit": 1,
                    "AltLengthUnit": 1,
                    "FreestreamPropChoice": 0,
                    "Vinf": 51.0,
                    "Altitude": 0.0,
                    "Sref": 6.0,
                    "RefFlag": 0,
                    "GeomSet": 0,
                },
            },
        },
        timeout_s=120,
    )

    cases = sw["data"]["cases"]
    assert len(cases) == 5, f"Expected 5 alpha cases, got {len(cases)}"
    assert all(c.get("converged") for c in cases), f"Unconverged NACA0012 cases: {cases}"

    c0 = next(c for c in cases if abs(c["alpha_deg"]) < 1e-4)
    assert abs(c0["cl"]) <= 0.015, f"Symmetric NACA 0012 CL(0)={c0['cl']}"
    assert abs(c0["cmy"]) <= 0.012, f"Symmetric NACA 0012 CMy(0)={c0['cmy']}"

    alphas_rad = [math.radians(c["alpha_deg"]) for c in cases]
    cls = [float(c["cl"]) for c in cases]
    cmys = [float(c["cmy"]) for c in cases]
    cl_alpha, _ = _linear_slope(alphas_rad, cls)
    cmy_cl, _ = _linear_slope(cls, cmys)

    # Helmbold lifting-surface theory for AR=6: 2*pi / (sqrt(1 + (2/AR)^2) + 2/AR) ≈ 4.53 /rad
    assert 4.15 <= cl_alpha <= 4.85, f"NACA0012 AR=6 CL_alpha={cl_alpha:.3f} /rad out of [4.15, 4.85]"

    # Moment about Xcg = 0.25*c: dCMy/dCL = x_cg/c - x_ac/c -> x_ac/c = 0.25 - dCMy/dCL
    x_ac_c = 0.25 - cmy_cl
    assert abs(x_ac_c - 0.25) <= 0.045, f"NACA0012 AR=6 x_ac/c={x_ac_c:.4f} far from 0.25"

    # Induced drag parabolic scaling & Oswald efficiency at alpha=4 deg and alpha=8 deg
    c4 = next(c for c in cases if abs(c["alpha_deg"] - 4.0) < 1e-4)
    c8 = next(c for c in cases if abs(c["alpha_deg"] - 8.0) < 1e-4)
    ar = 6.0
    e4 = (c4["cl"] ** 2) / (math.pi * ar * max(1e-9, c4["cdi"]))
    e8 = (c8["cl"] ** 2) / (math.pi * ar * max(1e-9, c8["cdi"]))
    assert 0.78 <= e4 <= 1.04, f"NACA0012 AR=6 e(4 deg)={e4:.3f} out of [0.78, 1.04]"
    assert 0.78 <= e8 <= 1.04, f"NACA0012 AR=6 e(8 deg)={e8:.3f} out of [0.78, 1.04]"
    cdi_ratio = c8["cdi"] / max(1e-9, c4["cdi"])
    cl2_ratio = (c8["cl"] / max(1e-9, c4["cl"])) ** 2
    assert abs(cdi_ratio - cl2_ratio) / cl2_ratio <= 0.12, (
        f"Induced drag non-parabolic: CDi ratio={cdi_ratio:.3f} vs CL^2 ratio={cl2_ratio:.3f}"
    )

    cd0 = _extract_parasite_cd0(pd)
    # Turbulent flat-plate + 12% airfoil form factor at Re=3e6 (2*Cf*FF ≈ 2*0.0036*1.32 ≈ 0.0095)
    assert 0.0065 <= cd0 <= 0.0135, f"NACA0012 ParasiteDrag CD0={cd0:.5f} out of [0.0065, 0.0135]"

    return {
        "benchmark": "naca0012_ar6",
        "cl_alpha_per_rad": round(cl_alpha, 4),
        "x_ac_c": round(x_ac_c, 4),
        "oswald_e_4deg": round(e4, 4),
        "cd0_parasite": round(cd0, 5),
    }


def run_benchmark_onera_m6(base_url: str, naca_cl_alpha: float | None = None) -> dict[str, Any]:
    """Benchmark 2: ONERA M6 swept tapered wing (AR = 3.80, Lambda_LE = 30 deg, taper = 0.560)."""
    # Full symmetric span b = 2 * 1.1963 = 2.3926 m, root chord = 0.8059 m, tip chord = 0.4513 m
    # Sref = 1.506 m², MAC = 0.646 m, AR = 3.801
    code = """
import openvsp as vsp
import vspkit as vk
w = vk.add_wing(
    "ONERA_M6",
    span=2.3926,
    area=1.506,
    taper=0.560,
    sweep_le_deg=30.0,
    airfoil="0010",
)
vsp.Update()
"""
    sha, b64, _ = _build_model_from_python(base_url, code)
    base_args = {"snapshot_sha256": sha, "snapshot_base64": b64}

    def _run_mach(mach: float) -> dict[str, Any]:
        return _post_execute(
            base_url,
            "native_analysis",
            {
                **base_args,
                "options": {
                    "analysis": "vspaero_sweep",
                    "conditions": {"alpha_start_deg": 0.0, "alpha_end_deg": 6.12, "alpha_points": 3},
                    "settings": {
                        "GeomSet": -1,
                        "ThinGeomSet": 0,
                        "RefFlag": 0,
                        "Sref": 1.506,
                        "bref": 2.3926,
                        "cref": 0.646,
                        "Xcg": 0.50,
                        "Ycg": 0.0,
                        "Zcg": 0.0,
                        "Vinf": 340.3 * mach,
                        "Rho": 1.225,
                        "MachStart": mach,
                        "ReCref": 11.7e6,
                        "WakeNumIter": 16,
                        "FarDistToggle": 1,
                        "FarDist": 12.0,
                    },
                },
            },
            timeout_s=180,
        )

    sw_lo = _run_mach(0.262)
    sw_hi = _run_mach(0.50)

    cases_lo = sw_lo["data"]["cases"]
    cases_hi = sw_hi["data"]["cases"]
    assert all(c.get("converged") for c in cases_lo), f"Unconverged ONERA M6 M=0.262: {cases_lo}"
    assert all(c.get("converged") for c in cases_hi), f"Unconverged ONERA M6 M=0.50: {cases_hi}"

    c0_m6 = next(c for c in cases_lo if abs(c["alpha_deg"]) < 1e-4)
    assert abs(c0_m6["cl"]) <= 0.015, f"Symmetric ONERA M6 CL(0)={c0_m6['cl']}"

    cl_a_lo, _ = _linear_slope(
        [math.radians(c["alpha_deg"]) for c in cases_lo],
        [float(c["cl"]) for c in cases_lo],
    )
    cl_a_hi, _ = _linear_slope(
        [math.radians(c["alpha_deg"]) for c in cases_hi],
        [float(c["cl"]) for c in cases_hi],
    )

    # Low-Mach swept AR=3.80 wing lift slope: Polhamus/Helmbold ≈ 3.45-3.65 /rad
    assert 3.10 <= cl_a_lo <= 3.90, f"ONERA M6 M=0.262 CL_alpha={cl_a_lo:.3f} out of [3.10, 3.90]"
    if naca_cl_alpha is not None:
        assert cl_a_lo < naca_cl_alpha, (
            f"Swept low-AR ONERA M6 CL_alpha ({cl_a_lo:.3f}) should be < unswept AR=6 ({naca_cl_alpha:.3f})"
        )

    # Direct VSPAERO evaluation at AGARD AR-138 alpha = 3.06 deg (subsonic low-Mach regime)
    c306 = next(c for c in cases_lo if abs(c["alpha_deg"] - 3.06) < 1e-3)
    cl_306 = float(c306["cl"])
    assert 0.160 <= cl_306 <= 0.215, f"ONERA M6 subsonic CL(3.06 deg)={cl_306:.4f} out of [0.160, 0.215]"

    # Prandtl-Glauert compressibility rise from M=0.262 (beta=0.965) to M=0.50 (beta=0.866)
    assert cl_a_hi > cl_a_lo * 1.03, (
        f"Missing Prandtl-Glauert compressibility rise: CL_alpha(0.50)={cl_a_hi:.3f} vs CL_alpha(0.262)={cl_a_lo:.3f}"
    )

    c6 = next(c for c in cases_lo if abs(c["alpha_deg"] - 6.12) < 1e-3)
    ar_m6 = (2.3926 ** 2) / 1.506
    # Use Trefftz-plane wake induced drag (CDiw) to avoid swept leading-edge suction discretization bias
    cdi_m6 = float(c6["cdi_wake"]) if c6.get("cdi_wake") else float(c6["cdi"])
    e_m6 = (c6["cl"] ** 2) / (math.pi * ar_m6 * max(1e-9, cdi_m6))
    assert 0.85 <= e_m6 <= 1.02, f"ONERA M6 Trefftz Oswald e(6.12 deg)={e_m6:.3f} out of [0.85, 1.02]"

    return {
        "benchmark": "onera_m6",
        "cl_alpha_m0262": round(cl_a_lo, 4),
        "cl_alpha_m050": round(cl_a_hi, 4),
        "pg_ratio": round(cl_a_hi / cl_a_lo, 4),
        "cl_306deg_subsonic": round(cl_306, 4),
        "oswald_e_6deg": round(e_m6, 4),
    }


def run_benchmark_tailless_flying_wing_6dof(base_url: str) -> dict[str, Any]:
    """Benchmark 3: Swept tailless flying wing with washout, Elevon, MassProp & 6-DOF stability."""
    # Span = 4.0 m, Area = 2.0 m², taper = 0.40 -> c_root = 0.7143 m, c_tip = 0.2857 m, MAC = 0.5306 m
    # Sweep LE = 28 deg, tip washout = -4.0 deg -> positive Cm0 for self-trim
    # Place CG at x = 0.530 m (ahead of swept aerodynamic center ~0.60 m -> positive static margin)
    code = """
import openvsp as vsp
import vspkit as vk
w = vk.add_wing(
    "FlyingWing",
    span=4.0,
    area=2.0,
    taper=0.40,
    sweep_le_deg=28.0,
    twist_tip_deg=-4.0,
    airfoil="0012",
)
vk.add_control_surface(
    w["geom_id"],
    "Elevon",
    u_start=0.55,
    u_end=0.92,
    chord_frac=0.22,
    mode="elevon",
)
vk.set_mass_props(
    w["geom_id"],
    mass_kg=25.0,
    cg=(0.530, 0.0, 0.0),
    inertia=(11.5, 2.6, 13.8, 0.0, 0.0, 0.0),
)
vsp.Update()
"""
    sha, b64, _ = _build_model_from_python(base_url, code)
    base_args = {"snapshot_sha256": sha, "snapshot_base64": b64}

    cm = _post_execute(
        base_url,
        "native_analysis",
        {
            **base_args,
            "options": {
                "analysis": "comp_mass",
                "mass": {"length_unit": "m", "mass_mode": "stored", "stored_mass_unit": "kg"},
            },
        },
        timeout_s=120,
    )
    mp = cm["data"]["mass_properties"]
    assert mp is not None and abs(mp["mass_kg"] - 25.0) <= 0.5, f"Unexpected mass_properties: {mp}"
    cg = mp["cg"]

    common_settings = {
        "GeomSet": -1,
        "ThinGeomSet": 0,
        "RefFlag": 0,
        "Sref": 2.0,
        "bref": 4.0,
        "cref": 0.5306,
        "Xcg": cg[0],
        "Ycg": cg[1],
        "Zcg": cg[2],
        "Vinf": 40.0,
        "Rho": 1.225,
        "MachStart": 0.12,
        "ReCref": 1.4e6,
        "WakeNumIter": 16,
        "FarDistToggle": 1,
        "FarDist": 20.0,
    }
    sw = _post_execute(
        base_url,
        "native_analysis",
        {
            **base_args,
            "options": {
                "analysis": "vspaero_sweep",
                "conditions": {"alpha_start_deg": 0.0, "alpha_end_deg": 6.0, "alpha_points": 4},
                "settings": common_settings,
            },
        },
        timeout_s=180,
    )
    st = _post_execute(
        base_url,
        "native_analysis",
        {
            **base_args,
            "options": {
                "analysis": "vspaero_stability",
                "stability_mode": "6dof",
                "conditions": {"alpha_start_deg": 3.0, "alpha_end_deg": 3.0, "alpha_points": 1},
                "settings": common_settings,
            },
        },
        timeout_s=240,
    )

    cases = sw["data"]["cases"]
    assert all(c.get("converged") for c in cases), f"Unconverged flying-wing sweep: {cases}"
    # Linear fit CMy vs CL gives zero-lift pitching moment CM0 (must be > 0 from sweep + washout)
    _, cm0_zero_lift = _linear_slope(
        [float(c["cl"]) for c in cases],
        [float(c["cmy"]) for c in cases],
    )
    assert cm0_zero_lift > 0.01, f"Swept washout flying wing CM0={cm0_zero_lift:.4f} should be > 0.01"

    stab_rows = st["data"]["stability"]
    assert len(stab_rows) == 1, f"Expected 1 stability row, got {len(stab_rows)}"
    derivs = stab_rows[0]["derivatives"]
    static_d = derivs["static"]
    damp_d = derivs["damping"]
    controls = derivs["control_surfaces"]

    assert static_d["CMm_alpha"] is not None and static_d["CMm_alpha"] < -0.05, (
        f"Tailless flying wing statically unstable: CMm_alpha={static_d['CMm_alpha']}"
    )
    sm = static_d.get("SM")
    if sm is None and static_d.get("CL_alpha"):
        sm = -static_d["CMm_alpha"] / static_d["CL_alpha"]
    assert sm is not None and 0.04 <= sm <= 0.35, f"Flying wing SM={sm} out of [0.04, 0.35]"
    assert damp_d["Cm_q"] is not None and damp_d["Cm_q"] < 0.0, f"Expected Cm_q < 0, got {damp_d['Cm_q']}"
    assert damp_d["Cl_p"] is not None and damp_d["Cl_p"] < 0.0, f"Expected Cl_p < 0, got {damp_d['Cl_p']}"

    elevon = next((c for c in controls if c.get("name") == "Elevon"), None)
    assert elevon is not None, f"Missing Elevon control surface in stability derivatives: {controls}"
    assert elevon["CMm_d"] is not None and abs(elevon["CMm_d"]) > 0.05, (
        f"Elevon pitch authority too small: {elevon}"
    )

    dynamics_summary: dict[str, Any] | None = None
    vv_required = os.environ.get("WEBVSP_NATIVE_VV_REQUIRED") == "1"
    try:
        from app.engineering.stability_dynamics import analyze_dynamics  # type: ignore[import-not-found]
    except ModuleNotFoundError as exc:
        if vv_required or exc.name not in ("app", "app.engineering", "app.engineering.stability_dynamics"):
            raise
        analyze_dynamics = None

    if analyze_dynamics is not None:
        c_mid = next((c for c in cases if abs(c["alpha_deg"] - 4.0) < 1.1), cases[-1])
        buildup = {
            "length_unit": "m",
            "mass": mp,
            "reference": {"sref": 2.0, "bref": 4.0, "cref": 0.5306, "xcg": cg[0]},
            "condition": {"rho": 1.225, "vinf": 40.0},
            "lift": c_mid["cl"],
            "drag": {"total": max(0.015, float(c_mid["cd"] or 0.02))},
            "pitching_moment": c_mid["cmy"],
            "stability": {"derivatives": derivs},
        }
        dyn = analyze_dynamics(buildup)
        # Note: a finless swept flying wing without winglets or yaw-damper SAS classically exhibits
        # Level 1 longitudinal/roll stability + weak/lightly-unstable bare-airframe Dutch Roll.
        assert dyn["status"] in ("pass", "fail"), f"4-DOF dynamics refused native flying-wing inputs: {dyn}"
        assert dyn["longitudinal"]["all_roots_stable"] is True, f"Longitudinal modes unstable: {dyn['longitudinal']}"
        assert dyn["longitudinal"]["short_period"]["mil_level"] == 1
        assert dyn["lateral_directional"]["roll"]["stable"] is True
        assert dyn["trim"]["control_surface"] == "Elevon", f"Expected Elevon trim, got {dyn['trim']}"
        assert dyn["trim"]["status"] == "pass", f"Elevon trim did not pass: {dyn['trim']}"
        assert dyn["trim"]["peak_abs_deflection_deg"] <= 15.0
        dynamics_summary = {
            "overall_mil_level": dyn["overall_mil_level"],
            "short_period_stable": dyn["longitudinal"]["short_period"]["stable"],
            "trim_control": dyn["trim"]["control_surface"],
            "trim_peak_deg": dyn["trim"]["peak_abs_deflection_deg"],
        }
    elif vv_required:
        raise RuntimeError("WEBVSP_NATIVE_VV_REQUIRED=1 requires 4-DOF dynamics verification")

    return {
        "benchmark": "tailless_flying_wing_6dof",
        "cm0_zero_lift": round(cm0_zero_lift, 4),
        "cm_alpha": round(float(static_d["CMm_alpha"]), 4),
        "static_margin": round(float(sm), 4),
        "cm_q": round(float(damp_d["Cm_q"]), 4),
        "cl_p": round(float(damp_d["Cl_p"]), 4),
        "elevon_cm_d": round(float(elevon["CMm_d"]), 4),
        "dynamics": dynamics_summary,
    }


def run_all(base_url: str | None = None) -> list[dict[str, Any]]:
    worker_url = (base_url or os.environ.get("WEBVSP_NATIVE_WORKER_URL") or DEFAULT_WORKER_URL).strip()
    r1 = run_benchmark_naca0012_ar6(worker_url)
    r2 = run_benchmark_onera_m6(worker_url, naca_cl_alpha=r1["cl_alpha_per_rad"])
    r3 = run_benchmark_tailless_flying_wing_6dof(worker_url)
    return [r1, r2, r3]


def main() -> int:
    results = run_all()
    print(json.dumps({"ok": True, "benchmarks": results}, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
