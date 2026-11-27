"""Local linear fit of frozen VSPAERO pitch-moment samples."""
from __future__ import annotations

import math
from typing import Any


def pitch_slope(record: dict[str, Any], *, snapshot_bound: bool) -> dict[str, Any]:
    def number(value: Any) -> bool:
        return type(value) in (int, float) and math.isfinite(value)

    reference = record.get("reference")
    keys = ("sref", "cref", "xcg", "ycg", "zcg")
    if not snapshot_bound or not isinstance(reference, dict) or any(not number(reference.get(key)) for key in keys) or min(reference["sref"], reference["cref"]) <= 0:
        return {"status": "insufficient", "reason": "missing_verified_moment_reference"}

    points = [row for row in record["cases"] if isinstance(row, dict) and number(row.get("alpha"))]
    # Fit the complete small-angle neighborhood, never silently discard missing
    # moments and present the remaining subset as a complete local fit.
    local = sorted((row for row in points if abs(row["alpha"]) <= 5), key=lambda row: row["alpha"])
    if any(not number(row.get("cmy")) for row in local):
        return {"status": "insufficient", "reason": "incomplete_moment_samples_in_fit_range"}
    if len(local) < 3 or len({row["alpha"] for row in local}) != len(local) or not (local[0]["alpha"] < 0 < local[-1]["alpha"]):
        return {"status": "insufficient", "reason": "need_three_distinct_moment_samples_bracketing_zero_within_5_deg"}
    flow_keys = ("mach", "beta", "reynolds")
    if any(not number(row.get(key)) or row[key] != local[0].get(key) for row in local for key in flow_keys):
        return {"status": "insufficient", "reason": "inconsistent_flow_conditions"}
    count = len(local)
    mean_alpha = sum(row["alpha"] for row in local) / count
    mean_cm = sum(row["cmy"] for row in local) / count
    variance = sum((row["alpha"] - mean_alpha) ** 2 for row in local)
    slope = sum((row["alpha"] - mean_alpha) * (row["cmy"] - mean_cm) for row in local) / variance
    cm_variance = sum((row["cmy"] - mean_cm) ** 2 for row in local)
    fit_error = sum((row["cmy"] - mean_cm - slope * (row["alpha"] - mean_alpha)) ** 2 for row in local)
    r_squared = max(0.0, 1.0 - fit_error / cm_variance) if cm_variance else None
    converged_count = sum(row.get("converged") is True for row in local)
    # Fit quality and residual screening are independent of snapshot provenance.
    return {"status": "available", "coefficient": "CMytot", "slope_per_deg": slope,
            "slope_per_rad": math.degrees(slope), "alpha_range_deg": [local[0]["alpha"], local[-1]["alpha"]],
            "sample_count": count, "converged_count": converged_count, "r_squared": r_squared,
            "quality": "verified" if converged_count == count and r_squared is not None and r_squared >= .95 else "sampled",
            "reference": {key: reference[key] for key in keys},
            "interpretation_scope": "Slope about the recorded moment center; whether that center is the actual center of gravity is not established. Report the trend without declaring this aircraft statically stable or unstable unless CG and solution quality are verified.",
            "flow": {key: local[0][key] for key in flow_keys}}
