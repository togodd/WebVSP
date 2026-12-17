"""Phase 3 regression tests: flying wing / BWB / tailsitter geometry builders, axial symmetry CG, and open-prop tailsitter."""
from __future__ import annotations

import math
import sys
import types
from pathlib import Path

import pytest

from app.engineering import aerolib
from app.engineering.taxonomy import resolve_vehicle_taxonomy
from app.engineering.transition import evaluate_prop_tailsitter


def _load_vspkit_modules(monkeypatch, stub_vsp):
    if not hasattr(stub_vsp, "GetGeomName"):
        stub_vsp.GetGeomName = lambda g: str(g)
    if not hasattr(stub_vsp, "GetGeomParent"):
        stub_vsp.GetGeomParent = lambda g: ""
    vspkit_dir = str(Path(__file__).resolve().parents[3] / "web" / "frontend" / "src" / "python" / "python")
    if vspkit_dir not in sys.path:
        sys.path.insert(0, vspkit_dir)
    monkeypatch.setitem(sys.modules, "openvsp", stub_vsp)
    monkeypatch.setitem(sys.modules, "vsp", stub_vsp)
    for mod in list(sys.modules):
        if mod.startswith("vspkit"):
            sys.modules.pop(mod, None)


def test_wing_tip_and_winglet_multi_panel_no_inward_fold(monkeypatch):
    parms = {
        ("W", "WingGeom", "TotalSpan"): 6.0,
        ("W", "Sym", "Sym_Planar_Flag"): 2.0,
        ("W", "XForm", "X_Location"): 1.0,
        ("W", "XForm", "Y_Location"): 0.0,
        ("W", "XForm", "Z_Location"): 0.2,
        ("W", "XForm", "X_Rel_Location"): 1.0,
        ("W", "XForm", "Y_Rel_Location"): 0.0,
        ("W", "XForm", "Z_Rel_Location"): 0.2,
        # Panel 1: semi-span 1.0, c0=2.0 -> c1=1.5, sweep_qc=20 deg, dihedral=0
        ("W", "XSec_1", "Span"): 1.0,
        ("W", "XSec_1", "Root_Chord"): 2.0,
        ("W", "XSec_1", "Tip_Chord"): 1.5,
        ("W", "XSec_1", "Sweep"): 20.0,
        ("W", "XSec_1", "Sweep_Location"): 0.25,
        ("W", "XSec_1", "Dihedral"): 0.0,
        # Panel 2: semi-span 2.0, c0=1.5 -> c1=0.5, sweep_qc=30 deg, dihedral=5 deg
        ("W", "XSec_2", "Span"): 2.0,
        ("W", "XSec_2", "Root_Chord"): 1.5,
        ("W", "XSec_2", "Tip_Chord"): 0.5,
        ("W", "XSec_2", "Sweep"): 30.0,
        ("W", "XSec_2", "Sweep_Location"): 0.25,
        ("W", "XSec_2", "Dihedral"): 5.0,
    }
    stub = types.ModuleType("openvsp")
    stub.FindParm = lambda gid, name, grp: f"{gid}|{grp}|{name}" if (gid, grp, name) in parms else ""
    stub.GetParmVal = lambda pid: parms[tuple(pid.split("|"))]
    stub.SYM_XZ = 2
    _load_vspkit_modules(monkeypatch, stub)

    import vspkit_catalog as vc

    monkeypatch.setattr(vc, "_geom_type", lambda g: "WING")

    tip = vc._wing_tip("W", eta=1.0)
    exp_x = (
        1.0
        + 0.25 * (2.0 - 1.5) + 1.0 * math.tan(math.radians(20.0))
        + 0.25 * (1.5 - 0.5) + 2.0 * math.tan(math.radians(30.0))
    )
    exp_z = 0.2 + 2.0 * math.tan(math.radians(5.0))
    assert tip["tip_le_xyz"] == pytest.approx([exp_x, 3.0, exp_z], abs=1e-5)
    assert tip["tip_chord"] == pytest.approx(0.5, abs=1e-6)

    multi_calls: list[dict] = []
    monkeypatch.setattr(vc, "_mirrored_bbox_readback", lambda g: {"min": [0.0, -3.0, 0.0], "max": [3.0, 3.0, 1.0]})
    monkeypatch.setattr(
        vc,
        "add_multi_wing",
        lambda name, **kw: (multi_calls.append({"name": name, **kw}), {"geom_id": "WL_1"})[1],
    )
    vc.add_winglet("TipFin", parent="W", kind="blended", height=0.8, cant_deg=75.0, toe_out_deg=2.5)
    assert len(multi_calls) == 1
    assert multi_calls[0]["relative_dihedral"] is False
    assert multi_calls[0]["rotate_z"] == pytest.approx(-2.5)
    assert multi_calls[0]["panels"][1]["dihedral_deg"] == pytest.approx(75.0)
    assert multi_calls[0]["y"] == pytest.approx(3.0)


