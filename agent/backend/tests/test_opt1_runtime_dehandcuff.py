"""Focused Opt-1 regression tests for runtime de-handcuffing, skill full-body load, and headless workspace."""
from __future__ import annotations

import hashlib
import io
import json
import zipfile
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage

from app.agent3 import skill_parser
from app.agent3.agent_context import working_set_brief
from app.agent3.design.common import ScopeError
from app.agent3.design.python_api import inspect_python_api
from app.agent3.model_tools import model_specs
from app.agent3.models import ToolCall, ToolResult, ToolSpec
from app.agent3.task_middleware import _trailing_blocked_tool_streak
from app.agent3.tool_adapter import BreakerState, _tool_from_spec
from app.agent3.tool_output import MAX_DOC_TOOL_MESSAGE_BYTES, project_output
from app.agent3.tools import Registry, ToolError
from app.agent3.tools_impl import build_registry
from app.agent3.vision_gate import require_visual_ready
from app.agent3.workspace_tools import register_workspace_tools
from app.api.main import create_app
from app.config import Settings


def test_turn_based_blocked_streak_does_not_kill_single_parallel_batch() -> None:
    # 1 turn with 4 parallel blocked ToolMessages == streak 1 (not 4!).
    msgs = [
        HumanMessage(content="build aircraft"),
        AIMessage(content="", tool_calls=[{"id": f"c{i}", "name": "vsp_inspect", "args": {}} for i in range(4)]),
        *[
            ToolMessage(content='{"ok":false,"data":{"code":"REPEATED_FAILURE_BLOCKED"}}', tool_call_id=f"c{i}", name="vsp_inspect")
            for i in range(4)
        ],
    ]
    assert _trailing_blocked_tool_streak(msgs) == 1

    # 4 consecutive all-blocked turns == streak 4 -> triggers terminal stop.
    four_turns: list = [HumanMessage(content="build aircraft")]
    for t in range(4):
        four_turns.append(AIMessage(content="", tool_calls=[{"id": f"t{t}", "name": "vsp_python", "args": {}}]))
        four_turns.append(
            ToolMessage(content='{"ok":false,"data":{"code":"REPEATED_FAILURE_BLOCKED"}}', tool_call_id=f"t{t}", name="vsp_python")
        )
    assert _trailing_blocked_tool_streak(four_turns) == 4

    # Successful ToolMessage merely quoting "TASK_BUDGET" must NOT be miscounted as blocked!
    ok_mention = [
        HumanMessage(content="inspect"),
        AIMessage(content="", tool_calls=[{"id": "c_ok", "name": "workspace", "args": {}}]),
        ToolMessage(content='{"ok":true,"data":{"text":"TASK_BUDGET docs"}}', tool_call_id="c_ok", name="workspace"),
    ]
    assert _trailing_blocked_tool_streak(ok_mention) == 0


def test_tool_adapter_idempotent_cache_and_identical_failure_only() -> None:
    reg = Registry()
    py_calls = 0

    def py_handler(args: dict) -> ToolResult:
        nonlocal py_calls
        py_calls += 1
        if args.get("code") == "bad()":
            raise ToolError("boom", code="PYTHON_EXEC_ERROR")
        return ToolResult(call_id="", ok=True, summary="built", data={"candidate_ref": f"cand_{py_calls}", "stdout": "ok"})

    spec = ToolSpec(
        name="vsp_python",
        description="py",
        family="design",
        effect="artifact",
        parameters={"type": "object", "properties": {"snapshot_ref": {"type": "string"}, "code": {"type": "string"}}, "required": ["snapshot_ref", "code"]},
    )
    reg.register(spec, py_handler)
    breaker = BreakerState()
    tool = _tool_from_spec(spec, reg, "th_1", breaker=breaker)

    # Identical failing call allowed 3 times, blocked only on 4th; changing code resets immediately.
    for attempt in range(3):
        _, art = tool.func(snapshot_ref="base_1", code="bad()")
        assert art["ok"] is False
        assert (art["data"] or {}).get("code") != "REPEATED_FAILURE_BLOCKED", f"attempt {attempt}"
    _, art4 = tool.func(snapshot_ref="base_1", code="bad()")
    assert art4["ok"] is False
    assert art4["data"]["code"] == "REPEATED_FAILURE_BLOCKED"

    # Distinct code executes immediately (no permanent REPEATED_PYTHON_ERROR_BLOCKED deadlock!).
    _, ok1 = tool.func(snapshot_ref="base_1", code="good()")
    assert ok1["ok"] is True and ok1["data"]["candidate_ref"] == "cand_4"

    # 1st repeat of identical successful script returns ok=True cache_hit=True with 0 python charge;
    # 2nd+ repeat hard-breaks autoregressive repetition loops with DUPLICATE_CALL_LOOP.
    _, hit = tool.func(snapshot_ref="base_1", code="good()")
    assert hit["ok"] is True
    assert hit["data"]["cache_hit"] is True
    assert hit["data"]["python_executions"] == 0
    assert hit["data"]["candidate_ref"] == "cand_4"
    _, loop = tool.func(snapshot_ref="base_1", code="good()")
    assert loop["ok"] is False
    assert loop["data"]["code"] == "DUPLICATE_CALL_LOOP"
    assert loop["data"]["candidate_ref"] == "cand_4"
    assert py_calls == 4


