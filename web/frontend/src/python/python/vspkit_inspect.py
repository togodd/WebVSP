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


def inspect_model():
    """One-call engineering inspection with origins, full-symmetry bboxes, wing panels/sections,
    fuselage station envelopes, stored mass/CG breakdown, named sets, and VSPAERO brief."""
    summary = model_summary()
    parts = []
    total_mass = 0.0
    for item in summary["geometries"]:
        gid = item["id"]
        gtype = item["type"].upper()
        part = {
            "id": gid,
            "name": item["name"],
            "type": gtype,
            "origin": [round(float(v), 4) for v in item.get("origin") or [0.0, 0.0, 0.0]],
            "copies": item.get("copies", 1),
        }
        if item.get("parent_id"):
            part["parent_id"] = item["parent_id"]
        xform = item.get("xform") or {}
        rot = [round(float(xform.get(f"{ax}_Rel_Rotation", 0.0)), 3) for ax in "XYZ"]
        if any(abs(v) > 1e-6 for v in rot):
            part["rotation_deg"] = rot
        bb = item.get("bbox")
        if isinstance(bb, dict) and "min" in bb and "max" in bb:
            part["bbox"] = {
                "min": [round(float(v), 4) for v in bb["min"]],
                "max": [round(float(v), 4) for v in bb["max"]],
            }
        pm = _get(gid, "PointMass", "Mass_Props")
        if pm is not None and float(pm) > 0:
            copies = max(1, int(part["copies"] or 1))
            part["point_mass_per_copy_kg"] = round(float(pm), 4)
            part["stored_mass_kg"] = round(float(pm) * copies, 4)
            total_mass += float(pm) * copies
        if gtype == "WING":
            w_row = next((w for w in summary["wings"] if w["id"] == gid), None)
            if w_row:
                part["dimensions"] = {
                    k: round(float(w_row[k]), 4)
                    for k in ("span", "projected_span", "area", "ar", "mac")
                    if w_row.get(k) is not None
                }
            surfs = list(_api("GetXSecSurfIDVec")(gid))
            if surfs:
                n_sec = int(_api("GetNumXSec")(surfs[0]))
                panels = []
                sections = []
                for idx in range(n_sec):
                    grp = f"XSec_{idx}"
                    twist = _get(gid, "Twist", grp)
                    sec = {
                        "station": idx,
                        "role": "root_airfoil_section" if idx == 0 else "panel_tip_section",
                        **({"twist_deg": round(float(twist), 3)} if twist is not None else {}),
                    }
                    sections.append(sec)
                    if idx >= 1:
                        panel = {"panel": idx}
                        for src, dst in (
                            ("Span", "span"),
                            ("Root_Chord", "root_chord"),
                            ("Tip_Chord", "tip_chord"),
                            ("Taper", "taper"),
                            ("Sweep", "sweep_deg"),
                            ("Dihedral", "dihedral_deg"),
                        ):
                            val = _get(gid, src, grp)
                            if val is not None:
                                panel[dst] = round(float(val), 4)
                        panels.append(panel)
                part["panels"] = panels
                part["sections"] = sections
        elif gtype in ("FUSELAGE", "STACK"):
            length = _get(gid, "Length", "Design")
            if length is not None:
                part["length"] = round(float(length), 4)
            surfs = list(_api("GetXSecSurfIDVec")(gid))
            if surfs:
                surf = surfs[0]
                n_sec = int(_api("GetNumXSec")(surf))
                stations = []
                x0, z0 = part["origin"][0], part["origin"][2]
                for i in range(n_sec):
                    xid = _api("GetXSec")(surf, i)
                    w = float(_api("GetXSecWidth")(xid))
                    h = float(_api("GetXSecHeight")(xid))
                    xp_id = _api("GetXSecParm")(xid, "XLocPercent")
                    zp_id = _api("GetXSecParm")(xid, "ZLocPercent")
                    xp = float(_api("GetParmVal")(xp_id)) if xp_id else None
                    zp = float(_api("GetParmVal")(zp_id)) if zp_id else 0.0
                    st = {"station": i, "width": round(w, 4), "height": round(h, 4)}
                    if length is not None and xp is not None:
                        st["x"] = round(x0 + xp * float(length), 4)
                        zc = z0 + zp * float(length)
                        st["z_min"] = round(zc - 0.5 * h, 4)
                        st["z_max"] = round(zc + 0.5 * h, 4)
                    stations.append(st)
                part["stations"] = stations
        parts.append(part)
    named_sets = [
        {"index": s["index"], "name": s["name"], "geometry_ids": s["geometry_ids"]}
        for s in summary.get("sets", [])
        if s["index"] >= 3 and (s["geometry_ids"] or s["name"] != f"Set_{s['index'] - 3}")
    ]
    return {
        "parts": parts,
        "total_stored_mass_kg": round(total_mass, 4),
        "named_sets": named_sets,
        "control_groups": summary.get("control_groups", []),
        "vspaero": summary.get("vspaero", {}),
    }


def api_hint(error):
    text = str(error)
    hints = []
    module = sys.modules.get('vspkit')

    # 1) Match explicit Python call errors (unexpected kwarg, missing positional arg, too many args)
    call_err = re.search(
        r"([A-Za-z_]\w*)\(\)\s+(?:got an unexpected keyword argument|missing \d+ required|takes \d+)",
        text,
    )
    if call_err:
        function_name = call_err.group(1)
        function = getattr(module, function_name, None) if module else None
        if callable(function):
            try:
                hints.append(f"vk.{function_name}{inspect.signature(function)}")
            except (TypeError, ValueError):
                pass

    # 2) On TypeError/ValueError inside vspkit, extract the called vk.<fn> from the traceback
    if not hints and isinstance(error, (TypeError, ValueError)) and module is not None:
        tb = getattr(error, "__traceback__", None)
        while tb is not None:
            frame = tb.tb_frame
            fn_name = frame.f_code.co_name
            fn_obj = getattr(module, fn_name, None)
            if callable(fn_obj) and not fn_name.startswith("_"):
                try:
                    hints.append(f"vk.{fn_name}{inspect.signature(fn_obj)}")
                except (TypeError, ValueError):
                    pass
            tb = tb.tb_next

    # 3) Match openvsp attribute/function names (require len >= 3 to prevent 'x'->Max, 'n'->Min noise)
    names = re.findall(r"(?:attribute |name )['\"]([A-Za-z_]\w*)['\"]|\b([A-Z][A-Za-z0-9_]+)\(", text)
    for pair in names[-2:]:
        name = next((n for n in pair if n), '')
        if len(name) < 3:
            continue
        if module is not None and callable(getattr(module, name, None)):
            try:
                hints.append(f"vk.{name}{inspect.signature(getattr(module, name))}")
                continue
            except (TypeError, ValueError):
                pass
        matches = [name] if callable(getattr(vsp, name, None)) else difflib.get_close_matches(name, dir(vsp), n=5, cutoff=.55)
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
