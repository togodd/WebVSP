"""Engineering component catalog and native OpenVSP 3.55.0 assembly builders.

All dimensions are SI metres/kilograms in the active native model.  Builders use
only native geometry, verify parameter/bbox readback, and return stable receipts
for the browser, Agent and native sidecar.  No placeholder meshes are used.
"""
from __future__ import annotations

import inspect
import math
import os
import re
from pathlib import Path

from vspkit_airfoil_presets import get_airfoil_preset

# The backend imports this module as a pure SSOT in an image without OpenVSP.
# Native symbols are loaded eagerly where available and lazily in catalog-only
# contexts, so metadata queries never require the geometry engine.
try:
    from vspkit_aero import geometry_set
    from vspkit_assemblies import add_prop_unit, add_tail_assembly
    from vspkit_bodies import add_pod, add_prop, set_mass_props
    from vspkit_components import (
        add_flow_duct,
        add_loft_body,
        add_multi_wing,
        audit_geometry,
    )
    from vspkit_core import (
        _api,
        _finite_number,
        _geom_type,
        _get,
        _get_many,
        _new_geometry,
        _parse_vec3,
        _set,
        _set_many,
        _symmetry_mask,
        _unwrap_geom_id,
        _write_parm,
        batch,
        vsp,
    )
    from vspkit_geometry import _mirrored_bbox_readback, add_fuselage, add_wing
except ModuleNotFoundError as _native_import_error:
    if _native_import_error.name != "openvsp":
        raise

    class _LazyNative:
        def __init__(self, name):
            self.name = name

        def __getattr__(self, name):
            return getattr(_load_native(self.name), name)

        def __call__(self, *args, **kwargs):
            return getattr(_load_native(self.name), self.name)(*args, **kwargs)

    def _load_native(name):
        if name == "vsp":
            from vspkit_core import vsp as native
            return native
        module, symbol = {
            "geometry_set": ("vspkit_aero", "geometry_set"),
            "add_pod": ("vspkit_bodies", "add_pod"), "add_prop": ("vspkit_bodies", "add_prop"),
            "set_mass_props": ("vspkit_bodies", "set_mass_props"),
            "add_flow_duct": ("vspkit_components", "add_flow_duct"),
            "add_loft_body": ("vspkit_components", "add_loft_body"),
            "add_multi_wing": ("vspkit_components", "add_multi_wing"),
            "audit_geometry": ("vspkit_components", "audit_geometry"),
            "_mirrored_bbox_readback": ("vspkit_geometry", "_mirrored_bbox_readback"),
            "add_fuselage": ("vspkit_geometry", "add_fuselage"), "add_wing": ("vspkit_geometry", "add_wing"),
            "add_prop_unit": ("vspkit_assemblies", "add_prop_unit"),
            "add_tail_assembly": ("vspkit_assemblies", "add_tail_assembly"),
        }.get(name, ("vspkit_core", name))
        module_obj = __import__(module, fromlist=[symbol])
        return getattr(module_obj, symbol)

    geometry_set = _LazyNative("geometry_set")
    add_pod = _LazyNative("add_pod")
    add_prop = _LazyNative("add_prop")
    set_mass_props = _LazyNative("set_mass_props")
    add_flow_duct = _LazyNative("add_flow_duct")
    add_loft_body = _LazyNative("add_loft_body")
    add_multi_wing = _LazyNative("add_multi_wing")
    audit_geometry = _LazyNative("audit_geometry")
    _api = _LazyNative("_api")
    _finite_number = _LazyNative("_finite_number")
    _geom_type = _LazyNative("_geom_type")
    _get = _LazyNative("_get")
    _get_many = _LazyNative("_get_many")
    _new_geometry = _LazyNative("_new_geometry")
    _parse_vec3 = _LazyNative("_parse_vec3")
    _set = _LazyNative("_set")
    _set_many = _LazyNative("_set_many")
    _symmetry_mask = _LazyNative("_symmetry_mask")
    _unwrap_geom_id = _LazyNative("_unwrap_geom_id")
    _write_parm = _LazyNative("_write_parm")
    batch = _LazyNative("batch")
    vsp = _LazyNative("vsp")
    _mirrored_bbox_readback = _LazyNative("_mirrored_bbox_readback")
    add_fuselage = _LazyNative("add_fuselage")
    add_wing = _LazyNative("add_wing")
    add_prop_unit = _LazyNative("add_prop_unit")
    add_tail_assembly = _LazyNative("add_tail_assembly")


def _positive(value, label):
    value = _finite_number(value, label)
    if value <= 0:
        raise ValueError(f"{label} must be positive")
    return value


def _safe_geom_name(raw: str) -> str:
    """Normalize geometry names so OpenVSP SetGeomName never silently rewrites them."""
    cleaned = re.sub(r"[^A-Za-z0-9_.\- ]+", "_", str(raw or "").strip())
    cleaned = re.sub(r"\s+", "_", cleaned).strip("_")
    return cleaned or "Component"


def _bbox_union(geom_ids):
    lows = [[math.inf] * 3, [math.inf] * 3, [math.inf] * 3]
    highs = [[-math.inf] * 3, [-math.inf] * 3, [-math.inf] * 3]
    boxes = []
    for geom_id in geom_ids:
        box = _mirrored_bbox_readback(geom_id)
        if not box:
            raise ValueError(f"Native geometry {geom_id} returned no bounding box")
        lo, hi = box["min"], box["max"]
        if len(lo) != 3 or len(hi) != 3 or not all(math.isfinite(v) for v in lo + hi) or any(hi[i] <= lo[i] for i in range(3)):
            raise ValueError(f"Native geometry {geom_id} has an invalid/zero bounding box")
        boxes.append({"geom_id": geom_id, **box})
        for i in range(3):
            lows[i] = [min(lows[i][j], lo[j]) for j in range(3)]
            highs[i] = [max(highs[i][j], hi[j]) for j in range(3)]
    if not boxes:
        return None
    lo = [min(row[0] for row in lows), min(row[1] for row in lows), min(row[2] for row in lows)]
    hi = [max(row[0] for row in highs), max(row[1] for row in highs), max(row[2] for row in highs)]
    return {"min": [round(v, 6) for v in lo], "max": [round(v, 6) for v in hi], "geometries": boxes}


def _receipt(name, geom_ids, *, primary=None, sets=None, **extra):
    primary = primary or geom_ids[0]
    bbox = _bbox_union(geom_ids)
    if not bbox:
        raise ValueError("Component produced no geometry")
    return {
        "ok": True,
        "name": vsp.GetGeomName(primary),
        "geom_id": primary,
        "geom_ids": list(geom_ids),
        "parent": str(vsp.GetGeomParent(primary) or ""),
        "bbox": bbox,
        "sets": sets or {},
        **extra,
    }


def _parent_bbox(parent):
    if not parent:
        return None
    parent = _unwrap_geom_id(parent)
    if parent not in set(vsp.FindGeoms()):
        raise ValueError("parent must be an existing native geometry ID")
    return _mirrored_bbox_readback(parent)


def _parent_pose(parent):
    if not parent:
        return (0.0, 0.0, 0.0)
    values = _get_many(parent, [(n, "XForm") for n in ("X_Rel_Location", "Y_Rel_Location", "Z_Rel_Location")])
    return tuple(float(values[("XForm", n)] or 0.0) for n in ("X_Rel_Location", "Y_Rel_Location", "Z_Rel_Location"))


def _wing_tip(parent, eta=1.0):
    parent = _unwrap_geom_id(parent)
    if _geom_type(parent) != "WING":
        raise ValueError("Wing-tip mounting requires a WING parent")
    values = _get_many(parent, [(n, g) for n, g in (
        ("TotalSpan", "WingGeom"), ("Sym_Planar_Flag", "Sym"),
        ("X_Location", "XForm"), ("Y_Location", "XForm"), ("Z_Location", "XForm"),
    )])
    span = float(values[("WingGeom", "TotalSpan")])
    symmetric = int(round(float(values[("Sym", "Sym_Planar_Flag")] or 0))) != 0
    semi_total = span * (0.5 if symmetric else 1.0)
    target_y = max(0.0, min(1.0, float(eta))) * semi_total

    # Prefer world coordinates (X_Location) with fallback to relative pose.
    px_rel, py_rel, pz_rel = _parent_pose(parent)
    px = float(values[("XForm", "X_Location")]) if values.get(("XForm", "X_Location")) is not None else px_rel
    py = float(values[("XForm", "Y_Location")]) if values.get(("XForm", "Y_Location")) is not None else py_rel
    pz = float(values[("XForm", "Z_Location")]) if values.get(("XForm", "Z_Location")) is not None else pz_rel

    # Walk all wing panels (XSec_1..N) accurately for single- and multi-panel wings (flying wing / BWB / cranked).
    panels = []
    for idx in range(1, 32):
        sec = f"XSec_{idx}"
        if not _api("FindParm")(parent, "Span", sec):
            break
        pvals = _get_many(parent, [(n, sec) for n in ("Span", "Root_Chord", "Tip_Chord", "Sweep", "Sweep_Location", "Dihedral")])
        sp = float(pvals[(sec, "Span")] or 0.0)
        rc = float(pvals[(sec, "Root_Chord")] or 0.0)
        tc = float(pvals[(sec, "Tip_Chord")] or rc)
        sw = float(pvals[(sec, "Sweep")] or 0.0)
        sl = float(pvals[(sec, "Sweep_Location")] if pvals[(sec, "Sweep_Location")] is not None else 0.25)
        dh = float(pvals[(sec, "Dihedral")] or 0.0)
        if sp > 0.0:
            panels.append((sp, rc, tc, sw, sl, dh))

    if not panels:
        root = float(_get(parent, "Root_Chord", "XSec_1") or 1.0)
        tip = float(_get(parent, "Tip_Chord", "XSec_1") or root)
        sweep = float(_get(parent, "Sweep", "XSec_1") or 0.0)
        dihedral = float(_get(parent, "Dihedral", "XSec_1") or 0.0)
        le = [px + target_y * math.tan(math.radians(sweep)), py + target_y, pz + target_y * math.tan(math.radians(dihedral))]
        te = [le[0] + tip, le[1], le[2]]
        return {"tip_le_xyz": le, "tip_te_xyz": te, "tip_chord": tip, "root_chord": root,
                "span": span, "sweep_deg": sweep, "dihedral_deg": dihedral, "eta": eta}

    root_chord = panels[0][1]
    x_cur, y_cur, z_cur = px, py, pz
    chord_at_y = root_chord
    last_sweep = panels[0][3]
    last_dihedral = panels[0][5]
    rem = target_y
    for sp, rc, tc, sw, sl, dh in panels:
        frac = 1.0 if rem >= sp else (rem / max(sp, 1e-9))
        dy = sp * frac
        chord_next = rc + (tc - rc) * frac
        dx = sl * (rc - chord_next) + dy * math.tan(math.radians(sw))
        dz = dy * math.tan(math.radians(dh))
        x_cur += dx
        y_cur += dy
        z_cur += dz
        chord_at_y = chord_next
        last_sweep = sw
        last_dihedral = dh
        rem -= dy
        if rem <= 1e-9:
            break

    le = [x_cur, y_cur, z_cur]
    te = [x_cur + chord_at_y, y_cur, z_cur]
    return {"tip_le_xyz": le, "tip_te_xyz": te, "tip_chord": chord_at_y, "root_chord": root_chord,
            "span": span, "sweep_deg": last_sweep, "dihedral_deg": last_dihedral, "eta": eta}


