"""Focused Opt-3 regression tests: Turn-1 schemas, 1-call DAG vsp_analyze, zero-ceremony tools, and Tier-0 SSOT."""
from __future__ import annotations

import base64
import hashlib
import json
from types import SimpleNamespace

import pytest
from langchain_core.messages import HumanMessage, ToolMessage

from app.agent3.agent_context import _latest_render_image_blocks
from app.agent3.design.analysis_options import AnalyzeInput
from app.agent3.design.analysis_tool import execute as run_analyze
from app.agent3.design.python_api import tier0_vspkit_card
from app.agent3.design.python_tool import PythonInput
from app.agent3.design.python_tool import execute as run_python
from app.agent3.design.render_tool import RenderInput
from app.agent3.ledger.repo import empty_ledger
from app.agent3.ledger.service import LedgerService
from app.agent3.model_tools import compact_schema, resolve_call
from app.agent3.models import ToolCall, ToolResult, ToolSpec
from app.agent3.tools import Registry, ToolError
from app.agent3.vision_tools import execute as run_vision
from app.domain.schemas import Artifact


def test_compact_schema_preserves_concise_descriptions_and_defaults():
    raw = {
        "type": "object",
        "title": "Demo",
        "properties": {
            "length_unit": {
                "type": "string",
                "default": "m",
                "description": "Short unit name.",
            },
            "verbose": {
                "type": "string",
                "description": "A" * 120,
            },
        },
    }
    compacted = compact_schema(raw, outline=True)
    assert "title" not in compacted
    assert compacted["properties"]["length_unit"]["default"] == "m"
    assert compacted["properties"]["length_unit"]["description"] == "Short unit name."
    assert len(compacted["properties"]["verbose"]["description"]) <= 80
    assert compacted["properties"]["verbose"]["description"].endswith("…")


def test_resolve_call_invalid_argument_inlines_did_you_mean_and_action_schema():
    reg = Registry()
    reg.register(
        ToolSpec(
            name="design_candidate_inspect",
            family="design",
            description="Inspect candidate",
            parameters={
                "type": "object",
                "properties": {
                    "candidate_ref": {"type": "string", "description": "Frozen candidate ID."},
                    "include": {"type": "array", "items": {"type": "string"}},
                },
                "required": ["candidate_ref"],
                "additionalProperties": False,
            },
            effect="read",
            approval="auto",
        ),
        lambda args: ToolResult(call_id="", ok=True, summary="ok", data={}),
    )
    reg.register(
        ToolSpec(
            name="model_inspect",
            family="design",
            description="Inspect live",
            parameters={"type": "object", "properties": {}, "additionalProperties": False},
            effect="read",
            approval="auto",
        ),
        lambda args: ToolResult(call_id="", ok=True, summary="ok", data={}),
    )

    # 1) action="model" with snapshot_ref maps cleanly to design_candidate_inspect
    resolved = resolve_call(reg, ToolCall(name="vsp_inspect", arguments={"action": "model", "snapshot_ref": "cand_1"}))
    assert resolved.name == "design_candidate_inspect"
    assert resolved.arguments["candidate_ref"] == "cand_1"

    # 2) Misspelled field triggers did_you_mean + inline action_schema
    with pytest.raises(ToolError) as exc_info:
        resolve_call(
            reg,
            ToolCall(name="vsp_inspect", arguments={"action": "candidate", "candidat_ref": "cand_1"}),
        )
    err = exc_info.value
    assert err.data["code"] == "INVALID_ARGUMENT"
    assert err.data["did_you_mean"]["candidat_ref"][0] == "candidate_ref"
    assert isinstance(err.data.get("action_schema"), dict)
    assert "candidate_ref" in err.data["action_schema"]["properties"]


def test_render_input_default_unit_and_flat_kwargs():
    minimal = RenderInput.model_validate({"snapshot_ref": "cand_1"})
    assert minimal.annotations.length_unit == "m"

    flat = RenderInput.model_validate({
        "snapshot_ref": "cand_1",
        "view_preset": "detail_4view",
        "style": "xray",
        "highlight_geoms": ["Packaging"],
    })
    assert flat.annotations.length_unit == "m"
    assert flat.annotations.view_preset == "detail_4view"
    assert flat.annotations.style == "xray"
    assert flat.annotations.highlight_geoms == ["Packaging"]

    with pytest.raises(ValueError, match="Conflicting render option"):
        RenderInput.model_validate({
            "snapshot_ref": "cand_1",
            "style": "xray",
            "annotations": {"length_unit": "m", "style": "shaded"},
        })


def test_analyze_declarative_flow_reference_and_one_call_dag():
    parsed = AnalyzeInput.model_validate({
        "snapshot_ref": "cand_1",
        "analyses": ["comp_mass", "parasite_drag", "vspaero_sweep", "vspaero_stability"],
        "flow": {"altitude_m": 6000, "mach": 0.72, "alpha_deg": [-2, 0, 2, 4, 6], "wake_iter": 24},
        "reference": {"sref": 20.0, "bref": 10.0, "cref": 2.1, "cg": "auto_from_mass", "oml_set": 4, "lifting_set": 5},
    })
    resolved = {opt.analysis: opt for opt in parsed.resolved()}
    assert resolved["comp_mass"].mass is not None
    assert resolved["comp_mass"].mass.mass_mode == "stored"
    assert resolved["comp_mass"].mass.geom_set == 4
    assert resolved["parasite_drag"].settings["Altitude"] == 6000.0
    assert resolved["parasite_drag"].settings["GeomSet"] == 4
    assert resolved["vspaero_sweep"].settings["Sref"] == 20.0
    assert resolved["vspaero_sweep"].settings["ThinGeomSet"] == 5
    assert resolved["vspaero_sweep"].settings["WakeNumIter"] == 24
    assert resolved["vspaero_sweep"].settings["ReCref"] > 1e6
    assert resolved["vspaero_stability"].conditions.alpha_points == 1

    # Exercise 1-call DAG execution: Phase 1 comp_mass CG [4.25, 0.0, 0.12] injected into Phase 2 VSPAERO!
    vsp_bytes = b"<Vsp_Geometry>dag</Vsp_Geometry>"
    vsp_sha = hashlib.sha256(vsp_bytes).hexdigest()
    store_records: dict[str, Artifact] = {}
    store_blobs: dict[str, bytes] = {}
    seen_calls: list[tuple[str, dict]] = []

    class _Store:
        def create(self, *, artifact_id, project_id, artifact_type, data, metadata, parent_artifact_id=None):
            sha = hashlib.sha256(data).hexdigest()
            store_blobs[sha] = data
            return Artifact(
                id=artifact_id, project_id=project_id, type=artifact_type, path=f"mem://{artifact_id}",
                content_hash=sha, size_bytes=len(data), metadata=metadata, parent_artifact_id=parent_artifact_id,
            )

        def save_artifact(self, art):
            store_records[art.id] = art
            return art

        def get_artifact(self, ref):
            return store_records.get(ref)

        def list_artifacts(self, project_id):
            return [a for a in store_records.values() if a.project_id == project_id]

        def read_bytes(self, sha):
            return store_blobs[sha]

    mem = _Store()
    cand = mem.save_artifact(mem.create(
        artifact_id="cand_dag", project_id="p1", artifact_type="design_candidate_vsp3",
        data=vsp_bytes, metadata={"label": "dag"},
    ))

    class _DagTools:
        project_id = "p1"
        state = SimpleNamespace(database=mem, artifacts=mem)

        def project_snapshot(self, ref):
            return cand

        def snapshot_label(self, item):
            return "dag"

        def payload(self, item):
            return {"snapshot_sha256": item.content_hash}

        def save(self, kind, data, meta, parent=None):
            aid = f"{kind}_{len(store_records)}"
            return mem.save_artifact(mem.create(
                artifact_id=aid, project_id="p1", artifact_type=kind, data=data, metadata=meta, parent_artifact_id=parent,
            ))

        def browser(self, api, req_args, schema):
            if api == "solver_build":
                return schema.model_validate({"solver_build": "a" * 64})
            opts = req_args["options"]
            an = opts["analysis"]
            seen_calls.append((an, opts))
            if an == "comp_mass":
                return schema.model_validate({
                    "solver_launches": 0, "snapshot_sha256": vsp_sha, "analysis": "comp_mass",
                    "native_analysis": "CompGeom", "effective_inputs": {}, "results": {}, "products": [], "warnings": [],
                    "data": {"length_unit": "m", "mass_properties": {"mass_kg": 1800.0, "cg": [4.25, 0.0, 0.12]}},
                })
            if an == "parasite_drag":
                return schema.model_validate({
                    "solver_launches": 0, "snapshot_sha256": vsp_sha, "analysis": "parasite_drag",
                    "native_analysis": "ParasiteDrag", "effective_inputs": {"LengthUnit": [2], "VelocityUnit": [1]},
                    "results": {"Total_CD_Total": [0.0185]}, "products": [], "warnings": [],
                    "data": {"freestream": {"vinf": 227.7, "mach": 0.72, "rho": 0.6601, "re_l": 9.8e6}},
                })
            s = opts.get("settings") or {}
            return schema.model_validate({
                "solver_launches": 1, "snapshot_sha256": vsp_sha, "analysis": an,
                "native_analysis": "VSPAEROSweep", "effective_inputs": s, "results": {}, "products": [], "warnings": [],
                "data": {
                    "effective_setup": {**s, "Sref": 20.0, "bref": 10.0, "cref": 2.1},
                    "reference": {"xcg": s.get("Xcg"), "ycg": s.get("Ycg"), "zcg": s.get("Zcg")},
                    "cases": [{"alpha_deg": 2.0, "cl": 0.35, "cd": 0.012, "cdi": 0.008, "cmy": -0.02, "log10_max_residual": -3.1}],
                    "rows": [{"alpha_deg": 2.0, "CL_alpha": 4.8, "CMy_alpha": -0.5, "X_np": 4.50, "SM": 0.119}],
                },
            })

    res = run_analyze(_DagTools(), parsed)
    assert res.ok is True
    assert res.data["dag_injected"]["cg"] == [4.25, 0.0, 0.12]
    vsp_calls = [opts for an, opts in seen_calls if an in {"vspaero_sweep", "vspaero_stability"}]
    assert len(vsp_calls) == 2
    for opts in vsp_calls:
        assert opts["settings"]["Xcg"] == 4.25
        assert opts["settings"]["Zcg"] == 0.12


