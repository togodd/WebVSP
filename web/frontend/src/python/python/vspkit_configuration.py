"""Read and create native parameter links, variable presets and Modes."""
import math
import re

from vspkit_core import _vspaero_settings_id, vsp


def _value(parm):
    if not vsp.ValidParm(parm):
        raise ValueError("Unknown native parameter: " + str(parm))
    return vsp.GetParmVal(parm)


def _matches(actual, expected):
    return math.isclose(actual, expected, rel_tol=1e-8, abs_tol=1e-9)


def adv_links():
    """List the saved native link names, code and parameter bindings."""
    return [
        {
            'name': name, 'index': index, 'code': vsp.GetAdvLinkCode(index),
            'inputs': dict(zip(vsp.GetAdvLinkInputNames(index), vsp.GetAdvLinkInputParms(index), strict=False)),
            'outputs': dict(zip(vsp.GetAdvLinkOutputNames(index), vsp.GetAdvLinkOutputParms(index), strict=False)),
        }
        for index, name in enumerate(vsp.GetAdvLinkNames())
    ]


def add_adv_link(name, inputs, outputs, code):
    """Build and verify an OpenVSP AngelScript link between existing parameter IDs.

    Pass `inputs={var_name: parm_id}`, `outputs={var_name: parm_id}` (obtain IDs via `vsp.GetParm(gid, parm, group)`),
    and AngelScript `code` e.g. `'xw = 0.37 * l;'`.
    """
    if not name or not isinstance(code, str) or not code.strip() or len(code) > 4096:
        raise ValueError("Provide a link name and 1..4096 characters of native code")
    if not inputs or not outputs or len(inputs) + len(outputs) > 24 or inputs.keys() & outputs.keys():
        raise ValueError("Provide disjoint, bounded link input and output variables")
    if any(not re.fullmatch(r'[A-Za-z_]\w*', key, re.ASCII) for key in (*inputs, *outputs)):
        raise ValueError("Link variables must be valid identifiers")
    values = {parm: _value(parm) for parm in (*inputs.values(), *outputs.values())}
    targets = set(outputs.values())
    if len(targets) != len(outputs) or targets & set(inputs.values()):
        raise ValueError("Output parameters must be unique and disjoint from inputs")
    links = adv_links()
    if any(link['name'] == name for link in links):
        raise ValueError("Native advanced link name already exists")
    edges = {}
    driven = set()
    for link in links:
        driven.update(link['outputs'].values())
        for source in link['inputs'].values():
            edges.setdefault(source, set()).update(link['outputs'].values())
    for offset in range(vsp.GetNumParmLinks()):
        link_id = vsp.GetParmLinkID(offset)
        target = vsp.GetParmLinkBParm(link_id)
        driven.add(target)
        edges.setdefault(vsp.GetParmLinkAParm(link_id), set()).add(target)
    if targets & driven:
        raise ValueError("An output already has a native link driver")
    visited, pending = set(), list(targets)
    while pending:
        parm = pending.pop()
        if parm in inputs.values():
            raise ValueError("Native link would create a dependency cycle")
        if parm not in visited:
            visited.add(parm)
            pending.extend(edges.get(parm, ()))
    index = len(links)
    vsp.AddAdvLink(name)
    if list(vsp.GetAdvLinkNames())[index:] != [name]:
        raise ValueError("Native advanced link name did not read back")
    try:
        for variable, parm in inputs.items():
            vsp.AddAdvLinkInput(index, parm, variable)
        for variable, parm in outputs.items():
            vsp.AddAdvLinkOutput(index, parm, variable)
        vsp.SetAdvLinkCode(index, code)
        if not vsp.ValidateAdvLinkParms(index) or not vsp.BuildAdvLinkScript(index):
            raise ValueError("OpenVSP rejected the advanced link script")
        receipt = adv_links()[index]
        if receipt['inputs'] != inputs or receipt['outputs'] != outputs or receipt['code'].strip() != code.strip():
            raise ValueError("Native link bindings or code differ from the request")
        if not all(math.isfinite(_value(parm)) for parm in targets):
            raise ValueError("Native link produced a non-finite result")
        return receipt
    except Exception:
        vsp.DelAdvLink(index)
        for parm in targets:
            vsp.SetParmVal(parm, values[parm])
        vsp.Update()
        raise


def var_presets():
    """List native preset groups, member parameter IDs and saved variants."""
    return [
        {'id': group, 'name': vsp.GetGroupName(group),
         'parameters': list(vsp.GetVarPresetParmIDs(group)),
         'settings': [{'id': setting, 'name': vsp.GetSettingName(setting),
                       'values': list(vsp.GetVarPresetParmVals(setting))}
                      for setting in vsp.GetVarPresetSettings(group)]}
        for group in vsp.GetVarPresetGroups()
    ]


