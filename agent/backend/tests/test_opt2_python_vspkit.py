"""Focused Opt-2 regression tests: AST preflight, script_ref + edits, model_receipt/anomalies, vspkit & _SafeVspModule."""
from __future__ import annotations

import base64
import contextlib
import hashlib
import importlib.util
import sys
import time
import types
from pathlib import Path
from types import SimpleNamespace

import pytest

from app.agent3.design.common import ScopeError
from app.agent3.design.python_preflight import preflight_python_code
from app.agent3.design.python_tool import (
    PythonInput,
    ScriptEdit,
    _detect_anomalies,
    execute,
)
from app.agent3.tool_adapter import BreakerState, _tool_from_spec
from app.agent3.tools import ToolSpec
from app.compute.native_executor import NativeExecError
from app.domain.schemas import Artifact

REPO_ROOT = Path(__file__).resolve().parents[3]
VSPKIT_DIR = REPO_ROOT / "web/frontend/src/python/python"
NATIVE_WORKER_DIR = REPO_ROOT / "agent/native_worker"


def test_preflight_zero_false_positives_and_fast():
    valid_script = """
import openvsp as vsp, vspkit as vk

with vk.batch():
    radar = vk.add_pod("Pkg_Radar", length=0.55, diameter=0.45, position=(0.8, 0.0, 0.0))
    fuse = vk.add_loft_body("Fuselage", length=8.6, kind="FUSELAGE", sections=[
        {"x": 0.0, "shape": "point"},
        {"x": 4.0, "shape": "super_ellipse", "width": 1.4, "height": 0.9},
        {"x": 8.6, "shape": "ellipse", "width": 0.65, "height": 0.55},
    ])
    wing = vk.add_multi_wing("Wing", position=(3.2, 0.0, -0.05), sym="xz", panels=[
        {"span": 2.5, "root_chord": 2.4, "tip_chord": 0.8, "sweep_le_deg": 38, "dihedral_deg": 2, "airfoil": "64A008"},
    ])
    nozzle = vk.add_flow_duct("Nozzle", kind="STACK", length=0.9, position=(7.7, 0.0, 0.05), sections=[
        {"x": 0.0, "shape": "circle", "width": 0.62, "height": 0.62},
        {"x": 0.9, "shape": "circle", "width": 0.54, "height": 0.54},
    ], chevron={"number": 8, "amplitude": 0.05})
    vsp.SetParmVal(wing["geom_id"], "Sym_Planar_Flag", "Sym", vsp.SYM_XZ)
    vk.add_adv_link(
        "Link_WingX",
        {"L": vsp.GetParm(fuse["geom_id"], "Length", "Design")},
        {"Xw": vsp.GetParm(wing["geom_id"], "X_Rel_Location", "XForm")},
        "Xw = 0.37 * L;",
    )
    if hasattr(vsp, "HypotheticalFutureAPI"):
        vsp.HypotheticalFutureAPI()
"""
    # Warm up lru_cache once
    assert preflight_python_code("x = 1") == []
    t0 = time.perf_counter()
    issues = preflight_python_code(valid_script)
    dt_ms = (time.perf_counter() - t0) * 1000.0
    assert issues == []
    assert dt_ms < 50.0


def test_preflight_catches_syntax_error():
    issues = preflight_python_code("x = (1 + 2\ny = 3\n")
    assert len(issues) == 1
    assert issues[0]["kind"] == "SyntaxError"
    assert issues[0]["context_lines"]