def test_turbofan_nacelle_full_diameter_and_xz_pylon_height(monkeypatch):
    stub = types.ModuleType("openvsp")
    _load_vspkit_modules(monkeypatch, stub)
    import vspkit_catalog as vc

    duct_calls: list[dict] = []
    wing_calls: list[dict] = []
    monkeypatch.setattr(vc, "_geom_type", lambda g: "WING")
    monkeypatch.setattr(vc, "_mirrored_bbox_readback", lambda g: {"min": [0.0, -5.0, -2.0], "max": [4.0, 5.0, 0.2]})
    monkeypatch.setattr(vc, "_parent_bbox", lambda g: {"min": [0.0, -5.0, -0.2], "max": [2.0, 5.0, 0.2]})
    monkeypatch.setattr(vc, "add_flow_duct", lambda name, **kw: (duct_calls.append(kw), {"geom_id": "NAC"})[1])
    monkeypatch.setattr(vc, "add_fuselage", lambda name, *a, **kw: {"geom_id": "CORE"})
    monkeypatch.setattr(vc, "add_pod", lambda name, *a, **kw: {"geom_id": "PLUG"})
    monkeypatch.setattr(vc, "add_wing", lambda name, **kw: (wing_calls.append(kw), {"geom_id": "PYL"})[1])

    vc.add_turbofan_nacelle_pylon("Eng", fan_diameter=2.0, x=2.0, y=3.0, z=-1.8, parent="W", sym="xz")
    sections = duct_calls[0]["sections"]
    max_w = max(s["width"] for s in sections)
    # Full diameter must exceed fan_diameter (approx 1.18 * D = 2.36 m, never half-diameter 1.0 m).
    assert max_w == pytest.approx(2.36, abs=0.05)
    # Pylon height = top(-0.16) - bottom(-1.8 + 1.08 = -0.72) + 0.12 = 0.68 -> XZ-doubled span = 1.36.
    assert wing_calls[0]["span"] == pytest.approx(2.0 * ((-0.2 + 0.04) - (-1.8 + 1.08) + 0.12), abs=1e-4)

    # Also verify underwing_drop_tank doubles XZ pylon span and forwards parent.
    wing_calls.clear()
    monkeypatch.setattr(vc, "set_mass_props", lambda *a, **kw: None)
    vc.add_standard_payload("DropTank", standard="underwing_drop_tank", parent="W", sym="xz")
    assert wing_calls[0]["span"] == pytest.approx(0.64)
    assert wing_calls[0]["parent"] == "W"


def test_stored_mass_cg_readback_handles_axial_rot_symmetry(monkeypatch):
    parms = {
        ("V", "Mass_Props", "PointMass"): 0.5,
        ("V", "XForm", "X_Location"): 2.0,
        ("V", "XForm", "Y_Location"): 0.0,
        ("V", "XForm", "Z_Location"): 0.0,
        ("V", "XForm", "X_Rotation"): 0.0,
        ("V", "XForm", "Y_Rotation"): 0.0,
        ("V", "XForm", "Z_Rotation"): 0.0,
        ("V", "Mass_Props", "CGx"): 0.1,
        ("V", "Mass_Props", "CGy"): 0.25,
        ("V", "Mass_Props", "CGz"): 0.05,
        ("V", "Sym", "Sym_Planar_Flag"): 0.0,
        ("V", "Sym", "Sym_Ancestor"): 0.0,
        ("V", "Sym", "Sym_Axial_Flag"): 1.0,  # SYM_ROT_X
        ("V", "Sym", "Sym_Rot_N"): 4.0,
    }
    stub = types.ModuleType("openvsp")
    stub.SYM_XZ = 2
    stub.SYM_XY = 1
    stub.SYM_YZ = 4
    stub.SYM_ROT_X = 1
    stub.SYM_ROT_Y = 2
    stub.SYM_ROT_Z = 3
    stub.FindGeoms = lambda: ["V"]
    stub.GetGeomName = lambda g: "CruciformVanes"
    stub.GetGeomParent = lambda g: ""
    stub.GetTotalNumSurfs = lambda g: 4
    stub.FindParm = lambda gid, name, grp: f"{gid}|{grp}|{name}" if (gid, grp, name) in parms else ""
    stub.GetParmVal = lambda pid: parms[tuple(pid.split("|"))]
    _load_vspkit_modules(monkeypatch, stub)

    import vspkit_assemblies as va

    monkeypatch.setattr(va, "_geom_type", lambda g: "WING")
    mass, cg, _, _ = va._stored_mass_cg_readback()
    assert mass == pytest.approx(2.0)
    assert cg == pytest.approx([2.1, 0.0, 0.0], abs=1e-5)


def test_open_prop_and_ducted_tailsitter_taxonomy_and_performance():
    tax_open = resolve_vehicle_taxonomy({"aircraft_class": "uav", "vtol_mode": "open_prop_tailsitter"})
    assert tax_open["vtol_mode"] == "tailsitter_prop"
    assert tax_open["airframe_topology"] == "tailsitter_wing"
    assert tax_open["propulsion_architecture"] == "electric_prop"

    res_prop = evaluate_prop_tailsitter(
        mtow_kg=12.0, n_rotors=2, rotor_diameter_m=0.55, sref_m2=0.85, crosswind_m_s=8.0
    )
    assert res_prop["regime"] == "prop_tailsitter"
    assert res_prop["hover_power_kw"] > 0.0
    assert res_prop["differential_thrust_available"] is True
    assert isinstance(res_prop["fidelity"], dict) and res_prop["fidelity"]

    perf = aerolib.performance(
        aircraft_class="uav",
        propulsion_type="electric",
        airframe_topology="tailsitter_wing",
        vtol_mode="tailsitter_prop",
        propulsion_architecture="electric_prop",
        mtow_kg=12.0,
        sref_m2=0.85,
        aspect_ratio=6.5,
        cd0=0.025,
        oswald_e=0.78,
        cl_max=1.1,
        cruise_altitude_m=100.0,
        v_cruise_m_s=22.0,
        n_rotors=2,
        rotor_diameter_m=0.55,
    )
    assert "prop_tailsitter" in (perf.get("regime_analysis") or {})
    assert "ducted_tailsitter" not in (perf.get("regime_analysis") or {})
