"""NeuralFoil 2D viscous/compressible airfoil analysis and Kulfan CST conversion."""
from __future__ import annotations

from math import cos, isfinite, radians
import re
from typing import Any

import aerosandbox as asb
import numpy as np

from .builtin_priors import method_cards
from .fidelity import fidelity_card


def _build_airfoil(spec: dict[str, Any]) -> tuple[asb.Airfoil, str]:
    """Construct an AeroSandbox Airfoil from NACA name, coordinates, or kulfan_parameters."""
    kulfan = spec.get("kulfan_parameters")
    coords = spec.get("coordinates")
    name = spec.get("name") or spec.get("airfoil")
    if isinstance(kulfan, dict):
        upper = [float(v) for v in kulfan["upper_weights"]]
        lower = [float(v) for v in kulfan["lower_weights"]]
        te = float(kulfan.get("TE_thickness", kulfan.get("te_thickness", 0.0)))
        lew = float(kulfan.get("leading_edge_weight", 0.0))
        af = asb.KulfanAirfoil(
            name=str(name or "custom_kulfan"),
            lower_weights=np.asarray(lower, dtype=float),
            upper_weights=np.asarray(upper, dtype=float),
            leading_edge_weight=lew,
            TE_thickness=te,
        )
        return af, af.name
    if isinstance(coords, list) and len(coords) >= 10:
        arr = np.asarray([[float(p[0]), float(p[1])] for p in coords], dtype=float)
        if not np.all(np.isfinite(arr)):
            raise ValueError("Airfoil coordinates must be finite [x, z] pairs")
        af = asb.Airfoil(name=str(name or "custom_coords"), coordinates=arr)
        return af, af.name
    if isinstance(name, str) and name.strip():
        clean = name.strip()
        if clean.isdigit() and len(clean) in (4, 5):
            clean = f"naca{clean}"
        else:
            clean = re.sub(r"^naca[\s_-]+(\d{4,5})$", r"naca\1", clean, flags=re.IGNORECASE)
        af = asb.Airfoil(clean)
        if af.coordinates is None or len(af.coordinates) < 10:
            raise ValueError(f"AeroSandbox could not resolve airfoil geometry for {name!r}")
        return af, clean
    raise ValueError("Provide airfoil name (e.g. 'naca2412'), coordinates, or kulfan_parameters")