def _airfoil_spec(name):
    try:
        preset = get_airfoil_preset(name)
    except KeyError:
        return str(name)
    return {"type": "cst", **preset["kulfan"]}


def _containment(parent, geom_id):
    if not parent:
        return None
    parent = _unwrap_geom_id(parent)
    try:
        result = audit_geometry(pairs=[{"part_a": parent, "part_b": geom_id, "mode": "packaging"}])
        case = (result.get("pairs") or [None])[0]
        if isinstance(case, dict):
            return {"ok": bool(case.get("meets_bounds")), "min_distance": case.get("min_distance")}
    except Exception:
        pass
    outer, inner = _parent_bbox(parent), _mirrored_bbox_readback(geom_id)
    if not outer or not inner:
        return {"ok": False, "reason": "bbox unavailable"}
    tolerance = 0.02 * max(inner["max"][i] - inner["min"][i] for i in range(3))
    return {"ok": all(inner["min"][i] >= outer["min"][i] - tolerance and inner["max"][i] <= outer["max"][i] + tolerance for i in range(3))}


def add_turbofan_nacelle_pylon(name, fan_diameter, *, bypass_ratio=8.5, length_ratio=1.65,
                               x=0.0, y=0.0, z=0.0, parent="", eta=None, sym="xz",
                               mass_kg=None, chevron=False):
    """Closed-loop flow-through fan cowl, core cowl/plug and embedded wing pylon."""
    diameter = _positive(fan_diameter, "fan_diameter")
    ratio = _positive(length_ratio, "length_ratio")
    length = diameter * ratio
    parent = _unwrap_geom_id(parent) if parent else ""
    if parent and _geom_type(parent) != "WING":
        raise ValueError("Turbofan pylon parent must be WING")
    mount = None
    if parent and eta is not None:
        if not 0 <= float(eta) <= 1:
            raise ValueError("eta must be in [0, 1]")
        mount = _wing_tip(parent, float(eta))
        y = mount["tip_le_xyz"][1]
        wing_box = _parent_bbox(parent)
        z = float(wing_box["min"][2]) - 0.55 * diameter
        x = float(mount["tip_le_xyz"][0]) - 0.55 * length
    # Outer lip -> highlight -> max cowl diameter -> bypass nozzle exit, then inner return wall.
    # STACK circle `width`/`height` are FULL diameters (not radii): throat inner diameter ≈ 1.00*D,
    # outer max diameter ≈ 1.18*D, cleanly enclosing the 0.54*D core cowl.
    outer = ((0.0, 1.06), (.05, 1.14), (.18, 1.18), (.42, 1.14), (.70, 1.04), (.94, .92), (1.0, .88))
    inner = ((1.0, .78), (.88, .76), (.55, .74), (.22, .98), (.08, 1.00), (0.0, 1.02))
    sections = [{"x": length * f, "width": diameter * d, "height": diameter * d, "shape": "circle"} for f, d in outer]
    sections += [{"x": length * f, "width": diameter * d, "height": diameter * d, "shape": "circle"} for f, d in inner]
    sections.append(dict(sections[0]))
    nacelle = add_flow_duct(
        name, kind="STACK", sections=sections, length=length, loop=True,
        x=x, y=y, z=z, sym=sym, cap_min="none", cap_max="none",
        engine_xsecs={"inlet_face": 0, "inlet_lip": 1, "outlet_face": 6, "outlet_lip": 7},
        chevron={"number": 12, "amplitude": 0.06, "peak_radius": 0.015, "valley_radius": 0.015} if chevron else None,
    )
    nacelle_id = nacelle["geom_id"]
    core_length = .64 * length
    core = add_fuselage(
        f"{name}_CoreCowl", core_length, max_width=.54 * diameter, max_height=.54 * diameter,
        x=x + .34 * length, y=y, z=z, sym=sym, parent="",
    )
    core_id = core["geom_id"]
    plug = add_pod(f"{name}_Plug", .30 * length, max_width=.25 * diameter,
                   x=x + .73 * length, y=y, z=z, sym=sym)
    plug_id = plug["geom_id"]
    geom_ids = [nacelle_id, core_id, plug_id]
    pylon_id = None
    if parent:
        wing_box = _parent_bbox(parent)
        top = float(wing_box["min"][2]) + .02 * diameter
        bottom = z + .54 * diameter
        height = top - bottom + .06 * diameter
        if height <= 0:
            raise ValueError("Parent wing is below the nacelle; provide an explicit mounted position")
        # add_wing splits TotalSpan across XZ mirror, so double span when sym="xz" to preserve per-side pylon height.
        pylon_span = (2.0 * height) if str(sym).strip().lower() == "xz" else height
        pylon = add_wing(
            f"{name}_Pylon", span=pylon_span, area=pylon_span * .32 * length, taper=.55,
            sweep_le_deg=18.0, dihedral_deg=0.0, airfoil="0012", sym=sym,
            x=x + .56 * length, y=y, z=bottom - .03 * diameter, rotate_x=90.0,
        )
        pylon_id = pylon["geom_id"]
        geom_ids.append(pylon_id)
    if mass_kg is not None:
        set_mass_props(nacelle_id, mass_kg=_positive(mass_kg, "mass_kg"), cg=[.45 * length, 0, 0])
    sets = {"oml": geom_ids, "lifting": [pylon_id] if pylon_id else [], "packaging": []}
    return _receipt(name, geom_ids, primary=nacelle_id, sets=sets,
                    nacelle_id=nacelle_id, core_cowl_id=core_id, plug_id=plug_id, pylon_id=pylon_id,
                    mount=mount, fan_diameter=diameter, length=length, bypass_ratio=float(bypass_ratio),
                    flowthrough=True)


def add_winglet(name, *, parent="", kind="blended", height=1.6, root_chord=None,
                tip_chord=None, cant_deg=75.0, sweep_deg=38.0, toe_out_deg=0.0,
                airfoil="sc20410", sym="xz", x=0.0, y=0.0, z=0.0):
    """Native blended/raked wingtip or streamlined tip tank with exact root overlap."""
    kind = str(kind).strip().lower().replace("-", "_")
    if kind not in {"blended", "raked", "tip_tank"}:
        raise ValueError("winglet kind must be blended, raked or tip_tank")
    height = _positive(height, "height")
    parent = _unwrap_geom_id(parent) if parent else ""
    mount = _wing_tip(parent) if parent else None
    if mount:
        root_chord = float(root_chord or mount["tip_chord"])
        le = mount["tip_le_xyz"]
        x, y, z = le[0] - .015 * root_chord, le[1], le[2]
        # A winglet attached to a mirrored wing follows the same global symmetry.
        sym = "xz" if int(round(float(_get(parent, "Sym_Planar_Flag", "Sym") or 0))) else "none"
    root_chord = _positive(root_chord or .45 * height, "root_chord")
    tip_chord = _positive(tip_chord or .48 * root_chord, "tip_chord")
    if kind == "tip_tank":
        result = add_pod(f"{name}_Tank", length=max(height * 2.4, root_chord * 2.2),
                         max_width=max(.22, root_chord * .55), x=x - .25 * height,
                         y=y, z=z + .22 * height, sym=sym)
        return _receipt(name, [result["geom_id"]], sets={"oml": [result["geom_id"]], "lifting": [], "packaging": []},
                        kind=kind, mount=mount, tip_tank_id=result["geom_id"])
    if kind == "raked":
        raked_span = (2.0 * height) if str(sym).strip().lower() == "xz" else height
        result = add_wing(name, span=raked_span, area=raked_span * (root_chord + tip_chord) / 2,
                          taper=tip_chord / root_chord, sweep_le_deg=sweep_deg,
                          dihedral_deg=cant_deg, airfoil=_airfoil_spec(airfoil), sym=sym,
                          x=x, y=y, z=z, rotate_z=-float(toe_out_deg))
        return _receipt(name, [result["geom_id"]], sets={"oml": [result["geom_id"]], "lifting": [result["geom_id"]], "packaging": []},
                        kind=kind, mount=mount, winglet_id=result["geom_id"])
    transition = .42 * height
    upper = height - transition
    upper_tip = tip_chord
    joint_chord = root_chord + (tip_chord - root_chord) * .42
    result = add_multi_wing(
        name,
        panels=[
            {"semi_span": transition, "root_chord": root_chord, "tip_chord": joint_chord,
             "sweep_le_deg": sweep_deg * .35, "dihedral_deg": cant_deg * .55, "airfoil": _airfoil_spec(airfoil)},
            {"semi_span": upper, "root_chord": joint_chord, "tip_chord": upper_tip,
             "sweep_le_deg": sweep_deg, "dihedral_deg": cant_deg, "airfoil": _airfoil_spec(airfoil)},
        ],
        blends={1: {"InLEMode": "match_in_le_trap", "InTEMode": "match_in_te_trap",
                    "OutLEMode": "free", "OutTEMode": "free", "InLEStrength": .7, "InTEStrength": .7}},
        sym=sym, x=x, y=y, z=z, rotate_z=-float(toe_out_deg), relative_dihedral=False,
    )
    gid = result["geom_id"]
    return _receipt(name, [gid], sets={"oml": [gid], "lifting": [gid], "packaging": []},
                    kind=kind, mount=mount, winglet_id=gid, blend_station=1)


