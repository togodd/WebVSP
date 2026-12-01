"""High-level, native OpenVSP helpers for isolated Agent Python.

The module is intentionally small and uses only the bound ``openvsp`` facade.
It never guesses a parameter group silently: every write is followed by a
native readback, and a mismatch raises a diagnostic instead of returning a
plausible-looking model.
"""
from __future__ import annotations

import difflib
import inspect
import math
import re

import openvsp as vsp


def install_compat():
    """Install small, read-only aliases used by legacy browser Python snippets.

    These do not change OpenVSP behavior. They map common object-style probes
    onto the supported string-ID facade so an Agent does not spend model calls
    rediscovering the same ID contract.
    """
    vsp.GetNumGeoms = lambda: len(vsp.FindGeoms())
    vsp.GetGeomList = vsp.FindGeoms
    vsp.GetGeomIDList = vsp.FindGeoms
    vsp.GetGeomTotalSpan = lambda geom_id: _get(geom_id, 'TotalSpan', 'WingGeom')
    vsp.GetGeomTotalArea = lambda geom_id: _get(geom_id, 'TotalArea', 'WingGeom')
    def compat_get_geom_id(value):
        geoms = vsp.FindGeoms()
        if isinstance(value, int):
            return geoms[value]
        if isinstance(value, str):
            if value in geoms:
                return value
            matches = vsp.FindGeomsWithName(value)
            return matches[0] if len(matches) == 1 else ''
        raise TypeError('GetGeomID expects a zero-based index or a unique geometry name')

    vsp.GetGeomID = compat_get_geom_id

    def compat_find_geom(value, index=0):
        """Support legacy ``FindGeom(name_or_id, index)`` without changing IDs."""
        if type(index) is not int or index < 0:
            raise ValueError('FindGeom index must be a non-negative integer')
        if isinstance(value, int):
            return compat_get_geom_id(value) if index == 0 else ''
        if not isinstance(value, str):
            raise TypeError('FindGeom expects an ID, name or zero-based index')
        if value in vsp.FindGeoms():
            return value if index == 0 else ''
        matches = vsp.FindGeomsWithName(value)
        return matches[index] if index < len(matches) else ''

    vsp.FindGeom = compat_find_geom
    vsp.GetGeomBBox = lambda geom_id: (
        [float(value) for value in vsp.GetGeomBBoxMin(geom_id, 0, True)],
        [float(value) for value in vsp.GetGeomBBoxMax(geom_id, 0, True)],
    )
    vsp.GetBoundingBox = lambda geom_id: [
        value for row in vsp.GetGeomBBox(geom_id) for value in row
    ]
    vsp.GetGeomXform = lambda geom_id: [
        vsp.GetParmVal(vsp.FindParm(geom_id, name, 'XForm'))
        for name in (
            'X_Rel_Location', 'Y_Rel_Location', 'Z_Rel_Location',
            'X_Rel_Rotation', 'Y_Rel_Rotation', 'Z_Rel_Rotation',
        )
    ]

    def geom_attachments(geom_id):
        return {
            vsp.GetParmName(parm): vsp.GetParmVal(parm)
            for parm in vsp.GetGeomParmIDs(geom_id)
            if vsp.GetParmGroupName(parm) == 'Attach'
        }

    vsp.GetAttachFlag = geom_attachments
    vsp.GetGeomAttachmentType = geom_attachments
    vsp.GetSubSurfIDs = lambda geom_id: vsp.GetSubSurfIDVec(geom_id)
    vsp.GetNumGeomParmIDs = lambda geom_id: len(vsp.GetGeomParmIDs(geom_id))
    vsp.GetGeomParmIDAtIndex = lambda geom_id, index: vsp.GetGeomParmIDs(geom_id)[index]
    vsp.GetContainerParmIDs = lambda container_id: vsp.FindContainerParmIDs(container_id)
    vsp.DeleteCSGroup = lambda group_id: vsp.DeleteVSPAEROControlSurfaceGroupByID(group_id)
    original_find_containers = vsp.FindContainers
    vsp.FindContainers = lambda *args: list(original_find_containers())
    original_add_to_group = vsp.AddSubSurfToCSGroup
    vsp.AddSubSurfToCSGroup = lambda group_id, sub_id, reflect_index=0: (
        original_add_to_group(group_id, sub_id, reflect_index)
    )

    class GeomHandle(str):
        def __new__(cls, geom_id):
            if geom_id not in vsp.FindGeoms():
                raise ValueError('Unknown geometry ID %s' % geom_id)
            return str.__new__(cls, geom_id)

        def GetID(self):
            return str(self)

        def GetName(self):
            return vsp.GetGeomName(str(self))

        def GetParent(self):
            parent = vsp.GetGeomParent(str(self))
            return GeomHandle(parent) if parent and parent != 'NONE' else ''

        def GetChildren(self):
            return [GeomHandle(child) for child in (vsp.GetGeomChildren(str(self)) or [])]

        def GetBBox(self):
            return vsp.GetGeomBBox(str(self))

        def GetXForm(self):
            return vsp.GetGeomXform(str(self))

    vsp.GetGeom = lambda geom_id: GeomHandle(geom_id)
    original_get_parm = vsp.GetParm

    def compat_get_parm(*args):
        if len(args) == 3:
            return original_get_parm(*args)
        if len(args) == 1 and isinstance(args[0], str):
            return args[0]
        # Older snippets probe a parameter ID's group with a two-argument
        # GetParm; an empty selector is not native and must not abort the script.
        if len(args) == 2:
            return ''
        raise TypeError('GetParm expects a parameter ID or (owner, name, group)')

    vsp.GetParm = compat_get_parm
    original_find_parm = vsp.FindParm

    def compat_find_parm(container_id, name=None, group=None):
        # Older scripts sometimes pass an already inspected parameter ID in the
        # name slot, or call FindParm(parm_id). Both are identity-preserving.
        if name is None and isinstance(container_id, str) and vsp.ValidParm(container_id):
            return container_id
        if group is not None and isinstance(name, str) and vsp.ValidParm(name):
            return name
        return original_find_parm(container_id, name, group)

    vsp.FindParm = compat_find_parm

    def compat_get_double_parm(parameter_id, index=0):
        if not isinstance(parameter_id, str) or not vsp.ValidParm(parameter_id):
            raise ValueError('GetDoubleParm needs a valid native parameter ID')
        if index not in (None, 0):
            raise ValueError('GetDoubleParm compatibility supports the scalar index 0 only')
        return float(vsp.GetParmVal(parameter_id))

    def compat_set_double_parm(parameter_id, value, index=0):
        if not isinstance(parameter_id, str) or not vsp.ValidParm(parameter_id):
            raise ValueError('SetDoubleParm needs a valid native parameter ID')
        if index not in (None, 0):
            raise ValueError('SetDoubleParm compatibility supports the scalar index 0 only')
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
            raise ValueError('SetDoubleParm needs a finite numeric value')
        vsp.SetParmValUpdate(parameter_id, float(value))
        vsp.Update()
        return float(vsp.GetParmVal(parameter_id))

    vsp.GetDoubleParm = compat_get_double_parm
    vsp.SetDoubleParm = compat_set_double_parm
    # The web facade has no file-header length-unit getter. Never guess metres:
    # expose an explicit, printable marker for scripts that probe the legacy name.
    vsp.GetLengthUnit = lambda: 'native/unspecified'
    vsp.GetVSPFileLengthUnit = lambda: 'native/unspecified'

    class ProjectCompat:
        def GetLengthUnit(self):
            return vsp.GetLengthUnit()

        def GetName(self):
            return vsp.GetVSPFileName()

    vsp.GetProject = lambda: ProjectCompat()
    for axis in ('X', 'Y', 'Z'):
        name = 'GetGeom%sPosParm' % axis
        setattr(vsp, name, lambda geom_id, axis=axis: vsp.FindParm(
            geom_id, '%s_Rel_Location' % axis, 'XForm'))
    return vsp


def _api(name):
    fn = getattr(vsp, name, None)
    if fn is None:
        matches = difflib.get_close_matches(name, dir(vsp), n=5, cutoff=0.55)
        hint = (" Did you mean: " + ", ".join(matches)) if matches else ""
        raise AttributeError("openvsp has no %s.%s" % (name, hint))
    return fn


def _symmetry_mask(sym):
    aliases = {'x': 'xz', 'y': 'xy', 'z': 'yz'}
    normalized = aliases.get(str(sym).strip().lower(), str(sym).strip().lower())
    masks = {'none': 0, 'xz': vsp.SYM_XZ, 'xy': vsp.SYM_XY, 'yz': vsp.SYM_YZ}
    if normalized not in masks:
        raise ValueError('sym must be none, x/xz, y/xy or z/yz')
    return normalized, masks[normalized]


def naca4_coordinates(code='0012', points=81):
    """Return a closed NACA four-digit contour generated from its analytic formula."""
    digits = str(code).removeprefix('NACA').strip()
    if not re.fullmatch(r'(?:00|[1-9][1-9])(?:0[1-9]|[1-9][0-9])', digits):
        raise ValueError('NACA four-digit code must be four digits with nonzero thickness')
    if type(points) is not int or not 21 <= points <= 400:
        raise ValueError('NACA coordinate points must be an integer in 21..400')
    camber = int(digits[0]) / 100.0
    camber_location = int(digits[1]) / 10.0
    thickness = int(digits[2:]) / 100.0
    beta = [math.pi * index / (points - 1) for index in range(points)]
    x_values = [0.5 * (1.0 - math.cos(value)) for value in beta]
    upper = []
    lower = []
    for x in x_values:
        yt = 5 * thickness * (
            0.2969 * math.sqrt(max(0.0, x))
            - 0.1260 * x - 0.3516 * x ** 2
            + 0.2843 * x ** 3 - 0.1036 * x ** 4
        )
        if camber == 0 or camber_location == 0:
            yc = 0.0
            dyc = 0.0
        elif x < camber_location:
            yc = camber / camber_location ** 2 * (2 * camber_location * x - x ** 2)
            dyc = 2 * camber / camber_location ** 2 * (camber_location - x)
        else:
            yc = camber / (1 - camber_location) ** 2 * (
                (1 - 2 * camber_location) + 2 * camber_location * x - x ** 2
            )
            dyc = 2 * camber / (1 - camber_location) ** 2 * (camber_location - x)
        angle = math.atan(dyc)
        upper.append((x - yt * math.sin(angle), yc + yt * math.cos(angle)))
        lower.append((x + yt * math.sin(angle), yc - yt * math.cos(angle)))
    upper[0] = (0.0, 0.0)
    lower[0] = (0.0, 0.0)
    upper[-1] = (1.0, 0.0)
    lower[-1] = (1.0, 0.0)
    contour = list(reversed(upper)) + lower[1:]
    contour[0] = (1.0, 0.0)
    contour[-1] = (1.0, 0.0)
    return {'code': digits, 'upper': upper, 'lower': lower, 'contour': contour}


