"""Regression cases from restoring the receipt summary with three instruction sets."""

import math

import pytest

from app.agent3.convergence import convergence_summary
from app.agent3.design.analysis_summary import _convergence


@pytest.mark.parametrize('bad', [None, True, False, '-4', {}, [], math.nan, math.inf, -math.inf])
def test_missing_sample_keeps_diagnostics_but_invalidates_the_whole_history(bad):
    rows = [{'max_log10_residual': x} for x in (-3, bad, -4)]
    assert _convergence(rows) == {
        'count': 3, 'max_log10_residual': -3, 'last_log10_residual': -4, 'grade': 'tight',
        'acceptable': False, 'standard_converged': False, 'all_below_minus_3': False,
        'threshold': -0.05, 'standard_threshold': -2,
    }


@pytest.mark.parametrize(('values', 'worst', 'last', 'grade', 'gates'), [
    ([], None, None, 'unknown', (False, False, False)),
    ([-4, None], -4, -4, 'tight', (False, False, False)),
    ([None], None, None, 'unknown', (False, False, False)),
    ([-3, -4, -4], -3, -4, 'tight', (True, True, True)),
    ([-4, -2, -3], -2, -3, 'standard', (True, True, False)),
    ([-3, -1.99999], -1.99999, -1.99999, 'coarse', (True, False, False)),
    ([-0.05, -3], -0.05, -3, 'coarse', (True, False, False)),
    ([-0.04999, -3], -0.04999, -3, 'diverged', (False, False, False)),
    pytest.param([-4, -2.5, -3, -3.5] * 2500, -2.5, -3.5, 'standard', (True, True, False), id='10k'),
])
def test_worst_sample_controls_nested_gates_on_one_pass_input(values, worst, last, grade, gates):
    actual = convergence_summary(iter(values))
    assert actual == {
        'count': len(values), 'max_log10_residual': worst, 'last_log10_residual': last, 'grade': grade,
        'acceptable': gates[0], 'standard_converged': gates[1], 'all_below_minus_3': gates[2],
        'threshold': -0.05, 'standard_threshold': -2,
    }
    assert all(type(actual[key]) is bool for key in ('acceptable', 'standard_converged', 'all_below_minus_3'))