def analyze_airfoil_2d(request: dict[str, Any], buildup: dict[str, Any] | None = None) -> dict[str, Any]:
    """Run NeuralFoil (model_size='large') 2D polar + Kulfan CST fit + 3D wing coupling."""
    reynolds = float(request.get("reynolds", 1e6))
    mach = float(request.get("mach", 0.15))
    if not isfinite(reynolds) or reynolds <= 0:
        raise ValueError("reynolds must be positive and finite")
    if not isfinite(mach) or not 0.0 <= mach <= 0.95:
        raise ValueError("NeuralFoil 2D analysis requires 0 <= mach <= 0.95")

    alpha_min = float(request.get("alpha_min_deg", -6.0))
    alpha_max = float(request.get("alpha_max_deg", 18.0))
    alpha_points = int(request.get("alpha_points", 25))
    if alpha_min >= alpha_max or not 5 <= alpha_points <= 61:
        raise ValueError("alpha_min_deg < alpha_max_deg and 5 <= alpha_points <= 61 required")

    n_weights = int(request.get("n_weights_per_side", 6))
    if not 3 <= n_weights <= 12:
        raise ValueError("n_weights_per_side must be between 3 and 12")
    sweep_c4_deg = float(request.get("sweep_c4_deg", 0.0))
    model_size = str(request.get("model_size", "large"))

    af, label = _build_airfoil(request)
    # NeuralFoil requires 8 CST weights per side; convert non-8 KulfanAirfoil via coordinates cleanly
    af_nf = (
        af.to_airfoil()
        if isinstance(af, asb.KulfanAirfoil)
        and (len(af.upper_weights) != 8 or len(af.lower_weights) != 8)
        else af
    )
    alphas = np.linspace(alpha_min, alpha_max, alpha_points)
    aero = af_nf.get_aero_from_neuralfoil(
        alpha=alphas, Re=reynolds, mach=mach, model_size=model_size,
    )
    cl = np.asarray(aero["CL"], dtype=float)
    cd = np.asarray(aero["CD"], dtype=float)
    cm = np.asarray(aero["CM"], dtype=float)
    conf = np.asarray(aero["analysis_confidence"], dtype=float)

    # Zero-alpha properties via dedicated evaluation so alpha=0 is exact even if not in grid
    aero0 = af_nf.get_aero_from_neuralfoil(alpha=0.0, Re=reynolds, mach=mach, model_size=model_size)
    cl0 = float(np.asarray(aero0["CL"]).ravel()[0])
    cd0_2d = float(np.asarray(aero0["CD"]).ravel()[0])
    cm0 = float(np.asarray(aero0["CM"]).ravel()[0])
    m_crit0 = float(np.asarray(aero0["mach_crit"]).ravel()[0])
    m_dd0 = float(np.asarray(aero0["mach_dd"]).ravel()[0])

    idx_clmax = int(np.argmax(cl))
    cl_max = float(cl[idx_clmax])
    alpha_stall = float(alphas[idx_clmax])
    idx_cdmin = int(np.argmin(cd))
    cd_min = float(cd[idx_cdmin])
    cl_at_cdmin = float(cl[idx_cdmin])
    ld_arr = np.where(cd > 1e-6, cl / cd, 0.0)
    idx_ldmax = int(np.argmax(ld_arr))
    ld_max_2d = float(ld_arr[idx_ldmax])

    # Raymer Eq.12.15 3D wing CLmax estimate from 2D section CLmax and quarter-chord sweep
    cl_max_3d_est = 0.9 * cl_max * cos(radians(sweep_c4_deg))

    # Convert to Kulfan CST weights compatible with Step 4 vspkit.set_airfoil
    kf = af if isinstance(af, asb.KulfanAirfoil) else af.to_kulfan_airfoil(n_weights_per_side=n_weights)
    kp = kf.kulfan_parameters
    lem_val = round(float(np.asarray(kp["leading_edge_weight"]).ravel()[0]), 6)
    kulfan_out = {
        "upper_weights": [round(float(v), 6) for v in np.asarray(kp["upper_weights"]).ravel()],
        "lower_weights": [round(float(v), 6) for v in np.asarray(kp["lower_weights"]).ravel()],
        "TE_thickness": round(float(np.asarray(kp["TE_thickness"]).ravel()[0]), 6),
        "leading_edge_weight": lem_val,
    }

    warnings: list[str] = []
    if abs(lem_val) > 1e-4:
        warnings.append(
            f"Kulfan leading_edge_weight={lem_val:.5f} is non-zero; OpenVSP native XS_CST_AIRFOIL omits the "
            "leading-edge modification term (minor nose-radius shift when exported to 3D CST)."
        )
    min_conf = float(np.min(conf))
    mean_conf = float(np.mean(conf))
    if min_conf < 0.8:
        warnings.append(
            f"NeuralFoil analysis_confidence dropped to {min_conf:.3f} (<0.80) at extreme alpha/Re/Mach; "
            "verify near-stall/transonic points with XFoil or viscous CFD."
        )
    if reynolds < 1e4 or reynolds > 1e8:
        warnings.append(f"Reynolds number {reynolds:.2e} is outside NeuralFoil primary training range [1e4, 1e8].")
    cos_sw = max(0.35, cos(radians(sweep_c4_deg)))
    m_dd_3d = m_dd0 / (cos_sw ** 0.5)
    m_crit_3d = m_crit0 / (cos_sw ** 0.5)
    if mach >= m_dd_3d:
        warnings.append(
            f"Freestream Mach {mach:.3f} >= swept M_dd ({m_dd_3d:.3f}, 2D M_dd={m_dd0:.3f}, sweep={sweep_c4_deg:.1f} deg): "
            "transonic drag divergence active."
        )
    elif mach >= m_crit_3d:
        warnings.append(
            f"Freestream Mach {mach:.3f} >= swept M_crit ({m_crit_3d:.3f}, 2D M_crit={m_crit0:.3f}): local supersonic pockets expected."
        )

    # Optional 3D coupling check against current OpenVSP VSPAERO buildup
    coupling_3d: dict[str, Any] | None = None
    if isinstance(buildup, dict) and buildup.get("lift") is not None:
        cl_3d = float(buildup["lift"])
        m_3d = float((buildup.get("condition") or {}).get("mach") or mach)
        # Check max sectional cl from Step 4 VSPAERO_Load if available
        spanwise = buildup.get("spanwise") or []
        sec_cl_max = max(
            (float(s["cl_max"]) for s in spanwise if isinstance(s, dict) and isinstance(s.get("cl_max"), (int, float))),
            default=None,
        )
        stall_margin = cl_max_3d_est - cl_3d
        sec_stall_margin = (cl_max - sec_cl_max) if sec_cl_max is not None else None
        coupling_warnings = []
        if stall_margin < 0:
            coupling_warnings.append(f"3D VSPAERO CL={cl_3d:.3f} exceeds estimated 3D CLmax={cl_max_3d_est:.3f} (inviscid VLM does not model stall).")
        if sec_stall_margin is not None and sec_stall_margin < 0:
            coupling_warnings.append(f"Peak sectional cl={sec_cl_max:.3f} exceeds 2D NeuralFoil Clmax={cl_max:.3f}: local wing stall onset predicted.")
        if m_3d >= m_dd_3d:
            coupling_warnings.append(
                f"3D flight Mach={m_3d:.3f} >= swept wing M_dd={m_dd_3d:.3f} (2D={m_dd0:.3f}): inviscid VSPAERO underpredicts transonic wave drag."
            )
        coupling_3d = {
            "cl_3d": round(cl_3d, 5),
            "cl_max_3d_est": round(cl_max_3d_est, 5),
            "stall_margin_cl": round(stall_margin, 5),
            "peak_sectional_cl": round(sec_cl_max, 5) if sec_cl_max is not None else None,
            "sectional_stall_margin_cl": round(sec_stall_margin, 5) if sec_stall_margin is not None else None,
            "mach_3d": round(m_3d, 4),
            "mach_dd_3d": round(m_dd_3d, 4),
            "mach_dd_margin": round(m_dd_3d - m_3d, 4),
            "warnings": coupling_warnings,
        }
        warnings.extend(coupling_warnings)

    polar_rows = [
        {
            "alpha_deg": round(float(alphas[i]), 3),
            "cl": round(float(cl[i]), 5),
            "cd": round(float(cd[i]), 6),
            "cm": round(float(cm[i]), 5),
            "confidence": round(float(conf[i]), 4),
        }
        for i in range(len(alphas))
    ]
    return {
        "status": "pass",
        "method": f"NeuralFoil ({model_size}) + AeroSandbox Kulfan CST",
        "aerosandbox_version": asb.__version__,
        "airfoil": label,
        "condition": {"reynolds": reynolds, "mach": mach, "sweep_c4_deg": sweep_c4_deg},
        "summary": {
            "cl_max": round(cl_max, 5),
            "alpha_stall_deg": round(alpha_stall, 3),
            "cd_min": round(cd_min, 6),
            "cl_at_cd_min": round(cl_at_cdmin, 5),
            "cl0": round(cl0, 5),
            "cd0_2d": round(cd0_2d, 6),
            "cm0": round(cm0, 5),
            "ld_max_2d": round(ld_max_2d, 3),
            "mach_crit": round(m_crit0, 4),
            "mach_dd": round(m_dd0, 4),
            "sweep_c4_deg": round(sweep_c4_deg, 3),
            "mach_crit_3d": round(m_crit_3d, 4),
            "mach_dd_3d": round(m_dd_3d, 4),
            "cl_max_3d_est": round(cl_max_3d_est, 5),
            "confidence_min": round(min_conf, 4),
            "confidence_mean": round(mean_conf, 4),
        },
        "kulfan_parameters": kulfan_out,
        "polar": polar_rows,
        "coupling_3d": coupling_3d,
        "warnings": warnings,
        "priors": method_cards("prior.neuralfoil.2d_to_3d_clmax"),
        "fidelity": fidelity_card("airfoil_neuralfoil"),
    }