def add_var_preset(name, settings):
    """Create a native preset group from setting names mapped to {parm_id: value}."""
    if not name or not settings or len(settings) > 32:
        raise ValueError("Provide a unique group and 1..32 named settings")
    if any(row['name'] == name for row in var_presets()):
        raise ValueError(
            f"VarPreset group {name!r} already exists on this snapshot; "
            "pass snapshot_ref='blank' when running a full from-scratch build script, or use script_ref + edits."
        )
    parameters = list(next(iter(settings.values())))
    if not 1 <= len(parameters) <= 64:
        raise ValueError("A preset must bind 1..64 native parameters")
    limits = {parm: (vsp.GetParmLowerLimit(parm), vsp.GetParmUpperLimit(parm))
              for parm in parameters if vsp.ValidParm(parm)}
    for setting, values in settings.items():
        if not setting or values.keys() != limits.keys() or any(
            not math.isfinite(value) or not limits[parm][0] <= value <= limits[parm][1]
            for parm, value in values.items()
        ):
            raise ValueError("All variants must specify the same valid parameters within native limits")
    group = vsp.AddVarPresetGroup(name)
    try:
        for parm in parameters:
            vsp.AddVarPresetParm(group, parm)
        if list(vsp.GetVarPresetParmIDs(group)) != parameters:
            raise ValueError("Native preset members differ")
        for name, values in settings.items():
            setting = vsp.AddVarPresetSetting(group, name)
            for parm in parameters:
                vsp.SetVarPresetParmVal(group, setting, parm, values[parm])
            if vsp.GetSettingName(setting) != name or any(
                not _matches(vsp.GetVarPresetParmVal(group, setting, parm), values[parm]) for parm in parameters
            ):
                raise ValueError("Native preset setting did not read back")
        return next(row for row in var_presets() if row['id'] == group)
    except Exception:
        vsp.DeleteVarPresetGroup(group)
        raise


def apply_var_preset(group, setting):
    """Apply a saved setting (by ID or unique human name) and verify each native effective value."""
    groups = list(vsp.GetVarPresetGroups())
    group_id = group
    if group_id not in groups:
        matches = [g for g in groups if vsp.GetGroupName(g) == str(group)]
        if len(matches) == 1:
            group_id = matches[0]
    if group_id not in groups:
        raise ValueError(f"Unknown native preset group {group!r}")
    settings = list(vsp.GetVarPresetSettings(group_id))
    setting_id = setting
    if setting_id not in settings:
        smatches = [s for s in settings if vsp.GetSettingName(s) == str(setting)]
        if len(smatches) == 1:
            setting_id = smatches[0]
    if setting_id not in settings:
        raise ValueError(f"Unknown native preset setting {setting!r} in group {group!r}")
    parms = vsp.GetVarPresetParmIDs(group_id)
    wanted = {parm: vsp.GetVarPresetParmVal(group_id, setting_id, parm) for parm in parms}
    vsp.ApplyVarPresetSetting(group_id, setting_id)
    vsp.Update()
    actual = {parm: _value(parm) for parm in parms}
    if any(not _matches(actual[parm], value) for parm, value in wanted.items()):
        raise ValueError("Native preset readback differs. Check parameter links and driver groups")
    return actual


def _mode(mode):
    return {
        'id': mode, 'name': vsp.GetModeName(mode),
        'geom_set': int(_value(vsp.FindParm(mode, 'NormalSet', 'Sets'))),
        'thin_geom_set': int(_value(vsp.FindParm(mode, 'DegenSet', 'Sets'))),
        'settings': dict(zip(vsp.ModeGetAllGroups(mode), vsp.ModeGetAllSettings(mode), strict=False)),
    }


def modes():
    """List native Modes with thick/thin set indices and preset bindings."""
    return [_mode(mode) for mode in vsp.GetAllModes()]


def add_mode(name, geom_set=-1, thin_geom_set=0, settings=None):
    """Create a Mode using disjoint existing sets and optional group → setting IDs."""
    settings = {} if settings is None else dict(settings)
    if not name or any(mode['name'] == name for mode in modes()):
        raise ValueError("Provide a unique Mode name")
    sets = (geom_set, thin_geom_set)
    if any(type(index) is not int or not -1 <= index < vsp.GetNumSets() for index in sets):
        raise ValueError("Mode must use native set indices or SET_NONE")
    thick, thin = (set(vsp.GetGeomSetAtIndex(index)) if index >= 0 else set() for index in sets)
    if not thick | thin or thick & thin:
        raise ValueError(
            f"Mode requires disjoint sets with geometry (geom_set={geom_set} has {len(thick)} geoms, "
            f"thin_geom_set={thin_geom_set} has {len(thin)} geoms, overlap={len(thick & thin)}; "
            "use geom_set=-1 for thin-only VLM)"
        )
    known = {group['id']: {setting['id'] for setting in group['settings']} for group in var_presets()}
    if any(setting not in known.get(group, ()) for group, setting in settings.items()):
        raise ValueError("Mode preset bindings must pair a group and its setting")
    mode = vsp.CreateAndAddMode(name, *sets)
    try:
        for group, setting in settings.items():
            vsp.ModeAddGroupSetting(mode, group, setting)
        readback = _mode(mode)
        if readback != {'id': mode, 'name': name, 'geom_set': geom_set, 'thin_geom_set': thin_geom_set, 'settings': settings}:
            raise ValueError("Native Mode differs from requested sets or preset bindings")
        return readback
    except Exception:
        vsp.DelMode(mode)
        raise