def test_preflight_multi_error_single_pass():
    buggy = """
import openvsp as vsp, vspkit as vk
g = vk.add_nacelle_magic("N")
vsp.GetGeom(g)
p = vk.add_pod("P", bogus_kw=123)
vk.add_adv_link("L", {vsp.GetParm(p, "Length", "Design"): "len"}, {"x": vsp.GetParm(p, "X_Rel_Location", "XForm")}, "x=len;")
vk.add_fuselage("F", [(0.0, 1.0, 1.0)])
vk.add_wing_panels("W", [{"span": 2.0, "root_chord": 1.0, "tip_chord": 0.5, "sweep": 30, "dihedral": 3}])
vk.add_flow_duct("D", length=1.0, sections=[{"x": 0.0, "shape": "circle", "width": 0.5, "height": 0.5}], chevron={"count": 8, "peak": 0.1, "valley": -0.02})
vsp.SetParmVal(p, "Sym_Planar_Flag", "Sym", 1)
"""
    issues = preflight_python_code(buggy)
    kinds = {item["kind"] for item in issues}
    assert "UnknownVspkitSymbol" in kinds
    assert "UnknownOpenVspSymbol" in kinds
    assert "UnknownKeywordArgument" in kinds
    assert "ReversedAdvLinkDict" in kinds
    assert "InvalidStationElement" in kinds
    assert "InvalidDictKey" in kinds
    assert "SymXYTrap" in kinds
    # Verify targeted hints are present
    msgs = " ".join(f"{item['message']} {item.get('fix', '')}" for item in issues)
    assert "vsp.GetGeom does not exist" in msgs
    assert "sweep_le_deg" in msgs
    assert "amplitude" in msgs
    assert "SYM_XY" in msgs


class _InMemoryStore:
    def __init__(self):
        self.records: dict[str, Artifact] = {}
        self.blobs: dict[str, bytes] = {}

    def create(self, *, artifact_id, project_id, artifact_type, data, metadata, parent_artifact_id=None):
        sha = hashlib.sha256(data).hexdigest()
        self.blobs[sha] = data
        return Artifact(
            id=artifact_id,
            project_id=project_id,
            type=artifact_type,
            path=f"mem://{artifact_id}",
            content_hash=sha,
            size_bytes=len(data),
            metadata=metadata,
            parent_artifact_id=parent_artifact_id,
        )

    def read_bytes(self, content_hash: str) -> bytes:
        return self.blobs[content_hash]

    def save_artifact(self, artifact: Artifact) -> Artifact:
        self.records[artifact.id] = artifact
        return artifact

    def get_artifact(self, ref: str) -> Artifact | None:
        return self.records.get(ref)


class _FakeDesignTools:
    def __init__(self, tmp_path: Path, browser_fn):
        self.project_id = "proj_opt2"
        store = _InMemoryStore()
        self.state = SimpleNamespace(database=store, artifacts=store)
        self._browser_fn = browser_fn
        self.browser_calls: list[dict] = []
        raw_vsp3 = b"<Vsp_Geometry>base</Vsp_Geometry>"
        self.base = self.save(
            "design_base_vsp3",
            raw_vsp3,
            {"label": "blank", "model_ref": "blank", "identity": {"modelEpoch": 1, "sessionId": "s1"}},
        )

    def save(self, kind: str, data: bytes, meta: dict, parent: str | None = None) -> Artifact:
        ref = ("base_" if kind == "design_base_vsp3" else "") + hashlib.sha256(
            f"{kind}:{len(data)}:{time.time_ns()}:{len(self.browser_calls)}".encode()
        ).hexdigest()[:16]
        art = self.state.artifacts.create(
            artifact_id=ref,
            project_id=self.project_id,
            artifact_type=kind,
            data=data,
            metadata=meta,
            parent_artifact_id=parent,
        )
        return self.state.database.save_artifact(art)

    def project_snapshot(self, ref: str) -> Artifact:
        art = self.state.database.get_artifact(ref)
        assert art is not None
        return art

    def project_artifact(self, ref: str, kind: str) -> Artifact:
        art = self.state.database.get_artifact(ref)
        assert art is not None and art.type == kind
        return art

    def snapshot_label(self, item: Artifact) -> str:
        return str((item.metadata or {}).get("label") or item.id)

    def apply_binding(self, base: Artifact, mode: str) -> dict:
        return {"apply_mode": mode, "base_sha256": base.content_hash}

    def payload(self, item: Artifact) -> dict:
        return {"snapshot_sha256": item.content_hash}

    def _snapshot_bytes(self, receipt) -> bytes:
        assert receipt.snapshot_base64 is not None
        return base64.b64decode(receipt.snapshot_base64)

    def browser(self, api: str, args: dict, schema):
        self.browser_calls.append({"api": api, "args": args})
        raw = self._browser_fn(api, args)
        return schema.model_validate(raw)