def test_python_default_blank_inline_render_and_context_visibility(monkeypatch):
    import app.agent3.design.render_tool as render_mod

    out_bytes = b"<Vsp_Geometry>built</Vsp_Geometry>"
    out_sha = hashlib.sha256(out_bytes).hexdigest()
    records: dict[str, Artifact] = {}
    blobs: dict[str, bytes] = {}

    class _Mem:
        def create(self, *, artifact_id, project_id, artifact_type, data, metadata, parent_artifact_id=None):
            sha = hashlib.sha256(data).hexdigest()
            blobs[sha] = data
            return Artifact(
                id=artifact_id, project_id=project_id, type=artifact_type, path=f"mem://{artifact_id}",
                content_hash=sha, size_bytes=len(data), metadata=metadata, parent_artifact_id=parent_artifact_id,
            )

        def save_artifact(self, art):
            records[art.id] = art
            return art

        def get_artifact(self, ref):
            return records.get(ref)

        def read_bytes(self, sha):
            return blobs[sha]

    mem = _Mem()

    class _Tools:
        project_id = "p1"
        state = SimpleNamespace(database=mem, artifacts=mem)

        def save(self, kind, data, meta, parent=None):
            prefix = "base_" if kind == "design_base_vsp3" else ""
            aid = f"{prefix}{kind}_{len(records)}"
            return mem.save_artifact(mem.create(
                artifact_id=aid, project_id="p1", artifact_type=kind, data=data, metadata=meta, parent_artifact_id=parent,
            ))

        def new_base(self, _args):
            art = self.save("design_base_vsp3", b"<Vsp_Geometry>blank</Vsp_Geometry>", {"label": "blank", "identity": {}})
            return ToolResult(call_id="", ok=True, summary="blank", data={"base_ref": art.id})

        def project_snapshot(self, ref):
            return records[ref]

        def project_artifact(self, ref, kind):
            return records[ref]

        def snapshot_label(self, item):
            return "blank"

        def apply_binding(self, base, mode):
            return {"apply_mode": mode, "base_sha256": base.content_hash}

        def payload(self, item):
            return {"snapshot_sha256": item.content_hash}

        def _snapshot_bytes(self, receipt):
            return base64.b64decode(receipt.snapshot_base64)

        def browser(self, api, req_args, schema):
            return schema.model_validate({
                "solver_launches": 0, "snapshot_sha256": out_sha,
                "snapshot_base64": base64.b64encode(out_bytes).decode("ascii"), "snapshot_size": len(out_bytes),
                "geometry_count": 1, "geometry_types": ["WING"],
                "geometries": [{"id": "G1", "name": "Wing", "type": "WING"}],
                "stdout": "ok", "value": "None", "model_summary": {"geometries": []},
            })

    monkeypatch.setattr(
        render_mod,
        "execute",
        lambda tools, rargs: ToolResult(
            call_id="", ok=True, summary="Rendered inline detail_4view",
            data={
                "view_image": {"artifact_ref": "img_inline_1", "type": "engineering_views_png"},
                "model_identity": {"label": "Test", "snapshot_ref": rargs.snapshot_ref, "short_sha": out_sha[:8]},
                "geometry_audit": {"part_count": 1, "detached_parts": []},
            },
        ),
    )

    res = run_python(_Tools(), PythonInput(code="x = 1\n", render="detail_4view"))
    assert res.ok is True
    assert res.data["base_ref"].startswith("base_")
    assert res.data["view_image"]["artifact_ref"] == "img_inline_1"

    # Inline render on vsp_python ToolMessage must be surfaced by _latest_render_image_blocks!
    msgs = [
        HumanMessage(content="build"),
        ToolMessage(
            content=json.dumps({"ok": True, "data": res.data}),
            name="vsp_python",
            tool_call_id="tc1",
            artifact={"ok": True, "data": res.data},
        ),
    ]
    blocks = _latest_render_image_blocks(msgs, lambda desc: {"type": "image_url", "ref": desc["artifact_ref"]}, 2)
    assert any(b.get("ref") == "img_inline_1" for b in blocks if isinstance(b, dict))


def test_ledger_optional_version_and_buildup_snapshot_auto_match():
    class _MemRepo:
        def __init__(self):
            self.data = empty_ledger()

        def read(self, project_id):
            return json.loads(json.dumps(self.data))

        def change(self, project_id, edit, *, expected_version=None):
            if expected_version is not None and self.data["version"] != expected_version:
                raise ValueError("Ledger version conflict")
            edit(self.data)
            self.data["version"] += 1
            return self.read(project_id)

    snap_bytes = b"<Vsp_Geometry>s1</Vsp_Geometry>"
    snap_sha = hashlib.sha256(snap_bytes).hexdigest()
    mass_json = json.dumps({
        "analysis": "comp_mass", "snapshot_sha256": snap_sha,
        "data": {"length_unit": "m", "mass_properties": {"mass_kg": 120.0, "cg": [1.5, 0.0, 0.0]}},
    }).encode()
    mass_sha = hashlib.sha256(mass_json).hexdigest()

    snap_art = Artifact(
        id="cand_s1", project_id="p1", type="design_candidate_vsp3", path="mem://cand_s1",
        content_hash=snap_sha, size_bytes=len(snap_bytes), metadata={"label": "v1"},
    )
    mass_art = Artifact(
        id="ev_mass_1", project_id="p1", type="native_analysis_json", path="mem://ev_mass_1",
        content_hash=mass_sha, size_bytes=len(mass_json),
        metadata={"analysis": "comp_mass", "snapshot_sha256": snap_sha, "source_ref": "cand_s1"},
    )

    class _DB:
        def get_artifact(self, ref):
            return {"cand_s1": snap_art, "ev_mass_1": mass_art}.get(ref)

        def list_artifacts(self, project_id):
            return [snap_art, mass_art]

    class _ArtStore:
        def read_bytes(self, sha):
            return {snap_sha: snap_bytes, mass_sha: mass_json}[sha]

    svc = LedgerService(_MemRepo(), SimpleNamespace(database=_DB(), artifacts=_ArtStore()))

    # 1) Omitting version succeeds atomically
    r1 = svc.update("p1", {"vehicle_profile": {"aircraft_class": "uav", "propulsion_type": "electric"}})
    assert r1["version"] == 1
    # 2) Passing stale explicit version still fails safely
    with pytest.raises(ValueError, match="version"):
        svc.update("p1", {"version": 0, "vehicle_profile": {"aircraft_class": "ga", "propulsion_type": "fuel"}})
    # 3) buildup(snapshot_ref=...) without version or evidence auto-binds baseline & matches comp_mass!
    r2 = svc.buildup("p1", {"snapshot_ref": "cand_s1", "alpha_deg": 2.0})
    assert r2["baseline"]["snapshot_ref"] == "cand_s1"
    assert r2["buildup"]["sources"] == {"comp_mass": "ev_mass_1"}
    assert r2["buildup"]["mass"]["mass_kg"] == 120.0