def bind_vspaero_mode(mode):
    """Select a native geometry Mode for VSPAERO and verify the active binding."""
    if isinstance(mode, dict) and isinstance(mode.get('id'), str):
        mode = mode['id']
    if mode not in vsp.GetAllModes():
        raise ValueError("Unknown native Mode")
    record = _mode(mode)
    parm = vsp.FindParm(_vspaero_settings_id(), 'UseMode', 'VSPAERO')
    vsp.SetVSPAEROModeID(mode)
    vsp.SetParmValUpdate(parm, 1)
    if vsp.GetVSPAEROModeID() != mode or _value(parm) != 1:
        raise ValueError("Native VSPAERO Mode binding differs")
    return record


def _des_rows(path, *, native_read=False):
    with open(path, 'rb') as source:
        raw = source.read(1024 * 1024 + 1)
    if len(raw) > 1024 * 1024:
        raise ValueError("OpenVSP .des exceeds 1 MiB")
    lines = raw.decode('utf-8').splitlines()
    count = int(lines[0]) if lines else -1
    if not 1 <= count <= 4096 or len(lines) <= count:
        raise ValueError("OpenVSP .des needs 1–4096 complete design variables")
    rows = {}
    for line in lines[1:count + 1]:
        fields, separator, value = line.rpartition(':')
        parm, _, labels = fields.partition(':')
        if (not separator or labels.count(':') != 2 or not parm or parm in rows
                or len(line.encode()) > 253 or native_read and any(char.isspace() for char in fields)):
            raise ValueError("Invalid .des variable record: " + parm)
        value = float(value)
        if not math.isfinite(value):
            raise ValueError("Non-finite native design variable: " + parm)
        rows[parm] = value
    for line in lines[count + 1:]:
        if not line or line.startswith('#'):
            continue
        fields, separator, values = line.rpartition(':')
        limits = [float(part) for part in values.split()]
        if (not separator or fields.partition(':')[0] not in rows or len(limits) != 2
                or not all(map(math.isfinite, limits)) or limits[0] > limits[1]
                or len(line.encode()) > 253 or native_read and any(char.isspace() for char in fields)):
            raise ValueError("Invalid .des variable limits")
    return rows


def _des_path(path):
    from pathlib import Path

    resolver = getattr(vsp, '_resolve_path', None)
    if callable(resolver):
        resolved = Path(resolver(path))
        if resolved.suffix.lower() != '.des' or resolved.resolve() != resolved:
            raise ValueError("Use a regular .des workspace path without symlinks")
        return resolved
    raw = Path(path)
    if raw.suffix.lower() != '.des':
        raise ValueError("Use a regular .des workspace path without symlinks")
    if raw.is_symlink():
        raise ValueError("Symlink .des paths are not permitted")
    cwd = Path.cwd().resolve()
    target = (raw if raw.is_absolute() else (cwd / raw)).resolve()
    if not (target.is_relative_to(cwd) or str(target).startswith('/tmp/')):
        raise ValueError("Use a regular .des workspace path inside the active working directory")
    return target


def _verify_des(expected):
    native = list(vsp.GetDesignVarVec())
    if set(native) != expected.keys() or len(native) != len(expected):
        raise ValueError("Native .des variable IDs differ from the requested file")
    actual = {parm: _value(parm) for parm in native}
    # The native writer uses %g, preserving six significant digits.
    if any(not math.isclose(actual[parm], value, rel_tol=5e-6, abs_tol=1e-12)
           for parm, value in expected.items()):
        raise ValueError("Native .des value differs after readback")
    return actual


def read_des(path):
    """Apply an OpenVSP .des file and return native variable IDs and values after update."""
    resolved = _des_path(path)
    rows = _des_rows(resolved, native_read=True)
    for parm, value in rows.items():
        _value(parm)
        if not vsp.GetParmLowerLimit(parm) <= value <= vsp.GetParmUpperLimit(parm):
            raise ValueError("Design value is outside native parameter bounds: " + parm)
    vsp.ReadApplyDESFile(str(resolved))
    return _verify_des(rows)


def write_des(path):
    """Write the current OpenVSP design variables and verify the saved IDs and values."""
    resolved = _des_path(path)
    ids = list(vsp.GetDesignVarVec())
    if not 1 <= len(ids) <= 4096 or not resolved.parent.is_dir():
        raise ValueError("Select native design variables and an existing workspace directory")
    if resolved.exists() and not resolved.is_file():
        raise ValueError("The destination must be a regular .des file")
    for parm in ids:
        _value(parm)
    vsp.WriteDESFile(str(resolved))
    return _verify_des(_des_rows(resolved))