_PROP_PROFILES = {
    "cruise_prop": {"beta": 26.0, "af": 110.0, "cli": .55, "airfoil": "clarky", "root_cluster": 1.2},
    "evtol_hover_rotor": {"beta": 18.0, "af": 145.0, "cli": .72, "airfoil": "0012", "root_cluster": 1.5},
    "uav_electric": {"beta": 22.0, "af": 85.0, "cli": .48, "airfoil": "e387", "root_cluster": 1.1},
}


def add_bemt_prop(name, diameter, *, x=0.0, y=0.0, z=0.0, blades=3,
                  profile="cruise_prop", beta_34_deg=26.0, activity_factor=110.0,
                  hub_diameter_ratio=0.16, sym="none", parent="", normal=(-1, 0, 0),
                  mass_kg=None, rpm=None, ct=None, cp=None):
    """Native PROP_BLADES with engineering chord/twist distribution and spinner mass anchor."""
    diameter = _positive(diameter, "diameter")
    key = str(profile).strip().lower()
    if key not in _PROP_PROFILES:
        raise ValueError(f"Unknown propeller profile {profile!r}")
    if not isinstance(blades, int) or isinstance(blades, bool) or not 1 <= blades <= 32:
        raise ValueError("blades must be an integer in 1..32")
    preset = _PROP_PROFILES[key]
    ratio = _finite_number(hub_diameter_ratio, "hub_diameter_ratio")
    if not 0 < ratio < .6:
        raise ValueError("hub_diameter_ratio must be in (0, 0.6)")
    prop = add_prop(name, diameter, blades=blades, x=x, y=y, z=z, normal=normal, sym=sym, parent=parent,
                    beta34=beta_34_deg, rpm=rpm, ct=ct, cp=cp, hub_diameter=diameter * ratio)
    gid = prop["geom_id"]
    af_target = _positive(activity_factor, "activity_factor")
    _set_many(gid, [("PropMode", "Design", float(vsp.PROP_BLADES)), ("UseBeta34Flag", "Design", 1.0),
                    ("InCluster", "Design", preset["root_cluster"]), ("OutCluster", "Design", 1.15)])
    # AF/CLi/Chord/Solidity are derived readbacks of the CHORD/TWIST P-curves in
    # OpenVSP 3.55.0 (not independent inputs).  Scale the native chord curve so
    # its integral lands on the requested activity factor, then set a twist
    # distribution anchored at Beta34 at r/R=0.75.
    chord_t = [float(v) for v in vsp.PCurveGetTVec(gid, vsp.PROP_CHORD)]
    chord_v = [float(v) for v in vsp.PCurveGetValVec(gid, vsp.PROP_CHORD)]
    if chord_t and chord_v:
        def _rcub(tvals, vvals):
            total = 0.0
            for i in range(len(tvals) - 1):
                dt = tvals[i + 1] - tvals[i]
                total += dt * (tvals[i] ** 3 * vvals[i] + tvals[i + 1] ** 3 * vvals[i + 1]) / 2.0
            return total
        integral = _rcub(chord_t, chord_v)
        if integral > 0 and af_target > 0:
            scale = af_target / max(1e-12, (100000.0 / 16.0) * 0.5 * integral)
            chord_v = [max(1e-8, v * scale) for v in chord_v]
            vsp.SetPCurve(gid, vsp.PROP_CHORD, chord_t, chord_v, int(vsp.PCurveGetType(gid, vsp.PROP_CHORD)))
    twist_t = [float(v) for v in vsp.PCurveGetTVec(gid, vsp.PROP_TWIST)]
    if twist_t:
        twist_v = [float(beta_34_deg) + 38.0 * (0.75 - t) for t in twist_t]
        vsp.SetPCurve(gid, vsp.PROP_TWIST, twist_t, twist_v, int(vsp.PCurveGetType(gid, vsp.PROP_TWIST)))
    vsp.Update()
    surface = vsp.GetXSecSurf(gid, 0)
    for index in range(int(vsp.GetNumXSec(surface))):
        from vspkit_airfoil import set_airfoil
        set_airfoil(gid, _airfoil_spec(preset["airfoil"]), stations=[index])
    vsp.Update()
    spinner = add_pod(f"{name}_Spinner", length=.42 * diameter, max_width=diameter * ratio * 1.12,
                      x=x, y=y, z=z, sym=sym, parent=parent)
    spinner_id = spinner["geom_id"]
    for pid in vsp.GetGeomParmIDs(gid):
        if vsp.GetParmName(pid) in {"PointMass", "Density", "Mass_Area"}:
            _write_parm(pid, 0.0)
    if mass_kg is not None:
        set_mass_props(spinner_id, mass_kg=_positive(mass_kg, "mass_kg"), cg=[.15 * diameter, 0, 0])
    return _receipt(name, [gid, spinner_id], primary=gid,
                    sets={"oml": [gid, spinner_id], "lifting": [gid], "packaging": []},
                    prop_id=gid, spinner_id=spinner_id, mass_geom_id=spinner_id,
                    profile=key, beta_34_deg=float(beta_34_deg), activity_factor=float(activity_factor),
                    actual_activity_factor=float(_get(gid, "AF", "Design") or 0.0),
                    actual_cl_i=float(_get(gid, "CLi", "Design") or 0.0),
                    actuator_disk=prop.get("actuator_disk"))


def _configure_bogie(bogie_id, *, x, y, z, diameter, width, symmetrical=False,
                     num_across=1, num_tandem=1, steering=0.0):
    items = [
        ("Symmetrical", "Bogie", 1.0 if symmetrical else 0.0),
        ("XContactPt", "Bogie", x), ("YContactPt", "Bogie", y), ("ZAboveGround", "Bogie", z),
        ("NumAcross", "Bogie", float(num_across)), ("NumTandem", "Bogie", float(num_tandem)),
        ("DiameterMode", "Tire", float(vsp.TIRE_DIM_MODEL)), ("DiameterModel", "Tire", diameter),
        ("WidthMode", "Tire", float(vsp.TIRE_DIM_MODEL)), ("WidthModel", "Tire", width),
        ("SteeringAngle", "Bogie", steering),
    ]
    _set_many(bogie_id, items)


def add_landing_gear(name, *, kind="tricycle", main_x=4.5, main_y=1.6, nose_x=1.2,
                     ground_z=-1.4, tire_diameter=0.55, tire_width=0.20,
                     main_num_across=2, main_num_tandem=1, nose_num_across=1,
                     parent="", mass_kg=None):
    """Native GEAR bogies with model-unit tires, or paired streamlined skid tubes."""
    kind = str(kind).strip().lower().replace("-", "_")
    if kind not in {"tricycle", "taildragger", "skid"}:
        raise ValueError("landing_gear kind must be tricycle, taildragger or skid")
    diameter = _positive(tire_diameter, "tire_diameter")
    width = _positive(tire_width, "tire_width")
    for label, value in (("main_num_across", main_num_across), ("main_num_tandem", main_num_tandem), ("nose_num_across", nose_num_across)):
        if not isinstance(value, int) or isinstance(value, bool) or not 1 <= value <= 8:
            raise ValueError(f"{label} must be an integer in 1..8")
    parent = _unwrap_geom_id(parent) if parent else ""
    if kind == "skid":
        ids = []
        skid_length = max(2.2, abs(main_x - nose_x) * .65)
        for side in (-1, 1):
            skid = add_loft_body(
                f"{name}_{'L' if side < 0 else 'R'}", skid_length, kind="FUSELAGE",
                sections=[{"x": 0, "width": .01, "height": .01, "shape": "point"},
                          {"x": .12 * skid_length, "width": .065, "height": .055, "shape": "ellipse"},
                          {"x": .75 * skid_length, "width": .055, "height": .05, "shape": "ellipse"},
                          {"x": skid_length, "width": .01, "height": .01, "shape": "point"}],
                x=nose_x, y=side * max(.22, main_y * .35), z=ground_z + .05, parent=parent,
            )
            ids.append(skid["geom_id"])
        if mass_kg is not None:
            for gid in ids:
                set_mass_props(gid, mass_kg=_positive(mass_kg, "mass_kg") / len(ids), cg=[.5 * skid_length, 0, 0])
        return _receipt(name, ids, sets={"oml": ids, "lifting": [], "packaging": []}, kind=kind, skid_ids=ids)
    gid = _new_geometry("GEAR", name, parent, 0)
    _set_many(gid, [
        ("m_ModelLenUnits", "Gear", float(vsp.LEN_M)),
        ("ShowNominalGroundPlane", "GroundPlane", 0.0),
    ])
    vsp.DelAllBogies(gid)
    bogies = []
    main_bogie = vsp.CreateAndAddBogie(gid)
    if not main_bogie:
        raise ValueError("CreateAndAddBogie failed")
    _configure_bogie(
        main_bogie, x=main_x, y=abs(float(main_y)), z=ground_z,
        diameter=diameter, width=width, symmetrical=True,
        num_across=main_num_across, num_tandem=main_num_tandem,
    )
    bogies.append(main_bogie)
    aux_bogie = vsp.CreateAndAddBogie(gid)
    if not aux_bogie:
        raise ValueError("CreateAndAddBogie failed")
    _configure_bogie(
        aux_bogie, x=nose_x, y=0.0, z=ground_z,
        diameter=diameter * (0.45 if kind == "taildragger" else 0.78),
        width=width * (0.55 if kind == "taildragger" else 0.8),
        symmetrical=False, num_across=nose_num_across, num_tandem=1,
        steering=12.0 if kind == "tricycle" else 0.0,
    )
    bogies.append(aux_bogie)
    vsp.Update()
    if mass_kg is not None:
        set_mass_props(gid, mass_kg=_positive(mass_kg, "mass_kg"), cg=[.5 * main_x, 0, 0])
    result = _receipt(name, [gid], sets={"oml": [gid], "lifting": [], "packaging": []}, kind=kind,
                      gear_id=gid, bogie_ids=bogies, bogie_count=len(bogies))
    if abs(float(_get(gid, "X_Rel_Location", "XForm") or 0)) > 1e-9:
        raise ValueError("GEAR contact coordinates must remain in its native local frame")
    return result


