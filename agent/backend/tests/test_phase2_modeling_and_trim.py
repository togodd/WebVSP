"""Phase 2 regression tests: vspkit ergonomics, multi-group native trim, NativeOptions coercion, and params_path."""
from __future__ import annotations

import math
import sys
import types
from pathlib import Path

import pytest

from app.agent3.design.analysis_options import NativeOptions, VspaeroTrimInput
from app.agent3.design.python_tool import PythonInput
from app.agent3.toolset_v5 import RunPythonInput


def test_native_options_coerces_benign_flags_and_accepts_trim_control_group():
    opts = NativeOptions.model_validate(
        {
            "analysis": "vspaero_sweep",
            "cp_slices": False,
            "stability_mode": "",
            "trim": {"cl_required": 0.45, "tolerance": 0.01, "control_group": "Elevator"},
        }
    )
    assert opts.cp_slices is None
    assert opts.stability_mode == "6dof"
    assert isinstance(opts.trim, VspaeroTrimInput)
    assert opts.trim.control_group == "Elevator"

    opts_empty_dict = NativeOptions.model_validate(
        {
            "analysis": "vspaero_stability",
            "cp_slices": {},
            "stability_mode": None,
        }
    )
    assert opts_empty_dict.cp_slices is None
    assert opts_empty_dict.stability_mode == "6dof"


def _make_fake_vsp_for_trim(group_names: list[str]):
    """Minimal openvsp stub exercising ops_vspaero's trim control-group selection logic."""
    active_flags: dict[str, float] = {f"grp_{i}": 1.0 for i in range(len(group_names))}
    group_ids = [f"grp_{i}" for i in range(len(group_names))]
    name_by_id = dict(zip(group_ids, group_names, strict=True))

    class FakeErrMgr:
        def GetNumTotalErrors(self): return 0
        def PopLastError(self): return None

    class FakeErrSingleton:
        @staticmethod
        def getInstance(): return FakeErrMgr()

    class FakeVsp:
        VSP_OK = 0
        SET_ALL = 0
        VORTEX_LATTICE = 0
        PANEL = 1
        ErrorMgrSingleton = FakeErrSingleton

        def ClearVSPModel(self): ...
        def ReadVSPFile(self, p): ...
        def Update(self): ...
        def SetVSPAEROPath(self, p): ...
        def GetGeomTypes(self): return ["WING"]
        def FindGeoms(self): return ["W1"]
        def GetGeomName(self, gid): return "MainWing"
        def GetGeomTypeName(self, gid): return "Wing"
        def GetNumSets(self): return 4
        def GetGeomSetAtIndex(self, idx): return ["W1"]
        def GetControlSurfaceGroupIDVec(self): return list(group_ids)
        def GetVSPAEROControlGroupNameByID(self, gid): return name_by_id[gid]
        def FindParm(self, gid, parm, group):
            if parm == "ActiveFlag" and group == "ControlSurfaceGroup":
                return f"{gid}:ActiveFlag"
            return ""
        def GetParmVal(self, pid):
            gid = pid.split(":")[0]
            return active_flags[gid]
        def SetParmVal(self, pid, val):
            gid = pid.split(":")[0]
            active_flags[gid] = float(val)
        def SetAnalysisInputDefaults(self, name): ...
        def SetIntAnalysisInput(self, name, key, vals): ...
        def SetDoubleAnalysisInput(self, name, key, vals): ...
        def SetStringAnalysisInput(self, name, key, vals): ...
        def GetDoubleAnalysisInput(self, name, key): return [2.0]
        def GetIntAnalysisInput(self, name, key): return [1]
        def GetAnalysisInputNames(self, name):
            return [
                "AlphaStart", "AlphaEnd", "AlphaNpts", "Vinf", "VinfEnd", "VinfNpts",
                "MachStart", "MachEnd", "MachNpts", "BetaStart", "BetaEnd", "BetaNpts",
                "ReCref", "ReCrefEnd", "ReCrefNpts", "NCPU", "GeomSet", "ThinGeomSet",
                "StopBeforeRun", "UnsteadyType",
            ]
        def ExecAnalysis(self, name):
            if name == "VSPAEROSweep":
                raise RuntimeError("REACHED_VSPAERO_SWEEP")
            return "res_ok"
        def WriteVSPFile(self, path, set_id):
            Path(path).write_bytes(b"vsp3")

    return FakeVsp(), active_flags


