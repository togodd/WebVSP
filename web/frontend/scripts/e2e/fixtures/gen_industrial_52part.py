#!/usr/bin/env python3
"""Deterministic OpenVSP 3.55.0 generator for R3 industrial 52-part linked fixture.

Produces web/frontend/public/starters/industrial_52part_linked.vsp3 with:
  - 52 geometries: 12 aero/structural parts (Fuselage, MainWing, HTail, VTail,
    Nacelle_L/R, Prop_L/R, TipPod_L/R, 2 Conformal fuel tanks) + 40 BLANK point-mass items
  - 6 AdvLinks driven by MainWing.TotalSpan (ws):
      1. Link_HTailSpan   : HTail.TotalSpan          =  0.35 * ws
      2. Link_VTailSpan   : VTail.TotalSpan          =  0.16 * ws
      3. Link_NacelleL_Y  : Nacelle_L.Y_Rel_Location =  0.18 * ws
      4. Link_NacelleR_Y  : Nacelle_R.Y_Rel_Location = -0.18 * ws
      5. Link_TipPodL_Y   : TipPod_L.Y_Rel_Location  =  0.50 * ws
      6. Link_TipPodR_Y   : TipPod_R.Y_Rel_Location  = -0.50 * ws
  - 2 VarPreset groups (MissionPose, PayloadState)
  - 2 Modes (Cruise_VLM, Full_Aero)
  - 4 VSPAERO control surface groups (Aileron, Flap, Elevator, Rudder)
"""
from __future__ import annotations

import json
import math
import sys
from pathlib import Path

# Allow running both from repo checkout and inside webvsp-native-worker container
_here = Path(__file__).resolve()
_candidates = [Path("/opt/vspkit")]
if len(_here.parents) > 3:
    _candidates.append(_here.parents[3] / "src" / "python" / "python")
for candidate in _candidates:
    if (candidate / "vspkit.py").exists() and str(candidate) not in sys.path:
        sys.path.insert(0, str(candidate))

import openvsp as vsp
import vspkit as vk


def _set(gid: str, name: str, group: str, val: float) -> str:
    pid = vsp.FindParm(gid, name, group)
    if not pid:
        raise RuntimeError(f"Missing parm {gid}.{group}.{name}")
    vsp.SetParmVal(pid, float(val))
    return pid


