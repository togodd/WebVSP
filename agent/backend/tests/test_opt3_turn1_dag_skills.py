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



