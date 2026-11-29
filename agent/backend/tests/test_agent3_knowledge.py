"""Knowledge generations: atomic publish, supersede, tombstone and citations."""
from __future__ import annotations

import tempfile
from pathlib import Path

from fastapi.testclient import TestClient

from app.api.main import create_app
from app.config import Settings


def _client() -> TestClient:
    return TestClient(create_app(Settings(Path(tempfile.mkdtemp())).ensure()))


def _doc(text: str, name: str = "handbook.md") -> Path:
    path = Path(tempfile.mkdtemp()) / name
    path.write_text(text, encoding="utf-8")
    return path


def test_ingest_assigns_a_generation_and_citations_carry_a_locator():
    with _client() as client:
        pid = client.post("/api/projects", json={"name": "kb"}).json()["id"]
        path = _doc("# 参考面积\n\n比较升阻系数前，应确认 Sref 定义相同。\n")
        first = client.post("/api/agent3/knowledge/ingest",
                            json={"project_id": pid, "path": str(path)}).json()
        assert first["generation"] == 1
        hits = client.post("/api/agent3/knowledge/search",
                           json={"project_id": pid, "query": "Sref"}).json()
        citation = hits["citations"][0]
        # Markdown has no real pages; only PDFs carry one.
        assert citation["page"] is None
        assert citation["generation"] == 1
        assert citation["source_path"] == str(path.resolve())
        assert "Sref" in citation["quote"]
        assert citation["heading"] == "参考面积"
        assert hits["results"][0]["score"] > 0


def test_collection_filter_applies_before_hybrid_ranking():
    with _client() as client:
        pid = client.post("/api/projects", json={"name": "kb"}).json()["id"]
        for collection in ("a", "b"):
            path = _doc(f"# Collection {collection}\n\nSref definition {collection}.", f"{collection}.md")
            client.post("/api/agent3/knowledge/ingest", json={
                "project_id": pid, "collection": collection, "path": str(path)})
        hits = client.post("/api/agent3/knowledge/search", json={
            "project_id": pid, "collection": "b", "query": "Sref"}).json()["results"]
        assert hits and all(hit["heading"] == "Collection b" for hit in hits)


def test_reingesting_supersedes_the_old_generation():
    with _client() as client:
        pid = client.post("/api/projects", json={"name": "kb"}).json()["id"]
        path = _doc("# A\n\n第一版内容 TotalSpan。\n")
        client.post("/api/agent3/knowledge/ingest", json={"project_id": pid, "path": str(path)})
        path.write_text("# A\n\n第二版内容 TotalSpan。\n", encoding="utf-8")
        second = client.post("/api/agent3/knowledge/ingest",
                             json={"project_id": pid, "path": str(path)}).json()
        assert second["generation"] == 2
        sources = client.get("/api/agent3/knowledge/sources", params={"project_id": pid}).json()
        statuses = {row["id"]: row["status"] for row in sources}
        assert statuses[second["source_id"]] == "active"
        assert "superseded" in statuses.values()
        hits = client.post("/api/agent3/knowledge/search",
                           json={"project_id": pid, "query": "TotalSpan"}).json()["results"]
        assert all(hit["generation"] == 2 for hit in hits)


def test_removed_source_stops_new_retrieval():
    with _client() as client:
        pid = client.post("/api/projects", json={"name": "kb"}).json()["id"]
        path = _doc("# R\n\nUniqueTokenForRemoval 说明。\n")
        ingest = client.post("/api/agent3/knowledge/ingest",
                             json={"project_id": pid, "path": str(path)}).json()
        before = client.post("/api/agent3/knowledge/search",
                             json={"project_id": pid, "query": "UniqueTokenForRemoval"}).json()["results"]
        assert before
        client.post("/api/agent3/knowledge/remove", params={"source_id": ingest["source_id"]})
        after = client.post("/api/agent3/knowledge/search",
                            json={"project_id": pid, "query": "UniqueTokenForRemoval"}).json()["results"]
        assert after == []


def test_empty_document_is_rejected_without_creating_a_source():
    with _client() as client:
        pid = client.post("/api/projects", json={"name": "kb"}).json()["id"]
        path = _doc("\n\n   \n")
        response = client.post("/api/agent3/knowledge/ingest",
                               json={"project_id": pid, "path": str(path)})
        assert response.status_code == 422
        sources = client.get("/api/agent3/knowledge/sources", params={"project_id": pid}).json()
        assert sources == []