def test_skill_load_and_references_have_no_artificial_16kb_or_12kb_cap() -> None:
    skills_dir = Path(__file__).resolve().parents[2] / "skills" / "openvsp-native-modeling"
    ref = skill_parser.load_reference(skills_dir, "detailed-oml-modeling.md")
    assert ref["bytes"] > 12_000
    assert "External_OML" in ref["body"]

    # Full SKILL.md AND large (>24 KB) skill bodies survive project_output intact under MAX_DOC_TOOL_MESSAGE_BYTES.
    skill_text = (skills_dir / "SKILL.md").read_text(encoding="utf-8")
    large_doc = skill_text + ("\n" + ("# Section\n" + "x" * 2000 + "\n") * 10)
    assert len(large_doc.encode("utf-8")) > 20_000
    rendered, truncated = project_output(
        {"ok": True, "summary": "Loaded", "data": {"body": large_doc}},
        limit=MAX_DOC_TOOL_MESSAGE_BYTES,
    )
    assert truncated is False
    assert json.loads(rendered)["data"]["body"] == large_doc

    # python_api exposes all vspkit helpers (previously truncated at 32 of 54) and survives project_output intact!
    from app.agent3.tool_output import is_document_response

    api_res = inspect_python_api({"module": "vspkit", "query": ""})
    assert api_res["total"] > 32
    assert len(api_res["matches"]) == api_res["total"]
    assert is_document_response("python_api", {}) is True
    assert is_document_response("vsp_inspect", {"action": "python_api"}) is True
    api_rendered, api_trunc = project_output(
        {"ok": True, "summary": "Read API", "data": api_res},
        limit=MAX_DOC_TOOL_MESSAGE_BYTES,
    )
    assert api_trunc is False
    assert len(json.loads(api_rendered)["data"]["matches"]) == api_res["total"]


def test_headless_registry_omits_live_tools_and_saves_to_server_workspace_and_bundle(tmp_path) -> None:
    app = create_app(Settings(home=tmp_path))
    with TestClient(app) as client:
        pid = client.post("/api/projects", json={"name": "Headless Test", "unit_system": "si"}).json()["id"]
        state = app.state.agent

        # Seed a frozen candidate artifact
        vsp3_bytes = b"<Vsp_Geometry><Headless/></Vsp_Geometry>"
        vsp3_sha = hashlib.sha256(vsp3_bytes).hexdigest()
        cand = state.artifacts.create(
            artifact_id="cand_headless_1",
            project_id=pid,
            artifact_type="design_candidate_vsp3",
            data=vsp3_bytes,
            metadata={
                "label": "Headless CCA",
                "geometry_count": 2,
                "geometries": [{"id": "G_FUSE", "name": "Fuselage", "type": "FUSELAGE"}],
            },
        )
        state.database.save_artifact(cand)

        # Build headless registry (has_isolated_engine=True, has_live_browser=False)
        fake_runtime = SimpleNamespace(
            state=state,
            store=state.a3store,
            has_isolated_engine=lambda: True,
            has_live_browser=lambda: False,
            browser_call=lambda *_a, **_kw: (_ for _ in ()).throw(AssertionError("browser_call must not run in headless mode")),
        )
        registry = build_registry(fake_runtime, pid)
        specs = {s.name: s for s in model_specs(registry)}
        assert "live" not in specs["vsp_inspect"].parameters["properties"]["action"]["enum"]
        assert "freeze_live" not in specs["workspace"].parameters["properties"]["action"]["enum"]
        assert "apply_live" not in specs["workspace"].parameters["properties"]["action"]["enum"]
        assert "save_candidate" in specs["workspace"].parameters["properties"]["action"]["enum"]

        # Save candidate via server project workspace (atomic + SHA-256 verified)
        res = registry.execute(
            ToolCall(name="workspace_save_candidate", arguments={"candidate_ref": "cand_headless_1", "path": "/work/models/cca.vsp3"}),
            "th_headless",
        )
        assert res.ok is True, res.error
        assert res.data["durability_status"] == "verified"
        assert res.data["storage_scope"] == "server_project"
        assert res.data["durable_sha256"] == vsp3_sha

        # Path traversal must be rejected
        bad = registry.execute(
            ToolCall(name="workspace_save_candidate", arguments={"candidate_ref": "cand_headless_1", "path": "../escape.vsp3"}),
            "th_headless",
        )
        assert bad.ok is False

        # Working set reflects candidate, geometry IDs, and saved workspace file
        ws_block = working_set_brief(state, pid)
        assert "cand_headless_1" in ws_block
        assert "G_FUSE" in ws_block
        assert "models/cca.vsp3" in ws_block

        # Exported project .zip bundle includes server-saved workspace/models/cca.vsp3,
        # and importing that bundle persists it into the imported project's server workspace!
        export_resp = client.post(f"/api/projects/{pid}/bundle/export")
        assert export_resp.status_code == 200
        with zipfile.ZipFile(io.BytesIO(export_resp.content), "r") as zf:
            assert "workspace/models/cca.vsp3" in zf.namelist()
            assert zf.read("workspace/models/cca.vsp3") == vsp3_bytes

        import_resp = client.post(
            "/api/projects/bundle/import",
            files={"file": ("bundle.zip", export_resp.content, "application/zip")},
        )
        assert import_resp.status_code == 200, import_resp.text
        imported_pid = import_resp.json()["project"]["id"]
        persisted_path = state.settings.project_workspace_dir(imported_pid) / "models" / "cca.vsp3"
        assert persisted_path.is_file()
        assert persisted_path.read_bytes() == vsp3_bytes