def test_vision_accepts_structured_params_dict(monkeypatch):
    import app.agent3.vision_tools as vt

    captured = {}
    monkeypatch.setattr(vt.VisionTools, "extract", lambda self, payload: captured.setdefault("payload", payload))
    run_vision(SimpleNamespace(state=None, store=None), "p1", {"name": "reference_extract", "params": {"blueprint_ref": "active"}})
    assert captured["payload"] == {"blueprint_ref": "active"}


def test_tier0_vspkit_card_ssot_bounded():
    card = tier0_vspkit_card()
    assert card.startswith("<vspkit_core_api>")
    assert card.endswith("</vspkit_core_api>")
    assert "vk.add_loft_body(" in card
    assert "vk.add_multi_wing(" in card
    assert "SYM_XZ=2" in card
    assert "continuity>0" in card
    assert len(card.encode("utf-8")) < 6000


def test_static_lookup_dedup_loop_breaker_and_vspkit_autobundle():
    from app.agent3.design.python_preflight import preflight_python_code
    from app.agent3.tool_adapter import BreakerState, _tool_from_spec

    exec_calls: list[dict] = []

    class _Reg:
        def get(self, name):
            return ToolSpec(
                name=name,
                description="api",
                family="knowledge",
                effect="read",
                parameters={
                    "type": "object",
                    "properties": {"module": {"type": "string"}, "query": {"type": "string"}},
                    "required": ["module"],
                },
            )

        def has_validator(self, name):
            return False

        def execute(self, call, thread_id):
            exec_calls.append(dict(call.arguments))
            return ToolResult(
                call_id=call.id,
                ok=True,
                summary="Read the shipped browser Python API",
                data={"module": call.arguments["module"], "matches": [{"name": call.arguments.get("query", "")}], "total": 1},
            )

    reg = _Reg()
    facade_spec = ToolSpec(
        name="vsp_inspect",
        description="inspect",
        family="design",
        effect="read",
        parameters={
            "type": "object",
            "properties": {
                "action": {"type": "string"},
                "module": {"type": "string"},
                "query": {"type": "string"},
            },
            "required": ["action"],
        },
    )
    tool = _tool_from_spec(facade_spec, reg, "th_lookup", breaker=BreakerState())

    # 1st call runs normally
    _, a1 = tool.func(action="python_api", module="vspkit", query="add_loft_body")
    assert a1["ok"] is True
    assert len(exec_calls) == 1

    # 2nd identical call returns compact cache_hit stub without re-executing
    _, a2 = tool.func(action="python_api", module="vspkit", query="add_loft_body")
    assert a2["ok"] is True
    assert a2["data"]["cache_hit"] is True
    assert len(exec_calls) == 1

    # 3rd identical call hard-breaks repetition attractor with DUPLICATE_LOOKUP_LOOP
    _, a3 = tool.func(action="python_api", module="vspkit", query="add_loft_body")
    assert a3["ok"] is False
    assert a3["data"]["code"] == "DUPLICATE_LOOKUP_LOOP"
    assert len(exec_calls) == 1

    # 2nd and 3rd DISTINCT vspkit queries succeed, and 3rd auto-bundles all_vspkit_signatures
    _, b2 = tool.func(action="python_api", module="vspkit", query="add_flow_duct")
    assert b2["ok"] is True
    assert "all_vspkit_signatures" not in b2["data"]
    _, b3 = tool.func(action="python_api", module="vspkit", query="add_multi_wing")
    assert b3["ok"] is True
    assert "add_loft_body" in b3["data"]["all_vspkit_signatures"]
    assert len(b3["data"]["all_vspkit_signatures"]) >= 40

    # Preflight catches endpoint continuity>0 statically
    errs = preflight_python_code(
        "import vspkit as vk\n"
        "vk.add_loft_body('Fuse', length=8.0, sections=[\n"
        "  {'x': 0.0, 'shape': 'point'},\n"
        "  {'x': 4.0, 'shape': 'ellipse', 'width': 1.0, 'height': 1.0, 'skinning': {'continuity': 1}},\n"
        "  {'x': 8.0, 'shape': 'ellipse', 'width': 0.5, 'height': 0.4, 'skinning': {'continuity': 1}},\n"
        "])\n"
    )
    assert any(e["kind"] == "EndpointContinuityError" and "index 2" in e["message"] for e in errs)


