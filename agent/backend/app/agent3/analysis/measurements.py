"""Read native evidence metrics without assuming missing units or convergence."""
from math import isclose, isfinite

from app.agent3.convergence import (
    acceptable_convergence,
    convergence_grade,
    standard_convergence,
)

_REFERENCES = ("sref", "bref", "cref", "xcg", "ycg", "zcg")


def finite(value):
    return type(value) in (float, int) and isfinite(value)


def match(left, right):
    # VSPAERO .stab/.polar ASCII fields print 5-7 significant digits (e.g. -1.85e-5 vs -1.8457e-5).
    return finite(left) and finite(right) and isclose(left, right, rel_tol=1e-4, abs_tol=1e-6)


def scalar(value):
    return value[0] if isinstance(value, list) and len(value) == 1 else value


def result_fields(record, result_name):
    objects = (record.get("results") or {}).get("objects", [])
    rows = [entry for entry in objects if entry.get("name") == result_name]
    if len(rows) != 1:
        return {}
    return {item["name"]: scalar(item.get("value")) for item in rows[0].get("fields", [])}


_INERTIA_KEYS = ("Ixx", "Iyy", "Izz", "Ixy", "Ixz", "Iyz")
_STANDARD_STAB_SUFFIXES = frozenset({"Alpha", "Beta", "Mach", "Total", "U", "p", "q", "r"})


def _validated_inertia(raw):
    if not isinstance(raw, dict):
        return None
    if not all(finite(raw.get(k)) for k in _INERTIA_KEYS):
        return None
    return {k: float(raw[k]) for k in _INERTIA_KEYS}


def mass(record):
    data = record.get("data") or {}
    measured = data.get("mass_properties") or {}
    cg = measured.get("cg")
    units = data.get("length_unit")
    if (units not in {"m", "ft"} or not finite(measured.get("mass_kg")) or measured["mass_kg"] <= 0
            or not isinstance(cg, list) or len(cg) != 3 or not all(map(finite, cg))):
        return None
    inertia = _validated_inertia(measured.get("inertia_kg_length2"))
    components = []
    for item in (measured.get("components") or []):
        if not isinstance(item, dict):
            continue
        comp_cg = item.get("cg")
        if (isinstance(item.get("name"), str) and finite(item.get("mass_kg"))
                and isinstance(comp_cg, list) and len(comp_cg) == 3 and all(map(finite, comp_cg))
                and finite(item.get("volume"))):
            comp_inertia = _validated_inertia(item.get("inertia_kg_length2"))
            components.append({
                "name": item["name"],
                "geom_id": item.get("geom_id"),
                "mass_kg": float(item["mass_kg"]),
                "cg": [float(c) for c in comp_cg],
                "volume": float(item["volume"]),
                **({"inertia_kg_length2": comp_inertia} if comp_inertia else {}),
            })
    out = {
        "mass_kg": float(measured["mass_kg"]),
        "cg": [float(c) for c in cg],
        "length_unit": units,
        "inertia_unit": measured.get("inertia_unit") or (f"kg*{units}^2"),
        "inertia_kg_length2": inertia,
        "approximation": measured.get("approximation"),
        "wetted_area": (data.get("totals") or {}).get("wet_area"),
    }
    if finite(measured.get("total_volume")):
        out["total_volume"] = float(measured["total_volume"])
    if components:
        out["components"] = components
    return out


