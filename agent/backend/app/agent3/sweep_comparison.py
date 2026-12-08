"""Compare only solver evidence on explicitly common aerodynamic conditions."""
from __future__ import annotations

import math
from typing import Any

from app.agent3.design.common import _case, _finite, sweep_quality

_FLOW = ("mach", "beta", "reynolds")
_REFERENCE = ("sref", "bref", "cref", "xcg", "ycg", "zcg")
_FIELDS = ("cl", "cd", "ld", "cmy", "residual")

# Grid endpoints may differ; the actual cases establish the common flow.
_CASE_SETTINGS = {"AlphaStart", "AlphaEnd", "AlphaNpts", "BetaStart", "BetaEnd", "BetaNpts",
                  "MachStart", "MachEnd", "MachNpts", "ReCref", "ReCrefEnd", "ReCrefNpts"}
_REFERENCE_SETTINGS = dict(zip(_REFERENCE, ("Sref", "bref", "cref", "Xcg", "Ycg", "Zcg"), strict=False))
_REFERENCE_IDS = {"WingID", "RefGeomID"}


def matching_manual_reference(a, b):
    return all(type(settings.get("RefFlag")) in (int, float) and settings["RefFlag"] == 0
               for settings in (a, b))


def compare_sweeps(a: dict[str, Any], b: dict[str, Any], *, alpha: float | None,
                   lift_coefficient: float | None) -> tuple[dict[str, Any] | None, str]:
    """Return a point only if both records support a controlled comparison.

    Equal CL means equal required lift only under common q and common Sref;
    callers calculate the required coefficient at the submitted mission point.
    """
    if a["inputs"].get("solver_build") != b["inputs"].get("solver_build") or not a["inputs"].get("solver_build"):
        return None, "The solver builds do not match or were not recorded."
    refs = [record.get("reference") for record in (a, b)]
    if any(not isinstance(ref, dict) or any(_finite(ref.get(k)) is None for k in _REFERENCE) for ref in refs):
        return None, "Reference dimensions and moment centers were not fully recorded."
    reference = [{k: ref[k] for k in _REFERENCE} for ref in refs]
    if any(ref[k] <= 0 for ref in refs for k in _REFERENCE[:3]):
        return None, "Reference dimensions must be positive."
    differences = [_REFERENCE_SETTINGS[key] for key in _REFERENCE
                   if not math.isclose(reference[0][key], reference[1][key], rel_tol=1e-7, abs_tol=1e-8)]
    if differences:
        return None, "Reference dimensions or moment centers differ: " + ", ".join(differences) + "."
    settings = [record.get("sweep_inputs") for record in (a, b)]
    if any(not isinstance(item, dict) or not item for item in settings):
        return None, "Effective solver settings are missing."
    cross_workspace = any(record.get('source') == 'fltk_workspace_import' for record in (a, b))
    if cross_workspace:
        # Workspace files describe the actual solver switches in the setup,
        # while AnalysisMgr also returns UI/dispatch inputs. Match the native
        # geometry selectors here and the complete solver setup below.
        keys = ('GeomSet', 'ThinGeomSet', 'RefFlag')
        if any(any(key not in item for key in keys) or item['RefFlag'] != 0 for item in settings):
            return None, "Workspace comparisons require measured geometry sets and manual reference quantities."
        settings = [{key: item[key] for key in keys} for item in settings]
    left_settings, right_settings = settings
    ignored = _CASE_SETTINGS
    if matching_manual_reference(*settings):
        ignored = ignored | _REFERENCE_IDS
    ref_setting_keys = set(_REFERENCE_SETTINGS.values())
    missing = object()
    differences = []
    for key in sorted((left_settings.keys() | right_settings.keys()) - ignored):
        left_value = left_settings.get(key, missing)
        right_value = right_settings.get(key, missing)
        if key in ref_setting_keys and _finite(left_value) is not None and _finite(right_value) is not None:
            if not math.isclose(left_value, right_value, rel_tol=1e-7, abs_tol=1e-8):
                differences.append(key)
        elif left_value != right_value:
            differences.append(key)
    if differences:
        return None, "Effective solver settings differ: " + ", ".join(differences[:8]) + "."
    # setup text carries control-surface deflections and other solver switches that
    # are not in sweep_inputs. Different text may be a different physical experiment.
    setups = [((record.get("solver") or {}).get("setup")
               if isinstance(record.get("solver"), dict) else None) for record in (a, b)]
    if cross_workspace or any(item is not None for item in setups):
        if not all(isinstance(item, str) and item.strip() for item in setups):
            return None, "Solver setup was not recorded for both sweeps."
        if " ".join(setups[0].split()) != " ".join(setups[1].split()):
            return None, "The solver setup differs (including control deflection or solver switches); coefficients are not directly comparable."
    cases = [record.get("cases") for record in (a, b)]
    if not all(cases):
        return None, "Both sweeps need recorded aerodynamic cases."
    flow = [{key: _finite(rows[0].get(key)) for key in _FLOW} for rows in cases]
    if (any(value is None for row in flow for value in row.values()) or flow[0] != flow[1]
            or any(any(_finite(case.get(key)) != values[key] for key in _FLOW)
                   for rows, values in zip(cases, flow, strict=False) for case in rows)):
        return None, "The recorded Mach, Reynolds number or sideslip differs or is missing."
    quality = [sweep_quality([_case(row) for row in rows], snapshot_bound=True) for rows in cases]
    if any(item["grade"] == "unusable" for item in quality):
        return None, "At least one sweep failed physical screening."

    axis = "cl" if lift_coefficient is not None else "alpha"
    goal = lift_coefficient if lift_coefficient is not None else alpha
    grids: list[dict[float, dict]] = []
    for rows in cases:
        grid: dict[float, dict] = {}
        for row in rows:
            value = _finite(row.get(axis))
            cd = _finite(row.get("cd"))
            if (value is None or row.get("converged") is not True or cd is None or cd <= 0
                    or any(_finite(row.get(key)) is None for key in ("alpha", "cl", "ld"))):
                continue
            grid[value] = row
        grids.append(grid)
    if not all(grids):
        return None, "At least one sweep lacks a converged, finite aerodynamic sample."
    if goal is None:
        common = grids[0].keys() & grids[1].keys()
        if not common:
            return None, "No identical converged angle was sampled; specify an alpha within both grids."
        goal = min(common, key=lambda value: (abs(value), value))

    def sample(grid: dict[float, dict], rows: list[dict]) -> tuple[dict, list[float]] | None:
        if goal in grid:
            return grid[goal], [goal, goal]
        # Interpolate only between adjacent original samples, never over an
        # unconverged point or beyond either sweep's coverage.
        ordered = sorted({value for row in rows if (value := _finite(row.get(axis))) is not None})
        for lo, hi in zip(ordered, ordered[1:], strict=False):
            if lo < goal < hi and lo in grid and hi in grid:
                fraction = (goal - lo) / (hi - lo)
                result = {}
                for key in ("alpha", *_FIELDS):
                    x, y = _finite(grid[lo].get(key)), _finite(grid[hi].get(key))
                    result[key] = None if x is None or y is None else x + fraction * (y - x)
                result["ld"] = result["cl"] / result["cd"]
                return result, [lo, hi]
        return None

    samples = [sample(grid, rows) for grid, rows in zip(grids, cases, strict=False)]
    if any(point is None for point in samples):
        return None, f"Requested {axis} is not sampled or bracketed by adjacent converged points in both sweeps."
    (left, range_a), (right, range_b) = samples
    fields = {}
    for key in _FIELDS:
        before, after = _finite(left.get(key)), _finite(right.get(key))
        fields[key] = {"a": before, "b": after}
        if before is not None and after is not None:
            fields[key]["delta"] = round(after - before, 6)
    ld_a, ld_b = left["ld"], right["ld"]
    point = {"mode": "equal_alpha" if axis == "alpha" else "equal_lift_coefficient",
             "alpha": goal if axis == "alpha" else None, "required_cl": lift_coefficient,
             "alpha_by_candidate": [left["alpha"], right["alpha"]], "flow": flow[0], "reference": reference,
             "interpolation_range": {"axis": axis, "a": range_a, "b": range_b}, "quality": quality,
             "fields": fields, "ld_change": round(ld_b - ld_a, 4),
             "ld_change_percent": round((ld_b - ld_a) / abs(ld_a) * 100, 2) if abs(ld_a) >= 1 else None,
             "note": "Preliminary same-condition comparison; not a mission, trim or physical validation."}
    return point, point["note"]
