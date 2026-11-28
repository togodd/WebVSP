"""Model-facing contracts that keep the legacy change list apart from native candidates."""
from __future__ import annotations

from types import SimpleNamespace

from app.agent3.store import AgentStore
from app.agent3.tools_impl import build_registry
from app.store.sqlite_store import Database


def _registry(tmp_path):
    db = Database(tmp_path / "a.db")
    db.init()
    runtime = SimpleNamespace(state=SimpleNamespace(database=db), store=AgentStore(tmp_path / "agent.db"),
                              _browser_session=None, _browser_binding=False)
    return build_registry(runtime, "p")


def test_legacy_candidates_declare_that_they_are_not_native(tmp_path):
    specs = {spec.name: spec for spec in _registry(tmp_path).specs()}
    for legacy, native, word in [("candidate.create", "design_candidate_create", ".vsp3"),
                                 ("candidate.list", "design_candidate_list", "native"),
                                 ("candidate.compare", "design_candidate_compare", "native"),
                                 ("candidate.promote", "design_candidate_apply", "native")]:
        text = specs[legacy].description
        assert "legacy" in text.lower(), legacy
        assert native in text, (legacy, native)
        assert word in text.lower(), legacy


def test_legacy_candidate_has_no_native_build_arguments(tmp_path):
    spec = {spec.name: spec for spec in _registry(tmp_path).specs()}["candidate.create"]
    assert set(spec.parameters["properties"]) == {"changes", "objective"}
    assert "base_ref" not in spec.parameters["properties"]