def sweep(record, alpha_deg, required_cl):
    data = record.get("data") or {}
    reference = data.get("reference") or {}
    if not all(finite(reference.get(key)) for key in _REFERENCES) or min(reference[key] for key in _REFERENCES[:3]) <= 0:
        raise ValueError("VSPAERO reference dimensions or moment center are missing")
    rows = data.get("cases") or []
    axis, goal = ("cl", required_cl) if required_cl is not None else ("alpha_deg", alpha_deg)
    if not finite(goal):
        raise ValueError("Specify one aerodynamic target, alpha_deg or required_cl")
    matches = [row for row in rows if match(row.get(axis), goal)]
    if len(matches) != 1:
        avail = [(row.get("alpha_deg"), round(float(row["cl"]), 4) if finite(row.get("cl")) else None) for row in rows[:16]]
        raise ValueError(
            f"Target {axis}={goal} is outside the uniquely sampled grid. "
            f"Use an exact solved point (alpha_deg, cl): {avail}."
        )
    case = matches[0]
    if case.get("invalid") or not acceptable_convergence(case.get("log10_max_residual")):
        converged = [
            row.get("alpha_deg") for row in rows
            if not row.get("invalid") and acceptable_convergence(row.get("log10_max_residual"))
        ]
        hint = f" Acceptable alpha_deg points in this sweep: {converged}." if converged else " Increase WakeNumIter or adjust panels."
        raise ValueError(
            f"The selected VSPAERO point (alpha_deg={case.get('alpha_deg')}, "
            f"log10_max_residual={case.get('log10_max_residual')}) diverged "
            f"(requires <= -0.05).{hint}"
        )
    if not all(finite(case.get(key)) for key in ("mach", "reynolds", "beta_deg", "alpha_deg", "cl")):
        raise ValueError("VSPAERO flow or lift is incomplete")
    inputs = data.get("sweepInputs") or {}
    if not inputs and isinstance(record.get("effective_inputs"), dict):
        inputs = record["effective_inputs"].get("sweep") or {}
    flow = {key: case[key] for key in ("mach", "reynolds", "beta_deg", "alpha_deg", "cl")}
    flow.update(vinf=inputs.get("Vinf"), rho=inputs.get("Rho"))
    return reference, case, flow


def static_margin(record, reference, flow, aft_cg):
    data = record.get("data") or {}
    points, histories = data.get("stability") or [], data.get("convergence") or []
    normalized = {
        "sref": "FC_Sref_", "bref": "FC_Bref_", "cref": "FC_Cref_", "xcg": "FC_Xcg_",
        "ycg": "FC_Ycg_", "zcg": "FC_Zcg_", "mach": "FC_Mach_", "alpha_deg": "FC_AoA_",
        "beta_deg": "FC_Beta_", "reynolds": "FC_ReCref_", "vinf": "FC_Vinf_", "rho": "FC_Rho_",
    }
    if not points or len(histories) < 7 * len(points):
        raise ValueError(
            f"Static margin requires a converged base case and six perturbations per alpha point "
            f"(got {len(histories)} histories for {len(points)} alpha points; "
            "run vspaero_stability with conditions={'alpha_start_deg': alpha, 'alpha_end_deg': alpha, 'alpha_points': 1})."
        )
    if len(points) == 1:
        selected_idx, selected = 0, points[0]
    else:
        target_alpha = flow.get("alpha_deg")
        match_pair = next(
            ((idx, p) for idx, p in enumerate(points) if match(scalar((p.get("fields") or {}).get("FC_AoA_")), target_alpha)),
            None,
        )
        if match_pair is None:
            alphas = [scalar((p.get("fields") or {}).get("FC_AoA_")) for p in points]
            raise ValueError(
                f"Stability receipt has alpha points {alphas}, none matching buildup alpha_deg={target_alpha}; "
                "run vspaero_stability with alpha_points=1 at the buildup alpha."
            )
        selected_idx, selected = match_pair
    per_point = len(histories) // len(points)
    point_histories = histories[selected_idx * per_point : (selected_idx + 1) * per_point]
    if any(not acceptable_convergence(row.get("max_log10_residual")) for row in point_histories):
        worst = max((row.get("max_log10_residual") for row in point_histories if finite(row.get("max_log10_residual"))), default=None)
        raise ValueError(
            f"Static margin point alpha_deg={flow.get('alpha_deg')} diverged "
            f"(worst log10_residual={worst}; run vspaero_stability with alpha_points=1 and higher WakeNumIter)."
        )
    fields = selected.get("fields") or {}
    effective = (record.get("effective_inputs") or {}).get("sweep") or {}
    observed = {key: scalar(fields.get(native)) for key, native in normalized.items()}
    for key, name in {"reynolds": "ReCref", "vinf": "Vinf", "rho": "Rho"}.items():
        if observed[key] is None:
            observed[key] = effective.get(name)
    if aft_cg is None:
        raise ValueError("Supply native mass and loading cases before binding stability")
    expected = {**reference, **{key: flow[key] for key in normalized.keys() & flow.keys()},
                **dict(zip(("xcg", "ycg", "zcg"), aft_cg, strict=False))}
    diffs = [
        f"{key} (stability={observed[key]!r} vs expected={expected[key]!r})"
        for key in normalized
        if not match(observed[key], expected[key])
    ]
    if diffs:
        raise ValueError(
            "Stability flow, reference area or aft loaded moment center differs: "
            f"{'; '.join(diffs)}. Re-run vsp_analyze(options={{'analysis':'vspaero_stability', 'settings':{{'Xcg':{expected['xcg']}, 'Ycg':{expected['ycg']}, 'Zcg':{expected['zcg']}}}}}) "
            "at the matched alpha/flow."
        )
    margin = scalar(fields.get("SM"))
    neutral = scalar(fields.get("X_np"))
    if not finite(margin) or not match(neutral, observed["xcg"] + margin * observed["cref"]):
        raise ValueError("Native neutral point and static margin disagree")
    stab_worst = max((row.get("max_log10_residual") for row in point_histories if finite(row.get("max_log10_residual"))), default=None)
    std_conv = bool(all(standard_convergence(row.get("max_log10_residual")) for row in point_histories))
    stability_class = (
        "statically_stable" if margin > 1e-4 else ("statically_unstable" if margin < -1e-4 else "neutrally_stable")
    )
    return {
        "status": "pass" if std_conv else "exploratory",
        "solver_converged": std_conv,
        "static_stability": stability_class,
        "neutral_point": neutral,
        "static_margin_at_aft_cg": margin,
        "convergence_grade": convergence_grade(stab_worst),
        "standard_converged": std_conv,
        "reference": observed,
        "finite_difference_cases": len(point_histories),
        "derivatives": _stability_derivatives(selected, fields),
    }


