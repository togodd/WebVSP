"""Airfoil coordinate validation, shape naming, and native profile inspection."""
from __future__ import annotations

import math

from vspkit_core import _api, _batch_active, vsp

_AIRFOIL_PARAMETER_NAMES = {
    'ThickChord', 'Camber', 'CamberLoc', 'CamberInputFlag', 'IdealCl', 'Series',
    'A', 'TC', 'NoAlpha', 'Smoothing', 'Invert', 'Upper', 'Lower',
    'TE_Close_Type', 'TE_Close_Thick_Chord', 'ContLERad',
}


def _collapse_consecutive_duplicates(points, eps=1e-10):
    deduped = []
    for x, z in points:
        if deduped and abs(x - deduped[-1][0]) <= eps and abs(z - deduped[-1][1]) <= eps:
            continue
        deduped.append((x, z))
    return deduped


def _normalized_airfoil_sides(upper, lower):
    """Validate ordered, closed normalized airfoil sides and return native vec3d rows."""
    def normalize(side, name):
        raw = [(float(x), float(z)) for x, z in side]
        if any(not math.isfinite(x) or not math.isfinite(z) for x, z in raw):
            raise ValueError('Airfoil coordinates must be finite')
        rows = _collapse_consecutive_duplicates(raw)
        if not 3 <= len(rows) <= 2048:
            raise ValueError(f'Airfoil {name} surface needs 3..2048 coordinate pairs (got {len(rows):d})')
        if any(x < -1e-7 or x > 1 + 1e-7 for x, _ in rows):
            bad_x = next(x for x, _ in rows if x < -1e-7 or x > 1 + 1e-7)
            raise ValueError(f'Airfoil x coordinates must lie in 0..1 (found x={bad_x:.6g})')
        if any(abs(z) > 2 for _, z in rows):
            bad_z = next(z for _, z in rows if abs(z) > 2)
            raise ValueError(f'Airfoil ordinates are implausibly large for a normalized contour (found y={bad_z:.6g})')
        rows = [(min(1.0, max(0.0, x)), z) for x, z in rows]
        endpoint_tolerance = 1e-3
        if abs(rows[0][0]) > endpoint_tolerance or abs(rows[-1][0] - 1) > endpoint_tolerance:
            raise ValueError(
                f'Airfoil {name} surface must run from leading edge (x=0) to trailing edge (x=1); '
                f'got x_start={rows[0][0]:.6g}, x_end={rows[-1][0]:.6g}'
            )
        rows[0] = (0.0, rows[0][1])
        rows[-1] = (1.0, rows[-1][1])
        for index, (left, right) in enumerate(zip(rows, rows[1:], strict=False)):
            if left[0] >= right[0] - 1e-9:
                raise ValueError(
                    f'Airfoil {name} x coordinates must increase strictly from LE to TE '
                    f'(index {index:d}->{index + 1:d}: x={left[0]:.6g} -> {right[0]:.6g})'
                )
        return rows

    upper = normalize(upper, 'upper')
    lower = normalize(lower, 'lower')
    tolerance = 1e-3
    te_gap = abs(upper[-1][1] - lower[-1][1])
    if te_gap > tolerance:
        raise ValueError(
            'Airfoil upper/lower trailing edges do not form a closed contour '
            f'(y_upper={upper[-1][1]:.6g}, y_lower={lower[-1][1]:.6g}, gap={te_gap:.6g})'
        )
    le_gap = abs(upper[0][1] - lower[0][1])
    if le_gap > tolerance:
        raise ValueError(
            'Airfoil upper/lower leading edges do not share one point '
            f'(y_upper={upper[0][1]:.6g}, y_lower={lower[0][1]:.6g}, gap={le_gap:.6g})'
        )
    return (
        [vsp.vec3d(float(x), float(z), 0.0) for x, z in upper],
        [vsp.vec3d(float(x), float(z), 0.0) for x, z in lower],
    )


def _shape_name(shape):
    for name in (
        'XS_POINT', 'XS_CIRCLE', 'XS_ELLIPSE', 'XS_SUPER_ELLIPSE',
        'XS_ROUNDED_RECTANGLE', 'XS_FILE_AIRFOIL', 'XS_FOUR_SERIES',
        'XS_SIX_SERIES', 'XS_BICONVEX', 'XS_WEDGE', 'XS_CST_AIRFOIL',
        'XS_FIVE_DIGIT', 'XS_FIVE_DIGIT_MOD', 'XS_ONE_SIX_SERIES',
        'XS_FOUR_DIGIT_MOD', 'XS_VKT_AIRFOIL', 'XS_AC25_773',
    ):
        if getattr(vsp, name, None) == shape:
            return name.removeprefix('XS_').lower()
    return 'unknown'


def _xyz_rows(values):
    rows = []
    for value in values or []:
        try:
            if hasattr(value, 'x') and hasattr(value, 'y') and hasattr(value, 'z'):
                rows.append([
                    float(value.x() if callable(value.x) else value.x),
                    float(value.y() if callable(value.y) else value.y),
                    float(value.z() if callable(value.z) else value.z),
                ])
            else:
                rows.append([float(value[0]), float(value[1]), float(value[2])])
        except (IndexError, KeyError, TypeError, ValueError) as error:
            raise ValueError('Native airfoil coordinates were not three-dimensional numeric values') from error
    return rows


class AirfoilCoordinates(list):
    """A closed contour sequence that also exposes named upper/lower sides."""
    def __init__(self, upper, lower):
        self._sides = {'upper': list(upper), 'lower': list(lower)}
        contour = list(upper)
        contour.extend(reversed(lower[1:]))
        super().__init__(contour)

    def __getitem__(self, key):
        if isinstance(key, str):
            return self._sides[key]
        return super().__getitem__(key)

    def get(self, key, default=None):
        return self._sides.get(key, default)

    def keys(self):
        return self._sides.keys()

    def items(self):
        return self._sides.items()

    def values(self):
        return self._sides.values()