def write_naca4_dat(path, code='0012', points=81):
    """Write one closed Selig-ordered NACA four-digit file for vk.set_airfoil."""
    if path is None or not str(path).strip():
        raise ValueError('Airfoil output path is required')
    path = str(path)
    generated = naca4_coordinates(code, points)
    with open(path, 'w', encoding='utf-8') as handle:
        handle.write('NACA%s analytic concept coordinates; generated, not experimental data\n' % generated['code'])
        for x, y in generated['contour']:
            handle.write('%.10f %.10f 0.0\n' % (x, y))
    _airfoil_sides_from_file(path)
    return {
        'path': path,
        'code': generated['code'],
        'point_count': len(generated['contour']),
        'upper_count': len(generated['upper']),
        'lower_count': len(generated['lower']),
        'closed': True,
    }


_AIRFOIL_NUMBER = re.compile(
    r'^[ \t]*([-+]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][-+]?\d+)?)'
    r'(?:[ \t,]+)'
    r'([-+]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][-+]?\d+)?)'
    r'(?:[ \t,]+[-+]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][-+]?\d+)?)?'
    r'[ \t]*(?:[#;].*)?$'
)


def _collapse_consecutive_duplicates(points, eps=1e-10):
    deduped = []
    for x, z in points:
        if deduped and abs(x - deduped[-1][0]) <= eps and abs(z - deduped[-1][1]) <= eps:
            continue
        deduped.append((x, z))
    return deduped


def _orient_le_to_te(side):
    if len(side) >= 2 and side[0][0] > side[-1][0]:
        return list(reversed(side))
    return list(side)


def _assign_upper_lower(side_a, side_b):
    mean_a = sum(z for _, z in side_a) / len(side_a)
    mean_b = sum(z for _, z in side_b) / len(side_b)
    if abs(mean_a - mean_b) > 1e-12:
        return (side_a, side_b) if mean_a >= mean_b else (side_b, side_a)
    max_a = max(z for _, z in side_a)
    max_b = max(z for _, z in side_b)
    return (side_a, side_b) if max_a >= max_b else (side_b, side_a)


def _reconstruct_airfoil_sides(rows):
    """Recover surfaces from paired ordinates at each chordwise station."""
    grouped = {}
    for x, z in rows:
        station = 0.0 if x <= 1e-3 else 1.0 if x >= 1 - 1e-3 else round(x, 8)
        grouped.setdefault(station, []).append(z)
    stations = sorted(grouped)
    if (
        len(stations) < 3
        or abs(stations[0]) > 1e-3
        or abs(stations[-1] - 1) > 1e-3
        or any(len(grouped[x]) < 2 for x in stations[1:-1])
    ):
        return None
    upper = []
    lower = []
    for index, x in enumerate(stations):
        values = grouped[x]
        if len(values) == 1 and index not in (0, len(stations) - 1):
            return None
        if index == 0 and (
            min(values) <= 0 <= max(values)
            or max(abs(value) for value in values) <= 1e-2
        ):
            shared = 0.0
            upper.append((x, shared))
            lower.append((x, shared))
        elif index == len(stations) - 1 and min(values) < 0 < max(values) \
                and max(abs(value) for value in values) <= 1e-2:
            shared = 0.0
            upper.append((x, shared))
            lower.append((x, shared))
        elif index in (0, len(stations) - 1) and max(values) - min(values) <= 1e-3:
            shared = sum(values) / len(values)
            upper.append((x, shared))
            lower.append((x, shared))
        else:
            upper.append((x, max(values)))
            lower.append((x, min(values)))
    return upper, lower


def _normalized_airfoil_sides(upper, lower):
    """Validate ordered, closed normalized airfoil sides and return native vec3d rows."""
    def normalize(side, name):
        raw = [(float(x), float(z)) for x, z in side]
        if any(not math.isfinite(x) or not math.isfinite(z) for x, z in raw):
            raise ValueError('Airfoil coordinates must be finite')
        rows = _collapse_consecutive_duplicates(raw)
        if not 3 <= len(rows) <= 2048:
            raise ValueError('Airfoil %s surface needs 3..2048 coordinate pairs (got %d)' % (name, len(rows)))
        if any(x < -1e-7 or x > 1 + 1e-7 for x, _ in rows):
            bad_x = next(x for x, _ in rows if x < -1e-7 or x > 1 + 1e-7)
            raise ValueError('Airfoil x coordinates must lie in 0..1 (found x=%.6g)' % bad_x)
        if any(abs(z) > 2 for _, z in rows):
            bad_z = next(z for _, z in rows if abs(z) > 2)
            raise ValueError('Airfoil ordinates are implausibly large for a normalized contour (found y=%.6g)' % bad_z)
        rows = [(min(1.0, max(0.0, x)), z) for x, z in rows]
        endpoint_tolerance = 1e-3
        if abs(rows[0][0]) > endpoint_tolerance or abs(rows[-1][0] - 1) > endpoint_tolerance:
            raise ValueError(
                'Airfoil %s surface must run from leading edge (x=0) to trailing edge (x=1); '
                'got x_start=%.6g, x_end=%.6g' % (name, rows[0][0], rows[-1][0])
            )
        rows[0] = (0.0, rows[0][1])
        rows[-1] = (1.0, rows[-1][1])
        for index, (left, right) in enumerate(zip(rows, rows[1:])):
            if left[0] >= right[0] - 1e-9:
                raise ValueError(
                    'Airfoil %s x coordinates must increase strictly from LE to TE '
                    '(index %d->%d: x=%.6g -> %.6g)' % (name, index, index + 1, left[0], right[0])
                )
        return rows

    upper = normalize(upper, 'upper')
    lower = normalize(lower, 'lower')
    tolerance = 1e-3
    te_gap = abs(upper[-1][1] - lower[-1][1])
    if te_gap > tolerance:
        raise ValueError(
            'Airfoil upper/lower trailing edges do not form a closed contour '
            '(y_upper=%.6g, y_lower=%.6g, gap=%.6g)' % (upper[-1][1], lower[-1][1], te_gap)
        )
    le_gap = abs(upper[0][1] - lower[0][1])
    if le_gap > tolerance:
        raise ValueError(
            'Airfoil upper/lower leading edges do not share one point '
            '(y_upper=%.6g, y_lower=%.6g, gap=%.6g)' % (upper[0][1], lower[0][1], le_gap)
        )
    return (
        [[x, z, 0.0] for x, z in upper],
        [[x, z, 0.0] for x, z in lower],
    )