def add_belly_fairing(name, *, parent="", length=5.0, width=2.2, height=0.8,
                      x=3.0, z=-0.6, nose_sharpness=0.5):
    length = _positive(length, "length")
    width = _positive(width, "width")
    height = _positive(height, "height")
    sharp = _finite_number(nose_sharpness, "nose_sharpness")
    if not 0 <= sharp <= 1:
        raise ValueError("nose_sharpness must be in [0, 1]")
    parent = _unwrap_geom_id(parent) if parent else ""
    if parent:
        box = _parent_bbox(parent)
        x = .5 * (box["min"][0] + box["max"][0]) - .5 * length
        z = box["min"][2] - .55 * height
    profile = (
        (0.0, .03, .03), (.04 + .08 * (1 - sharp), .38, .42), (.14, .72, .78),
        (.30, .96, .98), (.55, 1.0, 1.0), (.78, .82, .80), (.92, .45, .42), (1.0, .04, .04),
    )
    result = add_loft_body(name, length, kind="FUSELAGE",
                           sections=[{"x": length * f, "width": width * w, "height": height * h,
                                      "shape": "point" if f in (0.0, 1.0) else "ellipse"} for f, w, h in profile],
                           x=x, y=0, z=z, parent=parent, cap_min="none", cap_max="none")
    gid = result["geom_id"]
    return _receipt(name, [gid], sets={"oml": [gid], "lifting": [], "packaging": []}, fairing_id=gid)


def add_canopy(name, *, parent="", kind="bubble", length=2.4, width=0.95,
               height=0.55, x=1.8, z=0.45):
    kind = str(kind).strip().lower()
    if kind not in {"bubble", "tandem"}:
        raise ValueError("canopy kind must be bubble or tandem")
    length, width, height = _positive(length, "length"), _positive(width, "width"), _positive(height, "height")
    if kind == "bubble":
        profile = (
            (0.0, .02, .02), (.08, .34, .36), (.22, .72, .76), (.42, .96, .98),
            (.65, 1.0, 1.0), (.84, .74, .68), (1.0, .03, .03),
        )
    else:
        profile = (
            (0.0, .02, .02), (.07, .45, .48), (.18, .95, .96), (.32, 1.0, 1.0),
            (.44, .72, .55), (.52, .74, .60), (.64, 1.0, 1.0), (.80, .92, .90),
            (.93, .45, .42), (1.0, .02, .02),
        )
    sections = [{"x": length * f, "width": width * w, "height": height * h,
                 "shape": "point" if f in (0.0, 1.0) else "ellipse"} for f, w, h in profile]
    result = add_loft_body(name, length, kind="FUSELAGE", sections=sections,
                           x=x, y=0, z=z, parent=_unwrap_geom_id(parent) if parent else "",
                           cap_min="none", cap_max="none")
    gid = result["geom_id"]
    return _receipt(name, [gid], sets={"oml": [gid], "lifting": [], "packaging": []}, canopy_id=gid, kind=kind)


def add_s_duct_inlet(name, *, kind="chin", length=2.6, inlet_width=0.65, inlet_height=0.42,
                     exit_diameter=0.58, vertical_offset=0.25, x=2.5, y=0.0, z=-0.45,
                     sym="none", parent=""):
    kind = str(kind).strip().lower().replace("-", "_")
    if kind not in {"chin", "side_bifurcated", "dorsal"}:
        raise ValueError("S-duct kind must be chin, side_bifurcated or dorsal")
    length = _positive(length, "length")
    inlet_width = _positive(inlet_width, "inlet_width")
    inlet_height = _positive(inlet_height, "inlet_height")
    exit_diameter = _positive(exit_diameter, "exit_diameter")
    if kind == "side_bifurcated":
        sym = "xz"
        y = max(abs(float(y)), inlet_width * .8)
    offset = float(vertical_offset) * (1 if kind == "dorsal" else -1)
    # Centerline offset is carried by incremental STACK ZDelta steps (OpenVSP STACK
    # accumulates XDelta/YDelta/ZDelta station-by-station); outbound rises/drops to
    # `offset * o` and the annular return retraces back to z=0 cleanly.
    fractions = (0.0, .12, .30, .50, .72, .90, 1.0)
    offsets = (0.0, .10, .38, .78, 1.0, .88, .45)
    sections = []
    prev_z = 0.0
    for f, o in zip(fractions, offsets, strict=True):
        w = inlet_width * (1 - f) + exit_diameter * f
        h = inlet_height * (1 - f) + exit_diameter * f
        cur_z = offset * o
        sections.append({"x": length * f, "width": w, "height": h, "shape": "ellipse",
                         "z_delta": cur_z - prev_z})
        prev_z = cur_z
    for f, o in zip(reversed(fractions), reversed(offsets), strict=True):
        w = (inlet_width * (1 - f) + exit_diameter * f) * .82
        h = (inlet_height * (1 - f) + exit_diameter * f) * .82
        cur_z = offset * o
        sections.append({"x": length * f, "width": w, "height": h, "shape": "ellipse",
                         "z_delta": cur_z - prev_z})
        prev_z = cur_z
    close_sec = dict(sections[0])
    close_sec["z_delta"] = 0.0 - prev_z
    sections.append(close_sec)
    result = add_flow_duct(name, kind="STACK", sections=sections, length=length, loop=True,
                           x=x, y=y, z=z, sym=sym, cap_min="none", cap_max="none",
                           engine_xsecs={"inlet_face": 0, "inlet_lip": 1, "outlet_face": 6, "outlet_lip": 7})
    gid = result["geom_id"]
    return _receipt(name, [gid], sets={"oml": [gid], "lifting": [], "packaging": []}, inlet_id=gid, kind=kind)


_PAYLOAD_SPECS = {
    "arinc600_4mcu": (.324, .124, .194, 9.5),
    "arinc600_6mcu": (.324, .190, .194, 14.5),
}


def add_standard_payload(name, *, standard="arinc600_6mcu", x=1.5, y=0.0, z=0.0,
                         parent="", sym="none", count=1, energy_kwh=None, mass_kg=None):
    key = str(standard).strip().lower().replace("-", "_")
    if not isinstance(count, int) or isinstance(count, bool) or not 1 <= count <= 64:
        raise ValueError("count must be an integer in 1..64")
    parent = _unwrap_geom_id(parent) if parent else ""
    ids = []
    containment = None
    if key in _PAYLOAD_SPECS:
        length, width, height, default_mass = _PAYLOAD_SPECS[key]
        for index in range(count):
            result = add_loft_body(
                f"{name}_{index + 1:d}", length, kind="FUSELAGE",
                sections=[{"x": 0, "width": width, "height": height, "shape": "rounded_rect", "radius": .012},
                          {"x": length, "width": width, "height": height, "shape": "rounded_rect", "radius": .012}],
                x=x + index * (length + .025), y=y, z=z, sym=sym, parent=parent, cap_min="flat", cap_max="flat")
            gid = result["geom_id"]
            ids.append(gid)
            set_mass_props(gid, mass_kg=_positive(mass_kg or default_mass, "mass_kg") / count, cg=[.5 * length, 0, 0])
            if parent:
                containment = _containment(parent, gid)
        domain_set = "packaging"
    elif key == "iata_ld3_uld":
        length, height, default_mass = 1.562, 1.626, 1150.0
        bottom, top = 1.534, 2.007
        # OpenVSP XS_FILE_FUSE requires closed XY points starting at right-most point,
        # running clockwise: right -> outboard belly bevel -> bottom -> left -> top -> right.
        bevel_h = 0.508
        cy = height / 2.0
        eps = 1e-4
        points = [
            [top / 2, 0.0, 0.0],
            [top / 2, bevel_h - cy, 0.0],
            [-top / 2 + bottom, -cy, 0.0],
            [-top / 2 + bottom * 0.5, -cy - eps, 0.0],
            [-top / 2, -cy, 0.0],
            [-top / 2 - eps, 0.0, 0.0],
            [-top / 2, cy, 0.0],
            [0.0, cy + eps, 0.0],
            [top / 2, cy, 0.0],
            [top / 2, 0.0, 0.0],
        ]
        for index in range(count):
            result = add_loft_body(
                f"{name}_{index + 1:d}", length, kind="FUSELAGE",
                sections=[{"x": 0, "shape": "file_fuse", "file_points": points},
                          {"x": length, "shape": "file_fuse", "file_points": points}],
                x=x + index * (length + .04), y=y, z=z, sym=sym, parent=parent, cap_min="flat", cap_max="flat")
            gid = result["geom_id"]
            ids.append(gid)
            set_mass_props(gid, mass_kg=_positive(mass_kg or default_mass, "mass_kg") / count, cg=[.5 * length, 0, .5 * height])
            if parent:
                containment = _containment(parent, gid)
        domain_set = "packaging"
    elif key in {"wescam_mx10", "wescam_mx15"}:
        diameter, total_height, default_mass = (.211, .263, 16.5) if key == "wescam_mx10" else (.394, .480, 36.0)
        base_height = total_height - diameter
        for index in range(count):
            base = add_loft_body(
                f"{name}_{index + 1:d}_Base", base_height, kind="FUSELAGE",
                sections=[{"x": 0, "width": diameter * .55, "height": diameter * .45, "shape": "rounded_rect", "radius": .015},
                          {"x": base_height, "width": diameter * .55, "height": diameter * .45, "shape": "rounded_rect", "radius": .015}],
                x=x + index * (diameter + .05), y=y, z=z, sym=sym, parent=parent, cap_min="flat", cap_max="flat")
            sphere = add_pod(f"{name}_{index + 1:d}_Gimbal", diameter, max_width=diameter,
                             x=x + index * (diameter + .05) + .5 * base_height, y=y, z=z + .5 * base_height,
                             sym=sym, parent=parent)
            ids.extend([base["geom_id"], sphere["geom_id"]])
            set_mass_props(base["geom_id"], mass_kg=_positive(mass_kg or default_mass, "mass_kg") / count,
                           cg=[.5 * base_height, 0, 0])
            if parent:
                containment = _containment(parent, sphere["geom_id"])
        domain_set = "oml"
    elif key == "battery_pack_21700":
        energy = _positive(energy_kwh if energy_kwh is not None else 45.0, "energy_kwh")
        mass = _positive(mass_kg or energy * 1000.0 / 220.0, "mass_kg")
        volume = energy * 1000.0 / 380.0 / 1000.0
        length, width = 1.2, .60
        height = volume / (length * width)
        for index in range(count):
            result = add_loft_body(
                f"{name}_{index + 1:d}", length, kind="FUSELAGE",
                sections=[{"x": 0, "width": width, "height": height, "shape": "rounded_rect", "radius": .018},
                          {"x": length, "width": width, "height": height, "shape": "rounded_rect", "radius": .018}],
                x=x + index * (length + .03), y=y, z=z, sym=sym, parent=parent, cap_min="flat", cap_max="flat")
            gid = result["geom_id"]
            ids.append(gid)
            set_mass_props(gid, mass_kg=mass / count, cg=[.5 * length, 0, 0])
            if parent:
                containment = _containment(parent, gid)
        domain_set = "packaging"
    elif key == "underwing_drop_tank":
        if sym == "none":
            sym = "xz"
        length, diameter = 2.6, .42
        pylon_span = .64 if str(sym).strip().lower() == "xz" else .32
        for index in range(count):
            tank = add_pod(f"{name}_{index + 1:d}_Tank", length, max_width=diameter,
                           x=x + index * (length + .15), y=y, z=z, sym=sym, parent=parent)
            pylon = add_wing(f"{name}_{index + 1:d}_Pylon", span=pylon_span, area=pylon_span * .18, taper=.6,
                             sweep_le_deg=12, dihedral_deg=0, rotate_x=90.0, airfoil="0012", sym=sym,
                             x=x + index * (length + .15) + length * .48, y=y, z=z + .18, parent=parent)
            ids.extend([tank["geom_id"], pylon["geom_id"]])
            set_mass_props(tank["geom_id"], mass_kg=_positive(mass_kg or 310.0, "mass_kg") / count,
                           cg=[.5 * length, 0, 0])
        domain_set = "oml"
    else:
        raise ValueError(f"Unknown payload standard {standard!r}")
    sets = {"oml": ids if domain_set == "oml" else [], "lifting": [], "packaging": ids if domain_set == "packaging" else []}
    return _receipt(name, ids, sets=sets, standard=key, count=count,
                    **({"containment": containment} if containment is not None else {}))