def _bounded_coordinates(points, limit=17):
    if len(points) <= limit:
        return points
    if limit < 3:
        return points[:limit]
    sample = {0, len(points) - 1, (len(points) - 1) // 2}
    for index in range(1, limit - len(sample)):
        sample.add(round(index * (len(points) - 1) / (limit - 1)))
    return [points[index] for index in sorted(sample)]


def _airfoil_station_indices(station, count):
    """Normalize read-only station selection without inventing an airfoil."""
    if station is None:
        return list(range(count))
    if isinstance(station, str):
        selector = station.strip().lower()
        if selector == 'all':
            return list(range(count))
        if selector in ('root', 'inboard'):
            return [0]
        if selector in ('tip', 'outboard'):
            return [count - 1]
        raise ValueError("airfoil station name must be all, root/inboard, or tip/outboard")
    if isinstance(station, float):
        return list(range(count))
    if type(station) is int:
        indices = list(range(count)) if count <= 2 else [station]
    else:
        try:
            indices = list(station)
        except TypeError as error:
            raise ValueError('airfoil station must be all, one integer, or integer indices') from error
    if any(type(index) is not int for index in indices):
        raise ValueError('airfoil station must contain integer indices')
    if any(index < 0 or index >= count for index in indices):
        raise ValueError(f'airfoil station must be in 0..{count - 1:d}')
    return indices


def _selected_airfoil_stations(stations, count):
    """Normalize write selectors, accepting one complete one-based index set."""
    if stations is None or (isinstance(stations, str) and stations.strip().lower() == 'all'):
        return list(range(count))
    if type(stations) is int:
        selected = [stations]
    else:
        try:
            selected = list(stations)
        except TypeError as error:
            raise ValueError("stations must be 'all', one integer, or integer indices") from error
    if any(type(index) is not int for index in selected):
        raise ValueError('stations must contain integer native station indices')
    if selected and set(range(1, count + 1)).issubset(set(selected)):
        return list(range(count))
    if selected == [count]:
        return [count - 1]
    if any(index < 0 or index >= count for index in selected):
        bad = next(index for index in selected if index < 0 or index >= count)
        raise ValueError(f'airfoil station {bad} outside 0..{count - 1}')
    return list(dict.fromkeys(selected))


def airfoil_profile(geom_id, station=None, include_points=False):
    """Read native section shape and profile parameters without guessing API type."""
    from vspkit_core import _unwrap_geom_id
    geom_id = _unwrap_geom_id(geom_id)
    geoms = set(_api('FindGeoms')())
    if geom_id not in geoms:
        raise ValueError('airfoil_profile needs a geom_id from model_summary/FindGeoms, not an XSecSurf or parameter ID')
    if not _api('GetNumXSecSurfs')(geom_id):
        return {'geom_id': geom_id, 'station_count': 0, 'stations': []}
    surface = _api('GetXSecSurf')(geom_id, 0)
    count = _api('GetNumXSec')(surface)
    indices = _airfoil_station_indices(station, count)
    rows = []
    for index in indices:
        section = _api('GetXSec')(surface, index)
        shape = int(_api('GetXSecShape')(section))
        parameters = {}
        parm_ids = list(_api('GetXSecParmIDs')(section))
        if _batch_active() and hasattr(vsp, '_batch_execute') and parm_ids:
            names = vsp._batch_execute([{'op': 'live_parm_name', 'parm_id': p} for p in parm_ids])
            matched = [(n, p) for n, p in zip(names, parm_ids, strict=False) if n in _AIRFOIL_PARAMETER_NAMES]
            if matched:
                vals = vsp._batch_execute([{'op': 'live_parm_value_by_id', 'parm_id': p} for _, p in matched])
                for (n, _), val in zip(matched, vals, strict=False):
                    parameters[n] = val
        else:
            for parm in parm_ids:
                name = _api('GetParmName')(parm)
                if name in _AIRFOIL_PARAMETER_NAMES:
                    try:
                        parameters[name] = _api('GetParmVal')(parm)
                    except Exception:
                        pass
        row = {'station': index, 'xsec_id': section, 'shape': shape,
               'shape_name': _shape_name(shape), 'parameters': parameters}
        if shape == getattr(vsp, 'XS_FILE_AIRFOIL', None):
            upper = _xyz_rows(_api('GetAirfoilUpperPnts')(section))
            lower = _xyz_rows(_api('GetAirfoilLowerPnts')(section))
            row['coordinate_counts'] = {'upper': len(upper), 'lower': len(lower)}
            if include_points:
                sampled_upper = _bounded_coordinates(upper)
                sampled_lower = _bounded_coordinates(lower)
                row['coordinates'] = AirfoilCoordinates(sampled_upper, sampled_lower)
                row['coordinate_sides'] = {'upper': sampled_upper, 'lower': sampled_lower}
        elif shape == getattr(vsp, 'XS_CST_AIRFOIL', None):
            upper = [float(value) for value in _api('GetUpperCSTCoefs')(section)]
            lower = [float(value) for value in _api('GetLowerCSTCoefs')(section)]
            te_close_type = int(round(parameters.get('TE_Close_Type', 0)))
            te_thick = float(parameters.get('TE_Close_Thick_Chord', 0.0)) if te_close_type != 0 else 0.0
            row['cst_coefficients'] = {'upper': upper, 'lower': lower}
            row['kulfan_parameters'] = {
                'upper_weights': upper, 'lower_weights': lower, 'TE_thickness': te_thick,
            }
        rows.append(row)
    return {'geom_id': geom_id, 'station_count': count, 'stations': rows}