def test_python_tool_preflight_then_script_ref_patch_and_anomalies(tmp_path: Path):
    out_bytes = b"<Vsp_Geometry>modified</Vsp_Geometry>"
    out_sha = hashlib.sha256(out_bytes).hexdigest()

    def fake_browser(api, args):
        return {
            "solver_launches": 0,
            "snapshot_sha256": out_sha,
            "snapshot_base64": base64.b64encode(out_bytes).decode("ascii"),
            "snapshot_size": len(out_bytes),
            "geometry_count": 3,
            "geometry_types": ["FUSELAGE", "WING", "POD"],
            "geometries": [
                {"id": "G_FUSE", "name": "Fuselage", "type": "FUSELAGE"},
                {"id": "G_WING", "name": "MainWing", "type": "WING"},
                {"id": "G_POD", "name": "FloatingPod", "type": "POD"},
            ],
            "stdout": "built ok\n",
            "value": "None",
            "model_summary": {
                "geometries": [
                    {
                        "id": "G_FUSE", "name": "Fuselage", "type": "FUSELAGE",
                        "copies": 1, "sym_planar": 0,
                        "bbox": {"min": [0.0, -0.5, -0.5], "max": [10.0, 0.5, 0.5]},
                    },
                    {
                        "id": "G_WING", "name": "MainWing", "type": "WING",
                        "copies": 2, "sym_planar": 1,
                        "bbox": {"min": [3.0, -4.0, -0.2], "max": [5.0, 4.0, 0.2]},
                    },
                    {
                        "id": "G_POD", "name": "FloatingPod", "type": "POD",
                        "copies": 1, "sym_planar": 0,
                        "bbox": {"min": [4.0, 3.0, 2.5], "max": [5.5, 3.4, 2.9]},
                    },
                ],
                "wings": [{"id": "G_WING", "name": "MainWing", "span": 8.0, "area": 12.0, "ar": 5.33, "mac": 1.5}],
                "control_groups": [],
                "adv_links": [{"id": "ADV1", "name": "Link_WingX"}],
            },
        }

    tools = _FakeDesignTools(tmp_path, fake_browser)

    # 1) Initial script fails static preflight -> zero browser/native calls, returns script_ref & python_executions=0
    with pytest.raises(ScopeError) as exc_info:
        execute(
            tools,
            PythonInput(
                snapshot_ref=tools.base.id,
                code="import vspkit as vk\nvk.add_wing_panels('W', [{'span': 4.0, 'root_chord': 2.0, 'tip_chord': 1.0, 'sweep': 30}])\n",
            ),
        )
    err = exc_info.value
    assert err.code == "PYTHON_PREFLIGHT_ERROR"
    assert err.details["python_executions"] == 0
    assert err.details["python_usage_verified"] is True
    assert len(tools.browser_calls) == 0
    script_ref = err.details["script_ref"]
    assert script_ref

    # 2) Bad edit substring fails cleanly with SCRIPT_PATCH_FAILED and zero budget cost
    with pytest.raises(ScopeError) as patch_exc:
        execute(
            tools,
            PythonInput(
                snapshot_ref=tools.base.id,
                script_ref=script_ref,
                edits=[ScriptEdit(old="nonexistent_token", new="x")],
            ),
        )
    assert patch_exc.value.code == "SCRIPT_PATCH_FAILED"
    assert patch_exc.value.details["python_executions"] == 0

    # 3) Incremental edit fixes the key without resending whole code -> executes once and returns model_receipt + anomalies
    res = execute(
        tools,
        PythonInput(
            snapshot_ref=tools.base.id,
            script_ref=script_ref,
            edits=[ScriptEdit(old="'sweep': 30", new="'sweep_le_deg': 30")],
        ),
    )
    assert res.ok is True
    assert len(tools.browser_calls) == 1
    assert "'sweep_le_deg': 30" in tools.browser_calls[0]["args"]["code"]
    assert res.data["script_ref"]
    assert res.data["model_receipt"]["part_count"] == 3
    assert res.data["model_receipt"]["adv_links"] == [{"id": "ADV1", "name": "Link_WingX"}]
    anomaly_kinds = {a["kind"] for a in res.data["anomalies"]}
    assert "SYM_XY_ON_WING" in anomaly_kinds
    assert "DETACHED_PART" in anomaly_kinds
    assert "OFF_CENTER_UNMIRRORED" in anomaly_kinds


