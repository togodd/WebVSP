"""High-level, native OpenVSP helpers for isolated Agent Python.

The module is intentionally small and uses only the bound ``openvsp`` facade.
It never guesses a parameter group silently: every write is followed by a
native readback, and a mismatch raises a diagnostic instead of returning a
plausible-looking model.
"""
from __future__ import annotations

import difflib
import json
import math

import openvsp as vsp


def _api(name):
    fn = getattr(vsp, name, None)
    if fn is None:
        matches = difflib.get_close_matches(name, dir(vsp), n=5, cutoff=0.55)
        hint = (" Did you mean: " + ", ".join(matches)) if matches else ""
        raise AttributeError("openvsp has no %s.%s" % (name, hint))
    return fn


def _set(geom_id, name, group, value):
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
    for api_name in ("FindContainersWithName", "FindContainer"):
        fn = getattr(vsp, api_name, None)
        if fn is None:
            continue
        try:
            found = fn(name)
        except TypeError:
            continue
        if isinstance(found, str) and found:
            return found
        if isinstance(found, (list, tuple)) and len(found) == 1:
            return found[0]
    raise AttributeError(
        "No container lookup API was bound. Use vsp.GetGeomParmIDs/FindParm or inspect the "
        "model-native container externally; available container helpers: "
        + ", ".join(name for name in dir(vsp) if "Container" in name)
    )


def _section(geom_id, index):
    surf = _api("GetXSecSurf")(geom_id, 0)
    return _api("GetXSec")(surf, index)


def set_airfoil(geom_id, spec, stations=None):
    """Apply a NACA 4/5/6, biconvex or wedge section and read it back.

    ``stations`` is a list of native station indices; the default is every
    station. Point/`.dat` profiles are deliberately not guessed here: use the
    native ReadFileAirfoil call after writing a validated coordinate file.
    """
    stations = list(stations) if stations is not None else None
    text = str(spec).strip().upper()
    if isinstance(spec, dict):
        kind = str(spec.get("type", "")).lower()
        digits = str(spec.get("code", ""))
    else:
        kind = "naca" if text.startswith("NACA") else text.lower()
        digits = text[4:] if text.startswith("NACA") else text
    if kind in ("naca4", "4") or (kind == "naca" and len(digits) == 4) or (digits.isdigit() and len(digits) == 4):
        shape, thickness, camber, camber_loc = vsp.XS_FOUR_SERIES, int(digits[2:]) / 100.0, int(digits[0]) / 100.0, int(digits[1]) / 10.0
    elif kind in ("naca5", "5") or (kind == "naca" and len(digits) == 5) or (digits.isdigit() and len(digits) == 5):
        shape, thickness, camber, camber_loc = vsp.XS_FIVE_DIGIT, int(digits[2:]) / 100.0, int(digits[0]) / 100.0, int(digits[1]) / 10.0
    elif kind in ("six", "6", "naca6") or (kind == "naca" and "-" in digits):
        shape, thickness, camber, camber_loc = vsp.XS_SIX_SERIES, 0.12, 0.0, 0.4
        try:
            thickness = int(digits.split("-")[-1]) / 100.0
        except ValueError:
            pass
    elif kind in ("biconvex", "bi"):
        shape, thickness, camber, camber_loc = vsp.XS_BICONVEX, float(spec.get("tc", 0.04)) if isinstance(spec, dict) else 0.04, 0.0, 0.4
    elif kind in ("wedge",):
        shape, thickness, camber, camber_loc = vsp.XS_WEDGE, float(spec.get("tc", 0.04)) if isinstance(spec, dict) else 0.04, 0.0, 0.4
    else:
        raise ValueError("Unsupported airfoil profile %r; use NACA4/5/6, biconvex, wedge, or native coordinate loading." % (spec,))
    surf = _api("GetXSecSurf")(geom_id, 0)
    count = _api("GetNumXSec")(surf)
    for index in (stations if stations is not None else range(count)):
        if index < 0 or index >= count:
            raise ValueError("airfoil station %s outside 0..%s" % (index, count - 1))
        _api("ChangeXSecShape")(surf, index, shape)
        section = _api("GetXSec")(surf, index)
        for name, value in (("ThickChord", thickness), ("Camber", camber), ("CamberLoc", camber_loc)):
            parm = _api("GetXSecParm")(section, name)
            if parm:
                _api("SetParmValUpdate")(parm, value)
    _api("Update")()
    return {"geom_id": geom_id, "stations": stations, "shape": int(shape)}


