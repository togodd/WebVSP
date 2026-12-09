"""Focused contract and bug-regression tests for AG-02 (native_worker & vspkit)."""
from __future__ import annotations

import asyncio
import base64
import hashlib
import importlib
import sys
import threading
import types
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.agent3.design.receipt_schemas import InspectionReceipt

_AGENT_ROOT = Path(__file__).resolve().parents[2]


def _install_fake_openvsp(monkeypatch) -> types.SimpleNamespace:
    fake = types.SimpleNamespace(
        INT_DATA=1,
        DOUBLE_DATA=2,
        STRING_DATA=3,
        VEC3D_DATA=4,
        DOUBLE_MATRIX_DATA=5,
        INT_MATRIX_DATA=6,
        SS_CONTROL=1,
        XS_CST_AIRFOIL=15,
        XS_FOUR_SERIES=1,
        SET_ALL=0,
    )
    monkeypatch.setitem(sys.modules, "openvsp", fake)
    return fake


def _load_native_mod(monkeypatch, mod_name: str):
    monkeypatch.syspath_prepend(str(_AGENT_ROOT))
    for key in list(sys.modules):
        if key == "native_worker" or key.startswith("native_worker."):
            monkeypatch.delitem(sys.modules, key, raising=False)
    return importlib.import_module(mod_name)


def test_vspaero_product_byte_size_reads_snapshot_size(monkeypatch):
    _install_fake_openvsp(monkeypatch)
    ops_vspaero = _load_native_mod(monkeypatch, "native_worker.ops_vspaero")
    common = sys.modules["native_worker.common"]

    prod = common.encode_product("case.adb", b"x" * 1024)
    assert ops_vspaero._product_byte_size(prod) == 1024
    assert ops_vspaero._product_byte_size({"snapshot_size": True, "snapshot_base64": prod["snapshot_base64"]}) >= 1024
    assert ops_vspaero._product_byte_size({"snapshot_base64": prod["snapshot_base64"]}) >= 1024


def test_reynolds_near_tolerance_does_not_square_reynolds(monkeypatch):
    _install_fake_openvsp(monkeypatch)
    common = _load_native_mod(monkeypatch, "native_worker.common")

    assert common.near(1_000_500.0, 1_000_000.0, 1e-3) is True
    assert common.near(2_000_000.0, 1_000_000.0, 1e-3) is False


def test_vsp_runner_preserves_only_upper_snake_error_codes(monkeypatch):
    _install_fake_openvsp(monkeypatch)
    vsp_runner = _load_native_mod(monkeypatch, "native_worker.vsp_runner")

    assert vsp_runner.extract_error_code(ValueError("INVALID_GEOM_SET: GeomSet=99 out of range")) == "INVALID_GEOM_SET"
    assert vsp_runner.extract_error_code(ValueError("EMPTY_GEOM_SET: both sets empty")) == "EMPTY_GEOM_SET"
    assert vsp_runner.extract_error_code(ValueError("OVERLAPPING_GEOM_SETS: 2 geoms")) == "OVERLAPPING_GEOM_SETS"
    assert vsp_runner.extract_error_code(ValueError("SOLVER_LAUNCH_LIMIT_EXCEEDED: max 1")) == "SOLVER_LAUNCH_LIMIT_EXCEEDED"
    # Single-word uppercase prefixes must NOT be mistaken for structured error codes.
    assert vsp_runner.extract_error_code(ValueError("ERROR: something broke")) == "NATIVE_WORKER_FAILED"
    assert vsp_runner.extract_error_code(ValueError("WARNING: bad mesh")) == "NATIVE_WORKER_FAILED"
    assert vsp_runner.extract_error_code(ValueError("VSPAERO: solver failed")) == "NATIVE_WORKER_FAILED"
    assert vsp_runner.extract_error_code(RuntimeError("Generic unexpected error")) == "NATIVE_WORKER_FAILED"