def _stability_derivatives(selected, fields):
    if isinstance(selected.get("derivatives"), dict):
        return selected["derivatives"]
    def _opt(key):
        val = scalar(fields.get(key))
        return float(val) if finite(val) else None
    static_d = {
        "CL_alpha": _opt("CL_Alpha"), "CD_alpha": _opt("CD_Alpha"),
        "CMm_alpha": _opt("CMm_Alpha") if _opt("CMm_Alpha") is not None else _opt("CMy_Alpha"),
        "CMy_alpha": _opt("CMy_Alpha") if _opt("CMy_Alpha") is not None else _opt("CMm_Alpha"),
        "CS_beta": _opt("CS_Beta"), "Cl_beta": _opt("CMl_Beta"), "Cn_beta": _opt("CMn_Beta"),
        "CL_mach": _opt("CL_Mach"), "CD_mach": _opt("CD_Mach"), "CMm_mach": _opt("CMm_Mach"),
        "X_np": _opt("X_np"), "SM": _opt("SM"),
    }
    damping_d = {
        "Cl_p": _opt("CMl_p"), "Cm_q": _opt("CMm_q") if _opt("CMm_q") is not None else _opt("CMy_q"),
        "Cn_r": _opt("CMn_r"), "Cl_r": _opt("CMl_r"), "Cn_p": _opt("CMn_p"),
        "CL_q": _opt("CL_q"), "CD_q": _opt("CD_q"), "CS_p": _opt("CS_p"), "CS_r": _opt("CS_r"),
    }
    controls = []
    for idx, k in enumerate(sorted(k for k in fields if k.startswith("CL_") and k[3:] not in _STANDARD_STAB_SUFFIXES)):
        g = k[3:]
        controls.append({
            "index": idx, "id": None, "name": g,
            "CL_d": _opt(f"CL_{g}"), "CD_d": _opt(f"CD_{g}"), "CS_d": _opt(f"CS_{g}"),
            "CMm_d": _opt(f"CMm_{g}") if _opt(f"CMm_{g}") is not None else _opt(f"CMy_{g}"),
            "CMl_d": _opt(f"CMl_{g}"), "CMn_d": _opt(f"CMn_{g}"),
        })
    return {"static": static_d, "damping": damping_d, "control_surfaces": controls}
