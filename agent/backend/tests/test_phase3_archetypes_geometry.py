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


def test_set_airfoil_resolves_builtin_presets_and_export_cad_uses_oml_set(monkeypatch, tmp_path):
    from types import SimpleNamespace

    from app.agent3.design.analysis_options import AnalyzeInput, NativeOptions
    from app.agent3.fs_tools import execute_fs_write
    from app.agent3.governance import evaluate_policy

    # 1) _parse_airfoil_spec auto-resolves built-in presets like 's5010' and 'mh60' to CST
    stub = types.ModuleType("openvsp")
    stub.XS_CST_AIRFOIL = 12
    _load_vspkit_modules(monkeypatch, stub)
    import vspkit_airfoil as vaf

    spec, kind, shape, *_ = vaf._parse_airfoil_spec("s5010")
    assert kind == "cst"
    assert shape == 12
    assert isinstance(spec, dict) and "upper_weights" in spec

    # 2) export_cad inherits reference.oml_set and accepts export_set alias
    ai = AnalyzeInput.model_validate(
        {
            "snapshot_ref": "snap_1",
            "analyses": ["export_cad"],
            "reference": {"length_unit": "m", "oml_set": 4},
            "options": {"export_format": "step"},
        }
    )
    resolved = ai.resolved()
    assert resolved[0].set == 4

    opt_alias = NativeOptions.model_validate({"analysis": "export_cad", "export_format": "step", "export_set": 4})
    assert opt_alias.set == 4

    # 3) fs_write(action='save_artifact') is governed by workspace_write and saves exported STEP bytes
    class _Store:
        def get_permission_policy(self, _p): return {"workspace_write": "ask"}
        def granted_tools(self, _p, _t): return set()

    dec, reason = evaluate_policy(
        _Store(), "p1", "t1", "fs_write", {"action": "save_artifact", "artifact_ref": "a1", "path": "/work/fw.step"}
    )
    assert dec == "ask" and "artifact" in (reason or "").lower()

    step_bytes = b"ISO-10303-21;\nEND-ISO-10303-21;\n"
    import hashlib
    sha = hashlib.sha256(step_bytes).hexdigest()
    art = SimpleNamespace(id="art_step_1", project_id="p1", content_hash=sha, type="step_export", metadata={})
    work_dir = tmp_path / "p1"
    work_dir.mkdir()
    runtime = SimpleNamespace(
        state=SimpleNamespace(
            database=SimpleNamespace(get_artifact=lambda aid: art if aid == "art_step_1" else None),
            artifacts=SimpleNamespace(read_bytes=lambda h: step_bytes),
            workspace_root=tmp_path,
        ),
        has_live_browser=lambda: False,
    )
    monkeypatch.setattr("app.agent3.fs_tools.server_work_root", lambda _s, _p: work_dir)
    res = execute_fs_write(runtime, "p1", {"action": "save_artifact", "artifact_ref": "art_step_1", "path": "/work/fw.step"})
    assert res.ok
    assert (work_dir / "fw.step").read_bytes() == step_bytes


def test_ops_vspaero_trim_isolates_elevon_over_elevon_roll(monkeypatch, tmp_path):
    from tests.test_phase2_modeling_and_trim import _make_fake_vsp_for_trim

    fake_vsp, active_flags = _make_fake_vsp_for_trim(["Elevon", "Elevon_Roll"])
    monkeypatch.setitem(sys.modules, "openvsp", fake_vsp)
    sys.modules.pop("native_worker.ops_vspaero", None)
    import native_worker.ops_vspaero as ops_vspaero

    monkeypatch.setattr(ops_vspaero, "vspaero_settings_container", lambda: "")
    monkeypatch.setattr(ops_vspaero, "_bind_vspaero_sets", lambda *a, **k: None)
    monkeypatch.setattr(ops_vspaero, "_validate_geom_sets", lambda *a, **k: None)
    monkeypatch.setattr(ops_vspaero, "collect_analysis_inputs", lambda name: {"AlphaStart": [2.0], "GeomSet": [-1], "ThinGeomSet": [5]})

    with pytest.raises(RuntimeError, match="REACHED_VSPAERO_SWEEP"):
        ops_vspaero.run_vspaero(
            "abc123",
            {"analysis": "vspaero_sweep", "trim": {"cl_required": 0.31, "tolerance": 0.01}},
            tmp_path,
            stability=False,
        )
    assert active_flags == {"grp_0": 1.0, "grp_1": 0.0}


def test_electric_engine_type_coerced_to_none_in_performance():
    from app.agent3.ledger.contracts_physics import PerformanceSpec

    spec = PerformanceSpec.model_validate(
        {
            "aircraft_class": "uav",
            "propulsion_type": "electric",
            "engine_type": "ducted_fan",
            "airframe_topology": "tailsitter_wing",
            "vtol_mode": "tailsitter_ducted",
            "propulsion_architecture": "ducted_fan",
            "mtow_kg": 18.0,
            "sref_m2": 0.8,
            "aspect_ratio": 9.8,
            "cd0": 0.03,
            "oswald_e": 0.8,
            "cl_max": 1.2,
            "cruise_altitude_m": 0.0,
            "v_cruise_m_s": 24.0,
        }
    )
    assert spec.engine_type is None