def test_opt3_review_fixes_p0_and_p1():
    from app.agent3.design.common import ScopeError
    from app.agent3.tool_adapter import BreakerState, _tool_from_spec

    # 1) P0 #1: snapshot_ref="live" in headless raises BROWSER_UNAVAILABLE (not ImportError or NATIVE_WORKER_UNAVAILABLE)
    headless_tools = SimpleNamespace(
        registry=Registry(),
        runtime=SimpleNamespace(has_live_browser=lambda: False),
        project_id="p1",
    )
    with pytest.raises(ScopeError) as live_exc:
        run_python(headless_tools, PythonInput(snapshot_ref="live", code="x = 1\n"))
    assert live_exc.value.code == "BROWSER_UNAVAILABLE"

    # 2) P1 #3: tool_adapter cache hit preserves inline view_image and skips caching for snapshot_ref="live"
    calls = []

    class _Reg:
        def get(self, name):
            return ToolSpec(
                name=name, description="py", family="design", effect="artifact",
                parameters={
                    "type": "object",
                    "properties": {"snapshot_ref": {"type": "string"}, "code": {"type": "string"}, "render": {"type": "string"}},
                },
            )

        def has_validator(self, name):
            return False

        def execute(self, call, thread_id):
            calls.append(call.arguments)
            return ToolResult(
                call_id=call.id, ok=True, summary="ok",
                data={
                    "candidate_ref": f"cand_{len(calls)}",
                    "script_ref": "scr_1",
                    "view_image": {"artifact_ref": "img_cached_1", "type": "engineering_views_png"},
                    "model_identity": {"label": "M", "snapshot_ref": "cand_1", "short_sha": "12345678"},
                },
            )

    breaker = BreakerState()
    st = _tool_from_spec(
        ToolSpec(name="vsp_python", description="py", family="design", effect="artifact"),
        _Reg(), "t1", breaker=breaker, vision_enabled=True,
    )
    st.func(snapshot_ref="blank", code="x = 1", render="detail_4view")
    text2, art2 = st.func(snapshot_ref="blank", code="x = 1", render="detail_4view")
    assert len(calls) == 1
    assert art2["data"]["view_image"]["artifact_ref"] == "img_cached_1"
    # Mutable "live" must NOT hit cache
    st.func(snapshot_ref="live", code="x = 1")
    st.func(snapshot_ref="live", code="x = 1")
    assert len(calls) == 3

    # 3) P1 #4: read-only vsp_python (snapshot_unchanged=True) with inline view_image surfaces image
    ro_data = {
        "candidate_ref": "cand_ro", "snapshot_unchanged": True, "snapshot_sha256": "deadbeef" * 8,
        "view_image": {"artifact_ref": "img_ro_1", "type": "engineering_views_png"},
    }
    msgs = [
        HumanMessage(content="inspect"),
        ToolMessage(content=json.dumps({"ok": True, "data": ro_data}), name="vsp_python", tool_call_id="tc_ro", artifact={"ok": True, "data": ro_data}),
    ]
    blocks = _latest_render_image_blocks(msgs, lambda d: {"type": "image_url", "ref": d["artifact_ref"]}, 2)
    assert any(b.get("ref") == "img_ro_1" for b in blocks if isinstance(b, dict))

    # 4) P1 #5 & #6: non-uniform flow.alpha_deg rejected; lifting_set sets GeomSet=-1
    with pytest.raises(ValueError, match="uniformly spaced"):
        AnalyzeInput.model_validate({
            "snapshot_ref": "c1",
            "analyses": ["vspaero_sweep"],
            "flow": {"altitude_m": 0, "vinf_m_s": 50, "alpha_deg": [-2, 0, 5]},
        })
    an_ls = AnalyzeInput.model_validate({
        "snapshot_ref": "c1",
        "analyses": ["vspaero_sweep"],
        "flow": {"altitude_m": 0, "vinf_m_s": 50, "alpha_deg": [0, 2, 4]},
        "reference": {"sref": 10.0, "bref": 8.0, "cref": 1.25, "lifting_set": 5},
    })
    assert an_ls.resolved()[0].settings["GeomSet"] == -1
    assert an_ls.resolved()[0].settings["ThinGeomSet"] == 5

    # 5) P1 #8: vsp_inspect(action="model") handles candidate_ref=None & headless BROWSER_UNAVAILABLE
    reg = Registry()
    reg.register(
        ToolSpec(
            name="design_candidate_inspect", family="design", description="Inspect",
            parameters={"type": "object", "properties": {"candidate_ref": {"type": "string"}}, "required": ["candidate_ref"], "additionalProperties": False},
            effect="read", approval="auto",
        ),
        lambda args: ToolResult(call_id="", ok=True, summary="ok", data={}),
    )
    resolved = resolve_call(reg, ToolCall(name="vsp_inspect", arguments={"action": "model", "snapshot_ref": "cand_9", "candidate_ref": None}))
    assert resolved.name == "design_candidate_inspect" and resolved.arguments == {"candidate_ref": "cand_9"}
    with pytest.raises(ToolError) as headless_inspect_exc:
        resolve_call(reg, ToolCall(name="vsp_inspect", arguments={"action": "model"}))
    assert headless_inspect_exc.value.data["code"] == "BROWSER_UNAVAILABLE"

    # 6) Round-2 fixes: shared MachStart/vinf/geom_set with flow+parasite_drag normalizes cleanly;
    # stringified vsp_render flat kwargs coerce via list-typed schema; action="model" strips candidate_ref=None.
    an_mixed = AnalyzeInput.model_validate({
        "snapshot_ref": "c1",
        "analyses": ["parasite_drag", "vspaero_sweep"],
        "options": {"analysis": "vspaero_sweep", "settings": {"MachStart": 0.72, "vinf": 250.0, "geom_set": 4}},
        "flow": {"altitude_m": 6000},
    })
    res_mixed = {opt.analysis: opt for opt in an_mixed.resolved()}
    assert "MachStart" not in (res_mixed["parasite_drag"].settings or {})
    assert "GeomSet" not in (res_mixed["parasite_drag"].settings or {})
    assert res_mixed["parasite_drag"].settings["Vinf"] == 250.0

    reg.register(
        ToolSpec(
            name="vsp_render", family="design", description="Render",
            parameters=RenderInput.model_json_schema(),
            effect="artifact", approval="auto",
        ),
        lambda args: ToolResult(call_id="", ok=True, summary="ok", data={}),
        validator=RenderInput.model_validate,
    )
    resolved_render = resolve_call(
        reg,
        ToolCall(name="vsp_render", arguments={"snapshot_ref": "c1", "highlight_geoms": '["Packaging"]', "tile": "768"}),
    )
    assert resolved_render.arguments["highlight_geoms"] == ["Packaging"]
    assert resolved_render.arguments["tile"] == 768


def test_design_ledger_stage0_ergonomics_and_sliced_error_schema():
    from app.agent3.ledger.contracts import LedgerUpdate
    from app.agent3.ledger.spec_evaluator import evaluate_spec

    # 1) Stage-0 conceptual BWB update succeeds on call #1 without geometry_id, without Reynolds,
    #    with range_km/delta_altitude_m segments, L/D spec, and aerospace taxonomy synonyms!
    upd = LedgerUpdate.model_validate({
        "vehicle_profile": {
            "aircraft_class": "cargo_uav",
            "propulsion_type": "hybrid_electric",
            "cruise_mach": 0.20,
            "airframe_topology": "blended_wing_body",
            "vtol_mode": "ctol",
            "propulsion_architecture": "hybrid",
            "speed_regime": "subsonic",
        },
        "specs": [
            {"id": "req_span", "name": "Wingspan", "quantity": "wingspan", "upper": 12.0},
            {"id": "req_area", "name": "Wing area", "quantity": "area", "lower": 16.0, "upper": 26.0},
            {"id": "req_mtow", "name": "MTOW", "quantity": "mtow", "upper": 650.0},
            {"id": "req_sm", "name": "Static margin", "quantity": "static_margin", "unit": "1", "lower": 0.05},
            {"id": "req_ld", "name": "Cruise L/D", "quantity": "L/D", "lower": 18.0},
            {"id": "req_range", "name": "Cruise range", "quantity": "range", "lower": 1200.0},
        ],
        "mission": {
            "name": "BWB Cargo 1200km",
            "propulsion_type": "hybrid",
            "segments": [
                {"name": "Climb", "kind": "Climb", "altitude_m": 1500, "speed_m_s": 50, "climb_m_s": 5, "delta_altitude_m": 3000},
                {"name": "Cruise", "kind": "cruise", "altitude_m": 3000, "speed_m_s": 65, "range_km": 1200},
                {"name": "Loiter", "kind": "loiter", "altitude_m": 1500, "speed_m_s": 45, "duration_min": 30},
            ],
            "reserve_fraction": 0.15,
        },
        "load_cases": [
            {"name": "MTOW Cargo", "items": [{"mass_kg": 150.0, "position_m": [2.8, 0.0, 0.0]}]},
        ],
    })
    assert upd.vehicle_profile is not None
    assert upd.vehicle_profile.aircraft_class == "uav"
    assert upd.vehicle_profile.propulsion_type == "hybrid"
    assert upd.vehicle_profile.airframe_topology == "bwb"
    assert upd.vehicle_profile.vtol_mode == "none_ctol"
    assert upd.vehicle_profile.propulsion_architecture == "hybrid_parallel"
    assert upd.vehicle_profile.speed_regime == "low_subsonic"
    assert [s.quantity for s in upd.specs] == ["span", "area", "mass", "static_margin", "l_d", "range"]
    assert upd.specs[0].geometry_id is None and upd.specs[0].unit == "m"
    assert upd.specs[4].unit == "1"
    assert upd.mission.segments[0].duration_s == pytest.approx(600.0)
    assert upd.mission.segments[1].duration_s == pytest.approx(1200_000.0 / 65.0)
    assert upd.mission.segments[2].duration_s == pytest.approx(1800.0)

    # 2) Spec evaluation still enforces native evidence rigorously:
    #    - L/D evaluates CL / CD_total from verified buildup
    #    - Geometry spec without geometry_id can bind via buildup.reference.bref, or raises clear error if absent
    ledger_stub = {
        "baseline": {"snapshot_ref": "c1", "snapshot_sha256": "abc123", "length_unit": "m"},
        "buildup": {
            "status": "pass",
            "snapshot_sha256": "abc123",
            "condition": {"mach": 0.20, "reynolds": 4.2e6, "alpha_deg": 2.5, "beta_deg": 0.0},
            "reference": {"bref": 11.8, "sref": 20.5},
            "lift": 0.48,
            "drag": {"parasite": 0.014, "induced": 0.010, "total": 0.024},
            "sources": {"parasite_drag": "ev1", "vspaero_sweep": "ev2"},
        },
    }
    ld_res = evaluate_spec(None, None, None, ledger_stub, upd.specs[4].model_dump(mode="json"), None)
    assert ld_res["status"] == "pass" and ld_res["value"] == pytest.approx(20.0)
    span_res = evaluate_spec(None, None, None, ledger_stub, upd.specs[0].model_dump(mode="json"), None)
    assert span_res["status"] == "pass" and span_res["value"] == pytest.approx(11.8)
    with pytest.raises(ValueError, match="no geometry_id yet"):
        evaluate_spec(None, None, None, {"baseline": ledger_stub["baseline"]}, upd.specs[0].model_dump(mode="json"), None)

    # 3) Large action schema (LedgerUpdate ~5.3 KB) slices to failing nested $defs on INVALID_ARGUMENT
    #    instead of dropping action_schema to None!
    reg = Registry()
    reg.register(
        ToolSpec(
            name="ledger_update", family="ledger", description="Update ledger",
            parameters=LedgerUpdate.model_json_schema(),
            effect="artifact", approval="auto",
        ),
        lambda args: ToolResult(call_id="", ok=True, summary="ok", data={}),
        validator=LedgerUpdate.model_validate,
    )
    with pytest.raises(ToolError) as exc_info:
        resolve_call(
            reg,
            ToolCall(
                name="design_ledger",
                arguments={
                    "action": "update",
                    "vehicle_profile": {"speed_regime": "warp_factor_9"},
                    "mission": {"name": "Bad", "mtow_kg": 600, "segments": []},
                },
            ),
        )
    err = exc_info.value
    assert err.data["code"] == "INVALID_ARGUMENT"
    assert "mtow_kg" in str(err) and "load_cases" in str(err)
    inlined = err.data.get("action_schema")
    assert isinstance(inlined, dict), "action_schema must NEVER be dropped on large nested actions"
    raw_inlined = json.dumps(inlined)
    assert "low_subsonic" in raw_inlined and "high_subsonic_transonic" in raw_inlined
    assert "duration_s" in raw_inlined