def test_ops_inspect_combined_links_and_fuselage_dimensions_match_strict_receipt(monkeypatch):
    fake = _install_fake_openvsp(monkeypatch)

    class _Vec3:
        def __init__(self, x: float, y: float, z: float):
            self._v = (x, y, z)

        def x(self):
            return self._v[0]

        def y(self):
            return self._v[1]

        def z(self):
            return self._v[2]

    parms = {
        "p_len": ("Length", "Design", "Design", "g_fuse", 0, True, 0.1, 100.0, 8.5),
        "p_w": ("Width", "XSecCurve_1", "XSecCurve", "g_fuse", 0, True, 0.1, 10.0, 1.4),
        "p_h": ("Height", "XSecCurve_1", "XSecCurve", "g_fuse", 0, True, 0.1, 10.0, 1.6),
    }

    fake.FindGeoms = lambda: ["g_fuse"]
    fake.GetGeomParent = lambda gid: "NONE"
    fake.GetGeomName = lambda gid: "Fuselage"
    fake.GetGeomTypeName = lambda gid: "Fuselage"
    fake.FindParm = lambda cid, name, grp: ""
    fake.GetGeomParmIDs = lambda gid: list(parms.keys())
    fake.GetParmVal = lambda pid: parms[pid][8]
    fake.GetParmLowerLimit = lambda pid: parms[pid][6]
    fake.GetParmUpperLimit = lambda pid: parms[pid][7]
    fake.GetParmName = lambda pid: parms[pid][0]
    fake.GetParmDisplayGroupName = lambda pid: parms[pid][1]
    fake.GetParmGroupName = lambda pid: parms[pid][2]
    fake.GetParmContainer = lambda pid: parms[pid][3]
    fake.GetParmType = lambda pid: parms[pid][4]
    fake.GetParmActiveFlag = lambda pid: parms[pid][5]
    fake.GetGeomBBoxMin = lambda gid, *a: _Vec3(0.0, -0.7, -0.8)
    fake.GetGeomBBoxMax = lambda gid, *a: _Vec3(8.5, 0.7, 0.8)
    fake.GetSubSurfIDVec = lambda gid: []
    fake.GetNumSets = lambda: 4
    fake.GetSetName = lambda idx: f"Set_{idx}"
    fake.GetGeomSetAtIndex = lambda idx: ["g_fuse"] if idx == 0 else []
    fake.GetControlSurfaceGroupIDVec = lambda: []
    fake.FindContainer = lambda name, idx: ""
    fake.FindContainers = lambda: []
    fake.GetAdvLinkNames = lambda: []
    fake.GetVarPresetGroups = lambda: []
    fake.GetAllModes = lambda: []
    fake.GetNumParmLinks = lambda: 1
    fake.GetParmLinkID = lambda idx: "lnk_1"
    fake.GetParmLinkAParm = lambda lid: "p_len"
    fake.GetParmLinkBParm = lambda lid: "p_w"
    fake.GetParmLinkScaleFlag = lambda lid: False
    fake.GetParmLinkOffsetFlag = lambda lid: False

    ops_inspect = _load_native_mod(monkeypatch, "native_worker.ops_inspect")
    sha = "a" * 64
    result = ops_inspect.run_inspect(sha, {"query": {"include": ["links", "sets"], "offset": 0, "limit": 20}})

    receipt = InspectionReceipt.model_validate(result)
    assert receipt.links is not None and len(receipt.links) == 1
    assert receipt.geometries is not None and len(receipt.geometries) == 1
    dims = receipt.geometries[0].summary.dimensions
    assert dims["Length"] == 8.5
    assert dims["Width"] == 1.4
    assert dims["Height"] == 1.6
    assert "MaxWidth" not in dims and "MaxHeight" not in dims