def test_python_tool_runtime_error_preserves_script_ref_and_diagnostic(tmp_path: Path):
    def fail_browser(api, args):
        raise ScopeError(
            "PYTHON_EXEC_ERROR",
            "RuntimeError: boom",
            "Fix line 1.",
            diagnostic={"line": 1, "context_lines": ["> 1: raise RuntimeError('boom')"]},
        )

    tools = _FakeDesignTools(tmp_path, fail_browser)
    with pytest.raises(ScopeError) as exc_info:
        execute(tools, PythonInput(snapshot_ref=tools.base.id, code="x = 1\n"))
    err = exc_info.value
    assert err.code == "PYTHON_EXEC_ERROR"
    assert err.details.get("script_ref")
    assert err.details.get("diagnostic", {}).get("line") == 1
    assert "script_ref=" in err.next_action


@contextlib.contextmanager
def _stub_openvsp_env():
    agent_dir = str(REPO_ROOT / "agent")
    vspkit_dir = str(VSPKIT_DIR)
    for p in (agent_dir, vspkit_dir):
        if p not in sys.path:
            sys.path.insert(0, p)
    orig_openvsp = sys.modules.get("openvsp")
    if orig_openvsp is None:
        stub = types.ModuleType("openvsp")
        stub.Update = lambda: None
        sys.modules["openvsp"] = stub
    try:
        yield
    finally:
        if orig_openvsp is None:
            sys.modules.pop("openvsp", None)
        else:
            sys.modules["openvsp"] = orig_openvsp


def _load_ops_model(name: str):
    with _stub_openvsp_env():
        spec = importlib.util.spec_from_file_location(name, NATIVE_WORKER_DIR / "ops_model.py")
        assert spec and spec.loader
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        return mod


def test_safe_vsp_module_unwraps_pure_geom_dict_but_skips_multi_id_dicts():
    mod = _load_ops_model("test_ops_model")

    raw_vsp = types.ModuleType("fake_vsp")
    raw_vsp.SYM_XZ = 2

    def fake_set_name(gid: str, name: str):
        if not isinstance(gid, str):
            raise TypeError("in method 'SetGeomName', argument 1 of type 'std::string const &'")
        return (gid, name)

    def fake_del_vec(gids: list[str]):
        return list(gids)

    raw_vsp.SetGeomName = fake_set_name
    raw_vsp.DeleteGeomVec = fake_del_vec
    safe = mod._SafeVspModule(raw_vsp)

    # Pure geom dict unwraps cleanly
    assert safe.SetGeomName({"geom_id": "G1", "name": "Fuse"}, "NewName") == ("G1", "NewName")
    # Sequence of pure geom dicts unwraps cleanly
    assert safe.DeleteGeomVec([{"geom_id": "G1"}, {"geom_id": "G2"}]) == ["G1", "G2"]
    # Multi-ID dict (e.g. control surface return dict) is NOT silently collapsed to geom_id
    with pytest.raises(TypeError) as exc_info:
        safe.SetGeomName({"geom_id": "G1", "subsurface_id": "S1"}, "Bad")
    assert "subsurface_id" in str(exc_info.value)
    # Constants pass through unchanged
    assert safe.SYM_XZ == 2
    # Missing attribute suggests close match
    with pytest.raises(AttributeError) as attr_exc:
        _ = safe.SetGeomNam
    assert "SetGeomName" in str(attr_exc.value)


def test_vspkit_resolve_pose_and_strict_chevron_and_sym_guard():
    with _stub_openvsp_env():
        import vspkit_components as vc
        import vspkit_core as vcore

        assert vcore._resolve_pose(position=(1.0, 2.0, 3.0), rotation={"x": 5, "z": 10}) == (
            (1.0, 2.0, 3.0), (5.0, 0.0, 10.0),
        )
        with pytest.raises(ValueError, match="either position="):
            vcore._resolve_pose(x=1.0, position=(1.0, 2.0, 3.0))

        with pytest.raises(ValueError, match="peak"):
            vc._apply_chevron("G1", {"count": 8, "peak": 0.08, "valley": -0.02})