def test_artifact_get_missing_json_path_returns_parent_keys_and_breaks_loops(tmp_path):
    from app.agent3.design.live_contracts import ArtifactGet
    from app.agent3.design.reports import ReportsTools
    from app.agent3.tool_adapter import BreakerState, _tool_from_spec

    stab_doc = {
        "solver_launches": 1,
        "analysis": "vspaero_stability",
        "data": {
            "stability": [
                {
                    "id": "EIDKCIM",
                    "fields": {
                        "Alpha_CD": [0.012],
                        "Alpha_CL": [0.137],
                        "Alpha_CMm": [-0.042],
                        "Base_CL": [0.45],
                        "Base_CMm": [-0.015],
                        "Beta_CMn": [0.008],
                    },
                }
            ]
        },
    }
    raw_bytes = json.dumps(stab_doc).encode("utf-8")
    raw_sha = hashlib.sha256(raw_bytes).hexdigest()
    art_file = tmp_path / raw_sha
    art_file.write_bytes(raw_bytes)
    art = Artifact(
        id="art_stab_1",
        project_id="p1",
        type="native_analysis_json",
        path=str(art_file),
        content_hash=raw_sha,
        size_bytes=len(raw_bytes),
        metadata={"analysis": "vspaero_stability"},
    )

    class _Reports(ReportsTools):
        def __init__(self):
            self.project_id = "p1"
            self.state = SimpleNamespace(
                database=SimpleNamespace(get_artifact=lambda ref: art if ref == "art_stab_1" else None),
                artifacts=SimpleNamespace(path_for=lambda sha: art_file),
            )

    rt = _Reports()
    res = rt.open_artifact(ArtifactGet(artifact_ref="art_stab_1", query="data.stability.0.fields.CM_Alpha"))
    assert res.ok is True
    assert res.data["query_available"] is False
    assert res.data["matched_path"] == "data.stability[0].fields"
    assert res.data["missing_segment"] == "CM_Alpha"
    assert "Alpha_CMm" in res.data["available_keys"]
    assert "Alpha_CMm" in res.data.get("did_you_mean", [])
    assert "Alpha_CMm" in res.data["content"] and "-0.042" in res.data["content"]

    # Tool adapter fast-breaks repeated missing artifact_get queries on the very next call,
    # and dedups + breaks repeated valid artifact_get calls on call #2/#3.
    exec_calls: list[str] = []
    reg = Registry()
    reg.register(
        ToolSpec(
            name="artifact_get",
            family="design",
            description="Read artifact",
            parameters=ArtifactGet.model_json_schema(),
            effect="read",
            approval="auto",
        ),
        lambda args: (exec_calls.append(str(args.get("query"))), rt.open_artifact(ArtifactGet.model_validate(args)))[1],
        validator=ArtifactGet.model_validate,
    )
    facade = ToolSpec(
        name="vsp_inspect",
        description="inspect",
        family="design",
        effect="read",
        parameters={
            "type": "object",
            "properties": {
                "action": {"type": "string"},
                "artifact_ref": {"type": "string"},
                "query": {"type": ["string", "null"]},
                "range": {"type": ["object", "null"]},
            },
            "required": ["action"],
        },
    )
    tool = _tool_from_spec(facade, reg, "th_art_loop", breaker=BreakerState())

    # Missing JSON path: 1st executes and returns parent keys/did_you_mean; 2nd is immediately DUPLICATE_LOOKUP_LOOP!
    _, m1 = tool.func(action="artifact", artifact_ref="art_stab_1", query="data.stability.0.fields.CM_Alpha")
    assert m1["ok"] is True and m1["data"]["query_available"] is False
    _, m2 = tool.func(action="artifact", artifact_ref="art_stab_1", query="data.stability.0.fields.CM_Alpha")
    assert m2["ok"] is False and m2["data"]["code"] == "DUPLICATE_LOOKUP_LOOP"
    assert exec_calls == ["data.stability.0.fields.CM_Alpha"]

    # Valid JSON path: 1st executes, 2nd cache_hit, 3rd DUPLICATE_LOOKUP_LOOP
    _, v1 = tool.func(action="artifact", artifact_ref="art_stab_1", query="data.stability.0.fields.Alpha_CMm")
    assert v1["ok"] is True and "-0.042" in v1["data"]["content"]
    _, v2 = tool.func(action="artifact", artifact_ref="art_stab_1", query="data.stability.0.fields.Alpha_CMm")
    assert v2["ok"] is True and v2["data"]["cache_hit"] is True
    _, v3 = tool.func(action="artifact", artifact_ref="art_stab_1", query="data.stability.0.fields.Alpha_CMm")
    assert v3["ok"] is False and v3["data"]["code"] == "DUPLICATE_LOOKUP_LOOP"
    assert exec_calls == ["data.stability.0.fields.CM_Alpha", "data.stability.0.fields.Alpha_CMm"]


def test_skill_load_graceful_section_fallback_and_reference_discovery():
    from app.agent3 import skill_parser

    body = (
        "# Aircraft concept design\n\n"
        "Use sizing and mission closure.\n\n"
        "## Fast Zero-to-One Closed-Loop Workflow\n\n"
        "Build, render, analyze, close.\n"
    )
    # Topic keyword not in headings or body falls back cleanly to full SKILL.md instead of hard-failing
    fb = skill_parser.model_sections(body, "BWB")
    assert fb["section_fallback"] is True
    assert fb["requested_section"] == "BWB"
    assert "Fast Zero-to-One Closed-Loop Workflow" in fb["body"]

    # Topic keyword present in a section body returns that section directly
    hit = skill_parser.model_sections(body, "closure")
    assert hit["section_match_mode"] == "body_keyword"
    assert "mission closure" in hit["body"]

    # Ambiguous substring matching multiple headings returns concatenated matches instead of erroring
    multi_body = "# Overview\nintro\n## Wing Modeling\nwing\n## Tail Modeling\ntail\n"
    multi = skill_parser.model_sections(multi_body, "Modeling")
    assert multi["section_match_mode"] == "heading_multi"
    assert "wing" in multi["body"] and "tail" in multi["body"]

    # Out-of-range integer section still errors clearly
    with pytest.raises(ValueError, match="分段编号"):
        skill_parser.model_sections(body, 99)