def build_model(out_path: Path) -> dict:
    vsp.ClearVSPModel()
    vsp.VSPCheckSetup()

    # 1. Fuselage
    fuse = vk.add_fuselage("Fuselage", length=11.5, max_width=1.65, max_height=1.75)["geom_id"]
    _set(fuse, "Density", "Mass_Props", 18.0)

    # 2. MainWing (nominal TotalSpan = 15.0 m)
    wing = vk.add_wing(
        "MainWing",
        span=15.0,
        area=22.5,
        taper=0.55,
        sweep_le_deg=4.0,
        dihedral_deg=2.5,
        x=3.4,
        z=0.72,
        airfoil="2412",
    )["geom_id"]
    _set(wing, "Density", "Mass_Props", 24.0)

    # 3. HTail (TotalSpan driven by AdvLink = 0.35 * ws = 5.25 m)
    htail = vk.add_wing(
        "HTail",
        span=5.25,
        area=4.5,
        taper=0.62,
        sweep_le_deg=8.0,
        x=9.6,
        z=0.35,
        airfoil="0012",
    )["geom_id"]
    _set(htail, "Density", "Mass_Props", 16.0)

    # 4. VTail (TotalSpan driven by AdvLink = 0.16 * ws = 2.40 m, single vertical)
    vtail = vk.add_wing(
        "VTail",
        span=2.40,
        area=3.1,
        taper=0.55,
        sweep_le_deg=22.0,
        x=9.35,
        z=0.30,
        rotate_x=90.0,
        sym="none",
        airfoil="0012",
    )["geom_id"]
    _set(vtail, "Density", "Mass_Props", 16.0)

    # 5-6. Twin Nacelles (Y driven by AdvLink = ±0.18 * ws = ±2.70 m)
    nac_l = vk.add_pod("Nacelle_L", length=2.4, max_width=0.58, x=2.6, y=2.70, z=0.55)["geom_id"]
    nac_r = vk.add_pod("Nacelle_R", length=2.4, max_width=0.58, x=2.6, y=-2.70, z=0.55)["geom_id"]

    # 7-8. Twin Props parented to Nacelles
    prop_l = vk.add_prop("Prop_L", diameter=2.2, blades=4, x=-0.15, y=0.0, z=0.0, parent=nac_l)["geom_id"]
    prop_r = vk.add_prop("Prop_R", diameter=2.2, blades=4, x=-0.15, y=0.0, z=0.0, parent=nac_r)["geom_id"]

    # 9-10. Wingtip Pods (Y driven by AdvLink = ±0.50 * ws = ±7.50 m)
    tip_l = vk.add_pod("TipPod_L", length=1.35, max_width=0.21, x=3.95, y=7.50, z=1.05)["geom_id"]
    tip_r = vk.add_pod("TipPod_R", length=1.35, max_width=0.21, x=3.95, y=-7.50, z=1.05)["geom_id"]

    # 11-12. Two Conformal internal tanks (parented to MainWing & Fuselage)
    conf_wing = vsp.AddGeom("CONFORMAL", wing)
    vsp.SetGeomName(conf_wing, "WingFuelTank")
    _set(conf_wing, "UTrimFlag", "Design", 1.0)
    _set(conf_wing, "UTrimMin", "Design", 0.12)
    _set(conf_wing, "UTrimMax", "Design", 0.52)
    _set(conf_wing, "Offset", "Design", -0.02)

    conf_fuse = vsp.AddGeom("CONFORMAL", fuse)
    vsp.SetGeomName(conf_fuse, "FuseBayTank")
    _set(conf_fuse, "UTrimFlag", "Design", 1.0)
    _set(conf_fuse, "UTrimMin", "Design", 0.30)
    _set(conf_fuse, "UTrimMax", "Design", 0.55)
    _set(conf_fuse, "Offset", "Design", -0.03)

    # 13-52. 40 internal point-mass / equipment BLANK geoms
    mass_ids: list[str] = []
    for idx in range(1, 41):
        parent = fuse if idx <= 30 else wing
        mid = vsp.AddGeom("BLANK", parent)
        vsp.SetGeomName(mid, f"EqMass_{idx:02d}")
        if parent == fuse:
            x_pos = 1.2 + (idx - 1) * 0.28
            y_pos = -0.35 if idx % 2 else 0.35
            z_pos = -0.15 + (idx % 3) * 0.12
        else:
            k = idx - 30
            x_pos = 0.45
            y_pos = 0.6 * k
            z_pos = 0.0
        _set(mid, "X_Rel_Location", "XForm", x_pos)
        _set(mid, "Y_Rel_Location", "XForm", y_pos)
        _set(mid, "Z_Rel_Location", "XForm", z_pos)
        _set(mid, "PointMass", "Mass_Props", 12.0 + (idx % 7) * 4.5)
        mass_ids.append(mid)

    vsp.Update()

    # 4 VSPAERO control surface groups
    vk.add_control_surface(wing, "Aileron", u_start=0.60, u_end=0.88, chord_frac=0.24, mode="roll")
    vk.add_control_surface(wing, "Flap", u_start=0.14, u_end=0.54, chord_frac=0.28, mode="flap")
    vk.add_control_surface(htail, "Elevator", u_start=0.12, u_end=0.88, chord_frac=0.30, mode="pitch")
    vk.add_control_surface(vtail, "Rudder", u_start=0.12, u_end=0.88, chord_frac=0.30, mode="yaw")

    # Named sets
    aero_set = vk.geometry_set("AeroAll", (fuse, wing, htail, vtail, nac_l, nac_r, prop_l, prop_r, tip_l, tip_r))
    lifting_set = vk.geometry_set("Lifting", (wing, htail, vtail))
    vk.geometry_set("MassItems", tuple(mass_ids))

    # 6 AdvLinks driven by MainWing.TotalSpan (ws)
    ws_pid = vsp.FindParm(wing, "TotalSpan", "WingGeom")
    ht_pid = vsp.FindParm(htail, "TotalSpan", "WingGeom")
    vt_pid = vsp.FindParm(vtail, "TotalSpan", "WingGeom")
    nl_y_pid = vsp.FindParm(nac_l, "Y_Rel_Location", "XForm")
    nr_y_pid = vsp.FindParm(nac_r, "Y_Rel_Location", "XForm")
    tl_y_pid = vsp.FindParm(tip_l, "Y_Rel_Location", "XForm")
    tr_y_pid = vsp.FindParm(tip_r, "Y_Rel_Location", "XForm")

    vk.add_adv_link("Link_HTailSpan", {"ws": ws_pid}, {"hs": ht_pid}, "hs = 0.35 * ws;")
    vk.add_adv_link("Link_VTailSpan", {"ws": ws_pid}, {"vs": vt_pid}, "vs = 0.16 * ws;")
    vk.add_adv_link("Link_NacelleL_Y", {"ws": ws_pid}, {"ny": nl_y_pid}, "ny = 0.18 * ws;")
    vk.add_adv_link("Link_NacelleR_Y", {"ws": ws_pid}, {"ny": nr_y_pid}, "ny = -0.18 * ws;")
    vk.add_adv_link("Link_TipPodL_Y", {"ws": ws_pid}, {"ty": tl_y_pid}, "ty = 0.50 * ws;")
    vk.add_adv_link("Link_TipPodR_Y", {"ws": ws_pid}, {"ty": tr_y_pid}, "ty = -0.50 * ws;")
    vsp.Update()

    # 2 VarPreset groups (keep MainWing.TotalSpan free so AdvLink edits cascade cleanly)
    sweep_pid = vsp.FindParm(wing, "Sweep", "XSec_1")
    p_pose = vk.add_var_preset("MissionPose", {"Nominal": {sweep_pid: 4.0}, "HighSpeed": {sweep_pid: 12.0}})
    eq1_mass_pid = vsp.FindParm(mass_ids[0], "PointMass", "Mass_Props")
    p_load = vk.add_var_preset("PayloadState", {"Light": {eq1_mass_pid: 16.5}, "Heavy": {eq1_mass_pid: 85.0}})

    vk.apply_var_preset(p_pose["id"], p_pose["settings"][0]["id"])
    vk.apply_var_preset(p_load["id"], p_load["settings"][0]["id"])
    vsp.Update()

    # 2 Modes
    m_cruise = vk.add_mode(
        "Cruise_VLM",
        vsp.SET_NONE,
        lifting_set,
        {p_pose["id"]: p_pose["settings"][0]["id"]},
    )
    vk.add_mode(
        "Full_Aero",
        aero_set,
        vsp.SET_NONE,
        {p_pose["id"]: p_pose["settings"][1]["id"], p_load["id"]: p_load["settings"][1]["id"]},
    )

    # Configure VSPAERO VLM defaults for 3000 m cruise at 92 m/s
    h = 3000.0
    T = 288.15 - 0.0065 * h
    rho = 1.225 * (T / 288.15) ** (9.80665 / (287.05287 * 0.0065) - 1.0)
    a_snd = math.sqrt(1.4 * 287.05287 * T)
    mu = 1.458e-6 * T ** 1.5 / (T + 110.4)
    vinf = 92.0
    mach = vinf / a_snd
    sref = float(vsp.GetParmVal(vsp.FindParm(wing, "TotalArea", "WingGeom")))
    bref = float(vsp.GetParmVal(ws_pid))
    cref = float(vsp.GetParmVal(vsp.FindParm(wing, "TotalChord", "WingGeom")))
    re_cref = rho * vinf * cref / mu

    vk.configure_vspaero(
        mode="vlm",
        GeomSet=-1,
        ThinGeomSet=lifting_set,
        RefFlag=0,
        Sref=sref,
        bref=bref,
        cref=cref,
        Xcg=4.15,
        Ycg=0.0,
        Zcg=0.35,
        Vinf=vinf,
        Rho=rho,
        MachStart=mach,
        ReCref=re_cref,
        WakeNumIter=10,
    )
    vk.bind_vspaero_mode(m_cruise["id"])

    vsp.Update()
    out_path.parent.mkdir(parents=True, exist_ok=True)
    vsp.WriteVSPFile(str(out_path), vsp.SET_ALL)

    # Independent reopen + AdvLink cascade verification inside OpenVSP
    vsp.ClearVSPModel()
    vsp.ReadVSPFile(str(out_path))
    geoms = list(vsp.FindGeoms())
    adv_names = list(vsp.GetAdvLinkNames())
    vp_groups = list(vsp.GetVarPresetGroups())
    modes = list(vsp.GetAllModes())
    cgroups = list(vsp.GetControlSurfaceGroupIDVec())
    conformal_n = sum(1 for g in geoms if "conformal" in vsp.GetGeomTypeName(g).lower())

    assert len(geoms) == 52, f"Expected 52 geoms, got {len(geoms)}"
    assert len(adv_names) == 6, f"Expected 6 AdvLinks, got {len(adv_names)}"
    assert len(vp_groups) == 2, f"Expected 2 VarPreset groups, got {len(vp_groups)}"
    assert len(modes) == 2, f"Expected 2 Modes, got {len(modes)}"
    assert len(cgroups) == 4, f"Expected 4 control groups, got {len(cgroups)}"
    assert conformal_n == 2, f"Expected 2 Conformal geoms, got {conformal_n}"

    # Verify AdvLink cascade works live on reopen (15.0 -> 16.4 m)
    w_re = next(g for g in geoms if vsp.GetGeomName(g) == "MainWing")
    ht_re = next(g for g in geoms if vsp.GetGeomName(g) == "HTail")
    vt_re = next(g for g in geoms if vsp.GetGeomName(g) == "VTail")
    nl_re = next(g for g in geoms if vsp.GetGeomName(g) == "Nacelle_L")
    nr_re = next(g for g in geoms if vsp.GetGeomName(g) == "Nacelle_R")
    tl_re = next(g for g in geoms if vsp.GetGeomName(g) == "TipPod_L")
    tr_re = next(g for g in geoms if vsp.GetGeomName(g) == "TipPod_R")

    vsp.SetParmValUpdate(vsp.FindParm(w_re, "TotalSpan", "WingGeom"), 16.4)
    vsp.Update()
    checks = {
        "HTail.TotalSpan": (vsp.GetParmVal(vsp.FindParm(ht_re, "TotalSpan", "WingGeom")), 0.35 * 16.4),
        "VTail.TotalSpan": (vsp.GetParmVal(vsp.FindParm(vt_re, "TotalSpan", "WingGeom")), 0.16 * 16.4),
        "Nacelle_L.Y": (vsp.GetParmVal(vsp.FindParm(nl_re, "Y_Rel_Location", "XForm")), 0.18 * 16.4),
        "Nacelle_R.Y": (vsp.GetParmVal(vsp.FindParm(nr_re, "Y_Rel_Location", "XForm")), -0.18 * 16.4),
        "TipPod_L.Y": (vsp.GetParmVal(vsp.FindParm(tl_re, "Y_Rel_Location", "XForm")), 0.50 * 16.4),
        "TipPod_R.Y": (vsp.GetParmVal(vsp.FindParm(tr_re, "Y_Rel_Location", "XForm")), -0.50 * 16.4),
    }
    for k, (got, exp) in checks.items():
        assert abs(got - exp) < 1e-4, f"AdvLink cascade mismatch {k}: got={got}, expected={exp}"

    return {
        "path": str(out_path),
        "bytes": out_path.stat().st_size,
        "geometries": len(geoms),
        "conformal": conformal_n,
        "adv_links": adv_names,
        "var_presets": len(vp_groups),
        "modes": [vsp.GetModeName(m) for m in modes],
        "control_groups": [vsp.GetVSPAEROControlGroupNameByID(c) for c in cgroups],
        "cascade_check_16_4m": {k: round(v[0], 4) for k, v in checks.items()},
    }


if __name__ == "__main__":
    target = Path(sys.argv[1]) if len(sys.argv) > 1 else Path(__file__).resolve().parents[3] / "public" / "starters" / "industrial_52part_linked.vsp3"
    summary = build_model(target)
    print(json.dumps(summary, indent=2, ensure_ascii=False))
