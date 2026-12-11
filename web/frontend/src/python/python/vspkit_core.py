"""Core native OpenVSP helpers, readback primitives, and batch execution context."""
from __future__ import annotations

import difflib
import math
import sys
from contextlib import nullcontext

import openvsp as _openvsp


class _VspProxy:
    def _target(self):
        facade = sys.modules.get("vspkit")
        override = getattr(facade, "vsp", None) if facade is not None else None
        return _openvsp if override is None or override is self else override

    def __getattr__(self, name):
        return getattr(self._target(), name)

    def __dir__(self):
        return dir(self._target())


vsp = _VspProxy()


def _api(name):
    fn = getattr(vsp, name, None)
    if fn is None:
        matches = difflib.get_close_matches(name, dir(vsp), n=5, cutoff=0.55)
        hint = (" Did you mean: " + ", ".join(matches)) if matches else ""
        raise AttributeError(f"openvsp has no {name}.{hint}")
    return fn


def _vspaero_settings_id():
    fn = getattr(vsp, "GetVSPAEROSettingsID", None)
    if callable(fn):
        cid = fn()
        if cid:
            return cid
    cid = vsp.FindContainer("VSPAEROSettings", 0)
    if cid:
        return cid
    # Older / NASA Hangar .vsp3 models often name the VSPAERO settings container "Default".
    for candidate in _api("FindContainers")():
        if _api("FindParm")(candidate, "MachStart", "VSPAERO") or _api("FindParm")(candidate, "Sref", "VSPAERO"):
            return candidate
    return ""


def _batch_active():
    fn = getattr(vsp, "_batch_active", None)
    return bool(fn()) if callable(fn) else False


def batch():
    """Buffer consecutive independent OpenVSP calls into liveApiBatch RPCs.

    On Pyodide/WASM, collapses cross-thread Atomics.wait round-trips into single
    engine turns while preserving sequential consistency and error reporting.
    On native/desktop OpenVSP, degrades seamlessly to direct native execution.
    """
    fn = getattr(vsp, "batch", None)
    return fn() if callable(fn) else nullcontext()


def _symmetry_mask(sym):
    aliases = {'x': 'xz', 'y': 'xy', 'z': 'yz'}
    normalized = aliases.get(str(sym).strip().lower(), str(sym).strip().lower())
    masks = {'none': 0, 'xz': vsp.SYM_XZ, 'xy': vsp.SYM_XY, 'yz': vsp.SYM_YZ}
    if normalized not in masks:
        raise ValueError('sym must be none, x/xz, y/xy or z/yz')
    return normalized, masks[normalized]


def _parse_symmetry(sym, rot_n=None):
    """Parse planar ('none'|'xz'|'xy'|'yz') or axial rotational ('rot_x'|'rot_y'|'rot_z') symmetry."""
    normalized = str(sym).strip().lower()
    axial_map = {
        'rot_x': getattr(vsp, 'SYM_ROT_X', 8),
        'rot_y': getattr(vsp, 'SYM_ROT_Y', 16),
        'rot_z': getattr(vsp, 'SYM_ROT_Z', 32),
    }
    if normalized in axial_map:
        if rot_n is None or isinstance(rot_n, bool) or not isinstance(rot_n, int) or not 2 <= rot_n <= 64:
            raise ValueError('Axial rotational symmetry requires integer rot_n in 2..64')
        return normalized, 0, axial_map[normalized], rot_n
    if rot_n is not None:
        raise ValueError('rot_n is only valid with axial symmetry sym="rot_x"|"rot_y"|"rot_z"')
    norm_p, planar_mask = _symmetry_mask(sym)
    return norm_p, planar_mask, 0, None


def _unwrap_geom_id(item):
    if isinstance(item, dict):
        if isinstance(item.get('geom_id'), str) and item['geom_id']:
            return item['geom_id']
        if isinstance(item.get('id'), str) and item['id'] and not any(
            k in item for k in ('subsurface_id', 'group_id', 'disk_id', 'xsec_id', 'result_id')
        ):
            return item['id']
    if isinstance(item, str) and item:
        # OpenVSP native IDs are 10-char uppercase ASCII strings; skip lookup on that hot path.
        if not (len(item) == 10 and item.isascii() and item.isalpha() and item.isupper()):
            find_by_name = getattr(vsp, "FindGeomsWithName", None)
            if callable(find_by_name):
                try:
                    matches = find_by_name(item)
                    if (
                        isinstance(matches, (list, tuple))
                        and len(matches) == 1
                        and isinstance(matches[0], str)
                        and matches[0]
                    ):
                        return matches[0]
                except Exception:
                    pass
    return item