def test_tool_adapter_caches_script_ref_patch_runs():
    calls = []

    class _Reg:
        def get(self, name):
            return ToolSpec(
                name=name,
                description="py",
                family="design",
                effect="artifact",
                parameters={
                    "type": "object",
                    "properties": {"snapshot_ref": {"type": "string"}, "script_ref": {"type": "string"}, "edits": {"type": "array"}},
                },
            )

        def has_validator(self, name):
            return False

        def execute(self, call, thread_id):
            from app.agent3.models import ToolResult
            calls.append(call.arguments)
            return ToolResult(
                call_id=call.id,
                ok=True,
                summary="ok",
                data={"candidate_ref": "cand_1", "script_ref": "scr_2", "stdout": "hi"},
            )

    breaker = BreakerState()
    st = _tool_from_spec(
        ToolSpec(name="vsp_python", description="py", family="design", effect="artifact"),
        _Reg(),
        "t1",
        breaker=breaker,
        vision_enabled=False,
    )
    first_text, _ = st.func(snapshot_ref="base_1", script_ref="scr_1", edits=[{"old": "a", "new": "b"}])
    second_text, _ = st.func(snapshot_ref="base_1", script_ref="scr_1", edits=[{"old": "a", "new": "b"}])
    assert len(calls) == 1
    assert '"cache_hit":true' in second_text
    assert '"script_ref":"scr_2"' in second_text


def test_native_exec_error_preserves_diagnostic():
    err = NativeExecError("boom", code="PYTHON_EXEC_ERROR", diagnostic={"line": 7})
    assert err.diagnostic == {"line": 7}


def test_detect_anomalies_clean_model_returns_empty():
    summary = {
        "geometries": [
            {"id": "F", "name": "Fuse", "type": "FUSELAGE", "copies": 1, "sym_planar": 0, "bbox": {"min": [0, -0.5, -0.5], "max": [10, 0.5, 0.5]}},
            {"id": "W", "name": "Wing", "type": "WING", "copies": 2, "sym_planar": 2, "bbox": {"min": [3, -5.0, -0.2], "max": [5, 5.0, 0.2]}},
        ]
    }
    assert _detect_anomalies(summary, []) == []


def test_opt2_review_fixes_preflight_star_import_bool_pose_and_draft_preview():
    # 1) Non-function vspkit exports, SWIG extras, comprehension shadowing, import vsp
    ok_code = """
import vsp
import vspkit as vk
ac = vk.AirfoilCoordinates
vk.vsp.Update()
p = vsp.vec2d(0.0, 1.0)
names = [s.upper() for s in ["a", "b"]]
"""
    assert preflight_python_code(ok_code) == []
    assert preflight_python_code("vals = [vk.upper() for vk in ['a', 'b']]\n") == []
    assert preflight_python_code("for i, vk in enumerate(['a']):\n    vk.upper()\n") == []
    # Float 1.0 on Sym_Planar_Flag caught even with `import vsp`
    float_issues = preflight_python_code("import vsp\nvsp.SetParmVal('G1', 'Sym_Planar_Flag', 'Sym', 1.0)\n")
    assert any(item["kind"] == "SymXYTrap" for item in float_issues)

    # 2) _SafeVspModule supports `from openvsp import *`
    mod = _load_ops_model("test_ops_model_star")
    raw = types.ModuleType("openvsp_star")
    raw.SYM_XZ = 2
    raw.Ping = lambda: "pong"
    safe = mod._SafeVspModule(raw)
    assert "SYM_XZ" in safe.__all__ and "Ping" in safe.__all__
    ns: dict = {}
    orig = sys.modules.get("openvsp_star_test")
    sys.modules["openvsp_star_test"] = safe
    try:
        exec("from openvsp_star_test import *\nres = (SYM_XZ, Ping())\n", ns)
    finally:
        if orig is None:
            sys.modules.pop("openvsp_star_test", None)
        else:
            sys.modules["openvsp_star_test"] = orig
    assert ns["res"] == (2, "pong")

    # 3) _resolve_pose rejects bool
    with _stub_openvsp_env():
        import vspkit_core as vcore
        with pytest.raises(ValueError, match="not bool"):
            vcore._resolve_pose(x=True)
        with pytest.raises(ValueError, match="not bool"):
            vcore._resolve_pose(position=(True, 0, 0))