def test_design_ledger_wire_schema_exposes_spec_quantity_enum_and_numeric_error():
    from app.agent3.ledger.contracts import DesignSpec, LedgerUpdate
    from app.agent3.model_tools import DESCRIPTIONS, _wire_schema

    wire = _wire_schema("design_ledger", LedgerUpdate.model_json_schema())
    spec_items = wire["properties"]["specs"]["items"]
    qty_prop = spec_items["properties"]["quantity"]
    assert "mass" in qty_prop["enum"] and "span" in qty_prop["enum"] and "l_d" in qty_prop["enum"]
    assert "lower" in spec_items["properties"] and "upper" in spec_items["properties"]
    assert "NOT a number" in DESCRIPTIONS["design_ledger"]

    # Numeric quantity produces a crystal-clear actionable error
    with pytest.raises(Exception) as exc_info:
        DesignSpec.model_validate({"id": "REQ-01", "name": "MTOW", "quantity": 2400, "unit": "kg"})
    msg = str(exc_info.value)
    assert "NOT a number" in msg and "lower" in msg and "upper" in msg

    # Physical aliases normalize cleanly
    spec_mass = DesignSpec.model_validate({"id": "R1", "name": "MTOW", "quantity": "total_mass", "unit": "kg", "upper": 2400})
    assert spec_mass.quantity == "mass"
    spec_cg = DesignSpec.model_validate({"id": "R2", "name": "CG", "quantity": "x_cg", "unit": "m", "upper": 4.0})
    assert spec_cg.quantity == "xcg"


def test_duplicate_tool_call_compaction_and_escalating_cooldown():
    from langchain_core.messages import AIMessage, HumanMessage, ToolMessage

    from app.agent3.task_middleware import (
        _compact_duplicate_tool_calls,
        _duplicate_loop_cooldowns,
    )

    big_code = "import vspkit as vk\n" + ("# line\n" * 60)
    assert len(big_code) > 300

    # Normal run with no duplicates: returned verbatim (zero KV-cache disruption)
    normal = [
        HumanMessage(content="Build eVTOL"),
        AIMessage(content="", tool_calls=[{"name": "vsp_python", "args": {"code": big_code}, "id": "c1", "type": "tool_call"}]),
        ToolMessage(
            content=json.dumps({"ok": True, "summary": "ok", "data": {"candidate_ref": "cand_1"}}),
            tool_call_id="c1",
            name="vsp_python",
        ),
    ]
    assert _compact_duplicate_tool_calls(normal) is normal
    assert _duplicate_loop_cooldowns(normal) == {}

    # Repeat #1 (cache_hit) + Repeat #2 (DUPLICATE_CALL_LOOP):
    # - Original c1 stays verbatim; c2 & c3 have oversized args compacted
    # - 1st DUPLICATE_CALL_LOOP triggers immediate 1-turn pause on vsp_python
    msgs = [
        *normal,
        AIMessage(
            content="",
            tool_calls=[{"name": "vsp_python", "args": {"code": big_code}, "id": "c2", "type": "tool_call"}],
            additional_kwargs={"tool_calls": [{"id": "c2"}]},
        ),
        ToolMessage(
            content=json.dumps({"ok": True, "summary": "reused", "data": {"reused": True, "cache_hit": True, "candidate_ref": "cand_1"}}),
            tool_call_id="c2",
            name="vsp_python",
        ),
        AIMessage(content="", tool_calls=[{"name": "vsp_python", "args": {"code": big_code}, "id": "c3", "type": "tool_call"}]),
        ToolMessage(
            content=json.dumps({"ok": False, "summary": "dup", "data": {"code": "DUPLICATE_CALL_LOOP", "candidate_ref": "cand_1"}}),
            tool_call_id="c3",
            name="vsp_python",
            status="error",
        ),
    ]
    compacted = _compact_duplicate_tool_calls(msgs)
    assert compacted[1].tool_calls[0]["args"]["code"] == big_code  # original preserved!
    assert compacted[3].tool_calls[0]["args"]["_omitted_duplicate_args"] is True
    assert compacted[3].tool_calls[0]["args"]["candidate_ref"] == "cand_1"
    assert "tool_calls" not in (compacted[3].additional_kwargs or {})
    assert compacted[5].tool_calls[0]["args"]["_omitted_duplicate_args"] is True

    cd1 = _duplicate_loop_cooldowns(msgs)
    assert cd1["vsp_python"]["dup_turns"] == 1
    assert cd1["vsp_python"]["remaining_turns"] == 1
    assert cd1["vsp_python"]["locked_for_turn"] is False

    # After 1 turn with another tool (vsp_analyze), 1-turn cooldown expires
    msgs.extend([
        AIMessage(content="", tool_calls=[{"name": "vsp_analyze", "args": {"snapshot_ref": "cand_1"}, "id": "c4", "type": "tool_call"}]),
        ToolMessage(content=json.dumps({"ok": True, "summary": "analyzed", "data": {}}), tool_call_id="c4", name="vsp_analyze"),
    ])
    assert _duplicate_loop_cooldowns(msgs) == {}

    # Sawtooth recurrence: model repeats identical vsp_python again -> escalating 3-turn cooldown!
    msgs.extend([
        AIMessage(content="", tool_calls=[{"name": "vsp_python", "args": {"code": big_code}, "id": "c5", "type": "tool_call"}]),
        ToolMessage(
            content=json.dumps({"ok": False, "summary": "dup", "data": {"code": "DUPLICATE_CALL_LOOP", "candidate_ref": "cand_1"}}),
            tool_call_id="c5",
            name="vsp_python",
            status="error",
        ),
    ])
    cd2 = _duplicate_loop_cooldowns(msgs)
    assert cd2["vsp_python"]["dup_turns"] == 2
    assert cd2["vsp_python"]["remaining_turns"] == 3

    # After 1 more other-tool turn, STILL paused (remaining=2) — no more 1-turn amnesia sawtooth!
    msgs.extend([
        AIMessage(content="", tool_calls=[{"name": "vsp_render", "args": {"snapshot_ref": "cand_1"}, "id": "c6", "type": "tool_call"}]),
        ToolMessage(content=json.dumps({"ok": True, "summary": "rendered", "data": {}}), tool_call_id="c6", name="vsp_render"),
    ])
    assert _duplicate_loop_cooldowns(msgs)["vsp_python"]["remaining_turns"] == 2

    # Fresh non-cached success of vsp_python resets the cooldown cleanly
    msgs.extend([
        AIMessage(content="", tool_calls=[{"name": "vsp_python", "args": {"code": "new_code()"}, "id": "c7", "type": "tool_call"}]),
        ToolMessage(content=json.dumps({"ok": True, "summary": "new", "data": {"candidate_ref": "cand_2"}}), tool_call_id="c7", name="vsp_python"),
    ])
    assert _duplicate_loop_cooldowns(msgs) == {}

    # DUPLICATE_LOOKUP_LOOP allows 1 immediate retry with fixed query, then pauses 2 turns on recurrence
    lookup_msgs = [
        HumanMessage(content="Inspect"),
        AIMessage(content="", tool_calls=[{"name": "vsp_inspect", "args": {"action": "artifact", "query": "bad"}, "id": "l1", "type": "tool_call"}]),
        ToolMessage(content=json.dumps({"ok": False, "data": {"code": "DUPLICATE_LOOKUP_LOOP"}}), tool_call_id="l1", name="vsp_inspect", status="error"),
    ]
    assert _duplicate_loop_cooldowns(lookup_msgs) == {}
    lookup_msgs.extend([
        AIMessage(content="", tool_calls=[{"name": "vsp_inspect", "args": {"action": "artifact", "query": "bad"}, "id": "l2", "type": "tool_call"}]),
        ToolMessage(content=json.dumps({"ok": False, "data": {"code": "DUPLICATE_LOOKUP_LOOP"}}), tool_call_id="l2", name="vsp_inspect", status="error"),
    ])
    assert _duplicate_loop_cooldowns(lookup_msgs)["vsp_inspect"]["remaining_turns"] == 2