def _finite_number(raw, label):
    if isinstance(raw, bool):
        raise ValueError(f'{label} must be a finite number, not bool')
    val = float(raw)
    if not math.isfinite(val):
        raise ValueError(f'{label} must be finite')
    return val


def _parse_vec3(value, label):
    if isinstance(value, dict):
        unknown = sorted(set(value) - {'x', 'y', 'z'})
        if unknown:
            raise ValueError(f'{label} dict has unknown keys {unknown}; allowed: x, y, z')
        return (
            _finite_number(value.get('x', 0.0), f'{label}.x'),
            _finite_number(value.get('y', 0.0), f'{label}.y'),
            _finite_number(value.get('z', 0.0), f'{label}.z'),
        )
    if isinstance(value, (list, tuple)) and len(value) == 3:
        return (
            _finite_number(value[0], f'{label}[0]'),
            _finite_number(value[1], f'{label}[1]'),
            _finite_number(value[2], f'{label}[2]'),
        )
    raise ValueError(f'{label} requires a 3-element (x, y, z) sequence or {{x, y, z}} dict')


def _resolve_pose(x=0.0, y=0.0, z=0.0, rotate_x=0.0, rotate_y=0.0, rotate_z=0.0, *, position=None, rotation=None):
    """Unify scalar x/y/z + rotate_x/y/z with tuple/dict position + rotation."""
    sx, sy, sz = _finite_number(x, 'x'), _finite_number(y, 'y'), _finite_number(z, 'z')
    srx, sry, srz = (
        _finite_number(rotate_x, 'rotate_x'),
        _finite_number(rotate_y, 'rotate_y'),
        _finite_number(rotate_z, 'rotate_z'),
    )
    if position is not None:
        px, py, pz = _parse_vec3(position, 'position')
        if any(abs(v) > 1e-12 for v in (sx, sy, sz)):
            raise ValueError('Pass either position=(x, y, z) or scalar x/y/z, not both')
    else:
        px, py, pz = sx, sy, sz
    if rotation is not None:
        rx, ry, rz = _parse_vec3(rotation, 'rotation')
        if any(abs(v) > 1e-12 for v in (srx, sry, srz)):
            raise ValueError('Pass either rotation=(rx, ry, rz) or scalar rotate_x/rotate_y/rotate_z, not both')
    else:
        rx, ry, rz = srx, sry, srz
    return (px, py, pz), (rx, ry, rz)


def _geom_type(geom_id):
    gid = _unwrap_geom_id(geom_id)
    if not isinstance(gid, str) or not gid:
        raise ValueError(f'Expected a native geometry ID, got {geom_id!r}')
    return str(_api("GetGeomTypeName")(gid)).upper()


def _geometry_copies(geom_id):
    geom_id = _unwrap_geom_id(geom_id)
    mains = _api("GetNumMainSurfs")(geom_id)
    total = _api("GetTotalNumSurfs")(geom_id)
    if not isinstance(mains, int) or not isinstance(total, int) or mains <= 0 or total < mains:
        raise ValueError('Could not read native symmetry copy count')
    return total // mains


def _readback_ok(group, name, requested, actual):
    if not isinstance(actual, (int, float)):
        return False
    # OpenVSP natively quantizes Shape/Tess_W to 4k+1 (wings) or 8k+1 (fuselage/stack/prop, min 5).
    if group == "Shape" and name == "Tess_W":
        return actual >= 5 and abs(actual - requested) <= 8.0
    return abs(actual - requested) <= 1e-6 * max(1.0, abs(requested))


def _set(geom_id, name, group, value):
    geom_id = _unwrap_geom_id(geom_id)
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        raise ValueError('A finite numeric parameter value is required')
    val = float(value)
    if _batch_active() and hasattr(vsp, "_batch_execute"):
        return _set_many(geom_id, [(name, group, val)], update=True, verify=True)[(group, name)]
    parm = _api("FindParm")(geom_id, name, group)
    if not parm:
        raise ValueError(f"native parameter not found: {group}/{name}")
    _api("SetParmValUpdate")(parm, val)
    actual = _api("GetParmVal")(parm)
    if not _readback_ok(group, name, val, actual):
        raise ValueError(f"native readback mismatch for {group}/{name}: requested {val}, got {actual}")
    return actual


