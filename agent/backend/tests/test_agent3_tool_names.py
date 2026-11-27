"""Provider function names: OpenAI-compatible APIs reject dots and spaces."""
from types import SimpleNamespace
from pathlib import Path

from app.agent3.langchain_engine import _tool_from_spec
from app.agent3.store import AgentStore
from app.agent3.tools import Registry, exposed_name
from app.agent3.tools_impl import build_registry
from app.domain.schemas import Project
from app.store.sqlite_store import Database
import tempfile


def test_exposed_names_use_only_provider_safe_characters():
    assert exposed_name("python.run") == "python_run"
    assert exposed_name("analysis.status") == "analysis_status"
    assert exposed_name("already_ok-1") == "already_ok-1"
    registry = Registry()
    tmp = Path(tempfile.mkdtemp())
    db = Database(tmp / "t.db")
    db.init()
    db.save_project(Project(id="p", name="p"))
    runtime = SimpleNamespace(state=SimpleNamespace(database=db, hosts=SimpleNamespace(host=None, session=lambda *_: None)),
                              store=AgentStore(tmp / "a.db"), _browser_session=None)
    specs = build_registry(runtime, "p").specs()
    assert specs
    for spec in specs:
        name = _tool_from_spec(spec, build_registry(runtime, "p"), "thread").name
        assert name.replace("_", "").replace("-", "").isalnum(), name
        assert name == exposed_name(spec.name)


def test_an_obvious_tool_alias_reaches_the_real_handler():
    from app.agent3.models import ToolCall, ToolResult, ToolSpec
    from app.agent3.tools import Registry

    registry = Registry()
    seen = []

    def handler(args):
        seen.append(args)
        return ToolResult(call_id="", ok=True, summary="edited")

    registry.register(ToolSpec(name="design_component_edit", description="edit", family="design",
                               effect="artifact"), handler)
    registry.alias("design_candidate_edit", "design_component_edit")
    result = registry.execute(ToolCall(name="design_candidate_edit", arguments={"candidate_ref": "c"}), "t")
    assert result.ok and seen == [{"candidate_ref": "c"}]