def test_vision_gate_keeps_unconfirmed_scale_hard_and_downgrades_alignment_to_warning(tmp_path) -> None:
    app = create_app(Settings(home=tmp_path))
    with TestClient(app) as client:
        pid = client.post("/api/projects", json={"name": "Vision Gate", "unit_system": "si"}).json()["id"]
        state = app.state.agent
        runtime = SimpleNamespace(state=state, store=state.a3store, _thread_id="th_vg")

        sample_img = {"attachment_id": "img_1", "view_type": "top_ortho", "camera_assumptions": "orthographic"}
        confirmed_img = {
            **sample_img,
            "scale_anchors": [{
                "point_a_uv": [0.1, 0.5],
                "point_b_uv": [0.9, 0.5],
                "axis": "span",
                "value_m": 10.0,
                "source": "user_dimension",
                "confirmed_by_human": True,
            }],
        }
        # Unconfirmed scale MUST still hard-block with VISION_SCALE_UNCONFIRMED
        unconfirmed = state.artifacts.create(
            artifact_id="ref_unconfirmed",
            project_id=pid,
            artifact_type="reference_visual_spec_json",
            data=json.dumps({"spec": {"images": [sample_img], "scale_status": "unscaled_proportional"}}).encode(),
            metadata={"thread_id": "th_vg"},
        )
        state.database.save_artifact(unconfirmed)
        with pytest.raises(ScopeError) as exc:
            require_visual_ready(runtime, pid, "a" * 64)
        assert exc.value.code == "VISION_SCALE_UNCONFIRMED"

        # Confirmed scale with no vision rounds yet -> returns structured warning instead of hard-blocking
        confirmed = state.artifacts.create(
            artifact_id="ref_confirmed",
            project_id=pid,
            artifact_type="reference_visual_spec_json",
            data=json.dumps({"spec": {"images": [confirmed_img], "scale_status": "confirmed_metric"}}).encode(),
            metadata={"thread_id": "th_vg"},
        )
        state.database.save_artifact(confirmed)
        warnings = require_visual_ready(runtime, pid, "a" * 64)
        assert len(warnings) == 1
        assert warnings[0]["code"] == "VISION_ALIGNMENT_PENDING"


def test_register_workspace_tools_headless_list_read_write_mkdir(tmp_path) -> None:
    reg = Registry()
    state = SimpleNamespace(settings=Settings(home=tmp_path))
    register_workspace_tools(reg, lambda *_a: None, project_id="proj_io", state=state, has_live_browser=False)

    mk = reg.execute(ToolCall(name="workspace_mkdir", arguments={"path": "/work/notes"}), "th_1")
    assert mk.ok is True

    wr = reg.execute(
        ToolCall(name="workspace_write_text", arguments={"path": "/work/notes/log.txt", "text": "hello\nworld"}),
        "th_1",
    )
    assert wr.ok is True and wr.data["durability_status"] == "verified"

    rd = reg.execute(ToolCall(name="workspace_read", arguments={"path": "/work/notes/log.txt"}), "th_1")
    assert rd.ok is True and "hello" in rd.data["text"]

    ls = reg.execute(ToolCall(name="workspace_list", arguments={"recursive": True}), "th_1")
    assert ls.ok is True and any(e["path"] == "notes/log.txt" for e in ls.data["entries"])

    # Overwriting a non-existent file with expected_file_version must fail with STALE_FILE
    stale = reg.execute(
        ToolCall(
            name="workspace_write_text",
            arguments={
                "path": "/work/notes/missing.txt",
                "text": "x",
                "mode": "overwrite",
                "expected_file_version": "a" * 64,
            },
        ),
        "th_1",
    )
    assert stale.ok is False and stale.data["code"] == "STALE_FILE"
