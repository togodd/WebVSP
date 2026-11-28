"""Offline end-to-end rank checks against an isolated project/reference corpus."""
from pathlib import Path
from statistics import mean

from app.agent3 import embeddings, knowledge
from app.agent3.store import AgentStore
from app.agent3.vectorstore import WebVSPVectorStore


PROJECT = "evaluation-project"
OTHER_PROJECT = "unrelated-project"


def _ingest(store, root, scope, name, text):
    path = root / scope / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return knowledge.ingest(store, scope, "manuals", path)


def _store(tmp_path, monkeypatch):
    # Exercise the real SQLite/FTS/vector indexes without probing any model or
    # reading any user data. Restore the provider when pytest tears this test down.
    monkeypatch.setattr(embeddings, "_current", embeddings.LexicalEmbedder())
    return AgentStore(tmp_path / "evaluation.db")


def test_project_and_reference_retrieval_eval(tmp_path, monkeypatch):
    store = _store(tmp_path, monkeypatch)
    docs = (
        (PROJECT, "local-wing.md", "# Wing parameter readback\n\nGetParm returns the parameter ID for a named geometry parameter."),
        (PROJECT, "local-candidate.md", "# 项目约束\n\n本候选的翼展限制写在项目需求台账中。"),
        (PROJECT, "local-notes.md", "\n\n".join(
            f"Meeting note {i}: revise the workspace filenames and update the weekly schedule."
            for i in range(12)
        )),
        (knowledge.REFERENCE_PROJECT, "shared-sref.md", "# 参考面积\n\n参考面积定义必须与所对比的升阻系数口径一致。"),
        (knowledge.REFERENCE_PROJECT, "shared-mesh.md", "# VSPAERO 网格\n\n网格收敛检查至少对比粗、细两套设置的气动力。"),
        (knowledge.REFERENCE_PROJECT, "shared-aero.md", "# 气动曲线\n\n升力曲线斜率用于检查小迎角范围内的线性响应。"),
        (knowledge.REFERENCE_PROJECT, "shared-api.md", "# Geometry parameter\n\nSetParmVal changes a parameter value by ID."),
        (OTHER_PROJECT, "other-private.md", "参考面积定义\n\n网格收敛检查\n\n升力曲线斜率\n\n翼展限制\n\nGetParm\n\nSetParmVal"),
    )
    sources = {name: _ingest(store, tmp_path, scope, name, text)
               for scope, name, text in docs}
    cases = (
        ("参考面积定义", "shared-sref.md"),
        ("网格收敛检查", "shared-mesh.md"),
        ("升力曲线斜率", "shared-aero.md"),
        ("翼展限制", "local-candidate.md"),
        ("GetParm", "local-wing.md"),
        ("SetParmVal", "shared-api.md"),
    )
    retriever = WebVSPVectorStore(store, PROJECT)
    ranks = []
    for query, expected in cases:
        hits = retriever.similarity_search(query, k=3)
        names = [Path(hit.metadata["source_path"]).name for hit in hits]
        rank = names.index(expected) + 1 if expected in names else None
        ranks.append(rank)
        print(f"{query}: rank={rank}; top3={names}")
        assert "other-private.md" not in names
        if rank is not None:
            hit = hits[rank - 1]
            assert hit.id and hit.page_content
            assert hit.metadata["source_id"] == sources[expected]["source_id"]
            assert hit.metadata["source_path"] == sources[expected]["path"]
            assert hit.metadata["status"] == "active"
            assert hit.metadata["generation"] == sources[expected]["generation"]

    print(f"Hit@1={mean(rank == 1 for rank in ranks):.3f}; "
          f"Recall@3={mean(rank is not None for rank in ranks):.3f}; "
          f"MRR@3={mean(1 / rank if rank else 0 for rank in ranks):.3f}")
    assert ranks == [1] * len(cases)


def test_dense_ranks_only_active_sources_before_the_candidate_cutoff(tmp_path, monkeypatch):
    store = _store(tmp_path, monkeypatch)
    query = "参考面积定义"
    # Joined CJK text doesn't match the exact FTS token within these sentences.
    # Superseded vectors remain in the table: these are deliberately closer than
    # the current generation and exceed the previous overfetch budget (1 * 3 * 4).
    shared = knowledge.REFERENCE_PROJECT
    first = _ingest(store, tmp_path, shared, "shared-sref.md", "\n\n".join(
        f"参考面积定义旧版{i}。" for i in range(24)
    ))
    current = _ingest(store, tmp_path, shared, "shared-sref.md",
                      "对比升阻系数之前，参考面积的定义必须保持一致。")
    assert knowledge.source_status(store, first["source_id"]) == "superseded"

    hits = knowledge.search(store, PROJECT, query, limit=1)
    assert [hit.source_id for hit in hits] == [current["source_id"]]
    citation = knowledge.cite(hits[0])
    assert citation.chunk_id == hits[0].id
    assert citation.source_path == current["path"]
    assert citation.generation == current["generation"] == 2
    assert citation.status == "active"
    assert "参考面积的定义" in citation.quote


def test_substring_fallback_resolves_the_active_sources_relocated_path(tmp_path, monkeypatch):
    store = _store(tmp_path, monkeypatch)
    legacy_root = tmp_path / "old-home" / ".data"
    text = "比较升阻系数前，参考面积定义必须一致。"
    _ingest(store, legacy_root, PROJECT, "sref.md", "旧版参考面积定义。")
    current = _ingest(store, legacy_root, PROJECT, "sref.md", text)
    _ingest(store, legacy_root, OTHER_PROJECT, "private.md", "私有参考面积定义。")
    old_path = Path(current["path"])
    new_path = store.path.parent / old_path.relative_to(legacy_root)
    new_path.parent.mkdir()
    old_path.rename(new_path)
    query = "参考面积定义"

    # sqlite-vec exists but this legacy index has no vectors. The joined CJK
    # query is a literal substring, not a full FTS token in any active source.
    with store._connect() as connection:
        connection.execute("DELETE FROM vec_chunks")
        assert knowledge._fts(connection, PROJECT, query, 3) == []
        assert knowledge._dense(connection, PROJECT, query, 3) == []

    hits = knowledge.search(store, PROJECT, query)
    assert [hit.source_id for hit in hits] == [current["source_id"]]
    citation = knowledge.cite(hits[0])
    assert citation.chunk_id == hits[0].id
    assert citation.source_path == str(new_path)
    assert citation.generation == 2
    assert citation.status == "active"
    assert citation.quote == text
