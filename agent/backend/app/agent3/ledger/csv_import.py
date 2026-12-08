"""Bounded external CSV curve ingestion with declared units and reference checks."""
from __future__ import annotations

import csv
from hashlib import sha256
from io import StringIO
from math import isclose, isfinite

from pint.errors import PintError

from app.engineering.units import convert

from .contracts import ExternalCurveInput

_MAX_ROWS = 2048


def _check_unit(unit: str) -> None:
    try:
        convert(1.0, unit, unit)
    except (PintError, ValueError) as error:
        raise ValueError(f"Invalid Pint unit for external CSV: {unit}") from error


def parse_external_csv(request: ExternalCurveInput, buildup: dict | None) -> dict:
    _check_unit(request.x_unit)
    _check_unit(request.y_unit)
    if buildup and buildup.get("reference") and request.sref is not None:
        if not isclose(request.sref, buildup["reference"]["sref"], rel_tol=1e-6, abs_tol=1e-8):
            raise ValueError("External CSV reference area differs from the active baseline buildup")
    if buildup and buildup.get("condition") and request.mach is not None:
        if not isclose(request.mach, buildup["condition"]["mach"], rel_tol=1e-3, abs_tol=1e-4):
            raise ValueError("External CSV Mach differs from the active baseline buildup")

    reader = csv.DictReader(StringIO(request.csv_text.strip()))
    fields = reader.fieldnames or []
    if request.x_column not in fields or request.y_column not in fields:
        raise ValueError(f"CSV must contain columns {request.x_column!r} and {request.y_column!r}")

    points = []
    for row in reader:
        if len(points) >= _MAX_ROWS:
            raise ValueError(f"External CSV exceeds {_MAX_ROWS} rows")
        try:
            x = float((row.get(request.x_column) or "").strip())
            y = float((row.get(request.y_column) or "").strip())
        except ValueError as error:
            raise ValueError("External CSV contains non-numeric values") from error
        if not (isfinite(x) and isfinite(y)):
            raise ValueError("External CSV contains non-finite values")
        points.append([x, y])

    if not points:
        raise ValueError("External CSV must contain at least one numeric row")

    digest = sha256(request.csv_text.encode("utf-8")).hexdigest()
    return {
        "name": request.name,
        "source": request.source,
        "x_column": request.x_column,
        "y_column": request.y_column,
        "x_unit": request.x_unit,
        "y_unit": request.y_unit,
        "sref": request.sref,
        "mach": request.mach,
        "row_count": len(points),
        "points": points,
        "sha256": digest,
    }