def add_human_crew(name, *, percentile=95, pose="seated", x=1.8, y=0.0, z=0.0,
                   sym="none", parent="", mass_kg=None):
    if percentile not in {50, 95}:
        raise ValueError("percentile must be 50 or 95")
    pose_key = str(pose).strip().lower()
    if pose_key not in {"seated", "standing"}:
        raise ValueError("pose must be seated or standing")
    gid = _new_geometry("HUMAN", name, _unwrap_geom_id(parent) if parent else "", 0)
    _, symmetry = _symmetry_mask(sym)
    if symmetry:
        _set(gid, "Sym_Planar_Flag", "Sym", symmetry)
    _set_many(gid, [("LenUnit", "Anthropometric", float(vsp.LEN_M)),
                    ("MassUnit", "Anthropometric", float(vsp.MASS_UNIT_KG)),
                    ("Stature_pct", "Anthropometric", percentile / 100.0),
                    ("BMI_pct", "Anthropometric", .5),
                    ("PresetPose", "Pose", 1.0 if pose_key == "seated" else 0.0),
                    ("RLSym", "Pose", 1.0),
                    ("X_Rel_Location", "XForm", _finite_number(x, "x")),
                    ("Y_Rel_Location", "XForm", _finite_number(y, "y")),
                    ("Z_Rel_Location", "XForm", _finite_number(z, "z"))])
    vsp.Update()
    if mass_kg is not None:
        set_mass_props(gid, mass_kg=_positive(mass_kg, "mass_kg"))
    return _receipt(name, [gid], sets={"oml": [gid], "lifting": [], "packaging": []},
                    human_id=gid, percentile=percentile, pose=pose_key,
                    stature_m=float(_get(gid, "Stature", "Anthropometric")),
                    native_mass=float(_get(gid, "Mass", "Anthropometric") or 0))


# Existing native assemblies are exposed through the same validated SSOT.
def add_fuselage_preset(name, *, preset="transport", length=12.0, width=2.0, height=2.1,
                        x=0.0, y=0.0, z=0.0, parent="", sym="none"):
    result = add_fuselage(name, length, max_width=width, max_height=height, preset=preset,
                          x=x, y=y, z=z, parent=parent, sym=sym)
    return _receipt(name, [result["geom_id"]], sets={"oml": [result["geom_id"]], "lifting": [], "packaging": []}, preset=preset)


def add_wing_preset(name, *, preset="transport", span=None, area=None, taper=None,
                    sweep_deg=None, dihedral_deg=None, airfoil="sc20410", x=0.0, y=0.0, z=0.0,
                    parent="", sym="xz"):
    presets = {
        "transport": (16.0, 28.0, .45, 20.0, 3.0),
        "uav": (4.2, 5.6, .62, 6.0, 2.0),
        "glider": (18.0, 10.5, .85, 2.0, 1.5),
    }
    if preset not in presets:
        raise ValueError("Unknown wing preset")
    d_span, d_area, d_taper, d_sweep, d_dih = presets[preset]
    span = d_span if span is None else span
    area = d_area if area is None else area
    taper = d_taper if taper is None else taper
    sweep_deg = d_sweep if sweep_deg is None else sweep_deg
    dihedral_deg = d_dih if dihedral_deg is None else dihedral_deg
    result = add_wing(name, span, area, taper=taper, sweep_le_deg=sweep_deg, dihedral_deg=dihedral_deg,
                      airfoil=_airfoil_spec(airfoil), x=x, y=y, z=z, parent=parent, sym=sym)
    return _receipt(name, [result["geom_id"]], sets={"oml": [result["geom_id"]], "lifting": [result["geom_id"]], "packaging": []},
                    preset=preset, aspect_ratio=result["aspect_ratio"])


def add_tail_preset(name, *, preset="conventional", x=8.0, z=0.0, scale=1.0, parent=""):
    dimensions = {
        "conventional": (5.0, 4.2, 2.5, 2.0), "t_tail": (5.0, 4.0, 2.6, 2.0),
        "v_tail": (4.2, 4.4, 2.6, 2.1), "canard": (3.2, 2.8, 0, 0),
    }
    if preset not in dimensions:
        raise ValueError("Unknown tail preset")
    hs, ha, vs, va = dimensions[preset]
    result = add_tail_assembly(preset, x=x, z=z, h_span=hs * scale, h_area=ha * scale**2,
                               v_span=vs * scale, v_area=va * scale**2, taper=.5,
                               sweep_deg=18, v_dihedral_deg=32, airfoil="0012", controls=True,
                               name_prefix=name)
    return _receipt(name, result["geom_ids"], sets={"oml": result["geom_ids"], "lifting": result["geom_ids"], "packaging": []},
                    preset=preset, control_groups=result.get("control_groups", []))


def add_propeller_unit_preset(name, *, preset="tractor", diameter=2.2, x=2.0, y=0.0, z=0.0,
                              blades=3, sym="none", parent="", mass_kg=None):
    result = add_prop_unit(name, diameter, x, y=y, z=z, kind=preset, blades=blades, sym=sym,
                           nacelle_length=.65 * diameter, nacelle_diameter=.32 * diameter,
                           mass_kg=mass_kg, parent=parent)
    ids = result["geom_ids"]
    return _receipt(name, ids, sets={"oml": ids, "lifting": [result["prop_id"]], "packaging": []},
                    preset=preset, prop_id=result["prop_id"], nacelle_id=result["nacelle_id"])


def add_transport_fuselage(name, *, length=18.0, width=2.8, height=3.0, x=0.0, y=0.0, z=0.0, parent=""):
    return add_fuselage_preset(name, preset="transport", length=length, width=width, height=height, x=x, y=y, z=z, parent=parent)


def add_seat_group(name, *, rows=4, columns=2, pitch=.82, width=.46, x=1.0, y=0.0, z=-.35, parent="", mass_kg=None):
    if not isinstance(rows, int) or not 1 <= rows <= 30 or not isinstance(columns, int) or not 1 <= columns <= 8:
        raise ValueError("rows/columns outside supported range")
    total_seats = rows * columns
    per_seat_mass = _positive(mass_kg, "mass_kg") / total_seats if mass_kg is not None else None
    ids = []
    for row in range(rows):
        for column in range(columns):
            yy = y + (column - (columns - 1) / 2) * (width + .08)
            seat = add_loft_body(
                f"{name}_R{row + 1:d}C{column + 1:d}", .52, kind="FUSELAGE",
                sections=[{"x": 0, "width": width, "height": .12, "shape": "rounded_rect", "radius": .04},
                          {"x": .40, "width": width, "height": .12, "shape": "rounded_rect", "radius": .04},
                          {"x": .52, "width": width * .92, "height": .78, "shape": "rounded_rect", "radius": .05}],
                x=x + row * pitch, y=yy, z=z, parent=parent, cap_min="flat", cap_max="flat")
            ids.append(seat["geom_id"])
            if per_seat_mass is not None:
                set_mass_props(seat["geom_id"], mass_kg=per_seat_mass, cg=[.25, 0, .25])
    return _receipt(name, ids, sets={"oml": [], "lifting": [], "packaging": ids}, rows=rows, columns=columns)


_BUILDERS = {
    "add_turbofan_nacelle_pylon": add_turbofan_nacelle_pylon,
    "add_winglet": add_winglet,
    "add_bemt_prop": add_bemt_prop,
    "add_landing_gear": add_landing_gear,
    "add_belly_fairing": add_belly_fairing,
    "add_canopy": add_canopy,
    "add_s_duct_inlet": add_s_duct_inlet,
    "add_standard_payload": add_standard_payload,
    "add_human_crew": add_human_crew,
    "add_fuselage_preset": add_fuselage_preset,
    "add_wing_preset": add_wing_preset,
    "add_tail_preset": add_tail_preset,
    "add_propeller_unit_preset": add_propeller_unit_preset,
    "add_transport_fuselage": add_transport_fuselage,
    "add_seat_group": add_seat_group,
}


def _p(key, zh, en, default, *, kind="number", unit=None, minimum=None, maximum=None, step=None, options=None):
    row = {"key": key, "label": {"zh": zh, "en": en}, "type": kind, "default": default}
    if unit:
        row["unit"] = unit
    if minimum is not None:
        row["min"] = minimum
    if maximum is not None:
        row["max"] = maximum
    if step is not None:
        row["step"] = step
    if options is not None:
        row["options"] = [{"value": value, "label": {"zh": label_zh, "en": label_en}} for value, label_zh, label_en in options]
    return row


def _component(component_id, domain, zh, en, description_zh, description_en, regime, provenance,
               svg_kind, sets, mount, params, builder):
    return {"id": component_id, "version": "1.0.0", "domain": domain,
            "name": {"zh": zh, "en": en}, "description": {"zh": description_zh, "en": description_en},
            "regime": regime, "provenance": provenance, "svg_kind": svg_kind, "sets": sets,
            "mount_interface": mount, "params": params, "builder": builder}