def test_ops_vspaero_trim_auto_isolates_elevator_on_multi_group_aircraft(monkeypatch, tmp_path):
    fake_vsp, active_flags = _make_fake_vsp_for_trim(["Aileron", "Flap", "Elevator", "Rudder"])
    monkeypatch.setitem(sys.modules, "openvsp", fake_vsp)
    sys.modules.pop("native_worker.ops_vspaero", None)

    import native_worker.ops_vspaero as ops_vspaero

    monkeypatch.setattr(ops_vspaero, "vspaero_settings_container", lambda: "")
    monkeypatch.setattr(ops_vspaero, "_bind_vspaero_sets", lambda *a, **k: None)
    monkeypatch.setattr(ops_vspaero, "_validate_geom_sets", lambda *a, **k: None)
    monkeypatch.setattr(ops_vspaero, "collect_analysis_inputs", lambda name: {"AlphaStart": [2.0], "GeomSet": [-1], "ThinGeomSet": [3]})

    with pytest.raises(RuntimeError, match="REACHED_VSPAERO_SWEEP"):
        ops_vspaero.run_vspaero(
            "abc123",
            {"analysis": "vspaero_sweep", "trim": {"cl_required": 0.48, "tolerance": 0.01}},
            tmp_path,
            stability=False,
        )

    assert active_flags == {"grp_0": 0.0, "grp_1": 0.0, "grp_2": 1.0, "grp_3": 0.0}


def test_ops_vspaero_trim_explicit_control_group_and_ambiguous_error(monkeypatch, tmp_path):
    fake_vsp, active_flags = _make_fake_vsp_for_trim(["Inboard", "Outboard"])
    monkeypatch.setitem(sys.modules, "openvsp", fake_vsp)
    sys.modules.pop("native_worker.ops_vspaero", None)

    import native_worker.ops_vspaero as ops_vspaero

    monkeypatch.setattr(ops_vspaero, "vspaero_settings_container", lambda: "")
    monkeypatch.setattr(ops_vspaero, "_bind_vspaero_sets", lambda *a, **k: None)
    monkeypatch.setattr(ops_vspaero, "_validate_geom_sets", lambda *a, **k: None)
    monkeypatch.setattr(ops_vspaero, "collect_analysis_inputs", lambda name: {"AlphaStart": [2.0], "GeomSet": [-1], "ThinGeomSet": [3]})

    # Without a pitch token or explicit control_group, multi-group trim must fail clearly.
    with pytest.raises(ValueError, match="exactly 1 active control surface group"):
        ops_vspaero.run_vspaero(
            "abc123",
            {"analysis": "vspaero_sweep", "trim": {"cl_required": 0.35}},
            tmp_path,
            stability=False,
        )

    # With explicit control_group="Outboard", isolate grp_1 cleanly.
    with pytest.raises(RuntimeError, match="REACHED_VSPAERO_SWEEP"):
        ops_vspaero.run_vspaero(
            "abc123",
            {"analysis": "vspaero_sweep", "trim": {"cl_required": 0.35, "control_group": "Outboard"}},
            tmp_path,
            stability=False,
        )
    assert active_flags == {"grp_0": 0.0, "grp_1": 1.0}


