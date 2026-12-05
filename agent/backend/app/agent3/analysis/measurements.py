"""Read native evidence metrics without assuming missing units or convergence."""
from math import isclose, isfinite

from app.agent3.convergence import standard_convergence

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


def mass(record):
    data = record.get("data") or {}
    measured = data.get("mass_properties") or {}
    cg = measured.get("cg")
    units = data.get("length_unit")
    if (units not in {"m", "ft"} or not finite(measured.get("mass_kg")) or measured["mass_kg"] <= 0
            or not isinstance(cg, list) or len(cg) != 3 or not all(map(finite, cg))):
        return None
    return {"mass_kg": measured["mass_kg"], "cg": cg, "length_unit": units,
            "inertia_kg_length2": measured.get("inertia_kg_length2"),
            "approximation": measured.get("approximation"),
            "wetted_area": (data.get("totals") or {}).get("wet_area")}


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
        raise ValueError(f"Target {axis} is outside the uniquely sampled grid. Use an exact solved point.")
    case = matches[0]
    if case.get("invalid") or not standard_convergence(case.get("log10_max_residual")):
        raise ValueError("The selected VSPAERO point lacks a converged native residual")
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
    if (not points or len(histories) < 7 * len(points) or
            any(not standard_convergence(row.get("max_log10_residual")) for row in histories)):
        raise ValueError(
            "Static margin requires a converged base case and six perturbations per alpha point "
            "(run vspaero_stability with conditions={'alpha_start_deg': alpha, 'alpha_end_deg': alpha, 'alpha_points': 1})."
        )
    if len(points) == 1:
        selected = points[0]
    else:
        target_alpha = flow.get("alpha_deg")
        selected = next(
            (p for p in points if match(scalar((p.get("fields") or {}).get("FC_AoA_")), target_alpha)),
            None,
        )
        if selected is None:
            alphas = [scalar((p.get("fields") or {}).get("FC_AoA_")) for p in points]
            raise ValueError(
                f"Stability receipt has alpha points {alphas}, none matching buildup alpha_deg={target_alpha}; "
                "run vspaero_stability with alpha_points=1 at the buildup alpha."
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
                **dict(zip(("xcg", "ycg", "zcg"), aft_cg))}
    diffs = [
        f"{key} (stability={observed[key]!r} vs expected={expected[key]!r})"
        for key in normalized
        if not match(observed[key], expected[key])
    ]
    if diffs:
        raise ValueError(
            "Stability flow, reference area or aft loaded moment center differs: "
            f"{'; '.join(diffs)}. Re-run vsp_analyze(analysis='vspaero_stability') with the expected "
            f"settings (Xcg={expected['xcg']}, Ycg={expected['ycg']}, Zcg={expected['zcg']})."
        )
    margin = scalar(fields.get("SM"))
    neutral = scalar(fields.get("X_np"))
    if not finite(margin) or not match(neutral, observed["xcg"] + margin * observed["cref"]):
        raise ValueError("Native neutral point and static margin disagree")
    return {"status": "pass", "neutral_point": neutral, "static_margin_at_aft_cg": margin,
            "reference": observed, "finite_difference_cases": len(histories)}