def _airfoil_sides_from_file(path):
    """Parse Selig, Lednicer, or LE-first closed airfoil text with 0+ header lines.

    Accepts:
    - Selig closed contours (TE -> LE -> TE, optional leading point-count header)
    - Lednicer two-block files (with or without upper/lower count row)
    - Closed LE -> TE -> LE contours (with or without repeated final LE point)
    Consecutive duplicate points are safely collapsed. Returns native ``vec3d``
    lists (upper, lower), both ordered LE (x=0) -> TE (x=1).
    """
    rows = []
    with open(path, 'r', encoding='utf-8') as handle:
        for line in handle:
            match = _AIRFOIL_NUMBER.match(line)
            if match:
                x, y = float(match.group(1)), float(match.group(2))
                if math.isfinite(x) and math.isfinite(y):
                    rows.append((x, y))
    if len(rows) < 6:
        raise ValueError('Airfoil file needs at least six numeric coordinate pairs')

    # Some Selig-style writers emit a count followed by a symmetry/format flag.
    # Accept it only when the declared count exactly accounts for every remaining
    # coordinate row, so a genuine normalized (x, y) pair is never discarded.
    for split, (declared, flag) in enumerate(rows[:4]):
        if (
            float(int(declared)) == declared
            and int(declared) >= 6
            and flag in (0.0, 1.0)
            and len(rows) - split - 1 == int(declared)
        ):
            rows = rows[split + 1:]
            break

    # A Lednicer count row is the first numeric row whose two integer values
    # account for every remaining point. Requiring the full sum avoids mistaking
    # the common (0, 0) leading-edge point for a count line.
    for split, (upper_count, lower_count) in enumerate(rows[:-1]):
        counts = (upper_count, lower_count)
        if (
            all(float(int(value)) == value for value in counts)
            and 3 <= int(counts[0]) <= 2048
            and 3 <= int(counts[1]) <= 2048
            and len(rows) - split - 1 == int(counts[0]) + int(counts[1])
        ):
            block_a = _orient_le_to_te(rows[split + 1:split + 1 + int(counts[0])])
            block_b = _orient_le_to_te(rows[split + 1 + int(counts[0]):])
            upper, lower = _assign_upper_lower(block_a, block_b)
            return _normalized_airfoil_sides(upper, lower)

    rows = _collapse_consecutive_duplicates(rows)
    if len(rows) < 5:
        raise ValueError('Airfoil file has fewer than 5 distinct coordinate pairs')

    reconstructed = _reconstruct_airfoil_sides(rows)
    if reconstructed is not None:
        return _normalized_airfoil_sides(*reconstructed)

    # Two unlabelled surface blocks may both run TE->LE or both LE->TE. A
    # large upward x jump is the block boundary; a normal Selig LE return is
    # never this large and therefore remains a single contour.
    block_breaks = [
        index for index in range(1, len(rows))
        if rows[index][0] - rows[index - 1][0] > .5
    ]
    if len(block_breaks) == 1:
        split = block_breaks[0]
        side_a = _orient_le_to_te(rows[:split])
        side_b = _orient_le_to_te(rows[split:])
        if (
            len(side_a) >= 3 and len(side_b) >= 3
            and abs(side_a[0][0]) <= 1e-6 and abs(side_a[-1][0] - 1) <= 1e-6
            and abs(side_b[0][0]) <= 1e-6 and abs(side_b[-1][0] - 1) <= 1e-6
        ):
            upper, lower = _assign_upper_lower(side_a, side_b)
            return _normalized_airfoil_sides(upper, lower)

    # Case 1: Classic Selig TE -> LE -> TE single loop (interior leading edge).
    leading = min(range(len(rows)), key=lambda index: rows[index][0])
    if 0 < leading < len(rows) - 1 and rows[leading][0] <= 1e-6:
        side_a = _orient_le_to_te(rows[:leading + 1])
        side_b = _orient_le_to_te(rows[leading:])
        upper, lower = _assign_upper_lower(side_a, side_b)
        return _normalized_airfoil_sides(upper, lower)

    # Case 2: LE-first closed loop (LE -> TE -> LE) or headerless two-block (LE -> TE, LE -> TE).
    if rows[0][0] <= 1e-6:
        te_index = next(
            (index for index in range(2, len(rows) - 1) if rows[index][0] >= 1.0 - 1e-6),
            None,
        )
        if te_index is not None:
            side_a = list(rows[:te_index + 1])
            tail = list(rows[te_index + 1:])
            if len(tail) >= 3 and tail[0][0] <= 1e-6 and tail[-1][0] >= 1.0 - 1e-6:
                side_b = tail
            else:
                side_b = [rows[te_index]] + tail
                # A closed LE->TE->LE loop often omits repeating the starting LE point.
                if side_b[-1][0] > 1e-6 and len(side_b) >= 2 and side_b[-1][0] < side_b[-2][0]:
                    side_b.append(rows[0])
            side_a = _orient_le_to_te(side_a)
            side_b = _orient_le_to_te(side_b)
            upper, lower = _assign_upper_lower(side_a, side_b)
            return _normalized_airfoil_sides(upper, lower)

    raise ValueError(
        'Unrecognized airfoil contour ordering (first=%r, last=%r, min_x=%.6g, max_x=%.6g). '
        'Provide a normalized closed Selig (TE->LE->TE), LE->TE->LE, or Lednicer airfoil file.'
        % (rows[0], rows[-1], min(x for x, _ in rows), max(x for x, _ in rows))
    )


def _set(geom_id, name, group, value):
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        raise ValueError('A finite numeric parameter value is required')
    parm = _api("FindParm")(geom_id, name, group)
    if not parm:
        raise ValueError("native parameter not found: %s/%s" % (group, name))
    _api("SetParmValUpdate")(parm, value)
    actual = _api("GetParmVal")(parm)
    if not isinstance(actual, (int, float)) or abs(actual - value) > 1e-6 * max(1.0, abs(value)):
        raise ValueError("native readback mismatch for %s/%s: requested %s, got %s" % (group, name, value, actual))
    return actual


def _get(geom_id, name, group):
    parm = _api("FindParm")(geom_id, name, group)
    return _api("GetParmVal")(parm) if parm else None


def _find_container(name):
    found = vsp.FindContainersWithName(name)
    if len(found) != 1:
        raise ValueError('Expected one native %s container, got %d' % (name, len(found)))
    return found[0]


def _parm(container, name, group):
    parm = _api("FindParm")(container, name, group)
    if not parm:
        raise ValueError("native parameter not found: %s/%s" % (group, name))
    return parm


def _section(geom_id, index):
    surf = _api("GetXSecSurf")(geom_id, 0)
    return _api("GetXSec")(surf, index)


_AIRFOIL_PARAMETER_NAMES = {
    'ThickChord', 'Camber', 'CamberLoc', 'CamberInputFlag', 'IdealCl', 'Series',
    'A', 'TC', 'NoAlpha', 'Smoothing', 'Invert', 'Upper', 'Lower',
}

_WING_PANEL_PARAMETER_NAMES = {
    'Span', 'ProjectedSpan', 'Area', 'Root_Chord', 'Tip_Chord', 'Avg_Chord',
    'Taper', 'Sweep', 'Sweep_Location', 'Dihedral', 'Twist',
}


def _wing_panel_parameters(geom_id):
    """Return compact native IDs for the controlling panel stations (XSec_1+)."""
    panels = {}
    for parm in _api('GetGeomParmIDs')(geom_id):
        group = _api('GetParmDisplayGroupName')(parm)
        match = re.fullmatch(r'XSec_([1-9][0-9]*)', group or '')
        name = _api('GetParmName')(parm)
        if not match or name not in _WING_PANEL_PARAMETER_NAMES:
            continue
        if not _api('GetParmActiveFlag')(parm):
            continue
        panels.setdefault(group, {})[name] = {
            'id': parm,
            'value': _api('GetParmVal')(parm),
        }
    return panels