def test_self_chaining_vsp_python_and_inspect_geometry_routing_and_mass_set():
    from langchain_core.messages import AIMessage, HumanMessage, ToolMessage

    from app.agent3.design.analysis_options import AnalyzeInput
    from app.agent3.design.python_preflight import preflight_python_code
    from app.agent3.model_tools import resolve_call
    from app.agent3.models import ToolCall, ToolResult, ToolSpec
    from app.agent3.task_middleware import _prepare_messages_for_summary
    from app.agent3.tool_adapter import BreakerState, _tool_from_spec
    from app.agent3.tools import Registry

    # 1) Self-chaining vsp_python (v13->v14->...->v21): running identical script on its own output is immediately blocked
    reg = Registry()
    runs = 0

    def py_handler(_args):
        nonlocal runs
        runs += 1
        return ToolResult(call_id="", ok=True, summary="ran", data={"candidate_ref": f"cand_{runs}"})

    py_spec = ToolSpec(
        name="vsp_python",
        family="design",
        effect="execute",
        approval="auto",
        description="py",
        parameters={"type": "object", "properties": {"snapshot_ref": {"type": "string"}, "code": {"type": "string"}}},
    )
    reg.register(py_spec, py_handler)
    py_tool = _tool_from_spec(py_spec, reg, "th_self_chain", breaker=BreakerState())

    _, r1 = py_tool.func(snapshot_ref="base_0", code="vsp.Update()\nprint('x')")
    assert r1["ok"] is True and r1["data"]["candidate_ref"] == "cand_1"
    # Passing cand_1 (its own output!) back into the exact same script must immediately hit DUPLICATE_CALL_LOOP
    _, r2 = py_tool.func(snapshot_ref="cand_1", code="vsp.Update()\nprint('x')")
    assert r2["ok"] is False and r2["data"]["code"] == "DUPLICATE_CALL_LOOP"
    assert r2["data"]["self_chained"] is True
    assert runs == 1

    # 2) vsp_inspect(action="geometry", snapshot_ref=... | model_ref=<frozen>, include=["drivers"]) routes cleanly to candidate
    cand_spec = ToolSpec(
        name="design_candidate_inspect",
        family="design",
        effect="read",
        approval="auto",
        description="cand",
        parameters={
            "type": "object",
            "properties": {
                "candidate_ref": {"type": "string"},
                "geometry_id": {"type": "string"},
                "include": {"type": "array", "items": {"type": "string"}},
                "parameter_query": {"type": "string"},
            },
            "required": ["candidate_ref"],
        },
    )
    reg.register(cand_spec, lambda _a: ToolResult(call_id="", ok=True))
    res_snap = resolve_call(
        reg,
        ToolCall(
            name="vsp_inspect",
            arguments={"action": "geometry", "geometry_id": "G1", "snapshot_ref": "cand_abc", "include": ["drivers"]},
        ),
    )
    assert res_snap.name == "design_candidate_inspect"
    assert res_snap.arguments["candidate_ref"] == "cand_abc"
    assert res_snap.arguments["include"] == ["geometries"]

    res_mref = resolve_call(
        reg,
        ToolCall(
            name="vsp_inspect",
            arguments={"action": "geometry", "geometry_id": "G1", "model_ref": "cand_xyz", "include": ["parameters"], "parameter_query": "CG"},
        ),
    )
    assert res_mref.name == "design_candidate_inspect"
    assert res_mref.arguments["candidate_ref"] == "cand_xyz"

    # 3) add_loft_body accepts super_ellipse shorthand `n` / `m` in preflight
    pf_errors = preflight_python_code(
        'import vspkit as vk\n'
        'vk.add_loft_body("F", length=5.0, sections=['
        '{"x": 0.0, "width": 0.1, "height": 0.1, "shape": "ellipse"},'
        '{"x": 2.5, "width": 1.2, "height": 1.1, "shape": "super_ellipse", "n": 2.6},'
        '{"x": 5.0, "width": 0.1, "height": 0.1, "shape": "ellipse"}])\n'
    )
    assert pf_errors == [], pf_errors

    # 4) ReferenceSpec.mass_set separates MassProp set from External_OML set cleanly
    ai = AnalyzeInput.model_validate({
        "snapshot_ref": "cand_1",
        "analyses": ["comp_mass", "parasite_drag"],
        "flow": {"altitude_m": 1000.0, "vinf_m_s": 65.0},
        "reference": {"sref": 16.2, "bref": 13.5, "cref": 1.55, "oml_set": 3, "mass_set": 0},
    })
    resolved = {opt.analysis: opt for opt in ai.resolved()}
    assert resolved["comp_mass"].mass.geom_set == 3
    assert resolved["comp_mass"].mass.mass_set == 0

    # 5) _prepare_messages_for_summary bounds oversized stale tool payloads & code args
    huge_tool = "x" * 6000
    huge_code = "y = 1\n" * 600
    prepped = _prepare_messages_for_summary([
        HumanMessage(content="Build"),
        AIMessage(content="", tool_calls=[{"name": "vsp_python", "args": {"code": huge_code}, "id": "c1", "type": "tool_call"}]),
        ToolMessage(content=huge_tool, tool_call_id="c1", name="vsp_python"),
    ])
    assert len(prepped[1].tool_calls[0]["args"]["code"]) < 1600
    assert len(prepped[2].content) < 2600