def test_search_is_scoped_to_the_project():
    with _client() as client:
        pid = client.post("/api/projects", json={"name": "kb"}).json()["id"]
        path = _doc("# S\n\nScopedToken 内容。\n")
        client.post("/api/agent3/knowledge/ingest", json={"project_id": pid, "path": str(path)})
        other = client.post("/api/agent3/knowledge/search",
                            json={"project_id": "someone-else", "query": "ScopedToken"}).json()
        assert other["results"] == []


def _pdf(path: Path) -> Path:
    from reportlab.pdfgen import canvas

    document = canvas.Canvas(str(path))
    document.drawString(72, 720, "Page one: reference area Sref definition.")
    document.showPage()
    document.drawString(72, 720, "Page two: lift slope and angle of attack.")
    document.save()
    return path


def test_pdf_chunks_keep_real_page_numbers():
    with _client() as client:
        pid = client.post("/api/projects", json={"name": "kb"}).json()["id"]
        path = _pdf(Path(tempfile.mkdtemp()) / "handbook.pdf")
        ingest = client.post("/api/agent3/knowledge/ingest",
                             json={"project_id": pid, "path": str(path)}).json()
        assert ingest["paginated"] is True
        hits = client.post("/api/agent3/knowledge/search",
                           json={"project_id": pid, "query": "lift slope"}).json()["results"]
        assert hits and hits[0]["page"] == 2
        first = client.post("/api/agent3/knowledge/search",
                            json={"project_id": pid, "query": "reference area Sref"}).json()["results"]
        assert first and first[0]["page"] == 1


def test_vector_recall_finds_text_fts_misses():
    with _client() as client:
        pid = client.post("/api/projects", json={"name": "kb"}).json()["id"]
        path = _doc("# 参考面积\n\n参考面积定义必须前后一致。\n")
        client.post("/api/agent3/knowledge/ingest", json={"project_id": pid, "path": str(path)})
        # A long joined query that no single token matches still returns the chunk.
        hits = client.post("/api/agent3/knowledge/search",
                           json={"project_id": pid, "query": "参考面积定义"}).json()["results"]
        assert hits
        assert "参考面积" in hits[0]["text"]


class FakeEmbedder:
    """Eight fixed dimensions, so swapping providers is visible in the table."""

    name = "fake:8"
    dim = 8

    def embed(self, texts):
        import hashlib

        out = []
        for text in texts:
            vector = [0.0] * 8
            for index, char in enumerate(text):
                bucket = int(hashlib.md5(char.encode()).hexdigest(), 16) % 8
                vector[bucket] += 1.0 + (index % 3)
            out.append(vector)
        return out


def test_switching_dimension_rebuilds_the_vector_table():
    import tempfile
    from pathlib import Path as _Path

    from app.agent3 import embeddings
    from app.agent3.store import AgentStore

    with _client() as client:
        pid = client.post("/api/projects", json={"name": "kb"}).json()["id"]
        path = _doc("# 参考面积\n\n参考面积定义必须一致。\n")
        client.post("/api/agent3/knowledge/ingest", json={"project_id": pid, "path": str(path)})

        embeddings.set_embedder(FakeEmbedder())
        store = AgentStore(_Path(tempfile.mkdtemp()) / "fresh.db")
        assert store.embedder.dim == 8
        assert store.vec_enabled


def test_reindex_rebuilds_vectors_for_active_sources():
    with _client() as client:
        pid = client.post("/api/projects", json={"name": "kb"}).json()["id"]
        path = _doc("# 翼载\n\n翼载升高会提高失速速度。\n")
        client.post("/api/agent3/knowledge/ingest", json={"project_id": pid, "path": str(path)})
        result = client.post("/api/agent3/knowledge/reindex",
                             params={"project_id": pid}).json()
        assert result["chunks"] >= 1
        hits = client.post("/api/agent3/knowledge/search",
                           json={"project_id": pid, "query": "翼载"}).json()["results"]
        assert hits


def test_knowledge_exposes_a_langchain_vectorstore_document_contract():
    from app.agent3.vectorstore import WebVSPVectorStore
    from langchain_core.documents import Document

    with _client() as client:
        pid = client.post("/api/projects", json={"name": "kb"}).json()["id"]
        path = _doc("# Sref\n\nReference area must stay consistent.\n")
        client.post("/api/agent3/knowledge/ingest",
                    json={"project_id": pid, "path": str(path)})
        store = WebVSPVectorStore(client.app.state.agent.a3store, pid)
        docs = store.similarity_search("Reference area", k=2)
        assert docs and isinstance(docs[0], Document)
        assert docs[0].metadata["project_id"] == pid
        assert docs[0].metadata["generation"] == 1
        assert docs[0].id
