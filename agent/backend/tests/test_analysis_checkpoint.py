"""Check receipt identity through both layers of history compaction."""

import json
from unittest.mock import Mock

from app.agent3 import context_assembler as context
from app.agent3.store import AgentStore


def test_same_snapshot_receipts_survive_successive_checkpoints(monkeypatch, tmp_path):
    sha = "a" * 64
    refs = ["b" * 32, "c" * 32]
    tools = []
    for ref, sref in zip(refs, (10, 20), strict=True):
        row = {
            "role": "tool",
            "tool_name": "vsp_analyze",
            "ok": True,
            "content": json.dumps({"data": {
                "snapshot_sha256": sha,
                "evidence_map": {"parasite_drag": ref},
                "results_by_analysis": {"parasite_drag": {
                    "artifact_ref": ref, "sref_m2": sref, "parasite_force_n": 80.42,
                }},
            }}),
        }
        folded = context._fold_old_tool_result(row)
        assert ref in folded and sha in folded and f'"sref_m2":{sref}' in folded
        tools.append(row)

    monkeypatch.setattr(context, "context_window_limit", lambda: 5000)
    monkeypatch.setattr(context, "_ledger_brief", lambda *_: None)
    monkeypatch.setattr(context, "complete_text", lambda *args, **kwargs: "Review is ready.")
    store = Mock()
    store.open_connection = AgentStore(tmp_path / "agent.db").open_connection
    store.dangling_tool_calls.return_value = []
    padding = [{"role": "user", "content": "Continue the review."}] * 12
    store.list_messages_since_summary.return_value = tools + padding

    for run_id in ("first", "second"):
        assert context.maybe_compact_history(None, store, "thread", "project", run_id)
        args, kwargs = store.append_message.call_args
        _, role, content = args
        metadata = kwargs["metadata"]
        assert role == "summary"
        assert all(ref in content for ref in refs)
        receipts = metadata["native_receipts"]
        assert [(r["artifact_ref"], r["sref_m2"]) for r in receipts] == list(zip(refs, (10, 20), strict=True))
        assert all(r["snapshot_sha256"] == sha for r in receipts)
        store.list_messages_since_summary.return_value = [{"role": role, "content": content, "metadata": metadata}, *padding]