def test_native_worker_server_cache_verification_and_child_env(tmp_path, monkeypatch):
    monkeypatch.setenv("WEBVSP_NATIVE_CACHE_DIR", str(tmp_path / "cache"))
    monkeypatch.setenv("WEBVSP_NATIVE_RUNS_DIR", str(tmp_path / "runs"))
    monkeypatch.setenv("WEBVSP_NATIVE_VSPAERO_BIN", "/custom/bin/vspaero")
    server = _load_native_mod(monkeypatch, "native_worker.server")

    # _child_env propagates WEBVSP_NATIVE_VSPAERO_BIN consistently with config.py
    child_env = server._child_env(tmp_path)
    assert child_env["WEBVSP_NATIVE_VSPAERO_BIN"] == "/custom/bin/vspaero"

    # Invalid sha rejected by _verify_cached_file without touching filesystem
    assert server._verify_cached_file(tmp_path / "not-a-sha.vsp3", "../evil") is False

    raw = b"VSP3_TEST_PAYLOAD"
    sha = hashlib.sha256(raw).hexdigest()
    cached = server._cache_write(sha, raw)
    assert cached.is_file()
    assert sha in server._VERIFIED_CACHE
    assert server._verify_cached_file(cached, sha) is True

    # Simulate cold start with corrupted file on disk -> must reject and unlink.
    server._VERIFIED_CACHE.clear()
    cached.write_bytes(b"CORRUPTED_BYTES")
    assert server._verify_cached_file(cached, sha) is False
    assert not cached.exists()

    with TestClient(server.app) as client:
        h = client.get("/healthz")
        assert h.status_code == 200
        body = h.json()
        assert body["ok"] is True
        assert body["render_views"] is True
        sb = client.post("/execute", json={"operation": "solver_build", "args": {}})
        assert sb.status_code == 200
        assert "solver_build" in sb.json()


def test_native_worker_acquire_slot_no_semaphore_leak_on_cancel_race(tmp_path, monkeypatch):
    monkeypatch.setenv("WEBVSP_NATIVE_CACHE_DIR", str(tmp_path / "cache"))
    monkeypatch.setenv("WEBVSP_NATIVE_RUNS_DIR", str(tmp_path / "runs"))
    server = _load_native_mod(monkeypatch, "native_worker.server")

    async def _run():
        sem = asyncio.Semaphore(1)
        # Hold slot while task awaits, then release slot and cancel task in the same turn
        # so acquire_task finishes just before cancellation hits _acquire_slot.
        await sem.acquire()
        entered_disconnect = asyncio.Event()

        class _SlowDisconnectReq:
            async def is_disconnected(self) -> bool:
                entered_disconnect.set()
                await asyncio.sleep(10)
                return False

        monkeypatch.setattr(server, "_DISCONNECT_POLL_S", 0.01)
        task = asyncio.create_task(server._acquire_slot(sem, _SlowDisconnectReq()))
        await entered_disconnect.wait()
        # Release semaphore so acquire_task completes while _acquire_slot is suspended in is_disconnected.
        sem.release()
        await asyncio.sleep(0.02)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        # Semaphore must NOT be leaked — acquiring immediately must succeed.
        await asyncio.wait_for(sem.acquire(), timeout=0.5)
        sem.release()

    asyncio.run(_run())


def test_native_worker_execute_no_pin_leak_on_to_thread_cancel(tmp_path, monkeypatch):
    monkeypatch.setenv("WEBVSP_NATIVE_CACHE_DIR", str(tmp_path / "cache"))
    monkeypatch.setenv("WEBVSP_NATIVE_RUNS_DIR", str(tmp_path / "runs"))
    server = _load_native_mod(monkeypatch, "native_worker.server")

    raw = b"CANCEL_RACE_PAYLOAD"
    sha = hashlib.sha256(raw).hexdigest()
    b64 = base64.b64encode(raw).decode("ascii")

    started = threading.Event()
    unblock = threading.Event()
    real_cache_write = server._cache_write

    def _slow_cache_write(s, r, *, pin_guard=None):
        started.set()
        unblock.wait(timeout=5)
        return real_cache_write(s, r, pin_guard=pin_guard)

    monkeypatch.setattr(server, "_cache_write", _slow_cache_write)

    async def _run():
        class _FakeReq:
            async def is_disconnected(self) -> bool:
                return False

        req = server.ExecuteRequest(
            operation="candidate_inspect",
            args={"snapshot_sha256": sha, "snapshot_base64": b64},
        )
        task = asyncio.create_task(server.execute(req, _FakeReq()))
        # Wait until background thread is inside _cache_write before cancelling execute().
        while not started.is_set():
            await asyncio.sleep(0.01)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        # Now let the background worker finish its _cache_write attempt.
        unblock.set()
        await asyncio.sleep(0.05)
        assert server._INFLIGHT_SHAS == {}

    asyncio.run(_run())


