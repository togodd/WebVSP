"""Model inspection, parameter discovery, and interactive API help helpers."""
from __future__ import annotations

import difflib
import inspect
import re
import sys

from vspkit_airfoil import airfoil_profile
from vspkit_core import (
    _api,
    _get,
    _get_many,
    _unwrap_geom_id,
    _vspaero_settings_id,
    vsp,
)
from vspkit_geometry import _direct_children, _mirrored_bbox_readback, _xform_readback


def model_summary():
    """Native geometry and key dimensions; no aerodynamic claims."""
    result = {"geometries": [], "wing": None, "wings": [], "control_surfaces": [], "vspaero": {}, 'warnings': []}
    result['sets'] = [{'index': i, 'name': vsp.GetSetName(i), 'geometry_ids': list(vsp.GetGeomSetAtIndex(i))}
                      for i in range(vsp.GetNumSets())]
    result['units'] = 'native/unspecified; caller must state physical interpretation'
    surfaces = []
    for geom in _api("FindGeoms")():
        item = {"id": geom, "name": _api("GetGeomName")(geom), "type": _api("GetGeomTypeName")(geom)}
        try:
            bb = _mirrored_bbox_readback(geom)
            if bb:
                item["bbox"] = {**bb, "scope": "all_surfaces"}
        except Exception as error:
            result['warnings'].append(f'Bounding box unavailable for {geom}: {error}')
        try:
            sym_val = _get(geom, 'Sym_Planar_Flag', 'Sym')
            item['sym_planar'] = int(round(float(sym_val))) if sym_val is not None else 0
        except Exception:
            item['sym_planar'] = 0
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
        xform_all = _xform_readback(geom)
        xform = {name: value for name, value in xform_all.items()
                 if value is not None and abs(value) > 1e-12}
        if xform:
            item['xform'] = xform
        item['origin'] = [
            xform_all.get('X_Rel_Location') or 0.0,
            xform_all.get('Y_Rel_Location') or 0.0,
            xform_all.get('Z_Rel_Location') or 0.0,
        ]
        item['parent'] = item.get('parent_id')
        result["geometries"].append(item)
        if item["type"].lower() == "wing":
            reads = _get_many(geom, [
                ("TotalSpan", "WingGeom"), ("TotalProjectedSpan", "WingGeom"),
                ("TotalChord", "WingGeom"), ("TotalArea", "WingGeom"),
                ("TotalAR", "WingGeom"), ("MAC", "WingGeom"),
            ])
            dimensions = {
                "id": geom, "name": item['name'],
                "rel_rotation_deg": {axis: xform_all[axis + '_Rel_Rotation'] for axis in 'XYZ'},
                "span": reads[("WingGeom", "TotalSpan")],
                "projected_span": reads[("WingGeom", "TotalProjectedSpan")],
                "total_chord": reads[("WingGeom", "TotalChord")],
                "area": reads[("WingGeom", "TotalArea")],
                "ar": reads[("WingGeom", "TotalAR")],
                "mac": reads[("WingGeom", "MAC")],
            }
            if dimensions['span'] is not None and dimensions['area'] and dimensions['area'] > 0:
                dimensions['span_squared_over_area'] = dimensions['span'] ** 2 / dimensions['area']
            try:
                dimensions['airfoils'] = airfoil_profile(geom)['stations']
            except Exception as error:
                dimensions['airfoils'] = None
                result['warnings'].append(f'Airfoil profile unavailable for {geom}: {error}')
            result['wings'].append(dimensions)
            if result['wing'] is None or (dimensions['area'] or 0) > (result['wing']['area'] or 0):
                result['wing'] = dimensions
        main = vsp.GetNumMainSurfs(geom)
        item['instances'] = vsp.GetTotalNumSurfs(geom) // main if main else 0
        item['copies'] = item['instances']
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
                name = f'Surf_{sub}_{copy:d}_Gain'
                parm = _api("FindParm")(group, name, 'ControlSurfaceGroup')
                if parm:
                    parameters[name] = _api("GetParmVal")(parm)
        result['control_groups'].append({'id': group, 'name': vsp.GetVSPAEROControlGroupNameByID(group),
                                         'parameters': parameters})
    try:
        container = _vspaero_settings_id()
        for key in ("Sref", "bref", "cref", "Xcg", "Ycg", "Zcg", "Vinf", "MachStart",
                    "ReCref", "RefFlag", "WakeNumIter", "GeomSet", "ThinGeomSet"):
            parm = _api("FindParm")(container, key, "VSPAERO")
            if parm:
                result["vspaero"][key] = _api("GetParmVal")(parm)
    except Exception as error:
        result['warnings'].append(f'VSPAERO settings unavailable: {error}')
    result['actuator_disks'] = [
        {'id': disk, 'geom_id': vsp.GetActuatorDiskGeomID(disk),
         **{name: _get(disk, name, 'Rotor') for name in ('RotorRPM', 'RotorCT', 'RotorCP')}}
        for disk in vsp.GetActuatorDiskIDVec()
    ]
    try:
        result['modes'] = [
            {'id': mid, 'name': vsp.GetModeName(mid)}
            for mid in vsp.GetAllModes()
        ]
    except Exception:
        result['modes'] = []
    try:
        result['adv_links'] = [
            {'name': name, 'index': idx}
            for idx, name in enumerate(vsp.GetAdvLinkNames())
        ]
    except Exception:
        result['adv_links'] = []
    return result


def api_hint(error):
    text = str(error)
    hints = []
    unexpected_keyword = re.search(
        r"([A-Za-z_]\w*)\(\) got an unexpected keyword argument ['\"]([A-Za-z_]\w*)['\"]",
        text,
    )
    if unexpected_keyword:
        function_name, _keyword = unexpected_keyword.groups()
        module = sys.modules.get('vspkit')
        function = getattr(module, function_name, None) if module else None
        if callable(function):
            try:
                hints.append(f"vk.{function_name}{inspect.signature(function)}")
            except (TypeError, ValueError):
                pass
    names = re.findall(r"(?:attribute |name )['\"]([A-Za-z_]\w*)['\"]|\b([A-Z][A-Za-z]+)\(", text)
    for pair in names[-2:]:
        name = next((n for n in pair if n), '')
        matches = [name] if callable(getattr(vsp, name, None)) else difflib.get_close_matches(name, dir(vsp), n=5, cutoff=.5)
        for match in matches:
            try:
                hints.append(match + str(inspect.signature(getattr(vsp, match))))
            except (TypeError, ValueError):
                hints.append(match)
    return 'Native API hints: ' + '; '.join(dict.fromkeys(hints)) if hints else ''


def find_parms(geom_id, keyword=""):
    geom_id = _unwrap_geom_id(geom_id)
    text = str(keyword).lower()
    bulk = getattr(vsp, '_find_geom_parms', None)
    if bulk is not None:
        result = bulk(geom_id, text)
        if result is not None:
            return result
    rows = []
    for parm in _api("GetGeomParmIDs")(geom_id):
        name = _api("GetParmName")(parm)
        group = _api("GetParmGroupName")(parm)
        if text and text not in name.lower() and text not in group.lower():
            continue
        rows.append({"id": parm, "name": name, "group": group,
                     "display_group": _api("GetParmDisplayGroupName")(parm),
                     "active": bool(_api("GetParmActiveFlag")(parm)),
                     "value": _api("GetParmVal")(parm)})
    return rows
