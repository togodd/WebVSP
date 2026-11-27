"""Isolated solver records: only a matching snapshot and complete grid are stored."""
from __future__ import annotations

import pytest

from app.agent3.isolated_jobs import sweep_record

INPUTS = {"snapshot_sha256": "a" * 64,
          "conditions": {"alpha_start_deg": -2, "alpha_end_deg": 4, "alpha_points": 3}}


def solver(cases, exit_code=0, digest="a" * 64, root="R1"):
    return {"snapshotSha256": digest, "solver": {"exitCode": exit_code}, "rootId": root,
            "cases": cases, "reference": {"sref": 1, "bref": 2, "cref": 3},
            "geometryInputs": {}, "sweepInputs": {}}


def row(alpha, residual):
    return {"alpha_deg": alpha, "beta_deg": 0.0, "mach": 0.1, "reynolds": 1e6,
            "cl": 0.1, "cd": 0.01, "ld": 10.0, "log10_max_residual": residual,
            "history_id": f"H{alpha}"}


def test_records_each_grid_point_and_marks_residuals_not_certification():
    record = sweep_record(solver([row(-2, -4.0), row(1, -1.2), row(4, -4.0)]), INPUTS)
    assert [case["alpha"] for case in record["cases"]] == [-2, 1, 4]
    assert [case["converged"] for case in record["cases"]] == [True, False, True]
    assert record["provenance"] == "isolated_browser_snapshot"
    assert record["convergence_threshold"] == -3.0


def test_preserves_native_pitch_moment_and_reference_center():
    cases = [{**row(alpha, -4), "cmy": -.02 * alpha} for alpha in (-2, 1, 4)]
    result = solver(cases)
    result["reference"].update(xcg=1.25, ycg=0, zcg=-.3)
    record = sweep_record(result, INPUTS)
    assert [case["cmy"] for case in record["cases"]] == [.04, -.02, -.08]
    assert record["reference"]["xcg"] == 1.25
    result["cases"][0]["cmy"] = float("nan")
    with pytest.raises(ValueError, match="pitching moment"):
        sweep_record(result, INPUTS)


@pytest.mark.parametrize("result", [
    solver([row(-2, -4.0), row(1, -4.0)]),                      # incomplete grid
    solver([row(-2, -4.0), row(9, -4.0), row(4, -4.0)]),        # wrong angles
    solver([row(-2, -4.0), row(1, -4.0), row(4, -4.0)], exit_code=127),
    solver([row(-2, -4.0), row(1, -4.0), row(4, -4.0)], digest="b" * 64),
    solver([row(-2, float("nan")), row(1, -4.0), row(4, -4.0)]),
])
def test_rejects_results_that_do_not_match_the_captured_run(result):
    with pytest.raises(ValueError):
        sweep_record(result, INPUTS)