def test_vspkit_facade_no_proxy_recursion_and_monkeypatch_override(monkeypatch):
    """Importing vspkit must expose openvsp directly without _VspProxy recursion while still honoring vspkit.vsp overrides."""
    vspkit_dir = str(_AGENT_ROOT.parent / "web/frontend/src/python/python")
    monkeypatch.syspath_prepend(vspkit_dir)

    stub_vsp = types.ModuleType("openvsp")
    stub_vsp.FindGeoms = lambda: ["G_BASE"]
    stub_vsp.GetGeomName = lambda gid: f"name:{gid}"
    monkeypatch.setitem(sys.modules, "openvsp", stub_vsp)

    for mod_name in [m for m in list(sys.modules) if m == "vspkit" or m.startswith("vspkit_")]:
        monkeypatch.delitem(sys.modules, mod_name, raising=False)

    vk = importlib.import_module("vspkit")
    vspkit_core = importlib.import_module("vspkit_core")

    assert vk.vsp is stub_vsp
    assert vk.vsp.FindGeoms() == ["G_BASE"]
    assert vspkit_core.vsp.FindGeoms() == ["G_BASE"]
    assert "FindGeoms" in vk.find_api("FindGeoms")
    assert "vk.add_wing" in vk.find_api("add_wing")
    help_all = vk.help()
    assert help_all["count"] > 0 and "add_wing" in help_all["helpers"]
    help_one = vk.help("add_wing")
    assert help_one["signature"].startswith("vk.add_wing(")

    # Monkeypatching vk.vsp must still propagate through vspkit_core.vsp without recursion.
    custom_vsp = types.ModuleType("openvsp_override")
    custom_vsp.FindGeoms = lambda: ["G_OVERRIDE"]
    monkeypatch.setattr(vk, "vsp", custom_vsp)
    assert vspkit_core.vsp.FindGeoms() == ["G_OVERRIDE"]

    # Even if someone explicitly assigns vspkit_core.vsp back onto vk.vsp, _VspProxy guards against self-recursion.
    monkeypatch.setattr(vk, "vsp", vspkit_core.vsp)
    assert vspkit_core.vsp.FindGeoms() == ["G_BASE"]


def test_ops_model_guarded_exec_no_swig_recursion(monkeypatch, tmp_path):
    """Patching both vsp.ExecAnalysis and SWIG _vsp.ExecAnalysis must not recurse infinitely."""
    from native_worker import ops_model

    executed: list[str] = []

    class _FakeCMod:
        @staticmethod
        def ExecAnalysis(name: str) -> str:
            executed.append(name)
            return f"RES_{name}"

    class _FakeVsp:
        _vsp = _FakeCMod
        SET_ALL = 0
        ClearVSPModel = staticmethod(lambda: None)
        ReadVSPFile = staticmethod(lambda _p: None)
        SetVSPAEROPath = staticmethod(lambda _p: None)
        Update = staticmethod(lambda: None)
        WriteVSPFile = staticmethod(lambda p, _s: Path(p).write_bytes(b"vsp3"))
        GetGeomTypes = staticmethod(lambda: [])

        @classmethod
        def ExecAnalysis(cls, name: str) -> str:
            return cls._vsp.ExecAnalysis(name)

    fake_vsp = _FakeVsp()
    fake_vk = types.ModuleType("vspkit")
    fake_vk.model_summary = lambda: {}
    monkeypatch.setitem(sys.modules, "vspkit", fake_vk)
    monkeypatch.setattr(ops_model, "vsp", fake_vsp)
    monkeypatch.setattr(ops_model, "geom_tree", lambda: [])

    case_path = tmp_path / "in.vsp3"
    case_path.write_bytes(b"vsp3")
    res = ops_model.run_python(
        case_path,
        {"code": "rid = vsp.ExecAnalysis('GeometryAnalysis'); assert rid == 'RES_GeometryAnalysis'"},
        tmp_path,
    )
    assert executed == ["GeometryAnalysis"]
    assert res["geometry_count"] == 0
    # Verify restoration and VSPAEROSweep guard still works.
    assert fake_vsp._vsp.ExecAnalysis is _FakeCMod.ExecAnalysis
    with pytest.raises(RuntimeError, match="SOLVER_LAUNCH_LIMIT_EXCEEDED"):
        ops_model.run_python(
            case_path,
            {"code": "vsp.ExecAnalysis('VSPAEROSweep')", "max_solver_launches": 0},
            tmp_path,
        )


