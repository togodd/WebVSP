import math

import pytest

from app.agent3.pitch_metrics import pitch_slope


def record(*, converged=True):
    return {
        "reference": {"sref": 10, "cref": 1.2, "xcg": 0, "ycg": 0, "zcg": 0},
        "cases": [{"alpha": alpha, "cmy": .01 - .02 * alpha if abs(alpha) <= 5 else 99,
                   "mach": .1, "beta": 0, "reynolds": 1e6, "converged": converged}
                  for alpha in (-12, -4, -2, 0, 2, 4, 12)],
    }


def test_fits_local_pitch_slope_and_reports_reference_even_at_origin():
    fit = pitch_slope(record(), snapshot_bound=True)
    assert fit["quality"] == "verified"
    assert fit["slope_per_deg"] == pytest.approx(-.02)
    assert fit["slope_per_rad"] == pytest.approx(-.02 * 180 / math.pi)
    assert fit["sample_count"] == 5
    assert fit["reference"]["xcg"] == 0


def test_insufficient_and_unconverged_moments_are_distinct():
    old = record()
    for row in old["cases"]:
        row["cmy"] = None
    assert pitch_slope(old, snapshot_bound=True)["status"] == "insufficient"
    assert pitch_slope(record(), snapshot_bound=False)["status"] == "insufficient"
    assert pitch_slope(record(converged=False), snapshot_bound=True)["quality"] == "sampled"


def test_fit_rejects_partial_local_moment_series():
    data = record()
    data["cases"][1]["cmy"] = None
    assert pitch_slope(data, snapshot_bound=True)["reason"] == "incomplete_moment_samples_in_fit_range"


def test_fit_rejects_mixed_flow():
    data = record()
    data["cases"][1]["mach"] = .2
    assert pitch_slope(data, snapshot_bound=True)["reason"] == "inconsistent_flow_conditions"


def test_a_smooth_subthreshold_sweep_is_reportable_not_unusable():
    from app.agent3.engineering_tools import _sweep_consistency

    coherent = [{"alpha": a, "cl": c, "cd": d} for a, c, d in
                [(-4, -0.135, 0.0139), (-2, -0.068, 0.0111), (0, 0.0, 0.0102),
                 (2, 0.068, 0.0111), (4, 0.135, 0.0139)]]
    ok, problems = _sweep_consistency(coherent)
    assert ok and problems == []


def test_a_sweep_with_negative_drag_is_unusable():
    from app.agent3.engineering_tools import _sweep_consistency

    broken = [{"alpha": a, "cl": c, "cd": d} for a, c, d in
              [(-2, -4.88, -8.53), (0, 0.0, 0.015), (2, -4.01, -8.84)]]
    ok, problems = _sweep_consistency(broken)
    assert not ok
    assert any("negative" in problem for problem in problems)
    assert any("rise with angle" in problem for problem in problems)
