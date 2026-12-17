"""Regression tests for blank-canvas apply_live governance (Phase 2 Commit 2.3)."""
from __future__ import annotations

from app.agent3.governance import evaluate_policy
from app.agent3.native_loop import _is_live_canvas_blank


class _PolicyStore:
    def __init__(self, policy: dict[str, str], grants: set[str] | None = None):
        self._policy = policy
        self._grants = grants or set()

    def get_permission_policy(self, _project_id: str) -> dict[str, str]:
        return dict(self._policy)

    def granted_tools(self, _project_id: str, _thread_id: str) -> set[str]:
        return set(self._grants)


def test_blank_canvas_allows_apply_live_when_ask_but_preserves_deny_and_non_blank_ask():
    ask_store = _PolicyStore({"live_model_edit": "ask"})
    deny_store = _PolicyStore({"live_model_edit": "deny"})

    # Blank canvas + live_model_edit=ask -> auto-allow apply_live
    assert evaluate_policy(
        ask_store, "p1", "t1", "fs_write", {"action": "apply_live", "candidate_ref": "c1"}, live_canvas_blank=True
    ) == ("allow", None)

    # Non-blank canvas + live_model_edit=ask -> strictly ask
    dec, reason = evaluate_policy(
        ask_store, "p1", "t1", "fs_write", {"action": "apply_live", "candidate_ref": "c1"}, live_canvas_blank=False
    )
    assert dec == "ask"
    assert reason == "Apply candidate model to live viewport"

    # Explicit deny is ALWAYS respected even on blank canvas
    dec_deny, _ = evaluate_policy(
        deny_store, "p1", "t1", "fs_write", {"action": "apply_live", "candidate_ref": "c1"}, live_canvas_blank=True
    )
    assert dec_deny == "deny"

    # open_model still asks even on blank canvas
    dec_open, _ = evaluate_policy(
        ask_store, "p1", "t1", "fs_write", {"action": "open_model", "path": "/work/a.vsp3"}, live_canvas_blank=True
    )
    assert dec_open == "ask"


def test_is_live_canvas_blank_requires_explicit_zero_geometries_and_clean_state():
    from app.agent3.routes.schemas import BrowserContextIn

    assert _is_live_canvas_blank({"geometry_count": 0}, None) is True
    assert _is_live_canvas_blank({"geometry_count": 0}, {"dirty": False}) is True
    assert _is_live_canvas_blank({"geometry_count": 0}, {"dirty": True}) is False
    assert _is_live_canvas_blank({"geometry_count": 1}, {"dirty": False}) is False
    assert _is_live_canvas_blank(None, None) is False
    assert _is_live_canvas_blank({}, None) is False

    # Omitting geometry_count on BrowserContextIn must default to None (NOT 0) so it is never treated as blank
    omitted = BrowserContextIn.model_validate({"model_revision": 2, "values_revision": 2}).model_dump(mode="json")
    assert omitted["geometry_count"] is None
    assert _is_live_canvas_blank(omitted, None) is False


def test_refresh_live_canvas_blank_blocks_stale_auto_allow_after_mid_turn_edit():
    """P1-2: if the user adds geometry or changes revision mid-turn, blank-canvas auto-allow revokes itself."""
    from types import SimpleNamespace
    from app.agent3.native_loop import NativeRuntime

    rt = NativeRuntime.__new__(NativeRuntime)
    rt._live_canvas_blank = True
    rt._live_applied_runs = set()
    rt._browser_session = "11111111-1111-4111-8111-111111111111"
    rt._started_with_browser = True

    live_payload = {
        "identity": {"sessionId": "11111111-1111-4111-8111-111111111111", "modelEpoch": "ep1"},
        "context": {
            "sessionId": "11111111-1111-4111-8111-111111111111",
            "engineRevision": 1,
            "engineVersion": "3.55.0",
        },
        "fileName": "Unnamed.vsp3",
        "geometries": [],
        "selectedGeometryIds": [],
    }
    rt.browser_call = lambda api, args: live_payload

    # Still blank at matching epoch & revision -> stays True
    bc = {"model_epoch": "ep1", "model_revision": 1, "geometry_count": 0}
    assert rt._refresh_live_canvas_blank("run_1", bc, None) is True
    assert rt._live_canvas_blank is True

    # User adds a wing mid-turn -> immediately revokes blank flag
    live_payload["geometries"] = [
        {"id": "W1", "name": "MainWing", "type": "Wing", "parentId": None, "childIds": [], "shown": True}
    ]
    live_payload["context"]["engineRevision"] = 2
    assert rt._refresh_live_canvas_blank("run_1", bc, None) is False
    assert rt._live_canvas_blank is False


def test_apply_live_refuses_non_blank_base_when_auto_allowed_for_blank_canvas():
    """P1-2 execution boundary: auto-allowed blank apply_live refuses if frozen base has geometry_count > 0."""
    from types import SimpleNamespace
    import pytest
    from app.agent3.fs_tools import execute_fs_write
    from app.agent3.tools import ToolError, ToolResult

    applied = []
    runtime = SimpleNamespace(
        has_live_browser=lambda: True,
        _apply_live_requires_blank_base=True,
        state=SimpleNamespace(
            database=SimpleNamespace(
                get_artifact=lambda ref: SimpleNamespace(id=ref, project_id="p1", metadata={"geometry_count": 1})
            )
        ),
    )
    design_tools = SimpleNamespace(
        snapshot=lambda snap: ToolResult(call_id="", ok=True, summary="ok", data={"base_ref": "base_1", "geometry_count": 1}),
        apply=lambda req: applied.append(req),
    )

    with pytest.raises(ToolError) as exc_info:
        execute_fs_write(
            runtime,
            "p1",
            {"action": "apply_live", "candidate_ref": "cand_1"},
            design_tools=design_tools,
        )
    assert exc_info.value.data["code"] == "APPROVAL_REQUIRED"
    assert applied == []


def test_vspkit_api_search_handles_regex_alternation_and_def_prefixes():
    from app.agent3.design.python_api import inspect_python_api

    res = inspect_python_api(
        {
            "module": "vspkit",
            "query": "def add_fuselage|def add_wing|vk.add_tail_assembly|add_packaging_bay",
        }
    )
    names = {m["name"] for m in res["matches"]}
    assert {"add_fuselage", "add_wing", "add_tail_assembly", "add_packaging_bay"}.issubset(names)
