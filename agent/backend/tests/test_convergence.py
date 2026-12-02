from app.agent3.convergence import (
    CONCEPT_MAX_LOG10_RESIDUAL,
    acceptable_convergence,
    convergence_grade,
    convergence_summary,
    standard_convergence,
)


def test_convergence_bands_accept_coarse_but_finite_concept_evidence():
    assert convergence_grade(-4) == "tight"
    assert convergence_grade(-2) == "standard"
    assert convergence_grade(-1.2) == "coarse"
    assert convergence_grade(-0.9) == "coarse"
    assert convergence_grade(-0.0537) == "coarse"
    assert convergence_grade(0.0) == "diverged"
    assert convergence_grade(None) == "unknown"
    assert acceptable_convergence(CONCEPT_MAX_LOG10_RESIDUAL) is True
    assert acceptable_convergence(0.0) is False


def test_summary_preserves_count_last_and_grade():
    summary = convergence_summary([-4.0, -1.2, None])
    assert summary["count"] == 3
    assert summary["max_log10_residual"] == -1.2
    assert summary["last_log10_residual"] == -1.2
    assert summary["grade"] == "coarse"
    assert summary["acceptable"] is False
    assert summary["standard_converged"] is False
    assert summary["all_below_minus_3"] is False


def test_verified_gate_requires_complete_finite_native_histories():
    for value in (None, True, float('inf'), float('-inf'), float('nan'), -1.2):
        assert standard_convergence(value) is False
    assert standard_convergence(-2.) is True
    for values in ([], [-4., None], [-4., float('nan')]):
        summary = convergence_summary(values)
        assert summary['acceptable'] is False
        assert summary['standard_converged'] is False
        assert summary['all_below_minus_3'] is False
    assert convergence_summary([-2., -4.])['standard_converged'] is True