def test_seam_audit_treats_bay_inside_open_aft_fuselage_as_enclosed():
    import numpy as np
    from native_worker.render_audit import compute_seam_audit

    def _box_mesh(lo, hi, *, skip_pos_x_cap=False):
        x0, y0, z0 = lo
        x1, y1, z1 = hi
        verts = np.array([
            [x0, y0, z0], [x1, y0, z0], [x1, y1, z0], [x0, y1, z0],
            [x0, y0, z1], [x1, y0, z1], [x1, y1, z1], [x0, y1, z1],
        ], dtype=np.float64)
        tris = [
            [0, 1, 2], [0, 2, 3],  # -Z
            [4, 5, 6], [4, 6, 7],  # +Z
            [0, 1, 5], [0, 5, 4],  # -Y
            [3, 2, 6], [3, 6, 7],  # +Y
            [0, 3, 7], [0, 7, 4],  # -X
        ]
        if not skip_pos_x_cap:
            tris += [[1, 2, 6], [1, 6, 5]]  # +X
        return verts, np.array(tris, dtype=np.int32)

    fv, ft = _box_mesh((0.0, -0.2, -0.2), (2.0, 0.2, 0.2), skip_pos_x_cap=True)
    bv, bt = _box_mesh((0.4, -0.1, -0.1), (1.0, 0.1, 0.1), skip_pos_x_cap=False)
    parts = [
        {"geom_id": "F", "name": "Fuselage", "type": "Fuselage", "verts": fv, "tris": ft, "min": fv.min(axis=0), "max": fv.max(axis=0)},
        {"geom_id": "B", "name": "BatteryBay", "type": "Fuselage", "verts": bv, "tris": bt, "min": bv.min(axis=0), "max": bv.max(axis=0)},
    ]
    res = compute_seam_audit(parts, np.array([0.0, -0.2, -0.2]), np.array([2.0, 0.2, 0.2]))
    assert len(res["assembly_groups"]) == 1
    assert res["disconnected_group_count"] == 0
    assert res["floating_seam_count"] == 0
    assert res["pairs"][0]["contact_kind"] == "enclosed"


def test_seam_audit_multihop_connected_shroud_not_floating_seam():
    """Hollow duct shroud bridged to fuselage via MotorHub -> Stator -> Shroud is connected, not floating_seam."""
    import numpy as np
    from native_worker.render_audit import compute_seam_audit

    def _box_mesh(lo, hi):
        x0, y0, z0 = lo
        x1, y1, z1 = hi
        verts = np.array([
            [x0, y0, z0], [x1, y0, z0], [x1, y1, z0], [x0, y1, z0],
            [x0, y0, z1], [x1, y0, z1], [x1, y1, z1], [x0, y1, z1],
        ], dtype=np.float64)
        tris = np.array([
            [0, 1, 2], [0, 2, 3], [4, 5, 6], [4, 6, 7],
            [0, 1, 5], [0, 5, 4], [3, 2, 6], [3, 6, 7],
            [0, 3, 7], [0, 7, 4], [1, 2, 6], [1, 6, 5],
        ], dtype=np.int32)
        return verts, tris

    fv, ft = _box_mesh((0.0, -0.1, -0.1), (2.0, 0.1, 0.1))
    hv, ht = _box_mesh((1.95, -0.06, -0.06), (2.4, 0.06, 0.06))
    sv, st = _box_mesh((2.1, -0.01, 0.04), (2.3, 0.01, 0.32))
    # Hollow shroud simulated by top + bottom ring walls (AABB overlaps Fuselage/Hub, min surface gap ~0.2m to Fuselage)
    rv1, rt1 = _box_mesh((1.9, -0.32, 0.28), (2.4, 0.32, 0.34))
    rv2, rt2 = _box_mesh((1.9, -0.32, -0.34), (2.4, 0.32, -0.28))
    rv = np.vstack([rv1, rv2])
    rt = np.vstack([rt1, rt2 + len(rv1)])
    parts = [
        {"geom_id": "F", "name": "Fuselage", "type": "Fuselage", "verts": fv, "tris": ft, "min": fv.min(axis=0), "max": fv.max(axis=0)},
        {"geom_id": "H", "name": "MotorHub", "type": "Pod", "verts": hv, "tris": ht, "min": hv.min(axis=0), "max": hv.max(axis=0)},
        {"geom_id": "S", "name": "Stator", "type": "Wing", "verts": sv, "tris": st, "min": sv.min(axis=0), "max": sv.max(axis=0)},
        {"geom_id": "D", "name": "Shroud", "type": "BodyOfRevolution", "verts": rv, "tris": rt, "min": rv.min(axis=0), "max": rv.max(axis=0)},
    ]
    res = compute_seam_audit(parts, np.array([0.0, -0.32, -0.34]), np.array([2.4, 0.32, 0.34]))
    assert res["disconnected_group_count"] == 0
    assert res["floating_seam_count"] == 0