_FREE = {"accepted_parent_types": [], "default_mode": "free", "anchor_defaults": {}}
_WING = {"accepted_parent_types": ["WING"], "default_mode": "wing_under_eta", "anchor_defaults": {"eta": .34}}
_TIP = {"accepted_parent_types": ["WING"], "default_mode": "wing_tip", "anchor_defaults": {"eta": 1.0}}
_FUSE = {"accepted_parent_types": ["FUSELAGE"], "default_mode": "fuselage_aft", "anchor_defaults": {}}

COMPONENT_CATALOG: list[dict] = [
    _component("fuselage.transport", "fuselage", "运输机机身", "Transport Fuselage", "客机/运输机多站位流线机身", "Multi-station transport fuselage", ["subsonic_transport"], "OpenVSP native fuselage loft", "fuselage", {"oml": True, "lifting": False, "packaging": False}, _FREE,
               [_p("length", "机身长度", "Length", 18, unit="m", minimum=.5, maximum=80, step=.1), _p("width", "最大宽度", "Max Width", 2.8, unit="m", minimum=.1, maximum=12, step=.05), _p("height", "最大高度", "Max Height", 3, unit="m", minimum=.1, maximum=12, step=.05)], "add_transport_fuselage"),
    _component("fuselage.ga_cabin", "fuselage", "通用航空机身", "GA Cabin Fuselage", "短舱客舱与流线头尾", "GA cabin with streamlined nose/tail", ["ga_regional"], "OpenVSP native fuselage loft", "fuselage", {"oml": True, "lifting": False, "packaging": False}, _FREE,
               [_p("length", "机身长度", "Length", 7.6, unit="m", minimum=.5, maximum=40, step=.1), _p("width", "最大宽度", "Max Width", 1.15, unit="m", minimum=.1, maximum=8, step=.05), _p("height", "最大高度", "Max Height", 1.35, unit="m", minimum=.1, maximum=8, step=.05)], "add_fuselage_preset"),
    _component("fuselage.uav_slender", "fuselage", "细长无人机机身", "Slender UAV Fuselage", "大展弦比无人机细长机身", "Slender high-aspect-ratio UAV body", ["uav_low_re"], "OpenVSP native fuselage loft", "fuselage", {"oml": True, "lifting": False, "packaging": False}, _FREE,
               [_p("length", "机身长度", "Length", 4.2, unit="m", minimum=.3, maximum=25, step=.1), _p("width", "最大宽度", "Max Width", .34, unit="m", minimum=.05, maximum=4, step=.01), _p("height", "最大高度", "Max Height", .42, unit="m", minimum=.05, maximum=4, step=.01)], "add_fuselage_preset"),
    _component("fuselage.evtol_cabin", "fuselage", "eVTOL 座舱机身", "eVTOL Cabin Fuselage", "分布式推进机身与客舱包络", "eVTOL cabin and packaging envelope", ["evtol_rotor"], "OpenVSP native fuselage loft", "fuselage", {"oml": True, "lifting": False, "packaging": False}, _FREE,
               [_p("length", "机身长度", "Length", 5.4, unit="m", minimum=.5, maximum=30, step=.1), _p("width", "最大宽度", "Max Width", 1.5, unit="m", minimum=.1, maximum=8, step=.05), _p("height", "最大高度", "Max Height", 1.45, unit="m", minimum=.1, maximum=8, step=.05)], "add_fuselage_preset"),
    _component("fuselage.supersonic", "fuselage", "超声速细长机身", "Supersonic Slender Fuselage", "低阻超声速机身剖面", "Low-drag supersonic body", ["supersonic"], "OpenVSP native fuselage loft", "fuselage", {"oml": True, "lifting": False, "packaging": False}, _FREE,
               [_p("length", "机身长度", "Length", 15, unit="m", minimum=1, maximum=80, step=.1), _p("width", "最大宽度", "Max Width", 1.1, unit="m", minimum=.1, maximum=8, step=.05), _p("height", "最大高度", "Max Height", 1.0, unit="m", minimum=.1, maximum=8, step=.05)], "add_fuselage_preset"),
    _component("wing.transport", "wing", "运输机后掠主翼", "Transport Swept Wing", "高展弦比跨声速主翼", "Transonic transport main wing", ["transonic", "subsonic_transport"], "NASA CRM/OpenVSP wing ratios", "wing", {"oml": True, "lifting": True, "packaging": False}, _FREE,
               [_p("span", "展长", "Span", 16, unit="m", minimum=.2, maximum=100, step=.1), _p("area", "机翼面积", "Wing Area", 28, unit="m²", minimum=.05, maximum=500, step=.1), _p("taper", "梢根比", "Taper", .45, minimum=.05, maximum=1, step=.01), _p("sweep_deg", "前缘后掠", "LE Sweep", 20, unit="deg", minimum=0, maximum=70, step=.5)], "add_wing_preset"),
    _component("wing.uav", "wing", "无人机高升力翼", "UAV High-Lift Wing", "低速无人机厚翼型", "Low-speed UAV thick wing", ["uav_low_re"], "OpenVSP native wing", "wing", {"oml": True, "lifting": True, "packaging": False}, _FREE,
               [_p("span", "展长", "Span", 4.2, unit="m", minimum=.2, maximum=60, step=.1), _p("area", "机翼面积", "Wing Area", 5.6, unit="m²", minimum=.05, maximum=200, step=.1), _p("taper", "梢根比", "Taper", .62, minimum=.05, maximum=1, step=.01)], "add_wing_preset"),
    _component("wing.glider", "wing", "高展弦比滑翔翼", "High-Aspect Glider Wing", "低速高升阻比机翼", "High L/D low-speed wing", ["ga_regional", "uav_low_re"], "OpenVSP native wing", "wing", {"oml": True, "lifting": True, "packaging": False}, _FREE,
               [_p("span", "展长", "Span", 18, unit="m", minimum=.5, maximum=100, step=.1), _p("area", "机翼面积", "Wing Area", 10.5, unit="m²", minimum=.05, maximum=300, step=.1), _p("taper", "梢根比", "Taper", .85, minimum=.05, maximum=1, step=.01)], "add_wing_preset"),
    _component("empennage.conventional", "empennage", "常规尾翼", "Conventional Empennage", "平尾+垂尾与操纵面", "Horizontal/vertical tail with controls", ["ga_regional", "subsonic_transport"], "OpenVSP native tail assembly", "tail", {"oml": True, "lifting": True, "packaging": False}, _FUSE,
               [_p("x", "纵向站位", "X Station", 8, unit="m", minimum=-20, maximum=80, step=.1), _p("scale", "尺度", "Scale", 1, minimum=.1, maximum=5, step=.05)], "add_tail_preset"),
    _component("empennage.t_tail", "empennage", "T 型尾翼", "T-Tail Empennage", "垂尾顶置平尾", "Tip-mounted horizontal tail", ["ga_regional", "subsonic_transport"], "OpenVSP native tail assembly", "tail", {"oml": True, "lifting": True, "packaging": False}, _FUSE,
               [_p("x", "纵向站位", "X Station", 8, unit="m", minimum=-20, maximum=80, step=.1), _p("scale", "尺度", "Scale", 1, minimum=.1, maximum=5, step=.05)], "add_tail_preset"),
    _component("empennage.v_tail", "empennage", "V 型尾翼", "V-Tail Empennage", "复合俯仰/航向操纵面", "Combined pitch/yaw surfaces", ["ga_regional", "uav_low_re"], "OpenVSP native tail assembly", "tail", {"oml": True, "lifting": True, "packaging": False}, _FUSE,
               [_p("x", "纵向站位", "X Station", 7, unit="m", minimum=-20, maximum=80, step=.1), _p("scale", "尺度", "Scale", 1, minimum=.1, maximum=5, step=.05)], "add_tail_preset"),
    _component("empennage.canard", "empennage", "鸭翼组件", "Canard Assembly", "前翼与升降操纵", "Forward wing and elevator", ["uav_low_re", "evtol_rotor"], "OpenVSP native tail assembly", "tail", {"oml": True, "lifting": True, "packaging": False}, {"accepted_parent_types": ["FUSELAGE"], "default_mode": "fuselage_nose", "anchor_defaults": {}},
               [_p("x", "纵向站位", "X Station", 2.5, unit="m", minimum=-20, maximum=80, step=.1), _p("scale", "尺度", "Scale", 1, minimum=.1, maximum=5, step=.05)], "add_tail_preset"),
    _component("propulsion.turbofan_nacelle_pylon", "propulsion", "通流涡扇短舱与吊架", "Flowthrough Turbofan & Pylon", "双涵道通流短舱、核心机与嵌入式吊架", "Flowthrough fan cowl, core and embedded pylon", ["subsonic_transport", "transonic"], "OpenVSP flowthrough STACK + NASA CRM nacelle/pylon ratios", "turbofan_nacelle_pylon", {"oml": True, "lifting": False, "packaging": False}, _WING,
               [_p("fan_diameter", "风扇直径", "Fan Diameter", 2.4, unit="m", minimum=.3, maximum=4.2, step=.05), _p("bypass_ratio", "涵道比", "Bypass Ratio", 8.5, minimum=2, maximum=15, step=.1), _p("length_ratio", "长径比", "Length/Diameter", 1.65, minimum=.8, maximum=3.5, step=.05), _p("mass_kg", "质量", "Mass", 1200, unit="kg", minimum=1, maximum=20000, step=10), _p("chevron", "锯齿尾喷口", "Chevron Nozzle", False, kind="boolean")], "add_turbofan_nacelle_pylon"),
    _component("propulsion.bemt_prop", "propulsion", "BEMT 工程螺旋桨", "BEMT Engineering Propeller", "实体桨叶、实度/活动因子与桨毂", "Solid blades with AF/solidity and spinner", ["ga_regional", "evtol_rotor", "uav_low_re"], "OpenVSP PROP_BLADES + UIUC propeller sections", "propeller", {"oml": True, "lifting": False, "packaging": False}, _FREE,
               [_p("diameter", "桨径", "Diameter", 2.2, unit="m", minimum=.15, maximum=12, step=.05), _p("blades", "桨叶数", "Blades", 3, minimum=1, maximum=12, step=1), _p("beta_34_deg", "0.75R 桨距角", "Beta 34", 26, unit="deg", minimum=5, maximum=55, step=.5), _p("activity_factor", "活动因子", "Activity Factor", 110, minimum=30, maximum=250, step=5), _p("profile", "桨叶分布", "Blade Profile", "cruise_prop", kind="select", options=[("cruise_prop", "巡航桨", "Cruise"), ("evtol_hover_rotor", "悬停旋翼", "Hover Rotor"), ("uav_electric", "电动无人机桨", "UAV Electric")])], "add_bemt_prop"),
    _component("propulsion.prop_unit", "propulsion", "螺旋桨/倾转旋翼单元", "Propeller / Tilt-Rotor Unit", "短舱、桨与倾转铰链", "Nacelle, propeller and tilt hinge", ["ga_regional", "evtol_rotor"], "OpenVSP native propulsion assembly", "propeller", {"oml": True, "lifting": False, "packaging": False}, _FREE,
               [_p("diameter", "桨径", "Diameter", 2.2, unit="m", minimum=.2, maximum=12, step=.05), _p("preset", "构型", "Configuration", "tractor", kind="select", options=[("tractor", "拉式", "Tractor"), ("pusher", "推式", "Pusher"), ("tilt_rotor", "倾转旋翼", "Tilt Rotor")])], "add_propeller_unit_preset"),
    _component("propulsion.s_duct_inlet", "propulsion", "S 弯进气道", "S-Duct Inlet", "颌下/两侧/背负式通流进气道", "Chin, side or dorsal flowthrough inlet", ["transonic", "supersonic", "evtol_rotor"], "OpenVSP offset STACK flowpath", "s_duct", {"oml": True, "lifting": False, "packaging": False}, _FUSE,
               [_p("kind", "形式", "Type", "chin", kind="select", options=[("chin", "颌下", "Chin"), ("side_bifurcated", "两侧", "Side Bifurcated"), ("dorsal", "背负", "Dorsal")]), _p("length", "长度", "Length", 2.6, unit="m", minimum=.4, maximum=8, step=.1), _p("inlet_width", "入口宽度", "Inlet Width", .65, unit="m", minimum=.1, maximum=3, step=.05)], "add_s_duct_inlet"),
    _component("wing.blended_winglet", "wing", "融合翼梢小翼", "Blended Winglet", "两段融合过渡翼梢小翼", "Two-station blended wingtip", ["transonic", "subsonic_transport"], "OpenVSP BlendWingSect + UIUC SC-20410", "winglet", {"oml": True, "lifting": True, "packaging": False}, _TIP,
               [_p("height", "高度", "Height", 1.6, unit="m", minimum=.1, maximum=6, step=.05), _p("cant_deg", "上反角", "Cant", 75, unit="deg", minimum=20, maximum=89, step=1), _p("sweep_deg", "后掠角", "Sweep", 38, unit="deg", minimum=0, maximum=70, step=1), _p("kind", "形式", "Type", "blended", kind="select", options=[("blended", "融合", "Blended"), ("raked", "斜掠", "Raked"), ("tip_tank", "翼尖油箱", "Tip Tank")])], "add_winglet"),
    _component("landing_gear.tricycle", "landing_gear", "前三点起落架", "Tricycle Landing Gear", "原生 GEAR 轮毂与轮胎", "Native GEAR bogies and tires", ["ga_regional", "subsonic_transport", "uav_low_re"], "OpenVSP 3.55.0 native GEAR", "landing_gear", {"oml": True, "lifting": False, "packaging": False}, _FREE,
               [_p("kind", "形式", "Type", "tricycle", kind="select", options=[("tricycle", "前三点", "Tricycle"), ("taildragger", "后三点", "Taildragger"), ("skid", "滑撬", "Skid")]), _p("main_x", "主轮纵向站位", "Main Gear X", 4.5, unit="m", minimum=-10, maximum=40, step=.1), _p("main_y", "主轮横向距离", "Main Gear Y", 1.6, unit="m", minimum=.1, maximum=10, step=.05), _p("nose_x", "前轮纵向站位", "Nose Gear X", 1.2, unit="m", minimum=-10, maximum=40, step=.1), _p("ground_z", "地面高度", "Ground Z", -1.4, unit="m", minimum=-10, maximum=5, step=.05), _p("tire_diameter", "轮胎直径", "Tire Diameter", .55, unit="m", minimum=.1, maximum=2, step=.01), _p("tire_width", "轮胎宽度", "Tire Width", .20, unit="m", minimum=.03, maximum=1, step=.01)], "add_landing_gear"),
    _component("payload.standard", "payload", "标准载荷与封装", "Standard Payload & Packaging", "ARINC、LD3、光电转塔、电池与副油箱", "ARINC, LD3, EO/IR turret, battery and drop tank", ["ga_regional", "subsonic_transport", "uav_low_re", "evtol_rotor"], "ARINC 600 / IATA AKE / WESCAM published SI envelopes", "payload_box", {"oml": False, "lifting": False, "packaging": True}, {"accepted_parent_types": ["FUSELAGE", "WING"], "default_mode": "fuselage_internal", "anchor_defaults": {}},
               [_p("standard", "标准", "Standard", "arinc600_6mcu", kind="select", options=[("arinc600_4mcu", "ARINC 4 MCU", "ARINC 4 MCU"), ("arinc600_6mcu", "ARINC 6 MCU", "ARINC 6 MCU"), ("iata_ld3_uld", "IATA LD3", "IATA LD3"), ("wescam_mx10", "WESCAM MX-10", "WESCAM MX-10"), ("wescam_mx15", "WESCAM MX-15", "WESCAM MX-15"), ("battery_pack_21700", "21700 电池包", "21700 Battery"), ("underwing_drop_tank", "翼下副油箱", "Drop Tank")]), _p("energy_kwh", "电池能量", "Battery Energy", 45, unit="kWh", minimum=.1, maximum=500, step=1), _p("count", "数量", "Count", 1, minimum=1, maximum=64, step=1)], "add_standard_payload"),
    _component("payload.wescam_mx15", "payload", "WESCAM MX-15 光电转塔", "WESCAM MX-15 EO/IR Turret", "四轴稳定球体与安装基座", "Four-axis stabilized sphere and base", ["uav_low_re", "ga_regional"], "WESCAM MX-15 published envelope", "gimbal", {"oml": True, "lifting": False, "packaging": False}, _FREE,
               [_p("standard", "型号", "Model", "wescam_mx15", kind="select", options=[("wescam_mx10", "MX-10", "MX-10"), ("wescam_mx15", "MX-15", "MX-15")])], "add_standard_payload"),
    _component("fuselage.belly_fairing", "fuselage", "翼身下腹整流罩", "Belly Fairing", "光滑多站位翼身整流罩", "Smooth multi-station wing-body fairing", ["subsonic_transport", "ga_regional"], "OpenVSP native fuselage loft", "fairing", {"oml": True, "lifting": False, "packaging": False}, {"accepted_parent_types": ["FUSELAGE", "WING"], "default_mode": "fuselage_belly", "anchor_defaults": {}},
               [_p("length", "长度", "Length", 5, unit="m", minimum=.3, maximum=20, step=.1), _p("width", "宽度", "Width", 2.2, unit="m", minimum=.1, maximum=8, step=.05), _p("height", "高度", "Height", .8, unit="m", minimum=.05, maximum=4, step=.05)], "add_belly_fairing"),
    _component("cabin.canopy", "cabin", "座舱盖", "Aircraft Canopy", "水滴气泡或串列双座座舱盖", "Bubble or tandem canopy", ["ga_regional", "uav_low_re", "supersonic"], "OpenVSP native fuselage loft", "canopy", {"oml": True, "lifting": False, "packaging": False}, {"accepted_parent_types": ["FUSELAGE"], "default_mode": "fuselage_nose", "anchor_defaults": {}},
               [_p("kind", "形式", "Type", "bubble", kind="select", options=[("bubble", "气泡", "Bubble"), ("tandem", "串列", "Tandem")]), _p("length", "长度", "Length", 2.4, unit="m", minimum=.3, maximum=8, step=.1), _p("width", "宽度", "Width", .95, unit="m", minimum=.1, maximum=4, step=.05), _p("height", "高度", "Height", .55, unit="m", minimum=.05, maximum=3, step=.05)], "add_canopy"),
    _component("cabin.human_95", "cabin", "95th 百分位假人", "95th Percentile Human", "原生 HUMAN 坐姿/立姿人机校核", "Native HUMAN seated/standing packaging", ["ga_regional", "subsonic_transport", "evtol_rotor"], "OpenVSP 3.55.0 native HUMAN anthropometry", "human", {"oml": False, "lifting": False, "packaging": True}, {"accepted_parent_types": ["FUSELAGE"], "default_mode": "cabin_floor", "anchor_defaults": {}},
               [_p("percentile", "百分位", "Percentile", 95, kind="select", options=[(50, "50th", "50th"), (95, "95th", "95th")]), _p("pose", "姿态", "Pose", "seated", kind="select", options=[("seated", "坐姿", "Seated"), ("standing", "立姿", "Standing")])], "add_human_crew"),
    _component("cabin.seat_group", "cabin", "客舱座椅阵列", "Cabin Seat Group", "多排多列座椅与质量锚定", "Multi-row seating array with mass", ["ga_regional", "subsonic_transport"], "OpenVSP native seat lofts", "seats", {"oml": False, "lifting": False, "packaging": True}, {"accepted_parent_types": ["FUSELAGE"], "default_mode": "cabin_floor", "anchor_defaults": {}},
               [_p("rows", "排数", "Rows", 4, minimum=1, maximum=30, step=1), _p("columns", "列数", "Columns", 2, minimum=1, maximum=8, step=1), _p("pitch", "座椅间距", "Seat Pitch", .82, unit="m", minimum=.45, maximum=1.5, step=.01)], "add_seat_group"),
]