def test_vspkit_add_tail_assembly_accepts_name_or_kind_and_parent(monkeypatch):
    vspkit_dir = str(Path(__file__).resolve().parents[3] / "web" / "frontend" / "src" / "python" / "python")
    if vspkit_dir not in sys.path:
        sys.path.insert(0, vspkit_dir)

    stub_vsp = types.ModuleType("openvsp")
    stub_vsp.SYM_NONE = 0
    stub_vsp.SYM_XZ = 2
    monkeypatch.setitem(sys.modules, "openvsp", stub_vsp)
    monkeypatch.setitem(sys.modules, "vsp", stub_vsp)
    for mod in list(sys.modules):
        if mod.startswith("vspkit"):
            sys.modules.pop(mod, None)

    import vspkit_assemblies as va

    wing_calls: list[dict] = []

    def _fake_add_wing(name, **kwargs):
        wing_calls.append({"name": name, **kwargs})
        return {"geom_id": f"gid_{name}", "name": name}

    monkeypatch.setattr(va, "add_wing", _fake_add_wing)

    out1 = va.add_tail_assembly(
        "conventional",
        x=4.2,
        z=0.1,
        h_span=3.0,
        h_area=1.8,
        v_span=1.1,
        v_area=0.8,
        h_taper=0.6,
        v_taper=0.5,
        controls=False,
        parent="FUSE_1",
    )
    assert out1["htail_id"] == "gid_HTail"
    assert out1["vtail_id"] == "gid_VTail"
    assert wing_calls[0]["parent"] == "FUSE_1"
    assert wing_calls[0]["x"] == pytest.approx(4.2)
    assert wing_calls[0]["span"] == pytest.approx(3.0)
    assert wing_calls[0]["taper"] == pytest.approx(0.6)
    assert wing_calls[1]["parent"] == "FUSE_1"
    assert wing_calls[1]["span"] == pytest.approx(1.1)

    wing_calls.clear()
    out2 = va.add_tail_assembly(
        "Tail",
        kind="t_tail",
        x=4.5,
        h_span=2.8,
        h_area=1.4,
        v_span=1.2,
        v_area=0.9,
        controls=False,
    )
    assert out2["htail_id"] == "gid_Tail_HTail"
    assert out2["vtail_id"] == "gid_Tail_VTail"
    assert wing_calls[0]["name"] == "Tail_VTail"
    assert wing_calls[1]["name"] == "Tail_HTail"
    assert wing_calls[1]["z"] == pytest.approx(1.2 * 0.96)


def test_finalize_aircraft_reports_cg_mac_and_tail_volumes_and_skips_tailless(monkeypatch):
    vspkit_dir = str(Path(__file__).resolve().parents[3] / "web" / "frontend" / "src" / "python" / "python")
    if vspkit_dir not in sys.path:
        sys.path.insert(0, vspkit_dir)

    parms = {
        ("W", "TotalArea", "WingGeom"): 6.5,
        ("W", "TotalSpan", "WingGeom"): 6.0,
        ("W", "MAC", "WingGeom"): 1.35,
        ("W", "X_Location", "XForm"): 0.0,
        ("W", "Span", "XSec_1"): 1.0,
        ("W", "Root_Chord", "XSec_1"): 2.0,
        ("W", "Tip_Chord", "XSec_1"): 1.5,
        ("W", "Sweep", "XSec_1"): 20.0,
        ("W", "Sweep_Location", "XSec_1"): 0.25,
        ("W", "Span", "XSec_2"): 2.0,
        ("W", "Root_Chord", "XSec_2"): 1.5,
        ("W", "Tip_Chord", "XSec_2"): 0.5,
        ("W", "Sweep", "XSec_2"): 25.0,
        ("W", "Sweep_Location", "XSec_2"): 0.25,
        ("HT", "TotalArea", "WingGeom"): 1.2,
        ("HT", "X_Location", "XForm"): 4.0,
        ("HT", "MAC", "WingGeom"): 0.5,
        ("HT", "X_Rotation", "XForm"): 0.0,
    }
    gtypes = {"W": "WING", "HT": "WING"}
    gnames = {"W": "MainWing", "HT": "HTail"}

    stub_vsp = types.ModuleType("openvsp")
    stub_vsp.FindGeoms = lambda: list(gtypes.keys())
    stub_vsp.GetGeomName = lambda g: gnames[g]
    stub_vsp.GetNumControlSurfaceGroups = lambda: 0
    stub_vsp.GetVSPAEROControlGroupName = lambda i: ""
    stub_vsp.FindParm = lambda g, p, grp: f"{g}|{p}|{grp}" if (g, p, grp) in parms else ""
    stub_vsp.GetParmVal = lambda pid: parms[tuple(pid.split("|"))]
    stub_vsp.Update = lambda: None
    monkeypatch.setitem(sys.modules, "openvsp", stub_vsp)
    monkeypatch.setitem(sys.modules, "vsp", stub_vsp)
    for mod in list(sys.modules):
        if mod.startswith("vspkit"):
            sys.modules.pop(mod, None)

    import vspkit_assemblies as va

    monkeypatch.setattr(va, "_geom_type", lambda g: gtypes[g])
    monkeypatch.setattr(va, "_mirrored_bbox_readback", lambda g: {"min": [0.0, -3.0, -0.1], "max": [2.5, 3.0, 0.1]})
    monkeypatch.setattr(va, "_reserve_vspaero_set", lambda name, ids, exact=True: 3 if "OML" in name else 4)
    monkeypatch.setattr(va, "configure_vspaero", lambda *a, **k: None)
    monkeypatch.setattr(va, "bind_vspaero_mode", lambda *a, **k: None)
    monkeypatch.setattr(va, "_stored_mass_cg_readback", lambda: (12.0, [0.95, 0.0, 0.0], [], []))

    # 1) Tailless flying wing: computes exact multi-panel cg_mac_fraction and omits tail_volumes.
    res_fw = va.finalize_aircraft(oml_geoms=["W"], lifting_geoms=["W"], ref_wing="W", use_mode=False)
    assert "cg_mac_fraction" in res_fw
    assert "tail_volumes" not in res_fw
    x1 = 0.0 + 0.25 * (2.0 - 1.5) + 1.0 * math.tan(math.radians(20.0))
    x2 = x1 + 0.25 * (1.5 - 0.5) + 2.0 * math.tan(math.radians(25.0))
    a1 = 0.5 * (2.0 + 1.5) * 1.0
    a2 = 0.5 * (1.5 + 0.5) * 2.0
    xw1 = 1.0 * (0.0 * 1.75 + (x1 - 0.0) * (2.0 + 3.0) / 6.0)
    xw2 = 2.0 * (x1 * 1.0 + (x2 - x1) * (1.5 + 1.0) / 6.0)
    expected_mac_le = (xw1 + xw2) / (a1 + a2)
    expected_frac = round((0.95 - expected_mac_le) / 1.35, 4)
    assert res_fw["cg_mac_fraction"] == pytest.approx(expected_frac, abs=1e-4)

    # 2) Tailed aircraft: includes tail_volumes['Vh'].
    res_tailed = va.finalize_aircraft(oml_geoms=["W", "HT"], lifting_geoms=["W", "HT"], ref_wing="W", use_mode=False)
    assert "tail_volumes" in res_tailed
    assert res_tailed["tail_volumes"]["Vh"] == pytest.approx((1.2 * (4.0 + 0.125 - 0.95)) / (6.5 * 1.35), abs=1e-3)


