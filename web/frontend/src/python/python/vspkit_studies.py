"""Bounded parameter studies and trim for the live console and frozen candidates."""
import math
from collections.abc import Mapping
from itertools import product

from vspkit_configuration import apply_var_preset, var_presets
from vspkit_core import vsp


def _parameter(parm):
    if not vsp.ValidParm(parm) or not vsp.GetParmActiveFlag(parm):
        raise ValueError("Select an active native parameter: " + str(parm))
    return (vsp.GetParmVal(parm), vsp.GetParmLowerLimit(parm), vsp.GetParmUpperLimit(parm))


def _write(values):
    for parm, value in values.items():
        vsp.SetParmVal(parm, value)
    vsp.Update()
    for parm, value in values.items():
        if not math.isclose(vsp.GetParmVal(parm), value, rel_tol=1e-8, abs_tol=1e-9):
            raise ValueError("Native parameter was changed by another driver: " + parm)


def _budget(limit):
    if type(limit) is not int or not 1 <= limit <= 40:
        raise ValueError("max_evaluations must be an integer from 1 to 40")


def study(variables, evaluate, *, presets=None, max_evaluations=16, restore=True):
    """Evaluate a Cartesian grid of native Parm values and saved preset variants.

    evaluate() returns a finite metric or a mapping of named finite metrics. AdvLink
    dependencies run through OpenVSP. The original configuration is restored by
    default. Each native child solver is also counted by the isolated run budget.
    """
    _budget(max_evaluations)
    presets = {} if presets is None else presets
    if not variables and not presets:
        raise ValueError("Specify parameter or preset axes")
    selected = {}
    groups = {row['id']: row for row in var_presets()} if presets else {}
    initial = {}
    axes = []
    for parm, values in variables.items():
        initial[parm], lower, upper = _parameter(parm)
        values = tuple(values)
        if not values or any(not math.isfinite(value) or not lower <= value <= upper for value in values):
            raise ValueError("Parameter axis is empty or outside native limits: " + parm)
        axes.append(values)
    for group, settings in presets.items():
        settings = tuple(settings)
        record = groups.get(group)
        if not record or not settings or set(settings) - {row['id'] for row in record['settings']}:
            raise ValueError("Unknown or empty preset axis: " + group)
        if set(initial) & set(record['parameters']):
            raise ValueError("Study axes cannot address the same parameter twice")
        selected[group] = settings
        initial.update((parm, _parameter(parm)[0]) for parm in record['parameters'])
        axes.append(settings)
    if math.prod(map(len, axes)) > max_evaluations:
        raise ValueError("Study grid exceeds max_evaluations")
    rows = []
    try:
        for sample in product(*axes):
            values = dict(zip(variables, sample[:len(variables)], strict=True))
            variants = dict(zip(selected, sample[len(variables):], strict=True))
            for group, setting in variants.items():
                apply_var_preset(group, setting)
            _write(values)
            metrics = evaluate()
            metrics = dict(metrics) if isinstance(metrics, Mapping) else {'value': metrics}
            if not metrics or any(not math.isfinite(value) for value in metrics.values()):
                raise ValueError("Study metrics must be finite")
            rows.append({'parameters': values, 'presets': variants, 'metrics': metrics})
    finally:
        if restore or len(rows) != math.prod(map(len, axes)):
            _write(initial)
    return {'samples': rows, 'evaluations': len(rows)}


def trim(variables, residuals, *, max_evaluations=16, tolerance=1e-4):
    """Solve bounded native Parm controls against a vector of signed residuals.

    variables maps Parm IDs to (lower, upper). residuals() may run any native
    analysis and should scale its targets to comparable units. An accepted trim
    remains applied. Failed or budget-exhausted trim restores the initial values.
    """
    from scipy.optimize import least_squares

    _budget(max_evaluations)
    if not 1 <= len(variables) <= 8 or not math.isfinite(tolerance) or tolerance <= 0:
        raise ValueError("Trim requires 1..8 controls and a positive tolerance")
    initial, lower, upper = {}, [], []
    for parm, (lo, hi) in variables.items():
        value, native_lo, native_hi = _parameter(parm)
        if not all(map(math.isfinite, (lo, hi, value))) or not native_lo <= lo <= value <= hi <= native_hi or lo >= hi:
            raise ValueError("Initial value and trim bounds must fit native limits: " + parm)
        initial[parm] = value
        lower.append(lo)
        upper.append(hi)
    evaluations = 0
    best = None

    class Complete(Exception):
        pass

    def evaluate(values):
        nonlocal evaluations, best
        if evaluations >= max_evaluations:
            raise ValueError("Trim exhausted max_evaluations before meeting tolerance")
        evaluations += 1
        candidate = dict(zip(initial, map(float, values), strict=False))
        _write(candidate)
        error = tuple(map(float, residuals()))
        if not error or not all(map(math.isfinite, error)):
            raise ValueError("Trim residuals must be a finite, nonempty vector")
        if max(map(abs, error)) <= tolerance:
            best = {'parameters': candidate, 'residuals': error, 'evaluations': evaluations}
            raise Complete
        return error

    try:
        least_squares(evaluate, list(initial.values()), bounds=(lower, upper), max_nfev=max_evaluations)
        raise ValueError("Trim did not meet the requested residual tolerance")
    except Complete:
        return best
    except Exception:
        _write(initial)
        raise