COMPONENT_BY_ID = {item["id"]: item for item in COMPONENT_CATALOG}


def list_components(domain: str | None = None, regime: str | None = None, query: str | None = None) -> list[dict]:
    wanted_domain = str(domain).strip().lower() if domain else None
    wanted_regime = str(regime).strip().lower() if regime else None
    text = str(query or "").strip().casefold()
    result = []
    for item in COMPONENT_CATALOG:
        if wanted_domain and item["domain"] != wanted_domain:
            continue
        if wanted_regime and wanted_regime not in item["regime"]:
            continue
        if text and not any(text in str(value).casefold() for value in (item["id"], item["name"]["zh"], item["name"]["en"], item["description"]["zh"], item["description"]["en"])):
            continue
        result.append({key: value for key, value in item.items() if key != "params"})
    return result


def get_component(component_id: str) -> dict:
    try:
        return COMPONENT_BY_ID[str(component_id)]
    except KeyError as exc:
        raise KeyError(f"Unknown component {component_id!r}") from exc


def _validated_params(definition, params):
    allowed = {row["key"] for row in definition["params"]} | {"name", "parent", "x", "y", "z", "position", "rotation", "eta"}
    unknown = sorted(set(params) - allowed)
    if unknown:
        raise ValueError(f"Unknown parameters for {definition['id']}: {unknown}")
    values = {}
    for row in definition["params"]:
        key = row["key"]
        value = params.get(key, row["default"])
        if row["type"] == "number":
            if isinstance(value, bool):
                raise ValueError(f"{key} must be numeric")
            value = _finite_number(value, key)
            if row.get("step") == 1 and float(value).is_integer():
                value = int(value)
            if "min" in row and value < row["min"] or "max" in row and value > row["max"]:
                raise ValueError(f"{key} outside [{row.get('min')}, {row.get('max')}]")
        elif row["type"] == "select":
            choices = {str(option["value"]) for option in row.get("options", [])}
            if str(value) not in choices:
                raise ValueError(f"{key} must be one of {sorted(choices)}")
        elif row["type"] == "boolean" and not isinstance(value, bool):
            raise ValueError(f"{key} must be boolean")
        values[key] = value
    # Preset selectors are catalog metadata, not builder keyword names.
    selector_defaults = {
        "add_fuselage_preset": {"preset": {"fuselage.ga_cabin": "ga_cabin", "fuselage.uav_slender": "uav_slender", "fuselage.evtol_cabin": "evtol_cabin", "fuselage.supersonic": "supersonic"}},
        "add_wing_preset": {"preset": {"wing.transport": "transport", "wing.uav": "uav", "wing.glider": "glider"}},
        "add_tail_preset": {"preset": {"empennage.conventional": "conventional", "empennage.t_tail": "t_tail", "empennage.v_tail": "v_tail", "empennage.canard": "canard"}},
        "add_propeller_unit_preset": {"preset": {"propulsion.prop_unit": "tractor"}},
        "add_standard_payload": {"standard": {"payload.arinc600": "arinc600_6mcu", "payload.ld3": "iata_ld3_uld", "payload.wescam_mx15": "wescam_mx15", "payload.battery": "battery_pack_21700", "payload.drop_tank": "underwing_drop_tank"}},
    }
    for key, mapping in selector_defaults.get(definition["builder"], {}).items():
        if definition["id"] in mapping and key not in params:
            values[key] = mapping[definition["id"]]
    for key in ("name", "parent", "x", "y", "z", "position", "rotation", "eta"):
        if key in params:
            values[key] = params[key]
    return values