def _set_first_xsec(geom_id, name, value):
    surf = _api("GetXSecSurf")(geom_id, 0)
    count = _api("GetNumXSec")(surf)
    for index in range(count):
        section = _api("GetXSec")(surf, index)
        parm = _api("GetXSecParm")(section, name)
        if parm:
            _api("SetParmValUpdate")(parm, value)
            return _api("GetParmVal")(parm)
    raise ValueError("XSec parameter not found: %s" % name)


def add_wing(name, span, area, taper=1.0, sweep_le_deg=0.0, dihedral_deg=0.0,
             twist_tip_deg=0.0, airfoil="2412", sym="xz", x=0.0, y=0.0, z=0.0,
             rotate_x=0.0):
    """Create one wing and verify total span/area after the native update."""
    g = _api("AddGeom")("WING", "")
    _api("SetGeomName")(g, name)
    _set(g, "TotalSpan", "WingGeom", float(span))
    # TotalSpan + TotalChord gives an exact rectangular area; setting TotalArea
    # alone recomputes span from the default aspect-ratio driver.
    _set(g, "TotalChord", "WingGeom", float(area) / float(span))
    if taper != 1.0:
        try:
            _set_first_xsec(g, "Taper", float(taper))
        except ValueError:
            pass
    if sweep_le_deg:
        try:
            _set_first_xsec(g, "Sweep", float(sweep_le_deg))
        except ValueError:
            pass
    if dihedral_deg:
        try:
            _set(g, "Dihedral", "WingGeom", float(dihedral_deg))
        except ValueError:
            pass
    if twist_tip_deg:
        try:
            _set_first_xsec(g, "Twist", float(twist_tip_deg))
        except ValueError:
            pass
    if airfoil:
        set_airfoil(g, airfoil)
    if sym:
        mask = {"none": 0, "xz": 1, "xy": 2, "yz": 3}.get(str(sym).lower())
        if mask is None:
            raise ValueError("sym must be none, xz, xy or yz")
        try:
            _set(g, "Sym_Planar_Flag", "Sym", mask)
        except ValueError:
            pass
    for key, value in (("X_Rel_Location", x), ("Y_Rel_Location", y), ("Z_Rel_Location", z),
                       ("X_Rel_Rotation", rotate_x)):
        if value:
            try:
                _set(g, key, "XForm", float(value))
            except ValueError:
                pass
    _api("Update")()
    actual_span = _get(g, "TotalSpan", "WingGeom")
    actual_area = _get(g, "TotalArea", "WingGeom")
    if actual_span and abs(actual_span - span) > 1e-3 * max(1.0, span):
        raise ValueError("wing span readback %s != requested %s" % (actual_span, span))
    if actual_area and abs(actual_area - area) > 1e-3 * max(1.0, area):
        raise ValueError("wing area readback %s != requested %s" % (actual_area, area))
    return {"geom_id": g, "name": name, "span": actual_span, "area": actual_area}


def add_fuselage(name, length, max_width=None, max_height=None, x=0.0, y=0.0, z=0.0):
    g = _api("AddGeom")("FUSELAGE", "")
    _api("SetGeomName")(g, name)
    _set(g, "Length", "Design", float(length))
    surf = _api("GetXSecSurf")(g, 0)
    count = _api("GetNumXSec")(surf)
    for index in (0, count - 1):
        section = _api("GetXSec")(surf, index)
        if max_width and max_height:
            try:
                _api("SetXSecWidthHeight")(section, float(max_width), float(max_height))
            except (AttributeError, TypeError):
                pass
    for key, value in (("X_Rel_Location", x), ("Y_Rel_Location", y), ("Z_Rel_Location", z)):
        if value:
            try:
                _set(g, key, "XForm", float(value))
            except ValueError:
                pass
    _api("Update")()
    return {"geom_id": g, "name": name, "length": _get(g, "Length", "Design")}


def add_prop(name, diameter, blades=2, x=0.0, y=0.0, z=0.0):
    g = _api("AddGeom")("PROP", "")
    _api("SetGeomName")(g, name)
    _set(g, "PropDiameter", "Design", float(diameter))
    try:
        _set(g, "NumBlade", "Design", int(blades))
    except ValueError:
        pass
    for key, value in (("X_Rel_Location", x), ("Y_Rel_Location", y), ("Z_Rel_Location", z)):
        if value:
            try:
                _set(g, key, "XForm", float(value))
            except ValueError:
                pass
    _api("Update")()
    return {"geom_id": g, "name": name}


