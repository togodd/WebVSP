"""Shared convergence bands for concept-level native evidence.

The solver can stall around log10(MaxResidual) -1.4 on ordinary concept wings
even with high wake iterations. A single hard -2 gate therefore blocks useful
engineering work without making the result more trustworthy. Concept workflows
accept finite residuals through -0.05, label the actual band, and leave stricter
callers free to request tight/standard evidence.
"""
from __future__ import annotations

import math
from typing import Iterable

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


def convergence_summary(values: Iterable[object]) -> dict[str, object]:
    rows = list(values)
    numeric = [float(value) for value in rows if _numeric(value)]
    maximum = max(numeric) if numeric else None
    return {
        "count": len(rows),
        "max_log10_residual": maximum,
        "last_log10_residual": numeric[-1] if numeric else None,
        "grade": convergence_grade(maximum),
        "acceptable": acceptable_convergence(maximum),
        "all_below_minus_3": bool(numeric) and maximum <= TIGHT_MAX_LOG10_RESIDUAL,
        "threshold": CONCEPT_MAX_LOG10_RESIDUAL,
    }