def insert_component(component_id: str, *, name: str | None = None, parent: str = "", anchor: dict | None = None, **params) -> dict:
    definition = get_component(component_id)
    explicit_keys = set(params)
    params = _validated_params(definition, params)
    raw_name = str(name or definition["name"]["en"]).strip()
    if not raw_name:
        raise ValueError("Component name cannot be empty")
    actual_name = _safe_geom_name(raw_name)
    parent = _unwrap_geom_id(parent) if parent else ""
    if parent and parent not in set(vsp.FindGeoms()):
        raise ValueError("Unknown parent geometry")
    mount = definition["mount_interface"]
    accepted = mount.get("accepted_parent_types") or []
    if accepted and parent and _geom_type(parent) not in accepted:
        raise ValueError(f"{component_id} parent must be one of {accepted}")
    anchor = dict(anchor or {})
    unknown_anchor = sorted(set(anchor) - {"eta", "mode", "u", "w"})
    if unknown_anchor:
        raise ValueError(f"Unknown mount anchor keys {unknown_anchor}")
    builder = _BUILDERS[definition["builder"]]
    accepted_kwargs = set(inspect.signature(builder).parameters)
    if "eta" in anchor and mount.get("default_mode") in {"wing_under_eta", "wing_tip"}:
        eta = _finite_number(anchor["eta"], "anchor.eta")
        if not 0 <= eta <= 1:
            raise ValueError("anchor.eta must be in [0, 1]")
        if "eta" in accepted_kwargs:
            params["eta"] = eta
    elif "eta" in params and "eta" not in accepted_kwargs:
        params.pop("eta", None)
    if parent and "parent" in accepted_kwargs:
        params["parent"] = parent
    rotation = params.pop("rotation", None)
    rot_vec = _parse_vec3(rotation, "rotation") if rotation is not None else None
    if "position" in params:
        px, py, pz = _parse_vec3(params.pop("position"), "position")
        # Only override builder coordinates when explicitly non-zero or when the param wasn't already defined as a catalog field.
        defined_param_keys = {row["key"] for row in definition["params"]}
        for axis, val in (("x", px), ("y", py), ("z", pz)):
            if axis in accepted_kwargs:
                if axis in defined_param_keys and axis not in explicit_keys and abs(val) < 1e-12:
                    continue
                params[axis] = val
    # Filter any extra pose keys the target builder does not accept (e.g. y on tail/canopy, x/y/z on GEAR).
    call_params = {k: v for k, v in params.items() if k in accepted_kwargs}
    with batch():
        result = builder(actual_name, **call_params)
        ids = [_unwrap_geom_id(g) for g in result.get("geom_ids", [result["geom_id"]])]
        primary = _unwrap_geom_id(result.get("geom_id", ids[0]))
        if rot_vec and any(abs(a) > 1e-9 for a in rot_vec):
            top_ids = [g for g in ids if str(vsp.GetGeomParent(g) or "") not in ids] or [primary]
            for gid in top_ids:
                cur_x = float(_get(gid, "X_Rel_Rotation", "XForm") or 0.0)
                cur_y = float(_get(gid, "Y_Rel_Rotation", "XForm") or 0.0)
                cur_z = float(_get(gid, "Z_Rel_Rotation", "XForm") or 0.0)
                _set_many(gid, [
                    ("X_Rel_Rotation", "XForm", cur_x + rot_vec[0]),
                    ("Y_Rel_Rotation", "XForm", cur_y + rot_vec[1]),
                    ("Z_Rel_Rotation", "XForm", cur_z + rot_vec[2]),
                ])
            vsp.Update()
    if not vsp.GetGeomName(primary).startswith(actual_name):
        raise ValueError(f"Component native name readback mismatch ({vsp.GetGeomName(primary)!r} vs {actual_name!r})")
    sets = result.get("sets") or {}
    set_indices = {}
    for label, members in sets.items():
        set_name = {"oml": "External_OML", "lifting": "Lifting", "packaging": "Packaging"}.get(label, label)
        if members:
            set_indices[label] = geometry_set(set_name, members)
    return {
        "ok": True, "component_id": component_id, "geom_id": primary, "geom_ids": ids,
        "name": actual_name, "parent": parent, "domain": definition["domain"],
        "params_applied": {key: value for key, value in call_params.items() if key != "parent"},
        "bbox": _bbox_union(ids), "summary": definition["name"]["en"], "set_indices": set_indices,
        "details": {key: value for key, value in result.items() if key not in {"geom_id", "geom_ids", "bbox", "sets"}},
    }


_COMPONENT_ID_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$")


def _component_search_roots() -> list[Path]:
    roots: list[Path] = []
    env_dir = os.environ.get("WEBVSP_COMPONENTS_DIR", "").strip()
    if env_dir:
        roots.append(Path(env_dir))
    roots.append(Path("/components"))
    roots.append(Path.cwd() / "components")
    roots.append(Path("/work") / "components")
    return roots


def _resolve_component_path(path: str) -> Path:
    raw = str(path).strip()
    if raw.startswith(("project://", "global://")):
        scope, identifier = raw.split("://", 1)
        if not _COMPONENT_ID_RE.fullmatch(identifier):
            raise ValueError("Invalid reusable component identifier")
        target = None
        allowed_roots: list[Path] = []
        for base in _component_search_roots():
            scoped = base / scope
            allowed_roots.append(scoped.resolve())
            candidate = scoped / f"{identifier}.vsp3"
            if candidate.is_file():
                target = candidate
                break
        if target is None:
            raise ValueError(f"Reusable component {raw!r} not found in staged components directory")
        resolved = target.resolve()
        if not any(resolved.is_relative_to(root) for root in allowed_roots):
            raise ValueError("Component path escapes its allowed root")
        return resolved
    target = Path(raw)
    if not target.is_absolute() or ".." in target.parts or "\\" in raw or "\0" in raw:
        raise ValueError("Component path must be absolute and canonical")
    resolved = target.resolve()
    roots = [Path("/work").resolve(), Path("/tmp").resolve(), *[r.resolve() for r in _component_search_roots()]]
    if not any(resolved.is_relative_to(root) for root in roots):
        raise ValueError("Component path escapes its allowed root")
    if not resolved.is_file() or resolved.suffix.lower() != ".vsp3":
        raise ValueError("Component file does not exist or is not .vsp3")
    return resolved


def insert_vsp3_component(path: str, *, parent: str = "", name_prefix: str | None = None,
                          position=None, rotation=None) -> dict:
    source = _resolve_component_path(path)
    parent = _unwrap_geom_id(parent) if parent else ""
    if parent and parent not in set(vsp.FindGeoms()):
        raise ValueError("Unknown parent geometry")
    before = set(vsp.FindGeoms())
    vsp.InsertVSPFile(str(source), parent)
    vsp.Update()
    after = set(vsp.FindGeoms())
    added = sorted(after - before)
    if not added:
        raise ValueError("InsertVSPFile added no geometries")
    top = [gid for gid in added if str(vsp.GetGeomParent(gid) or "") not in added]
    pose = _parse_vec3(position, "position") if position is not None else None
    angles = _parse_vec3(rotation, "rotation") if rotation is not None else None
    clean_prefix = _safe_geom_name(name_prefix).rstrip("_") if name_prefix else ""
    for gid in top:
        if clean_prefix:
            vsp.SetGeomName(gid, f"{clean_prefix}_{vsp.GetGeomName(gid)}")
        items = []
        if pose:
            items += [(axis + "_Rel_Location", "XForm", value) for axis, value in zip("XYZ", pose, strict=True)]
        if angles:
            items += [(axis + "_Rel_Rotation", "XForm", value) for axis, value in zip("XYZ", angles, strict=True)]
        if items:
            _set_many(gid, items)
    vsp.Update()
    return _receipt(clean_prefix or source.stem, top, primary=top[0],
                    sets={"oml": top, "lifting": [], "packaging": []},
                    source=str(source), inserted_geom_ids=added, top_level_geom_ids=top,
                    before_count=len(before), after_count=len(after))