def test_run_python_params_path_injects_params_into_native_exec(monkeypatch, tmp_path):
    inp = RunPythonInput.model_validate({"code": "import vspkit as vk\nprint(PARAMS['span'])", "params_path": "/work/sizing.json"})
    assert inp.params_path == "/work/sizing.json"

    p_inp = PythonInput(code="print(PARAMS['span'])", params={"span": 14.0, "ar": 10.0})
    assert p_inp.params == {"span": 14.0, "ar": 10.0}

    fake_vsp = types.ModuleType("openvsp")
    fake_vsp.SET_ALL = 0
    fake_vsp.SetVSPAEROPath = lambda p: None
    fake_vsp.ClearVSPModel = lambda: None
    fake_vsp.ReadVSPFile = lambda p: None
    fake_vsp.ExecAnalysis = lambda n: ""
    fake_vsp.Update = lambda: None
    fake_vsp.WriteVSPFile = lambda p, s: Path(p).write_bytes(b"vsp3-out")
    fake_vsp.GetGeomTypes = lambda: []
    fake_vk = types.ModuleType("vspkit")
    fake_vk.model_summary = lambda: {"geometries": []}
    fake_vk.api_hint = lambda exc: ""
    monkeypatch.setitem(sys.modules, "openvsp", fake_vsp)
    monkeypatch.setitem(sys.modules, "vspkit", fake_vk)
    sys.modules.pop("native_worker.ops_model", None)

    import native_worker.ops_model as ops_model

    monkeypatch.setattr(ops_model, "geom_tree", lambda: [])
    snap_path = tmp_path / "base.vsp3"
    snap_path.write_bytes(b"base")
    res = ops_model.run_python(
        snap_path,
        {
            "code": "print(f'span={PARAMS[\"span\"]}, ar={PARAMS[\"ar\"]}')",
            "params": {"span": 14.0, "ar": 10.0},
            "max_solver_launches": 0,
        },
        tmp_path,
    )
    assert "span=14.0, ar=10.0" in res["stdout"]
