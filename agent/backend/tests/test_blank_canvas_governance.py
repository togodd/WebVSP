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
    assert _is_live_canvas_blank({"geometry_count": 0}, None) is True
    assert _is_live_canvas_blank({"geometry_count": 0}, {"dirty": False}) is True
    assert _is_live_canvas_blank({"geometry_count": 0}, {"dirty": True}) is False
    assert _is_live_canvas_blank({"geometry_count": 1}, {"dirty": False}) is False
    assert _is_live_canvas_blank(None, None) is False
    assert _is_live_canvas_blank({}, None) is False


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
