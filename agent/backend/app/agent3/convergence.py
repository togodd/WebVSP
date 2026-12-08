"""Residual bands, with exploratory screening separate from verified convergence.

These are platform evidence gates, not a native solver accuracy guarantee.
Coarse finite results remain available for diagnosis and preliminary trends;
verified comparisons and coupled engineering require the standard gate.
"""
from __future__ import annotations

import math
from collections.abc import Iterable

CONCEPT_MAX_LOG10_RESIDUAL = -0.05
TIGHT_MAX_LOG10_RESIDUAL = -3.0
STANDARD_MAX_LOG10_RESIDUAL = -2.0

GRADE_TIGHT = "tight"
GRADE_STANDARD = "standard"
GRADE_COARSE = "coarse"
GRADE_DIVERGED = "diverged"
GRADE_UNKNOWN = "unknown"


def _numeric(value: object) -> bool:
    return type(value) in (int, float) and math.isfinite(value)


def convergence_grade(value: object) -> str:
    if not _numeric(value):
        return GRADE_UNKNOWN
    if value <= TIGHT_MAX_LOG10_RESIDUAL:
        return GRADE_TIGHT
    if value <= STANDARD_MAX_LOG10_RESIDUAL:
        return GRADE_STANDARD
    if value <= CONCEPT_MAX_LOG10_RESIDUAL:
        return GRADE_COARSE
    return GRADE_DIVERGED


def acceptable_convergence(value: object) -> bool:
    return _numeric(value) and value <= CONCEPT_MAX_LOG10_RESIDUAL


def standard_convergence(value: object) -> bool:
    """A coarse exploratory screen does not establish solver convergence."""
    return _numeric(value) and value <= STANDARD_MAX_LOG10_RESIDUAL


def convergence_summary(values: Iterable[object]) -> dict[str, object]:
    rows = list(values)
    numeric = [float(value) for value in rows if _numeric(value)]
    maximum = max(numeric) if numeric else None
    complete = bool(rows) and len(numeric) == len(rows)
    return {
        "count": len(rows),
        "max_log10_residual": maximum,
        "last_log10_residual": numeric[-1] if numeric else None,
        "grade": convergence_grade(maximum),
        "acceptable": complete and acceptable_convergence(maximum),
        "standard_converged": complete and standard_convergence(maximum),
        "all_below_minus_3": complete and maximum <= TIGHT_MAX_LOG10_RESIDUAL,
        "threshold": CONCEPT_MAX_LOG10_RESIDUAL,
        "standard_threshold": STANDARD_MAX_LOG10_RESIDUAL,
    }