def test_capabilities_ssot_matches_provider_and_respects_overrides(monkeypatch):
    """Runtime vision gating shares single capability SSOT with provider catalog and honors explicit overrides."""
    import json

    from app.models.capabilities import capabilities, infer_model_capabilities

    monkeypatch.delenv("WEBVSP_AGENT_MODEL_CAPABILITIES", raising=False)
    monkeypatch.delenv("WEBVSP_AGENT_VISION", raising=False)
    assert "vision" in infer_model_capabilities("deepseek-v4.1-flash")
    assert capabilities("deepseek-v4.1-flash")["vision"] is True
    assert capabilities("unknown-local-model")["vision"] is False

    # Explicit catalog entry can disable a recognized model or enable a custom one (even when base_url=None).
    monkeypatch.setenv(
        "WEBVSP_AGENT_MODEL_CAPABILITIES",
        json.dumps({"deepseek-v4.1-flash": {"vision": False}, "custom-vlm": {"vision": True}}),
    )
    assert capabilities("deepseek-v4.1-flash", base_url=None)["vision"] is False
    assert capabilities(" custom-vlm ", base_url=None)["vision"] is True

    # Global WEBVSP_AGENT_VISION env override still takes highest precedence.
    monkeypatch.setenv("WEBVSP_AGENT_VISION", "1")
    assert capabilities("deepseek-v4.1-flash")["vision"] is True
    monkeypatch.setenv("WEBVSP_AGENT_VISION", "0")
    assert capabilities("custom-vlm")["vision"] is False


def test_ops_inspect_omits_semantic_summary_when_parameter_names_requested(monkeypatch):
    """Parameter-filtered candidate inspection must omit semantic_summary to match strict host receipt schema."""
    from native_worker import ops_inspect

    class _StubVsp:
        GetGeomParmIDs = staticmethod(lambda _gid: ["P1"])

    monkeypatch.setattr(ops_inspect, "vsp", _StubVsp)
    monkeypatch.setattr(
        ops_inspect,
        "geom_tree",
        lambda: [{"id": "G1", "name": "MainWing", "type": "WING", "parent": "", "origin": [0.0, 0.0, 0.0]}],
    )
    monkeypatch.setattr(ops_inspect, "get_surfaces", lambda _gid: [])
    monkeypatch.setattr(
        ops_inspect,
        "parm_info",
        lambda _pid: {
            "id": "P1", "name": "Span", "group": "XSec_1", "groupName": "XSec", "value": 3.2, "active": True,
        },
    )
    monkeypatch.setattr(ops_inspect, "_semantic_summary", lambda _g, _cat, _ids: {"span": 3.2})

    full = ops_inspect.run_inspect("a" * 64, {"query": {"geometry_id": "G1"}})
    assert full["semantic_summary"] == {"span": 3.2}

    filtered = ops_inspect.run_inspect(
        "a" * 64, {"query": {"geometry_id": "G1", "parameter_names": ["Span"]}}
    )
    assert "semantic_summary" not in filtered
    assert len(filtered["parameters"]) == 1