def test_component_library_and_thread_isolation_contracts(tmp_path):
    from app.agent3.agent_context import working_set_brief
    from app.agent3.design.python_api import tier0_vspkit_card
    from app.agent3.design.python_preflight import preflight_python_code
    from app.store.sqlite_store import Database

    # 1) Tier-0 card stays < 6000 B and includes all 4 composable aerospace component helpers
    card = tier0_vspkit_card()
    assert len(card.encode("utf-8")) < 6000
    for sym in ("vk.add_tail_assembly(", "vk.add_prop_unit(", "vk.add_packaging_bay(", "vk.finalize_aircraft("):
        assert sym in card

    # 2) All 6 new zero-false-positive AST preflight rules
    bad_scripts = {
        "PropPointMassTrap": (
            "import vspkit as vk\n"
            "p = vk.add_prop('P', diameter=1.0)\n"
            "vk.set_mass_props(p, mass_kg=5.0)\n"
        ),
        "ThickBodyInThinSet": (
            "import vspkit as vk\n"
            "f = vk.add_fuselage('F', 5.0, 0.8, 0.8)\n"
            "w = vk.add_wing('W', 6.0, 4.0)\n"
            "vk.finalize_aircraft(lifting_geoms=[f['geom_id'], w['geom_id']])\n"
        ),
        "MassPropSideEffectTrap": (
            "import openvsp as vsp\n"
            "vsp.ExecAnalysis('MassProp')\n"
        ),
        "DuplicateVarPresetGroup": (
            "import vspkit as vk\n"
            "vk.add_var_preset('FlightMode', {'Cruise': {'P1': 0.0}})\n"
            "vk.add_var_preset('FlightMode', {'Hover': {'P2': 90.0}})\n"
        ),
        "UseModeSetConflict": (
            "import vspkit as vk\n"
            "vk.configure_vspaero(mode='vlm', UseMode=1, ThinGeomSet=4)\n"
        ),
        "UnitSystemMismatch": (
            "import openvsp as vsp\n"
            "cid = vsp.FindContainer('ParasiteDragSettings', 0)\n"
            "vsp.SetParmVal(cid, 'LengthUnit', 'ParasiteDrag', vsp.LEN_M)\n"
            "vsp.SetParmVal(cid, 'AltLengthUnit', 'ParasiteDrag', 0)\n"
        ),
    }
    for expected_kind, code in bad_scripts.items():
        errs = preflight_python_code(code)
        assert any(e["kind"] == expected_kind for e in errs), (expected_kind, errs)

    # Clean composable component script + flow-sensitive reassignment + if/else preset + non-thin set names pass with zero errors
    clean_errs = preflight_python_code(
        "import vspkit as vk\n"
        "with vk.batch():\n"
        "    f = vk.add_fuselage('F', 7.6, width=1.65, height=1.55, preset='evtol_cabin')\n"
        "    w = vk.add_wing('W', 13.5, 16.2, x=2.8, z=0.65)\n"
        "    t = vk.add_tail_assembly('v_tail', x=6.5, h_span=4.2, h_area=3.2, mass_kg=70.0)\n"
        "    p = vk.add_prop_unit('Tilt', 2.4, x=2.6, y=2.2, z=0.6, kind='tilt_rotor', sym='xz', mass_kg=160.0)\n"
        "    b = vk.add_packaging_bay('Batt', 2.0, 1.0, 0.35, x=2.6, z=-0.2, parent=f['geom_id'], mass_kg=600.0)\n"
        "    vk.geometry_set('Everything', members=[f['geom_id'], w['geom_id']])\n"
        "    vk.geometry_set('LiftingBody_OML', members=[f['geom_id']])\n"
        "    g = vk.add_fuselage('Tmp', 3.0, 0.5, 0.5)\n"
        "    g = vk.add_wing('TmpW', 4.0, 2.0)\n"
        "    vk.geometry_set('Lifting', members=[g['geom_id']])\n"
        "    if True:\n"
        "        vk.add_var_preset('FlightMode', {'Cruise': {'P1': 0.0}})\n"
        "    else:\n"
        "        vk.add_var_preset('FlightMode', {'Hover': {'P1': 90.0}})\n"
        "vk.finalize_aircraft(oml_geoms=[f['geom_id'], w['geom_id'], *t['geom_ids'], *p['geom_ids']], "
        "lifting_geoms=[w['geom_id'], *t['geom_ids']], packaging_geoms=[b['geom_id']], ref_wing=w['geom_id'], length_unit='m')\n"
    )
    assert clean_errs == [], clean_errs

    # Keyword arg & sub-0.5 kg float PointMass traps are caught too
    kw_errs = preflight_python_code(
        "import openvsp as vsp, vspkit as vk\n"
        "p = vk.add_prop('P', diameter=1.0)\n"
        "f = vk.add_fuselage('F', 5.0, 0.8, 0.8)\n"
        "vk.set_mass_props(geom_id=p, mass_kg=5.0)\n"
        "vsp.SetParmVal(p, 'PointMass', 'Mass_Props', 0.3)\n"
        "vk.geometry_set('Lifting', members=[f['geom_id']])\n"
    )
    kinds = [e["kind"] for e in kw_errs]
    assert kinds.count("PropPointMassTrap") == 2 and "ThickBodyInThinSet" in kinds, kw_errs

    # Metric summary extractor handles real native worker parasite_drag & vspaero_stability schemas
    from app.agent3.design.analysis_tool import _extract_metric_summary

    pd_ms = _extract_metric_summary("parasite_drag", {
        "data": None,
        "results": {
            "objects": [{
                "id": "R1",
                "name": "Parasite_Drag",
                "fields": [{"name": "Total_CD_Total", "type": "double", "index": 0, "value": [0.0245]}],
            }]
        },
    })
    assert pd_ms == {"cd0": 0.0245}
    st_ms = _extract_metric_summary("vspaero_stability", {
        "data": {"stability": [{"derivatives": {"static": {"SM": 0.142, "X_np": 3.85}}, "fields": {"SM": [0.142]}}]},
    })
    assert st_ms == {"sm": 0.142, "x_np": 3.85}

    # 3) Thread-scoped list_recent_artifacts prevents LIMIT starvation and isolates working_set_brief
    from app.domain.schemas import Artifact, Project

    db = Database(tmp_path / "agent.db")
    db.init()
    proj = db.save_project(Project(id="p_iso", name="Test Project"))
    cand_a = db.save_artifact(Artifact(
        id="art_a",
        project_id=proj.id,
        type="design_candidate_vsp3",
        path="a.vsp3",
        content_hash="sha_a" + "0" * 59,
        size_bytes=100,
        metadata={"label": "ThreadA Model", "thread_id": "th_a", "source": "isolated_python", "script_ref": "scr_a"},
    ))
    db.save_artifact(Artifact(
        id="scr_a",
        project_id=proj.id,
        type="python_script_draft",
        path="scr_a.py",
        content_hash="sha_sa" + "0" * 58,
        size_bytes=80,
        metadata={"thread_id": "th_a", "script_ref": "scr_a"},
    ))
    # Flood Thread B with 50 artifacts so an unfiltered LIMIT 40 would hide Thread A
    for i in range(50):
        db.save_artifact(Artifact(
            id=f"art_b_{i}",
            project_id=proj.id,
            type="design_candidate_vsp3",
            path=f"b{i}.vsp3",
            content_hash=f"sha_b{i:02d}" + "0" * 57,
            size_bytes=100,
            metadata={"label": f"ThreadB_{i}", "thread_id": "th_b", "source": "isolated_python"},
        ))
    # Cross-thread cached analysis for cand_a's exact sha (should join into Thread A working_set!)
    db.save_artifact(Artifact(
        id="art_an_a",
        project_id=proj.id,
        type="native_analysis_json",
        path="an.json",
        content_hash="sha_an" + "0" * 58,
        size_bytes=50,
        metadata={"analysis": "comp_mass", "snapshot_sha256": cand_a.content_hash, "thread_id": "th_b",
                  "metric_summary": {"mass_kg": 120.0}},
    ))
    rows_a = db.list_recent_artifacts(proj.id, limit=10, thread_id="th_a")
    assert {r.id for r in rows_a} == {cand_a.id, "scr_a"}
    ws_raw = working_set_brief(SimpleNamespace(database=db), proj.id, "th_a")
    assert ws_raw and "<working_set>" in ws_raw
    ws_a = json.loads(ws_raw.split("<working_set>", 1)[1].split("</working_set>", 1)[0])
    assert ws_a["latest_candidates"][0]["ref"] == cand_a.id
    assert len(ws_a["latest_candidates"]) == 1  # Thread B's 50 candidates are isolated!
    assert ws_a["latest_script_ref"] == "scr_a"
    assert "comp_mass" in ws_a["verified_evidence"]


def test_apply_script_edits_blocks_exponential_oom_and_duplicate_loops():
    from app.agent3.design.common import ScopeError
    from app.agent3.design.python_tool import ScriptEdit, _apply_script_edits

    line = '    "v_arm": 0.0,  # aft shift of V-tail root LE'
    base = f"PARAMS = {{\n{line}\n}}\n"
    # 16x self-duplicating replace_all bomb must fail instantaneously without allocating RAM
    bomb = [ScriptEdit(old=line, new=f"{line}\n{line}", replace_all=True) for _ in range(16)]
    with pytest.raises(ScopeError) as exc:
        _apply_script_edits(base, bomb, "scr_bomb")
    assert exc.value.code == "SCRIPT_PATCH_FAILED"

    # Pre-allocation projected-length guard blocks non-duplicate expansion past 64 KB
    big_base = "x = 1\n" * 1000
    huge_new = "y" * 200
    with pytest.raises(ScopeError) as exc2:
        _apply_script_edits(big_base, [ScriptEdit(old="x = 1", new=huge_new, replace_all=True)], "scr_big")
    assert exc2.value.code == "SCRIPT_PATCH_FAILED"
    assert "exceed" in str(exc2.value)

    # Legitimate single-anchor line append still works cleanly
    ok = _apply_script_edits(base, [ScriptEdit(old=line, new=f'{line}\n    "v_cant": 38.0,')], "scr_ok")
    assert '"v_cant": 38.0,' in ok


def test_batched_stability_picks_cruise_midpoint_and_supports_override():
    p1 = AnalyzeInput.model_validate({
        "snapshot_ref": "cand_1",
        "analyses": ["vspaero_sweep", "vspaero_stability"],
        "flow": {"altitude_m": 11000, "mach": 0.78, "alpha_deg": [0, 2, 4]},
        "reference": {"sref": 13.5, "bref": 9.2, "cref": 1.61},
    })
    r1 = {o.analysis: o for o in p1.resolved()}
    assert r1["vspaero_stability"].conditions.alpha_start_deg == 2.0
    assert r1["vspaero_stability"].conditions.alpha_points == 1

    p2 = AnalyzeInput.model_validate({
        "snapshot_ref": "cand_1",
        "analyses": ["vspaero_sweep", "vspaero_stability"],
        "flow": {"altitude_m": 11000, "mach": 0.78, "alpha_deg": [0, 2, 4], "stability_alpha_deg": 4.0},
        "reference": {"sref": 13.5, "bref": 9.2, "cref": 1.61},
    })
    r2 = {o.analysis: o for o in p2.resolved()}
    assert r2["vspaero_stability"].conditions.alpha_start_deg == 4.0