def _shape_name(shape):
    for name in (
        'XS_POINT', 'XS_CIRCLE', 'XS_ELLIPSE', 'XS_SUPER_ELLIPSE',
        'XS_ROUNDED_RECTANGLE', 'XS_FILE_AIRFOIL', 'XS_FOUR_SERIES',
        'XS_SIX_SERIES', 'XS_BICONVEX', 'XS_WEDGE', 'XS_CST_AIRFOIL',
        'XS_FIVE_DIGIT', 'XS_FIVE_DIGIT_MOD', 'XS_ONE_SIX_SERIES',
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
    # A fractional station would imply interpolation, which this helper does not
    # provide. Return the actual physical stations instead of rejecting the query.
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
        raise ValueError('airfoil station must be in 0..%d' % (count - 1))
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
        raise ValueError('airfoil station %s outside 0..%s' % (bad, count - 1))
    return list(dict.fromkeys(selected))


def airfoil_profile(geom_id, station=None, include_points=False):
    """Read native section shape and profile parameters without guessing API type.

    Coordinate extraction is valid only for file/points and CST sections. NACA,
    biconvex and similar analytic profiles expose their shape parameters instead.
    Include at most 17 representative coordinate pairs when requested.
    """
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
        for parm in _api('GetXSecParmIDs')(section):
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
                row['coordinate_sides'] = {
                    'upper': sampled_upper,
                    'lower': sampled_lower,
                }
        elif shape == getattr(vsp, 'XS_CST_AIRFOIL', None):
            upper = [float(value) for value in _api('GetUpperCSTCoefs')(section)]
            lower = [float(value) for value in _api('GetLowerCSTCoefs')(section)]
            row['cst_coefficients'] = {'upper': upper, 'lower': lower}
        rows.append(row)
    return {'geom_id': geom_id, 'station_count': count, 'stations': rows}


def set_airfoil(geom_id, spec, stations=None):
    """Apply a NACA 4/5/6, biconvex or wedge section and read it back.

    ``stations`` selects native stations; the default is every station.
    CST, .dat files and explicit normalized upper/lower coordinates are supported.
    """
    requested_stations = stations
    text = str(spec).strip().upper()
    if isinstance(spec, dict):
        kind = str(spec.get("type", "")).lower()
        digits = str(spec.get("code", ""))
        if not kind and (spec.get("file") or spec.get("path")):
            kind = "dat_file"
            spec = {**spec, "path": spec.get("file") or spec.get("path")}
        elif kind in ("file", "dat", "airfoil_file"):
            kind = "dat_file"
    else:
        kind = "naca" if text.startswith("NACA") else text.lower()
        digits = text[4:] if text.startswith("NACA") else text
        if kind.startswith("file:") or kind.endswith(".dat"):
            spec = {"type": "dat_file", "path": text[5:] if kind.startswith("file:") else str(spec)}
            kind = "dat_file"
    if kind in ("naca4", "4") or (kind == "naca" and len(digits) == 4) or (digits.isdigit() and len(digits) == 4):
        shape, thickness, camber, camber_loc = vsp.XS_FOUR_SERIES, int(digits[2:]) / 100.0, int(digits[0]) / 100.0, int(digits[1]) / 10.0
    elif kind in ("naca5", "5") or (kind == "naca" and len(digits) == 5) or (digits.isdigit() and len(digits) == 5):
        if not re.fullmatch(r'[1-6][1-5]0(?:0[1-9]|[1-9][0-9])', digits):
            raise ValueError('Native five-digit profiles require non-reflex NACA codes; use CST/points for reflex')
        shape, thickness, camber, camber_loc = vsp.XS_FIVE_DIGIT, int(digits[3:]) / 100.0, int(digits[0]) * .15, int(digits[1]) * .05
    elif kind in ("six_series", "naca6") and isinstance(spec, dict):
        shape, thickness, camber, camber_loc = vsp.XS_SIX_SERIES, spec['tc'], spec['ideal_cl'], spec.get('a', 1.)
    elif kind in ('cst', 'dat_file', 'points'):
        shape, thickness, camber, camber_loc = (vsp.XS_CST_AIRFOIL if kind == 'cst' else vsp.XS_FILE_AIRFOIL), None, None, None
    elif kind in ("biconvex", "bi"):
        shape, thickness, camber, camber_loc = vsp.XS_BICONVEX, float(spec.get("tc", 0.04)) if isinstance(spec, dict) else 0.04, 0.0, 0.4
    elif kind in ("wedge",):
        shape, thickness, camber, camber_loc = vsp.XS_WEDGE, float(spec.get("tc", 0.04)) if isinstance(spec, dict) else 0.04, 0.0, 0.4
    else:
        raise ValueError("Unsupported airfoil profile %r; use NACA4/5/6, biconvex, wedge, or native coordinate loading." % (spec,))
    expected_sides = None
    if kind == 'dat_file':
        expected_sides = _airfoil_sides_from_file(spec['path'])
    elif kind == 'points':
        upper = []
        lower = []
        for side, target in (('upper', upper), ('lower', lower)):
            points = spec[side]
            if not isinstance(points, (list, tuple)):
                raise ValueError('Airfoil %s coordinates must be a list' % side)
            for point in points:
                if not isinstance(point, (list, tuple)) or len(point) != 2:
                    raise ValueError('Airfoil %s points need two finite values' % side)
                target.append((point[0], point[1]))
        expected_sides = _normalized_airfoil_sides(upper, lower)
    surf = _api("GetXSecSurf")(geom_id, 0)
    count = _api("GetNumXSec")(surf)
    selected = _selected_airfoil_stations(stations, count)
    summaries = []
    for index in selected:
        _api("ChangeXSecShape")(surf, index, shape)
        section = _api("GetXSec")(surf, index)
        values = {"ThickChord": thickness}
        if shape == vsp.XS_FOUR_SERIES:
            values.update(CamberInputFlag=0, Camber=camber, CamberLoc=camber_loc or .2)
        elif shape == vsp.XS_FIVE_DIGIT:
            values.update(IdealCl=camber, CamberLoc=camber_loc)
        elif shape == vsp.XS_SIX_SERIES:
            series = ['63','64','65','66','67','63A','64A','65A'].index(str(spec['series']))
            values.update(Series=series, IdealCl=camber)
            if series < 5: values['A'] = camber_loc
        for name, value in values.items():
            if value is None: continue
            parm = _api("GetXSecParm")(section, name)
            _write_parm(parm, value)
        if kind == 'cst':
            for side in ('Upper', 'Lower'):
                coefs = spec[side.lower()]
                if not 2 <= len(coefs) <= 32 or not all(math.isfinite(v) for v in coefs):
                    raise ValueError('CST needs 2..32 finite coefficients per side')
                getattr(vsp, 'Set'+side+'CST')(section, len(coefs)-1, coefs)
                actual = getattr(vsp, 'Get'+side+'CSTCoefs')(section)
                if len(actual) != len(coefs) or any(abs(a-b) > 1e-9 for a,b in zip(actual,coefs)):
                    raise ValueError('Native CST coefficient readback mismatch')
        elif kind == 'dat_file':
            vsp.SetAirfoilPnts(section, *expected_sides)
        elif kind == 'points':
            vsp.SetAirfoilPnts(section, *expected_sides)
        vsp.Update()
        if vsp.GetXSecShape(section) != shape:
            raise ValueError('Native airfoil shape readback mismatch')
        summary = {
            'station': index,
            'xsec_id': section,
            'shape': shape,
            'shape_name': _shape_name(shape),
        }
        if expected_sides is not None:
            actual_upper = _xyz_rows(vsp.GetAirfoilUpperPnts(section))
            actual_lower = _xyz_rows(vsp.GetAirfoilLowerPnts(section))
            for expected, actual, name in zip(
                expected_sides,
                (actual_upper, actual_lower),
                ('upper', 'lower'),
            ):
                if len(expected) != len(actual) or any(
                    abs(a - b) > 1e-6
                    for expected_point, actual_point in zip(expected, actual)
                    for a, b in zip(expected_point, actual_point)
                ):
                    raise ValueError('Native airfoil %s coordinate readback mismatch' % name)
            summary.update({
                'upper_count': len(actual_upper),
                'lower_count': len(actual_lower),
                'max_thickness': max(point[1] for point in actual_upper) - min(point[1] for point in actual_lower),
                'leading_edge_gap': abs(actual_upper[0][1] - actual_lower[0][1]),
                'trailing_edge_gap': abs(actual_upper[-1][1] - actual_lower[-1][1]),
            })
        summaries.append(summary)
    _api("Update")()
    return {
        "ok": True,
        "geom_id": geom_id,
        "requested_stations": requested_stations,
        "resolved_stations": selected,
        "stations": summaries,
        "shape": int(shape),
        "shape_name": _shape_name(shape),
    }


def add_wing(name, span, area, taper=1.0, sweep_le_deg=0.0, dihedral_deg=0.0,
             twist_tip_deg=0.0, airfoil="2412", sym="xz", x=0.0, y=0.0, z=0.0,
             rotate_x=0.0, aspect=None):
    """Create one wing and verify total span/area after the native update."""
    if span <= 0 or area <= 0 or taper < 0 or not all(math.isfinite(v) for v in (span, area, taper)):
        raise ValueError('Wing span and area must be positive; taper must be finite and nonnegative')
    if aspect is not None and not math.isclose(aspect, span*span/area, rel_tol=1e-6):
        raise ValueError('aspect conflicts with span squared / area')
    sym, symmetry = _symmetry_mask(sym)
    g = _api("AddGeom")("WING", "")
    _api("SetGeomName")(g, name)
    _set(g, 'Sym_Planar_Flag', 'Sym', symmetry)
    vsp.SetDriverGroup(g, 1, vsp.SPAN_WSECT_DRIVER, vsp.ROOTC_WSECT_DRIVER, vsp.TIPC_WSECT_DRIVER)
    root = 2*area/(span*(1+taper))
    for key,value in {'Span': span/(2 if sym != 'none' else 1), 'Root_Chord': root, 'Tip_Chord': root*taper,
                      'Sweep_Location': 0, 'Sweep': sweep_le_deg, 'Dihedral': dihedral_deg, 'Twist': twist_tip_deg}.items():
        _set(g, key, 'XSec_1', value)
    if airfoil:
        set_airfoil(g, airfoil)
    for key, value in (("X_Rel_Location", x), ("Y_Rel_Location", y), ("Z_Rel_Location", z),
                       ("X_Rel_Rotation", rotate_x)):
        _set(g, key, "XForm", float(value))
    _api("Update")()
    actual_span = _get(g, "TotalSpan", "WingGeom")
    actual_area = _get(g, "TotalArea", "WingGeom")
    actual_ar = _get(g, "TotalAR", "WingGeom")
    actual_root = _get(g, "Root_Chord", "XSec_1")
    actual_tip = _get(g, "Tip_Chord", "XSec_1")
    actual_taper = _get(g, "Taper", "XSec_1")
    if actual_span is None or abs(actual_span - span) > 1e-6 * max(1.0, span):
        raise ValueError("wing span readback %s != requested %s" % (actual_span, span))
    if actual_area is None or abs(actual_area - area) > 1e-6 * max(1.0, area):
        raise ValueError("wing area readback %s != requested %s" % (actual_area, area))
    return {
        "geom_id": g,
        "id": g,
        "name": name,
        "span": actual_span,
        "area": actual_area,
        "aspect_ratio": actual_ar,
        "root_chord": actual_root,
        "tip_chord": actual_tip,
        "taper": actual_taper,
        "drivers": ["Span", "Root_Chord", "Tip_Chord"],
        "panel_parms": _wing_panel_parameters(g),
    }


def add_wing_panels(name, panels, sym="xz", x=0.0, y=0.0, z=0.0, rotate_x=0.0):
    """Create a multi-panel wing from contiguous trapezoids and verify its planform.

    ``panels`` is ordered root to tip. Every panel needs ``span``,
    ``root_chord`` and ``tip_chord``; ``sweep_le_deg``, ``dihedral_deg``,
    ``twist_deg`` and ``airfoil`` are optional. Adjacent chord values must
    match so the shared native station has one physical chord. Panel spans are
    full-aircraft dimensions; the native half-span is applied for symmetry.
    """
    if not isinstance(panels, (list, tuple)) or not 1 <= len(panels) <= 16:
        raise ValueError('panels must contain 1..16 trapezoids')
    sym, symmetry = _symmetry_mask(sym)
    rows = []
    for index, panel in enumerate(panels):
        if not isinstance(panel, dict):
            raise ValueError('panel %d must be an object' % index)
        try:
            span, root, tip = (float(panel[key]) for key in ('span', 'root_chord', 'tip_chord'))
        except (KeyError, TypeError, ValueError):
            raise ValueError('panel %d needs numeric span, root_chord and tip_chord' % index)
        if min(span, root, tip) <= 0 or not all(math.isfinite(v) for v in (span, root, tip)):
            raise ValueError('panel %d dimensions must be finite and positive' % index)
        values = {
            'span': span, 'root_chord': root, 'tip_chord': tip,
            'sweep_le_deg': float(panel.get('sweep_le_deg', 0.0)),
            'dihedral_deg': float(panel.get('dihedral_deg', 0.0)),
            'twist_deg': float(panel.get('twist_deg', 0.0)),
            'airfoil': panel.get('airfoil', '2412'),
        }
        if not all(math.isfinite(values[key]) for key in ('sweep_le_deg', 'dihedral_deg', 'twist_deg')):
            raise ValueError('panel %d angles must be finite' % index)
        if rows and not math.isclose(rows[-1]['tip_chord'], root, rel_tol=1e-6, abs_tol=1e-8):
            raise ValueError('panel %d root_chord %s does not match previous tip_chord %s'
                             % (index, root, rows[-1]['tip_chord']))
        rows.append(values)
    span = sum(row['span'] for row in rows)
    area = sum(row['span'] * (row['root_chord'] + row['tip_chord']) / 2.0 for row in rows)
    g = _api("AddGeom")("WING", "")
    _api("SetGeomName")(g, name)
    _set(g, 'Sym_Planar_Flag', 'Sym', symmetry)
    surf = _api("GetXSecSurf")(g, 0)
    while _api("GetNumXSec")(surf) < len(rows) + 1:
        _api("InsertXSec")(g, 1, vsp.XS_FOUR_SERIES)
        surf = _api("GetXSecSurf")(g, 0)
    for index, row in enumerate(rows):
        section = index + 1
        _api("SetDriverGroup")(g, section, vsp.SPAN_WSECT_DRIVER,
                               vsp.ROOTC_WSECT_DRIVER, vsp.TIPC_WSECT_DRIVER)
        values = {
            'Span': row['span'] / (2 if sym != 'none' else 1),
            'Root_Chord': row['root_chord'], 'Tip_Chord': row['tip_chord'],
            'Sweep_Location': 0, 'Sweep': row['sweep_le_deg'],
            'Dihedral': row['dihedral_deg'], 'Twist': row['twist_deg'],
        }
        for key, value in values.items():
            _set(g, key, 'XSec_%d' % section, value)
    for index, row in enumerate(rows + [rows[-1]]):
        if row['airfoil']:
            set_airfoil(g, row['airfoil'], stations=[index])
    for key, value in (("X_Rel_Location", x), ("Y_Rel_Location", y), ("Z_Rel_Location", z),
                       ("X_Rel_Rotation", rotate_x)):
        _set(g, key, "XForm", float(value))
    _api("Update")()
    actual_span = _get(g, "TotalSpan", "WingGeom")
    actual_area = _get(g, "TotalArea", "WingGeom")
    if actual_span is None or abs(actual_span - span) > 1e-6 * max(1.0, span):
        raise ValueError("multi-panel span readback %s != requested %s" % (actual_span, span))
    if actual_area is None or abs(actual_area - area) > 1e-6 * max(1.0, area):
        raise ValueError("multi-panel area readback %s != requested %s" % (actual_area, area))
    return {"geom_id": g, "id": g, "name": name, "span": actual_span, "area": actual_area,
            "panels": len(rows), "panel_parms": _wing_panel_parameters(g)}


def add_fuselage(name, length, max_width=None, max_height=None, x=0.0, y=0.0, z=0.0,
                 nose_type='point', tail_type='point', sections=None, sym='none'):
    if nose_type != 'point' or tail_type != 'point':
        raise ValueError('Use native station editing for non-point nose/tail shapes')
    if length <= 0 or (sections is None and (max_width is None) != (max_height is None)) or any(
        v is not None and (not math.isfinite(v) or v <= 0) for v in (length,max_width,max_height)
    ):
        raise ValueError('Fuselage dimensions must be positive; supply both width and height')
    if sections is None and max_width is not None and max_height is not None:
        # Explicit intermediate stations avoid the spline overshoot produced by
        # a point -> full-width -> point default body.
        profile = (
            (0.0, 0.0, 'point'), (0.05, 0.47, 'ellipse'),
            (0.125, 0.70, 'ellipse'), (0.225, 0.87, 'ellipse'),
            (0.325, 0.95, 'ellipse'), (0.4375, 1.0, 'ellipse'),
            (0.5625, 1.0, 'ellipse'), (0.725, 0.92, 'ellipse'),
            (0.8625, 0.70, 'ellipse'), (0.95, 0.43, 'rounded_rect'),
            (1.0, 0.07, 'rounded_rect'),
        )
        sections = [{
            'x': length * fraction,
            'width': max_width * scale,
            'height': max_height * scale,
            'shape': shape,
        } for fraction, scale, shape in profile]
    rows = _fuselage_sections(length, sections) if sections is not None else None
    _, symmetry = _symmetry_mask(sym)
    g = _api("AddGeom")("FUSELAGE", "")
    _api("SetGeomName")(g, name)
    _set(g, 'Sym_Planar_Flag', 'Sym', symmetry)
    _set(g, "Length", "Design", float(length))
    surf = _api("GetXSecSurf")(g, 0)
    if rows is not None:
        while _api("GetNumXSec")(surf) > len(rows):
            _api("CutXSec")(g, _api("GetNumXSec")(surf) - 1)
            surf = _api("GetXSecSurf")(g, 0)
        while _api("GetNumXSec")(surf) < len(rows):
            # Insert before the tail station: InsertXSec refuses after the last
            # index, which made every fuselage longer than five stations fail.
            _api("InsertXSec")(g, max(0, _api("GetNumXSec")(surf) - 2), vsp.XS_ELLIPSE)
            surf = _api("GetXSecSurf")(g, 0)
        shapes = {'point': vsp.XS_POINT, 'circle': vsp.XS_CIRCLE, 'ellipse': vsp.XS_ELLIPSE,
                  'super_ellipse': vsp.XS_SUPER_ELLIPSE, 'rounded_rect': vsp.XS_ROUNDED_RECTANGLE}
        for index, row in enumerate(rows):
            section = _api("GetXSec")(surf, index)
            _api("ChangeXSecShape")(surf, index, shapes[row['shape']])
            section = _api("GetXSec")(surf, index)
            _write_parm(_parm(section, 'XLocPercent', 'XSec'), row['x'] / length)
            if row['shape'] != 'point':
                _api("SetXSecWidthHeight")(section, row['width'], row['height'])
                if not math.isclose(vsp.GetXSecWidth(section), row['width']) or not math.isclose(vsp.GetXSecHeight(section), row['height']):
                    raise ValueError('Fuselage section readback mismatch')
        for key, value in (("X_Rel_Location", x), ("Y_Rel_Location", y), ("Z_Rel_Location", z)):
            if value:
                _set(g, key, "XForm", float(value))
        _api("Update")()
        return {"geom_id": g, "id": g, "name": name, "length": _get(g, "Length", "Design"),
                "sections": len(rows)}
    count = _api("GetNumXSec")(surf)
    for index in range(1, count - 1):
        section = _api("GetXSec")(surf, index)
        if max_width and max_height:
            _api("SetXSecWidthHeight")(section, float(max_width), float(max_height))
            if not math.isclose(vsp.GetXSecWidth(section), max_width) or not math.isclose(vsp.GetXSecHeight(section), max_height):
                raise ValueError('Fuselage section readback mismatch')
    for key, value in (("X_Rel_Location", x), ("Y_Rel_Location", y), ("Z_Rel_Location", z)):
        if value:
            _set(g, key, "XForm", float(value))
    _api("Update")()
    return {"geom_id": g, "id": g, "name": name, "length": _get(g, "Length", "Design")}


def _fuselage_sections(length, sections):
    if not isinstance(sections, (list, tuple)) or not 2 <= len(sections) <= 64:
        raise ValueError('sections must contain 2..64 control stations')
    shapes = {'point', 'circle', 'ellipse', 'super_ellipse', 'rounded_rect'}
    aliases = {'round': 'rounded_rect', 'round_rect': 'rounded_rect', 'rect': 'rounded_rect'}
    rows = []
    for index, section in enumerate(sections):
        if not isinstance(section, dict):
            raise ValueError('section %d must be an object' % index)
        shape = aliases.get(str(section.get('shape', 'ellipse')).lower(), str(section.get('shape', 'ellipse')).lower())
        if shape not in shapes:
            raise ValueError('Unknown fuselage section shape %r' % shape)
        try:
            x = float(section['x'])
            width = float(section.get('width', 0.0))
            height = float(section.get('height', 0.0))
        except (KeyError, TypeError, ValueError):
            raise ValueError('section %d needs numeric x and optional width/height' % index)
        if not math.isfinite(x) or x < 0 or x > length:
            raise ValueError('section %d x must be within 0..length' % index)
        if shape != 'point' and (width <= 0 or height <= 0 or not math.isfinite(width) or not math.isfinite(height)):
            raise ValueError('section %d needs positive finite width and height' % index)
        if rows and x <= rows[-1]['x']:
            raise ValueError('fuselage sections must have increasing x')
        rows.append({'x': x, 'width': width, 'height': height, 'shape': shape})
    if rows[0]['x'] != 0 or not math.isclose(rows[-1]['x'], length, rel_tol=0, abs_tol=1e-9):
        raise ValueError('fuselage sections must start at x=0 and end at x=length')
    return rows


def add_prop(name, diameter, blades=2, x=0.0, y=0.0, z=0.0, normal=(1,0,0),
             rpm=None, ct=None, cp=None):
    if not math.isfinite(diameter) or diameter <= 0 or not isinstance(blades,int) or blades < 1:
        raise ValueError('Positive diameter and integer blade count required')
    if any(v is not None for v in (rpm,ct,cp)) and any(v is None for v in (rpm,ct,cp)):
        raise ValueError('Actuator disk requires explicit rpm, ct and cp together')
    axis = {'x': (1,0,0), 'y': (0,1,0), 'z': (0,0,1)}.get(normal.lower()) if isinstance(normal, str) else normal
    if not isinstance(axis, (list, tuple)) or len(axis) != 3:
        raise ValueError('Propeller normal must be one of x/y/z or a three-value vector')
    nx,ny,nz = (float(value) for value in axis)
    if not all(math.isfinite(v) for v in (nx,ny,nz)) or nx*nx+ny*ny+nz*nz == 0:
        raise ValueError('A finite nonzero propeller normal is required')
    g = _api("AddGeom")("PROP", "")
    _api("SetGeomName")(g, name)
    _set(g, "Diameter", "Design", float(diameter))
    _set(g, "NumBlade", "Design", int(blades))
    _set(g, 'Sym_Planar_Flag', 'Sym', 0)
    _set(g, 'Y_Rel_Rotation', 'XForm', -math.degrees(math.atan2(nz,math.hypot(nx,ny))))
    _set(g, 'Z_Rel_Rotation', 'XForm', math.degrees(math.atan2(ny,nx)))
    for key, value in (("X_Rel_Location", x), ("Y_Rel_Location", y), ("Z_Rel_Location", z)):
        if value:
            _set(g, key, "XForm", float(value))
    _api("Update")()
    result = {"geom_id": g, "id": g, "name": name}
    if rpm is not None:
        result['actuator_disk'] = configure_actuator_disk(g, rpm, ct, cp)
    return result


def configure_actuator_disk(geom_id, rpm, ct, cp):
    """Steady actuator disk, coefficients use native VSPAERO conventions.

    This configures prescribed thrust/power; it does not predict a propeller map.
    """
    if not all(isinstance(v,(int,float)) and math.isfinite(v) for v in (rpm,ct,cp)) or rpm == 0:
        raise ValueError('Finite nonzero rpm and finite ct/cp required')
    _set(geom_id, 'PropMode', 'Design', vsp.PROP_DISK)
    vsp.Update()
    disk = vsp.FindActuatorDiskByGeom(geom_id, 0)
    if not disk or vsp.GetActuatorDiskGeomID(disk) != geom_id:
        raise ValueError('Native actuator disk was not created in the active geometry sets')
    diameter = _get(geom_id, 'Diameter', 'Design')
    if diameter is None or not math.isfinite(diameter) or diameter <= 0:
        raise ValueError('Propeller geometry has no positive native diameter')
    values = {'RotorDiameter': diameter, 'RotorRPM':rpm,'RotorCT':ct,'RotorCP':cp}
    actual = {}
    for name,value in values.items():
        actual[name] = _write_parm(_parm(disk, name, 'Rotor'), value)
    if not math.isclose(actual['RotorDiameter'], diameter, rel_tol=1e-6, abs_tol=1e-9):
        raise ValueError('Actuator disk diameter did not match its propeller geometry')
    return {'disk_id':disk, **actual}


def _geometry_copies(geom_id):
    mains = _api("GetNumMainSurfs")(geom_id)
    total = _api("GetTotalNumSurfs")(geom_id)
    if not isinstance(mains, int) or not isinstance(total, int) or mains <= 0 or total < mains:
        raise ValueError('Could not read native symmetry copy count')
    return total // mains


def set_mass_props(geom_id, mass_kg=None, density=None, mass_area=None, cg=None,
                   shell=False, inertia=None):
    """Set stored point or distributed mass and verify every native readback.

    ``mass_kg`` describes the whole unmirrored component. It is divided across
    every native symmetry copy, and distributed density is disabled so the same
    mass is not counted twice. ``density`` selects volume density; ``mass_area``
    selects shell areal density. Values use the model's native mass/length units.
    ``cg`` and ``inertia`` are three-item native-coordinate/axis quantities.
    """
    copies = _geometry_copies(geom_id)
    if isinstance(mass_kg, bool) or mass_kg is not None and (
        not isinstance(mass_kg, (int, float)) or not math.isfinite(mass_kg) or mass_kg <= 0
    ):
        raise ValueError('mass_kg must be a positive finite component mass')
    if density is not None and mass_kg is not None:
        raise ValueError('Use either whole-component mass_kg or distributed density, not both')
    if mass_area is not None and (mass_kg is not None or density is not None):
        raise ValueError('mass_area is mutually exclusive with mass_kg and density')
    if density is None and mass_area is None and mass_kg is None:
        raise ValueError('Provide mass_kg, density or mass_area')
    if mass_kg is None and shell and mass_area is None:
        raise ValueError('shell=True requires mass_area; Volume density uses shell=False')
    if mass_area is not None:
        shell = True
    for label, value in (('density', density), ('mass_area', mass_area)):
        if value is not None and (
            isinstance(value, bool) or not isinstance(value, (int, float))
            or not math.isfinite(value) or value <= 0
        ):
            raise ValueError('%s must be a positive finite native value' % label)

    requests = {}
    if mass_kg is not None:
        requests.update(PointMass=mass_kg / copies, Density=0.0, Mass_Area=0.0, Shell_Flag=0.0)
    elif density is not None:
        requests.update(PointMass=0.0, Density=density, Shell_Flag=1.0 if shell else 0.0)
    else:
        requests.update(PointMass=0.0, Mass_Area=mass_area, Shell_Flag=1.0)

    def vector(name, value, signed=False):
        if isinstance(value, dict):
            value = [value.get(axis) for axis in ('x', 'y', 'z')]
        if not isinstance(value, (list, tuple)) or len(value) != 3 or any(
            isinstance(item, bool) or not isinstance(item, (int, float)) or not math.isfinite(item)
            for item in value
        ):
            raise ValueError('%s needs three finite native values' % name)
        if not signed and any(item < 0 for item in value):
            raise ValueError('%s values must be nonnegative' % name)
        for axis, item in zip(('x', 'y', 'z'), value):
            requests['CG' + axis] = float(item)

    if cg is not None:
        vector('cg', cg, signed=True)
    if inertia is not None:
        values = list(inertia.values()) if isinstance(inertia, dict) else inertia
        if not isinstance(values, (list, tuple)) or len(values) != 6 or any(
            isinstance(item, bool) or not isinstance(item, (int, float)) or not math.isfinite(item)
            for item in values
        ):
            raise ValueError('inertia needs Ixx,Iyy,Izz,Ixy,Ixz,Iyz')
        requests.update(dict(zip(('Ixx', 'Iyy', 'Izz', 'Ixy', 'Ixz', 'Iyz'),
                                 (float(item) for item in values))))

    # Resolve the whole batch before the first mutation.
    parameters = {}
    for name, value in requests.items():
        parameters[name] = _parm(geom_id, name, 'Mass_Props')
    actual = {name: _write_parm(parm, requests[name]) for name, parm in parameters.items()}
    vsp.Update()
    for name, parm in parameters.items():
        current = vsp.GetParmVal(parm)
        if not math.isclose(current, actual[name], rel_tol=1e-6, abs_tol=1e-8):
            raise ValueError('Native %s mass readback changed after update: %s != %s'
                             % (name, current, actual[name]))
    return {
        'geom_id': geom_id,
        'copies': copies,
        'point_mass_per_copy': actual.get('PointMass'),
        'total_point_mass': actual.get('PointMass', 0.0) * copies,
        'density': actual.get('Density'),
        'mass_area': actual.get('Mass_Area'),
        'shell': bool(actual.get('Shell_Flag', 0)),
        'cg': [actual.get('CGx', 0.0), actual.get('CGy', 0.0), actual.get('CGz', 0.0)],
        'units': 'Native model mass and length units; component mass is divided across symmetry copies.',
    }


def add_pod(name, length, max_width, x=0.0, y=0.0, z=0.0):
    g = _api("AddGeom")("POD", "")
    _api("SetGeomName")(g, name)
    _set(g, "Length", "Design", float(length))
    _set(g, "FineRatio", "Design", float(length)/float(max_width))
    for key, value in (("X_Rel_Location", x), ("Y_Rel_Location", y), ("Z_Rel_Location", z)):
        if value:
            _set(g, key, "XForm", float(value))
    _api("Update")()
    return {"geom_id": g, "id": g, "name": name}


def add_control_surface(geom_id, name, u_start=0.2, u_end=0.8, chord_frac=0.25,
                        mode="pitch", group_name=None, cs_group=None):
    """Create a control SubSurf and bind it to one or two VSPAERO groups.

    ``mode='elevon'`` creates a symmetric pitch group and an antisymmetric roll
    group that both drive the same surface, so a flying wing can be trimmed and
    rolled without ambiguous gain signs.
    """
    if not 0 <= u_start < u_end <= 1 or not 0 < chord_frac < 1:
        raise ValueError('Invalid control surface bounds')
    aliases = {
        'elevator': 'pitch',
        'aileron': 'roll',
        'rudder': 'yaw',
        'flap': 'pitch',
        'symmetric': 'pitch',
        'antisymmetric': 'roll',
    }
    mode = aliases.get(str(mode).strip().lower(), str(mode).strip().lower())
    if mode not in ('pitch','roll','yaw','elevon'):
        raise ValueError('Unknown control mode')
    if mode == 'elevon' and cs_group is not None:
        raise ValueError('An elevon needs two new groups; do not pass cs_group')
    copies = vsp.GetTotalNumSurfs(geom_id)//vsp.GetNumMainSurfs(geom_id)
    if copies > 2: raise ValueError('Multiple symmetry planes need explicit native per-copy gains')
    # Validate before the first native mutation: a rejected mode must not leave
    # a stray SubSurf in the frozen candidate.
    ss = _api("AddSubSurf")(geom_id, vsp.SS_CONTROL, 0)
    vsp.SetSubSurfName(ss, name)
    for key, value in {'UStart': u_start, 'UEnd': u_end, 'Length_C_Start': chord_frac}.items():
        _write_parm(_parm(ss, key, 'SS_Control'), value)
    label = group_name or name
    if mode == 'elevon':
        definitions = [('pitch', label), ('roll', label + '_Roll')]
    else:
        definitions = [(mode, label)]
    groups = []
    for role, group_label in definitions:
        group = cs_group or _api("AddVSPAEROControlSurfaceGroup")()
        for copy in range(copies):
            _api("AddSubSurfToCSGroup")(group, ss, copy)
        _api("SetVSPAEROControlGroupNameByID")(group_label, group)
        vsp.Update()
        gains = []
        for copy in range(copies):
            gain = -1 if copy == 1 and role not in ('roll','antisymmetric') else 1
            _write_parm(_parm(group, 'Surf_%s_%d_Gain' % (ss, copy), 'ControlSurfaceGroup'), gain)
            gains.append(gain)
        groups.append({'group_id': group, 'group_name': group_label, 'role': role, 'gains': gains})
    _api("Update")()
    first = groups[0]
    return {"geom_id": geom_id, "id": geom_id, "subsurface_id": ss, "group_id": first['group_id'],
            "group_name": first['group_name'], "mode": mode, "gains": first['gains'],
            "groups": groups, "u_start": u_start, "u_end": u_end, "chord_frac": chord_frac}


_VSPAERO_SETTINGS = ('Sref', 'bref', 'cref', 'Xcg', 'Ycg', 'Zcg', 'Vinf',
                     'MachStart', 'BetaStart', 'ReCref', 'Rho', 'RefFlag', 'WakeNumIter',
                     'GeomSet', 'ThinGeomSet')
_VSPAERO_BY_NORMALIZED = {re.sub(r'[^a-z0-9]', '', name.lower()): name
                          for name in _VSPAERO_SETTINGS}
_VSPAERO_ALIASES = {
    'mach': 'MachStart',
    'beta': 'BetaStart',
    'betastart': 'BetaStart',
    'rec': 'ReCref',
    'rec_ref': 'ReCref',
    'reynolds': 'ReCref',
    'wake_iters': 'WakeNumIter',
    'wakeiter': 'WakeNumIter',
    'wakeiters': 'WakeNumIter',
    'geomset': 'GeomSet',
    'geometry_set': 'GeomSet',
    'thin_geom_set': 'ThinGeomSet',
    'ref': 'RefFlag',
}


def vspaero_settings(keys=None):
    """Read VSPAERO reference/CG/flight settings with native readback.

    Use this instead of probing containers or ordinary geometry parameters.
    """
    container = _find_container("VSPAEROSettings")
    names = tuple(keys) if keys is not None else _VSPAERO_SETTINGS
    settings = {}
    for name in names:
        parm = _api("FindParm")(container, name, "VSPAERO")
        if parm:
            settings[name] = _api("GetParmVal")(parm)
    if not settings:
        raise ValueError('No requested VSPAERO settings exist in the native container')
    return settings


def _classify_vspaero_geometry_types(types):
    """Split native geometry types into thin lifting surfaces and thick bodies."""
    thin, thick = [], []
    for geom_id, geom_type in types.items():
        if str(geom_type).upper() == 'WING':
            thin.append(geom_id)
        else:
            thick.append(geom_id)
    return thin, thick


def _reserve_vspaero_set(name, members):
    """Create or refresh a named user set without overwriting another set."""
    names = [vsp.GetSetName(index) for index in range(vsp.GetNumSets())]
    if name in names:
        index = names.index(name)
    else:
        index = next((
            candidate for candidate in range(3, vsp.GetNumSets())
            if not vsp.GetGeomSetAtIndex(candidate)
        ), None)
        if index is None:
            raise ValueError(
                'VSPAERO VLM needs an empty user geometry set for %s; '
                'create one or pass explicit GeomSet/ThinGeomSet.' % name)
        vsp.SetSetName(index, name)
    for geom_id in vsp.FindGeoms():
        vsp.SetSetFlag(geom_id, index, False)
    for geom_id in members:
        vsp.SetSetFlag(geom_id, index, True)
    vsp.Update()
    actual = set(vsp.GetGeomSetAtIndex(index))
    if actual != set(members):
        raise ValueError('Native geometry set %s did not read back exactly' % name)
    return index


def configure_vspaero(mode=None, **values):
    """Write normalized VSPAERO settings atomically and verify native readback.

    Key case and underscores are ignored (``machstart``, ``MachStart`` and
    ``mach`` are equivalent). ``mode='vlm'`` selects only thin lifting
    surfaces, excluding thick bodies. ``mode='hybrid'`` explicitly couples thick
    bodies and thin surfaces; ``mode='panel'`` selects body panels. Explicit
    geometry sets override automatic selection.
    """
    container = _find_container("VSPAEROSettings")
    requests = {}
    explicit_sets = set()
    if mode is not None:
        selected = str(mode).strip().lower().replace('-', '_')
        modes = {
            'vlm': {'GeomSet': -1.0, 'ThinGeomSet': 0.0},
            'thin': {'GeomSet': -1.0, 'ThinGeomSet': 0.0},
            'hybrid': {'GeomSet': -1.0, 'ThinGeomSet': 0.0},
            'panel': {'GeomSet': 0.0, 'ThinGeomSet': -1.0},
            'thick': {'GeomSet': 0.0, 'ThinGeomSet': -1.0},
        }
        if selected not in modes:
            raise ValueError("VSPAERO mode must be 'vlm', 'hybrid' or 'panel'")
        requests.update(modes[selected])
    for key, value in values.items():
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
            raise ValueError('VSPAERO setting %s needs a finite numeric value' % key)
        normalized = re.sub(r'[^a-z0-9]', '', str(key).lower())
        canonical = _VSPAERO_ALIASES.get(str(key).lower(), _VSPAERO_BY_NORMALIZED.get(normalized))
        if canonical is None:
            raise ValueError(
                'VSPAERO setting not found: %s. Available: %s'
                % (key, ', '.join(_VSPAERO_SETTINGS)))
        if canonical in requests and canonical not in {'GeomSet', 'ThinGeomSet'} and not math.isclose(requests[canonical], float(value)):
            raise ValueError('Conflicting VSPAERO values for %s' % canonical)
        if canonical in {'GeomSet', 'ThinGeomSet'}:
            explicit_sets.add(canonical)
        requests[canonical] = float(value)
    if not requests:
        raise ValueError('Provide at least one VSPAERO setting or mode')
    selected = str(mode).strip().lower().replace('-', '_') if mode is not None else None
    geometry_sets = None
    if selected in {'vlm', 'thin', 'hybrid'} and not explicit_sets:
        types = {geom_id: vsp.GetGeomTypeName(geom_id) for geom_id in vsp.FindGeoms()}
        thin, thick = _classify_vspaero_geometry_types(types)
        if not thin:
            raise ValueError(
                "VSPAERO lifting-surface modes require at least one WING; use mode='panel' "
                'or provide explicit geometry sets for a thick-only model')
        if thick:
            thin_index = _reserve_vspaero_set('WebVSP_VLM_Thin', thin)
            thick_index = (_reserve_vspaero_set('WebVSP_VLM_Thick', thick)
                           if selected == 'hybrid' else -1)
            requests['GeomSet'] = float(thick_index)
            requests['ThinGeomSet'] = float(thin_index)
            geometry_sets = {
                'strategy': 'hybrid' if selected == 'hybrid' else 'thin_only',
                'thick': {'set': thick_index, 'geometries': thick if selected == 'hybrid' else []},
                'excluded_thick_bodies': [] if selected == 'hybrid' else thick,
                'reason': ('Explicit thick/thin potential-flow coupling.' if selected == 'hybrid'
                           else 'Thick-body parasite drag requires ParasiteDrag; use hybrid for coupling.'),
                'thin': {'set': thin_index, 'geometries': thin},
            }
        else:
            geometry_sets = {'strategy': 'thin_only', 'thin': {'set': 0, 'geometries': thin}}
    if mode is not None and requests.get('GeomSet') == requests.get('ThinGeomSet'):
        requests['GeomSet' if selected in {'vlm', 'thin', 'hybrid'} else 'ThinGeomSet'] = -1.0
    # Resolve every parameter before changing any setting.
    parameters = {name: _parm(container, name, 'VSPAERO') for name in requests}
    for name, parm in parameters.items():
        lower = _api("GetParmLowerLimit")(parm)
        upper = _api("GetParmUpperLimit")(parm)
        value = requests[name]
        if value < lower or value > upper:
            raise ValueError('VSPAERO %s=%s is outside native limits %s..%s'
                             % (name, value, lower, upper))
    written = {name: _write_parm(parm, requests[name]) for name, parm in parameters.items()}
    _api("Update")()
    for name, parm in parameters.items():
        current = _api("GetParmVal")(parm)
        if not math.isclose(current, written[name], rel_tol=1e-6, abs_tol=1e-8):
            raise ValueError('VSPAERO %s changed after native update: %s != %s'
                             % (name, current, written[name]))
    if mode is not None:
        written['mode'] = selected
    if geometry_sets is not None:
        written['geometry_sets'] = geometry_sets
    return written


def set_control_deflections(angles):
    """Apply simultaneous group-ID or unique group-name commands, in degrees."""
    groups = vsp.GetControlSurfaceGroupIDVec()
    resolved = {}
    for key, value in angles.items():
        matches = [g for g in groups if g == key or vsp.GetVSPAEROControlGroupNameByID(g) == key]
        if len(matches) != 1:
            raise ValueError('Control group ID/name must resolve uniquely: %s' % key)
        if matches[0] in resolved:
            raise ValueError('Duplicate command for the same control group')
        resolved[matches[0]] = value
    # Resolve and validate the entire command before the first write.
    for group, value in resolved.items():
        if isinstance(value,bool) or not isinstance(value,(float,int)) or not math.isfinite(value) or abs(value) > 90:
            raise ValueError('Control command must be finite degrees within +/-90')
    for group, value in resolved.items():
        _write_parm(_parm(group, 'DeflectionAngle', 'ControlSurfaceGroup'), value)
    vsp.Update()
    return resolved


def _direct_children(geom_id):
    try:
        return [str(child) for child in (_api('GetGeomChildren')(geom_id) or [])]
    except Exception:
        return []


def _descendants(geom_id):
    result = []
    pending = list(_direct_children(geom_id))
    seen = set()
    while pending:
        child = pending.pop(0)
        if child in seen:
            raise ValueError('Native geometry hierarchy contains a cycle at %s' % child)
        seen.add(child)
        result.append(child)
        pending.extend(_direct_children(child))
    return result


def _xform_readback(geom_id):
    return {name: _get(geom_id, name, 'XForm') for name in (
        'X_Rel_Location', 'Y_Rel_Location', 'Z_Rel_Location',
        'X_Rel_Rotation', 'Y_Rel_Rotation', 'Z_Rel_Rotation',
    )}


def _bbox_readback(geom_id):
    try:
        lower = _api('GetGeomBBoxMin')(geom_id, 0, True)
        upper = _api('GetGeomBBoxMax')(geom_id, 0, True)
        return {'min': [float(value) for value in lower],
                'max': [float(value) for value in upper],
                'scope': 'main_surface_0'}
    except Exception:
        return None


def translate_geometry(geom_id, dx=0.0, dy=0.0, dz=0.0, include_details=False):
    """Translate one native geometry and report attached descendants unchanged in topology.

    The helper writes the native relative X/Y/Z location as one update. It never
    changes a parent relationship or an attachment mode. Attached descendants
    follow the native hierarchy; their readback is included for verification.
    """
    if geom_id not in set(_api('FindGeoms')()):
        raise ValueError('translate_geometry needs a geom_id from model_summary/FindGeoms')
    deltas = {'X_Rel_Location': float(dx), 'Y_Rel_Location': float(dy), 'Z_Rel_Location': float(dz)}
    if not all(math.isfinite(value) for value in deltas.values()):
        raise ValueError('Translation values must be finite')
    if not any(deltas.values()):
        raise ValueError('Provide a nonzero translation')
    try:
        parent = str(_api('GetGeomParent')(geom_id) or '')
    except Exception:
        parent = ''
    descendants = _descendants(geom_id)
    topology = {child: _direct_children(child) for child in descendants}
    before = {
        child: {'xform': _xform_readback(child), 'bbox': _bbox_readback(child)}
        for child in descendants
    }
    requested = {}
    parameters = {}
    for name, delta in deltas.items():
        parameter = _parm(geom_id, name, 'XForm')
        current = _api('GetParmVal')(parameter)
        if not isinstance(current, (int, float)) or not math.isfinite(current):
            raise ValueError('Native %s is not a finite translation' % name)
        requested[name] = current + delta
        parameters[name] = parameter
    for name, parameter in parameters.items():
        _api('SetParmVal')(parameter, requested[name])
    _api('Update')()
    actual = {name: _api('GetParmVal')(parameter) for name, parameter in parameters.items()}
    if any(not math.isclose(actual[name], requested[name], rel_tol=1e-6, abs_tol=1e-8)
           for name in requested):
        raise ValueError('Native geometry translation did not read back: %r != %r' % (actual, requested))
    try:
        after_parent = str(_api('GetGeomParent')(geom_id) or '')
    except Exception:
        after_parent = ''
    after_topology = {child: _direct_children(child) for child in descendants}
    if parent != after_parent or topology != after_topology:
        raise ValueError('Native geometry topology changed during translation')
    expected_bbox_delta = [float(dx), float(dy), float(dz)]

    def child_result(child):
        after = {'xform': _xform_readback(child), 'bbox': _bbox_readback(child)}
        before_bbox, after_bbox = before[child]['bbox'], after['bbox']
        followed = None
        actual_delta = None
        if before_bbox and after_bbox:
            actual_delta = [after_bbox['min'][axis] - before_bbox['min'][axis] for axis in range(3)]
            followed = all(math.isclose(actual_delta[axis], expected_bbox_delta[axis],
                                        rel_tol=1e-6, abs_tol=1e-7) for axis in range(3))
        row = {'geom_id': child, 'bbox_delta': actual_delta, 'followed_parent': followed}
        if include_details:
            row.update(before=before[child], after=after)
        return row

    descendant_rows = [child_result(child) for child in descendants]
    followed_rows = [row for row in descendant_rows if row['followed_parent'] is True]
    unfollowed_ids = [row['geom_id'] for row in descendant_rows if row['followed_parent'] is not True]
    return {
        'geom_id': geom_id,
        'requested_delta': {'x': float(dx), 'y': float(dy), 'z': float(dz)},
        'location': actual,
        'parent_id': parent,
        'descendant_geometries': followed_rows,
        'followed_count': len(followed_rows),
        'unfollowed_descendant_ids': unfollowed_ids,
        'descendant_policy': (
            'Only listed descendant_geometries followed the native translation. '
            'unfollowed_descendant_ids retained their native transforms and must not be moved manually.'
        ),
        'topology_preserved': True,
    }


def model_summary():
    """Native geometry and key dimensions; no aerodynamic claims."""
    result = {"geometries": [], "wing": None, "wings": [], "control_surfaces": [], "vspaero": {}, 'warnings': []}
    surfaces = []
    for geom in _api("FindGeoms")():
        item = {"id": geom, "name": _api("GetGeomName")(geom), "type": _api("GetGeomTypeName")(geom)}
        try:
            lo = _api("GetGeomBBoxMin")(geom, 0, True)
            hi = _api("GetGeomBBoxMax")(geom, 0, True)
            item["bbox"] = {"min": [float(value) for value in lo],
                            "max": [float(value) for value in hi], "scope":"main_surface_0"}
        except Exception as error:
            result['warnings'].append('Bounding box unavailable for %s: %s' % (geom,error))
        try:
            parent = str(_api('GetGeomParent')(geom) or '')
            if parent and parent != 'NONE':
                item['parent_id'] = parent
        except Exception:
            pass
        children = _direct_children(geom)
        if children:
            item['child_ids'] = children
            item['children'] = children
        item['children'] = item.get('children', [])
        xform = {name: value for name, value in _xform_readback(geom).items()
                 if value is not None and abs(value) > 1e-12}
        if xform:
            item['xform'] = xform
        item['origin'] = [
            _get(geom, 'X_Rel_Location', 'XForm') or 0.0,
            _get(geom, 'Y_Rel_Location', 'XForm') or 0.0,
            _get(geom, 'Z_Rel_Location', 'XForm') or 0.0,
        ]
        item['parent'] = item.get('parent_id')
        result["geometries"].append(item)
        if item["type"].lower() == "wing":
            dimensions = {
                "id": geom,
                "name": item['name'],
                "span": _get(geom, "TotalSpan", "WingGeom"),
                "area": _get(geom, "TotalArea", "WingGeom"),
                "ar": _get(geom, "TotalAR", "WingGeom"),
                "mac": _get(geom, "MAC", "WingGeom"),
            }
            try:
                dimensions['airfoils'] = airfoil_profile(geom)['stations']
            except Exception as error:
                dimensions['airfoils'] = None
                result['warnings'].append('Airfoil profile unavailable for %s: %s' % (geom, error))
            result['wings'].append(dimensions)
            if result['wing'] is None or (dimensions['area'] or 0) > (result['wing']['area'] or 0):
                result['wing'] = dimensions
        main = vsp.GetNumMainSurfs(geom)
        item['instances'] = vsp.GetTotalNumSurfs(geom)//main if main else 0
        for sub in _api("GetSubSurfIDVec")(geom):
            result["control_surfaces"].append({"geom_id": geom, "subsurface_id": sub,
                                                "type": _api("GetSubSurfType")(sub),
                                                "name": _api("GetSubSurfName")(sub)})
            surfaces.append((sub, item['instances']))
    result['control_groups'] = []
    for group in vsp.GetControlSurfaceGroupIDVec():
        parameters = {}
        for name in ('DeflectionAngle', 'ActiveFlag'):
            parm = _api("FindParm")(group, name, 'ControlSurfaceGroup')
            if parm:
                parameters[name] = _api("GetParmVal")(parm)
        for sub, copies in surfaces:
            for copy in range(copies):
                name = 'Surf_%s_%d_Gain' % (sub, copy)
                parm = _api("FindParm")(group, name, 'ControlSurfaceGroup')
                if parm:
                    parameters[name] = _api("GetParmVal")(parm)
        result['control_groups'].append({'id': group, 'name': vsp.GetVSPAEROControlGroupNameByID(group),
                                         'parameters': parameters})
    try:
        container = _find_container("VSPAEROSettings")
        for key in ("Sref", "bref", "cref", "Xcg", "Ycg", "Zcg", "Vinf", "MachStart",
                    "ReCref", "RefFlag", "WakeNumIter", "GeomSet", "ThinGeomSet"):
            parm = _api("FindParm")(container, key, "VSPAERO")
            if parm:
                result["vspaero"][key] = _api("GetParmVal")(parm)
    except Exception as error:
        result['warnings'].append('VSPAERO settings unavailable: %s' % error)
    result['actuator_disks'] = [
        {'id':disk, 'geom_id':vsp.GetActuatorDiskGeomID(disk),
         **{name:_get(disk,name,'Rotor') for name in ('RotorRPM','RotorCT','RotorCP')}}
        for disk in vsp.GetActuatorDiskIDVec()
    ]
    return result


def _write_parm(parm, value):
    if not parm or not isinstance(value,(float,int)) or not math.isfinite(value):
        raise ValueError('Missing parameter or non-finite value')
    vsp.SetParmValUpdate(parm,value)
    actual = vsp.GetParmVal(parm)
    if not math.isclose(actual,value,rel_tol=1e-6,abs_tol=1e-8):
        raise ValueError('Native parameter readback differs: %s != %s' % (actual,value))
    return actual


add_boom = add_pod


def api_hint(error):
    text = str(error)
    names = re.findall(r"(?:attribute |name )['\"]([A-Za-z_]\w*)['\"]|\b([A-Z][A-Za-z]+)\(", text)
    hints = []
    if 'GetGeom' in text or 'GetBoundingBox' in text:
        hints.append("use vk.model_summary()['geometries'] for IDs, hierarchy, XForm and bbox; GetGeom is not part of the browser facade")
    if 'GetXSecPnt' in text or 'GetAirfoilUpperPnts' in text or 'GetAirfoilLowerPnts' in text:
        hints.append("use vk.airfoil_profile(geom_id, include_points=True); coordinate arrays are available only for file/points sections")
    if re.search(r"Can't Find XSecSurf|Invalid xsec_surf", text, re.I):
        hints.append("that value is not an XSecSurf ID; get one with vsp.GetXSecSurf(geom_id, 0) from a geometry ID")
    if re.search(r'Geom not found|Invalid geom_id', text, re.I):
        hints.append("that value is not a geometry ID; use vk.model_summary() or vsp.FindGeoms() and keep XSec/SubSurf/Parm IDs on their own APIs")
    if 'No module named' in text and "'vsp'" in text:
        hints.append("use import openvsp as vsp; the short import vsp alias is also provided")
    for pair in names[-2:]:
        name = next((n for n in pair if n),'')
        matches = [name] if callable(getattr(vsp,name,None)) else difflib.get_close_matches(name,dir(vsp),n=5,cutoff=.5)
        for match in matches:
            try: hints.append(match+str(inspect.signature(getattr(vsp,match))))
            except (TypeError,ValueError): hints.append(match)
    return 'Native API hints: '+ '; '.join(dict.fromkeys(hints)) if hints else ''


def find_api(keyword=""):
    text = str(keyword).lower()
    native = {name for name in dir(vsp) if not name.startswith("_") and text in name.lower()}
    helpers = {
        'vk.' + name for name, value in globals().items()
        if callable(value) and not name.startswith('_')
        and getattr(value, '__module__', '') == __name__ and text in name.lower()
    }
    return sorted(native | helpers)


def find_parms(geom_id, keyword=""):
    text = str(keyword).lower()
    rows = []
    for parm in _api("GetGeomParmIDs")(geom_id):
        name = _api("GetParmName")(parm)
        group = _api("GetParmGroupName")(parm)
        if text and text not in name.lower() and text not in group.lower():
            continue
        rows.append({"id": parm, "name": name, "group": group, "value": _api("GetParmVal")(parm)})
    return rows