def test_ledger_projection_exercises_ultra_compact_and_tier6_focus():
    """Tiers 5 (ultra_compact) and 6 (focus_active) must preserve active & headline sections within byte budget."""
    import json

    from app.agent3.tool_output import (
        MAX_TOOL_MESSAGE_BYTES,
        _compact_plot_section,
        project_output,
    )

    # Direct verification that ultra_compact drops prose/applicability/fidelity/priors even when strip_prose=True.
    compacted = _compact_plot_section(
        {
            "status": "verified",
            "fidelity": {"domain": "perf", "method": "ISA1976"},
            "priors": [{"card_id": "P1"}],
            "applicability": {"applicable": True, "status": "supported"},
            "inputs_used": {"mtow_kg": 2300.0},
            "power_curve": [{"v": i} for i in range(12)],
            "regime_analysis": {
                "transonic_korn": {"m_dd": 0.888, "fidelity": {"method": "Korn"}},
            },
        },
        strip_prose=True,
        ultra_compact=True,
    )
    assert "fidelity" not in compacted
    assert "priors" not in compacted
    assert "applicability" not in compacted
    assert "inputs_used" not in compacted
    assert compacted["power_curve_count"] == 12
    assert "fidelity" not in compacted["regime_analysis"]["transonic_korn"]
    assert compacted["regime_analysis"]["transonic_korn"]["m_dd"] == 0.888

    # Construct a genuinely oversized multi-domain ledger (~40 KB raw, >12 KB even after Tiers 1-4)
    # so Tier 5/6 (focus_active + _condense_inactive_section) are actually exercised.
    heavy_ledger = {
        "version": 4,
        "recommendation_blocked": False,
        "blocking": [],
        "stale": [],
        "vehicle_profile": {
            "aircraft_class": "uav",
            "airframe_topology": "vtail_ucav",
            "vtol_mode": "none_ctol",
            "propulsion_architecture": "turbofan",
            "speed_regime": "high_subsonic_transonic",
        },
        "baseline": {"snapshot_ref": "snap_1", "snapshot_sha256": "a" * 64, "decision_note": "x" * 350},
        "mission": {"segments": [{"name": f"seg{i}", "detail": "d" * 200} for i in range(6)]},
        "constraint_envelope": {
            "status": "pass",
            "propulsion_type": "fuel",
            "cd0": 0.0134,
            "hover": {"hover_feasible": True, "hover_power_weight_w_n": 18.5},
            "wing_loading_pa": [1500.0 + i * 50.0 for i in range(12)],
            "required_thrust_weight": [0.22 + i * 0.01 for i in range(12)],
            "feasible": [True] * 10 + [False, False],
            "curves": [{"name": f"c{i}", "cl": [0.2] * 12} for i in range(10)],
            "assumptions": {"cl_max": 1.1, "notes": "k" * 800},
            "priors": [{"card_id": f"SC{i}", "text": "s" * 500} for i in range(2)],
            "fidelity": {"domain": "constraint_screening", "method": "Raymer", "assumptions": ["a" * 300] * 2},
        },
        "mission_closure": {
            "status": "pass",
            "propulsion_type": "fuel",
            "engine_type": "jet",
            "fuel_required_kg": 378.0,
            "fuel_available_after_reserve_kg": 510.0,
            "fuel_margin_kg": 132.0,
            "range_km": 1682.0,
            "combat_radius_km": 841.0,
            "segments": [{"segment": f"leg{i}", "fuel_kg": 80.0, "notes": "m" * 180} for i in range(6)],
            "cases": [{"name": f"case{i}", "detail": "c" * 300} for i in range(6)],
            "fidelity": {"domain": "mission_closure", "method": "Breguet", "assumptions": ["m" * 300] * 2},
        },
        "buildup": {
            "status": "verified",
            "mass": {"mass_kg": 2300.0, "cg": [3.05, 0.0, 0.03], "components": [{"id": f"c{i}", "mass": 100} for i in range(12)]},
            "stability": {"status": "verified", "neutral_point": 3.36, "static_margin_at_aft_cg": 0.252, "notes": "n" * 2400},
            "drag": {"total": 0.0152, "parasite": 0.0134, "induced": 0.0018, "notes": "d" * 1600},
            "spanwise_profile": [{"y": i * 0.3, "cl": 0.2} for i in range(20)],
            "fidelity": {"domain": "buildup", "method": "VSPAERO", "assumptions": ["a" * 300] * 3},
        },
        "loads_weight": {
            "status": "pass",
            "class2_weights": {
                "breakdown_kg": {"wing": 86.2, "fuselage": 52.0, "htail": 0.0, "vtail": 39.8, "empty_total": 684.0},
                "vspkit_mass_plan": [{"name": f"part{i}", "mass_kg": 50.0} for i in range(10)],
                "detail_table": {"note": "w" * 1500},
            },
            "vn_envelope": {
                "status": "pass",
                "speeds_m_s": {"v_s1": 55.0, "v_a": 120.0, "v_c": 255.0, "v_d": 300.0},
                "load_factors": {"n_limit_pos": 6.0, "n_limit_neg": -3.0},
                "maneuver_positive": [{"v": i * 15, "n": 1.0 + i * 0.3} for i in range(20)],
                "maneuver_negative": [{"v": i * 15, "n": -0.5 - i * 0.15} for i in range(16)],
            },
            "priors": [{"card_id": f"P{i}", "text": "p" * 600} for i in range(3)],
            "fidelity": {"domain": "loads_weight", "method": "Raymer", "assumptions": ["b" * 300] * 3},
        },
        "dynamics": {
            "status": "verified",
            "longitudinal": {"all_roots_stable": True, "matrix_A": [[0.1] * 4 for _ in range(4)], "notes": "l" * 1600},
            "lateral_directional": {"notes": "d" * 1600},
            "trim": {"status": "pass", "points": [{"v": 100 + i * 10, "delta_deg": -2.0} for i in range(15)]},
            "fidelity": {"domain": "dynamics", "method": "4DOF", "assumptions": ["c" * 300] * 3},
        },
        "performance": {
            "status": "verified",
            "field_performance": {"mode": "ctol", "takeoff_total_m": 620.0},
            "climb_ceiling": {"service_ceiling_m": 15200.0, "profile": [{"alt_m": i * 800, "roc": 15.0} for i in range(20)]},
            "flight_envelope": {"max_level_mach": 0.91, "points": [{"alt_m": i * 800, "v_max": 270.0} for i in range(20)]},
            "regime_analysis": {
                "transonic_korn": {"regime": "transonic_korn", "cruise_mach": 0.858, "m_dd": 0.888, "mach_margin_to_mdd": 0.03},
            },
            "fidelity": {"domain": "performance", "method": "ISA1976", "assumptions": ["d" * 300] * 3},
        },
        "closure_checklist": [{"domain": f"d{i}", "status": "pass", "detail": "ok" * 20} for i in range(8)],
    }

    # Action="screen" must enter Tier 6 and preserve its own constraint_envelope + mission_closure core fields
    # while condensing inactive buildup/dynamics/loads_weight.
    out_screen, trunc_screen = project_output(
        {"ok": True, "summary": "Project engineering ledger (screen)", "data": heavy_ledger},
        limit=MAX_TOOL_MESSAGE_BYTES,
    )
    assert trunc_screen is True and len(out_screen.encode("utf-8")) <= MAX_TOOL_MESSAGE_BYTES
    screen_data = json.loads(out_screen)["data"]
    assert screen_data["constraint_envelope"]["cd0"] == 0.0134
    assert screen_data["constraint_envelope"]["wing_loading_pa"][0] == 1500.0
    assert screen_data["mission_closure"]["combat_radius_km"] == 841.0
    assert "stability" not in screen_data["buildup"] and screen_data["buildup"]["static_margin_at_aft_cg"] == 0.252
    assert "longitudinal" not in screen_data["dynamics"] and screen_data["dynamics"]["longitudinal_stable"] is True

    # Action="performance", "loads_weight", "buildup", and "get" at Tier 6 must each preserve active details
    # and keep headline summaries (including regime_analysis, loads_weight breakdown, and mission_closure).
    for action in ("performance", "loads_weight", "buildup", "get"):
        out_str, truncated = project_output(
            {"ok": True, "summary": f"Project engineering ledger ({action})", "data": heavy_ledger},
            limit=MAX_TOOL_MESSAGE_BYTES,
        )
        assert truncated is True and len(out_str.encode("utf-8")) <= MAX_TOOL_MESSAGE_BYTES
        data = json.loads(out_str)["data"]
        assert data["performance"]["regime_analysis"]["transonic_korn"]["m_dd"] == 0.888
        lw = data["loads_weight"]
        breakdown = lw.get("breakdown_kg") or (lw.get("class2_weights") or {}).get("breakdown_kg")
        assert breakdown["htail"] == 0.0 and breakdown["vtail"] == 39.8
        assert data["constraint_envelope"]["cd0"] == 0.0134
        assert data["mission_closure"]["fuel_margin_kg"] == 132.0
        if action == "get":
            # Consistent condensation: buildup must also be condensed on action="get" at Tier 6.
            assert "stability" not in data["buildup"] and data["buildup"]["neutral_point"] == 3.36
        elif action == "buildup":
            assert data["buildup"]["stability"]["neutral_point"] == 3.36
            assert data["mission_closure"]["combat_radius_km"] == 841.0