def _set_many(geom_id, items, *, update=True, verify=True):
    """Write a sequence of (name, group, value) tuples and verify native readback."""
    geom_id = _unwrap_geom_id(geom_id)
    validated = []
    for name, group, value in items:
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
            raise ValueError(f'A finite numeric parameter value is required for {group}/{name}')
        validated.append((name, group, float(value)))
    if not validated:
        return {}
    if _batch_active() and hasattr(vsp, "_batch_execute"):
        pids = vsp._batch_execute([
            {'op': 'live_parm_find', 'container_id': geom_id, 'key': f'{group}\x1f{name}'}
            for name, group, _ in validated
        ])
        for (name, group, _), pid in zip(validated, pids, strict=False):
            if not pid:
                raise ValueError(f"native parameter not found: {group}/{name}")
        set_op = 'live_parm_set_update' if update else 'live_parm_set_by_id'
        calls = [
            {'op': set_op, 'parm_id': pid, 'value': val}
            for pid, (_, _, val) in zip(pids, validated, strict=False)
        ]
        read_offset = len(calls)
        if verify:
            calls.extend({'op': 'live_parm_value_by_id', 'parm_id': pid} for pid in pids)
        res = vsp._batch_execute(calls)
        out = {}
        for i, (name, group, val) in enumerate(validated):
            actual = res[read_offset + i] if verify else res[i]
            if verify and not _readback_ok(group, name, val, actual):
                raise ValueError(f"native readback mismatch for {group}/{name}: requested {val}, got {actual}")
            out[(group, name)] = actual
        return out
    out = {}
    for name, group, val in validated:
        out[(group, name)] = _set(geom_id, name, group, val)
    return out


def _get(geom_id, name, group):
    geom_id = _unwrap_geom_id(geom_id)
    parm = _api("FindParm")(geom_id, name, group)
    return _api("GetParmVal")(parm) if parm else None


def _get_many(geom_id, items):
    """Read a sequence of (name, group) pairs in minimal bridge round-trips."""
    geom_id = _unwrap_geom_id(geom_id)
    pairs = list(items)
    if not pairs:
        return {}
    if _batch_active() and hasattr(vsp, "_batch_execute"):
        find_calls = [
            {'op': 'live_parm_find', 'container_id': geom_id, 'key': f'{group}\x1f{name}'}
            for name, group in pairs
        ]
        parm_ids = vsp._batch_execute(find_calls)
        present = [(i, pid) for i, pid in enumerate(parm_ids) if pid]
        values = {}
        if present:
            read_calls = [{'op': 'live_parm_value_by_id', 'parm_id': pid} for _, pid in present]
            read_vals = vsp._batch_execute(read_calls)
            for (idx, _), val in zip(present, read_vals, strict=False):
                values[idx] = val
        return {(group, name): values.get(i) for i, (name, group) in enumerate(pairs)}
    return {(group, name): _get(geom_id, name, group) for name, group in pairs}


def _parm(container, name, group):
    container = _unwrap_geom_id(container)
    parm = _api("FindParm")(container, name, group)
    if not parm:
        raise ValueError(f"native parameter not found: {group}/{name}")
    return parm


def _container_parm_map(container):
    """Build a single-scan lookup of (display_group, name) -> parm_id for a container and its sub-containers."""
    rows = []
    for pid in _api("FindContainerParmIDs")(container):
        rows.append((_api("GetParmDisplayGroupName")(pid) or "", _api("GetParmName")(pid), pid))
    return rows


def _lookup_container_parm(parm_rows, name, group_prefix=None, container_label=""):
    """Resolve a unique Parm ID from a pre-scanned `_container_parm_map` list."""
    matches = [
        pid for dg, pname, pid in parm_rows
        if pname == name and (
            group_prefix is None or dg == group_prefix or dg.startswith(group_prefix + "_")
        )
    ]
    if len(matches) != 1:
        raise ValueError(
            f"native parameter {group_prefix or '*'}/{name} in container {container_label} "
            f"has {len(matches):d} matches"
        )
    return matches[0]