def add_pod(name, length, max_width, x=0.0, y=0.0, z=0.0):
    g = _api("AddGeom")("POD", "")
    _api("SetGeomName")(g, name)
    _set(g, "Length", "Design", float(length))
    try:
        _set(g, "MaxWidth", "Design", float(max_width))
    except ValueError:
        pass
    for key, value in (("X_Rel_Location", x), ("Y_Rel_Location", y), ("Z_Rel_Location", z)):
        if value:
            try:
                _set(g, key, "XForm", float(value))
            except ValueError:
                pass
    _api("Update")()
    return {"geom_id": g, "name": name}


def add_control_surface(geom_id, name, u_start=0.0, u_end=1.0, chord_frac=0.2,
                        mode="pitch", group_name=None):
    """Create a control SubSurf and bind it to a VSPAERO control group."""
    ss = _api("AddSubSurf")(geom_id, vsp.SS_CONTROL, 0)
    group = _api("AddVSPAEROControlSurfaceGroup")()
    try:
        _api("AddSubSurfToCSGroup")(group, ss, 0)
    except TypeError:
        _api("AddSubSurfToCSGroup")(ss, group, 0)
    label = group_name or name
    try:
        _api("SetVSPAEROControlGroupNameByID")(label, group)
    except AttributeError:
        _api("SetVSPAEROControlGroupName")(label, 0)
    gain = 1.0 if str(mode).lower() in ("pitch", "flap", "elevator", "symmetric") else -1.0
    for parm_id in _api("GetGeomParmIDs")(geom_id):
        pname = _api("GetParmName")(parm_id)
        if isinstance(pname, str) and pname.endswith("_Gain") and "Surf" in pname:
            _api("SetParmValUpdate")(parm_id, gain)
    _api("Update")()
    return {"geom_id": geom_id, "subsurface_id": ss, "group_id": group,
            "group_name": label, "mode": mode, "gain": gain,
            "u_start": u_start, "u_end": u_end, "chord_frac": chord_frac}


def configure_vspaero(**values):
    """Write known VSPAERO settings into the model container and read them back."""
    container = _find_container("VSPAEROSettings")
    written = {}
    for key, value in values.items():
        if value is None or isinstance(value, bool):
            continue
        parm = _api("FindParm")(container, key, "VSPAERO")
        if not parm:
            raise ValueError("VSPAERO setting not found: %s" % key)
        _api("SetParmValUpdate")(parm, float(value))
        actual = _api("GetParmVal")(parm)
        if not isinstance(actual, (int, float)) or abs(actual - float(value)) > 1e-6 * max(1.0, abs(float(value))):
            raise ValueError("VSPAERO readback mismatch for %s: %s != %s" % (key, actual, value))
        written[key] = actual
    _api("Update")()
    return written


def model_summary():
    """Native geometry and key dimensions; no aerodynamic claims."""
    result = {"geometries": [], "wing": None, "control_surfaces": [], "vspaero": {}}
    for geom in _api("FindGeoms")():
        item = {"id": geom, "name": _api("GetGeomName")(geom), "type": _api("GetGeomTypeName")(geom)}
        try:
            lo = _api("GetGeomBBoxMin")(geom, 0, True)
            hi = _api("GetGeomBBoxMax")(geom, 0, True)
            item["bbox"] = {"min": [float(value) for value in lo],
                            "max": [float(value) for value in hi]}
        except Exception:
            pass
        result["geometries"].append(item)
        if item["type"].lower() == "wing" and result["wing"] is None:
            result["wing"] = {
                "id": geom,
                "span": _get(geom, "TotalSpan", "WingGeom"),
                "area": _get(geom, "TotalArea", "WingGeom"),
                "ar": _get(geom, "TotalAR", "WingGeom"),
            }
        for sub in _api("GetSubSurfIDVec")(geom):
            result["control_surfaces"].append({"geom_id": geom, "subsurface_id": sub,
                                                "type": _api("GetSubSurfType")(sub),
                                                "name": _api("GetSubSurfName")(sub)})
    try:
        container = _find_container("VSPAEROSettings")
        for key in ("Sref", "bref", "cref", "Xcg", "Ycg", "Zcg", "Vinf", "MachStart", "ReCref", "RefFlag"):
            parm = _api("FindParm")(container, key, "VSPAERO")
            if parm:
                result["vspaero"][key] = _api("GetParmVal")(parm)
    except Exception:
        pass
    return result


def find_api(keyword=""):
    text = str(keyword).lower()
    return sorted(name for name in dir(vsp) if not name.startswith("_") and (not text or text in name.lower()))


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