def _container_parm(container, name, group_prefix=None):
    """Find a unique native Parm ID inside a container and its sub-containers by name and group prefix.

    OpenVSP sub-containers (XSecCurve_k, Chevron_k, Close_k, Trim_k, Cap_k, SS_Rectangle_k)
    expose indexed display groups via FindContainerParmIDs where FindParm(xsec, name, group)
    cannot traverse sub-container boundaries.
    """
    return _lookup_container_parm(_container_parm_map(container), name, group_prefix, str(container))


def _write_parm(parm, value):
    if not parm or isinstance(value, bool) or not isinstance(value, (float, int)) or not math.isfinite(value):
        raise ValueError('Missing parameter or non-finite value')
    val = float(value)
    vsp.SetParmValUpdate(parm, val)
    actual = vsp.GetParmVal(parm)
    if not math.isclose(actual, val, rel_tol=1e-6, abs_tol=1e-8):
        raise ValueError(f'Native parameter readback differs: {actual} != {val}')
    return actual


def _write_parms_many(pairs, *, update=True, verify=True):
    """Write (parm_id, value) pairs in one batch and verify readback."""
    validated = []
    for parm, value in pairs:
        if not parm or isinstance(value, bool) or not isinstance(value, (float, int)) or not math.isfinite(value):
            raise ValueError('Missing parameter or non-finite value')
        validated.append((parm, float(value)))
    if not validated:
        return []
    if _batch_active() and hasattr(vsp, "_batch_execute"):
        calls = [
            {'op': 'live_parm_set_by_id', 'parm_id': p, 'value': v}
            for p, v in validated
        ]
        if update:
            calls.append({'op': 'live_update'})
        read_offset = len(calls)
        if verify:
            calls.extend({'op': 'live_parm_value_by_id', 'parm_id': p} for p, _ in validated)
        res = vsp._batch_execute(calls)
        actuals = res[read_offset:] if verify else res[:len(validated)]
        if verify:
            for (_, val), actual in zip(validated, actuals, strict=False):
                if not math.isclose(actual, val, rel_tol=1e-6, abs_tol=1e-8):
                    raise ValueError(f'Native parameter readback differs: {actual} != {val}')
        return actuals
    actuals = []
    for parm, val in validated:
        vsp.SetParmVal(parm, val)
    if update:
        _api("Update")()
    for parm, val in validated:
        actual = vsp.GetParmVal(parm)
        if verify and not math.isclose(actual, val, rel_tol=1e-6, abs_tol=1e-8):
            raise ValueError(f'Native parameter readback differs: {actual} != {val}')
        actuals.append(actual)
    return actuals


def _section(geom_id, index):
    geom_id = _unwrap_geom_id(geom_id)
    surf = _api("GetXSecSurf")(geom_id, 0)
    return _api("GetXSec")(surf, index)


def _new_geometry(kind, name, parent="", symmetry=0, *, axial_symmetry=0, rot_n=None):
    parent = _unwrap_geom_id(parent) if parent else ""
    if not isinstance(parent, str) or parent and parent not in vsp.FindGeoms():
        raise ValueError('parent must be an existing geometry ID or an empty string')
    if not isinstance(name, str) or not name.strip():
        raise ValueError('A geometry name is required')
    geom = vsp.AddGeom(kind, parent)
    if not geom:
        raise ValueError('Native AddGeom failed: ' + kind)
    try:
        actual = vsp.GetGeomParent(geom)
        if actual != parent and (parent or actual not in ('', 'NONE')):
            raise ValueError(f'Native geometry parent differs: {actual} != {parent}')
        vsp.SetGeomName(geom, name)
        if vsp.GetGeomName(geom) != name:
            raise ValueError('Native geometry name differs')
        # ConformalGeom inherits its parent's symmetry and rejects overriding Sym_Planar_Flag.
        init_parms = [] if str(kind).upper() == 'CONFORMAL' and parent else [('Sym_Planar_Flag', 'Sym', symmetry)]
        if axial_symmetry and str(kind).upper() != 'CONFORMAL':
            init_parms.append(('Sym_Axial_Flag', 'Sym', axial_symmetry))
            if rot_n is not None:
                init_parms.append(('Sym_Rot_N', 'Sym', int(rot_n)))
        if parent:
            init_parms.extend([
                ('Trans_Attach_Flag', 'Attach', vsp.ATTACH_TRANS_COMP),
                ('Rots_Attach_Flag', 'Attach', vsp.ATTACH_ROT_COMP),
            ])
        _set_many(geom, init_parms)
    except Exception:
        vsp.DeleteGeom(geom)
        raise
    return geom
