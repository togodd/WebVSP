"""Local retrieval: PDF pages, plus FTS5 and sqlite-vec fused by rank.

Text is split into chunks; PDFs keep their real page number, other files record the
chunk ordinal. Each chunk gets a local character-ngram embedding (no network model),
stored in a sqlite-vec table next to the FTS5 index. A query runs both and fuses the
rankings with reciprocal rank fusion, so an exact API name and a paraphrase both work.
"""
from __future__ import annotations

import hashlib
import math
import re
import sqlite3
from pathlib import Path
from typing import Any

from app.agent3.models import Citation, KnowledgeChunk, new_id
from app.agent3.store import AgentStore

TEXT_SUFFIXES = {".md", ".markdown", ".txt", ".rst", ".csv", ".json", ".yaml", ".yml"}
PDF_SUFFIXES = {".pdf"}
EMBED_DIM = 256
REFERENCE_PROJECT = "reference"  # shared standards library, searchable from every project
CHUNK_SIZE = 900
CHUNK_OVERLAP = 120


# ------------------------------------------------------------------ embeddings


def embed(text: str) -> list[float]:
    """One embedding from the active provider (Ollama when present)."""
    from app.agent3.embeddings import current

    return current().embed([text])[0]


def embed_many(texts: list[str]) -> list[list[float]]:
    from app.agent3.embeddings import current

    return current().embed(texts)


def _vector_bytes(values: list[float]) -> bytes:
    import sqlite_vec

    return sqlite_vec.serialize_float32(values)


# ------------------------------------------------------------------ extraction


def _split_text(text: str) -> list[tuple[int | None, str]]:
    """(page, chunk) with page=None for non-paginated sources."""
    blocks = re.split(r"\n(?=#{1,6} )", text)
    out: list[tuple[int | None, str]] = []
    for block in blocks:
        heading = ""
        match = re.match(r"(#{1,6})\s+(.*)", block)
        if match:
            heading = match.group(2).strip()
            block = block[match.end():]
        for para in re.split(r"\n\s*\n", block):
            para = para.strip()
            if not para:
                continue
            body = f"{heading}\n{para}" if heading else para
            if len(body) <= CHUNK_SIZE:
                out.append((None, body))
                continue
            start = 0
            while start < len(body):
                out.append((None, body[start:start + CHUNK_SIZE]))
                start += CHUNK_SIZE - CHUNK_OVERLAP
    return out


def _split_pdf(path: Path) -> list[tuple[int | None, str]]:
    """Real page numbers: one page at a time, then paragraph chunks within it."""
    from pypdf import PdfReader

    reader = PdfReader(str(path))
    out: list[tuple[int | None, str]] = []
    for number, page in enumerate(reader.pages, start=1):
        text = (page.extract_text() or "").strip()
        if not text:
            continue
        for _, chunk in _split_text(text):
            out.append((number, chunk))
    return out


def extract(path: Path) -> list[tuple[int | None, str]]:
    suffix = path.suffix.lower()
    if suffix in PDF_SUFFIXES:
        return _split_pdf(path)
    if suffix in TEXT_SUFFIXES:
        return _split_text(path.read_text(encoding="utf-8", errors="replace"))
    raise ValueError(f"unsupported file type: {suffix}")


# ------------------------------------------------------------------- ingestion


def _next_generation(store: AgentStore, project_id: str, collection: str) -> int:
    with store._connect() as connection:
        row = connection.execute(
            "SELECT MAX(generation) AS g FROM a3_knowledge_sources WHERE project_id = ? AND collection = ?",
            (project_id, collection)).fetchone()
    return int(row["g"] or 0) + 1


def ingest(store: AgentStore, project_id: str, collection: str, path: Path) -> dict[str, Any]:
    path = path.resolve()
    chunks = extract(path)
    if not chunks:
        raise ValueError("文件没有可索引的文本（扫描版 PDF 需要先 OCR）")
    digest = hashlib.sha256(path.read_bytes()).hexdigest()[:32]
    generation = _next_generation(store, project_id, collection)
    source_id = new_id("ks_")
    with store._connect() as connection:
        connection.execute(
            "INSERT INTO a3_knowledge_sources (id, project_id, collection, path, sha256,"
            " version, status, created_at, generation)"
            " VALUES (?, ?, ?, ?, ?, 1, 'building', datetime('now'), ?)",
            (source_id, project_id, collection, str(path), digest, generation))
        inserted = 0
        for ordinal, (page, text) in enumerate(chunks, start=1):
            chunk_id = new_id("kc_")
            connection.execute(
                "INSERT INTO a3_knowledge_chunks (id, source_id, project_id, path, page,"
                " heading, text, generation, ordinal) VALUES (?, ?, ?, ?, ?, '', ?, ?, ?)",
                (chunk_id, source_id, project_id, str(path), page, text, generation, ordinal))
            connection.execute(
                "INSERT INTO a3_knowledge_fts (chunk_id, source_id, project_id, path, heading,"
                " text, generation) VALUES (?, ?, ?, ?, '', ?, ?)",
                (chunk_id, source_id, project_id, str(path), text, generation))
            inserted += 1
        if inserted != len(chunks):
            connection.execute("DELETE FROM a3_knowledge_sources WHERE id = ?", (source_id,))
            connection.execute("DELETE FROM a3_knowledge_chunks WHERE source_id = ?", (source_id,))
            connection.execute("DELETE FROM a3_knowledge_fts WHERE source_id = ?", (source_id,))
            raise ValueError("索引构建不完整，已回滚；旧 generation 不受影响")
        connection.execute(
            "UPDATE a3_knowledge_sources SET status = 'superseded'"
            " WHERE project_id = ? AND collection = ? AND path = ? AND id != ? AND status = 'active'",
            (project_id, collection, str(path), source_id))
        connection.execute("UPDATE a3_knowledge_sources SET status = 'active' WHERE id = ?",
                           (source_id,))
    _index_vectors(store, project_id, source_id)
    return {"source_id": source_id, "path": str(path), "collection": collection,
            "generation": generation, "chunks": inserted, "sha256": digest,
            "paginated": path.suffix.lower() in PDF_SUFFIXES}


def _index_vectors(store: AgentStore, project_id: str, source_id: str) -> None:
    with store._connect() as connection:
        rows = connection.execute(
            "SELECT id, text FROM a3_knowledge_chunks WHERE source_id = ?", (source_id,)).fetchall()
        if not rows:
            return
        try:
            vectors = embed_many([row["text"] for row in rows])
        except Exception:  # noqa: BLE001 - keep the source searchable through FTS
            return
        for row, vector in zip(rows, vectors):
            connection.execute(
                "INSERT INTO vec_chunks (chunk_id, project_id, source_id, embedding)"
                " VALUES (?, ?, ?, ?)",
                (row["id"], project_id, source_id, _vector_bytes(vector)))


def reindex(store: AgentStore, project_id: str | None = None) -> dict[str, int]:
    """Rebuild vectors for every stored chunk (used after switching providers)."""
    query = ("SELECT c.id, c.project_id, c.text FROM a3_knowledge_chunks c"
             " JOIN a3_knowledge_sources s ON s.id = c.source_id WHERE s.status = 'active'")
    params: tuple = ()
    if project_id:
        query += " AND c.project_id = ?"
        params = (project_id,)
    with store._connect() as connection:
        rows = connection.execute(query, params).fetchall()
    if not rows:
        return {"chunks": 0}
    try:
        vectors = embed_many([row["text"] for row in rows])
    except Exception as error:  # noqa: BLE001 - reported to the caller
        raise ValueError(f"embedding provider failed: {error}") from error
    if not vectors:
        return {"chunks": 0}
    # The provider may have changed dimension: recreate the table, then insert in a
    # fresh connection so this transaction sees the new schema.
    store.rebuild_vec_table(len(vectors[0]))
    with store._connect() as connection:
        connection.execute("DELETE FROM vec_chunks")
        connection.executemany(
            "INSERT INTO vec_chunks (chunk_id, project_id, source_id, embedding)"
            " VALUES (?, ?, (SELECT source_id FROM a3_knowledge_chunks WHERE id = ?), ?)",
            [(row["id"], row["project_id"], row["id"], _vector_bytes(vector))
             for row, vector in zip(rows, vectors)])
    return {"chunks": len(rows)}


def remove(store: AgentStore, source_id: str) -> None:
    with store._connect() as connection:
        connection.execute("UPDATE a3_knowledge_sources SET status = 'removed' WHERE id = ?",
                           (source_id,))
        connection.execute("DELETE FROM a3_knowledge_fts WHERE source_id = ?", (source_id,))
        connection.execute("DELETE FROM vec_chunks WHERE source_id = ?", (source_id,))


# --------------------------------------------------------------------- search


def _fts(connection: sqlite3.Connection, project_id: str, query: str, limit: int) -> list[tuple[str, int]]:
    terms = [term for term in re.split(r"\s+", query.strip()) if term]
    if not terms:
        return []
    match = " OR ".join(f'"{term}"' for term in terms)
    rows = connection.execute(
        "SELECT f.chunk_id FROM a3_knowledge_fts f"
        " JOIN a3_knowledge_sources s ON s.id = f.source_id"
        " WHERE a3_knowledge_fts MATCH ? AND f.project_id IN (?, ?) AND s.status = 'active'"
        " ORDER BY bm25(a3_knowledge_fts) LIMIT ?",
        (match, project_id, REFERENCE_PROJECT, limit)).fetchall()
    return [(row["chunk_id"], index) for index, row in enumerate(rows, start=1)]


def _dense(connection: sqlite3.Connection, project_id: str, query: str, limit: int) -> list[tuple[str, int]]:
    vector = _vector_bytes(embed(query))
    kept: list[tuple[str, int]] = []
    seen: set[str] = set()
    for scope in (project_id, REFERENCE_PROJECT):
        rows = connection.execute(
            "SELECT chunk_id FROM vec_chunks WHERE embedding MATCH ? AND k = ? AND project_id = ?",
            (vector, limit * 4, scope)).fetchall()
        for row in rows:
            if row["chunk_id"] in seen:
                continue
            status = connection.execute(
                "SELECT s.status FROM a3_knowledge_chunks c JOIN a3_knowledge_sources s ON s.id = c.source_id"
                " WHERE c.id = ?", (row["chunk_id"],)).fetchone()
            if status and status["status"] == "active":
                seen.add(row["chunk_id"])
                kept.append((row["chunk_id"], len(kept) + 1))
            if len(kept) >= limit:
                return kept
    return kept


def _fuse(rankings: list[list[tuple[str, int]]], k: int = 60) -> list[str]:
    scores: dict[str, float] = {}
    for ranking in rankings:
        for chunk_id, rank in ranking:
            scores[chunk_id] = scores.get(chunk_id, 0.0) + 1.0 / (k + rank)
    return [chunk_id for chunk_id, _ in sorted(scores.items(), key=lambda item: item[1], reverse=True)]


def search(store: AgentStore, project_id: str, query: str, limit: int = 6) -> list[KnowledgeChunk]:
    with store._connect() as connection:
        fused = _fuse([_fts(connection, project_id, query, limit * 3),
                       _dense(connection, project_id, query, limit * 3)])
        if not fused:
            return _substring(connection, project_id, query, limit)
        out: list[KnowledgeChunk] = []
        for chunk_id in fused[:limit]:
            row = connection.execute(
                "SELECT c.id, c.source_id, c.path, c.page, c.heading, c.text, c.generation,"
                " c.ordinal, s.status FROM a3_knowledge_chunks c"
                " JOIN a3_knowledge_sources s ON s.id = c.source_id WHERE c.id = ?",
                (chunk_id,)).fetchone()
            if row is None:
                continue
            out.append(KnowledgeChunk(
                id=row["id"], source_id=row["source_id"],
                source_path=_current_path(store, row["path"]),
                page=row["page"], heading=row["heading"] or "", text=row["text"],
                score=0.0, generation=row["generation"], status=row["status"]))
        return out


def _current_path(store: AgentStore, stored: str) -> str:
    """Report where a source lives now, not the machine that ingested it."""
    return str(store.resolve_data_path(stored))


def _substring(connection: sqlite3.Connection, project_id: str, query: str,
               limit: int) -> list[KnowledgeChunk]:
    for term in re.split(r"\s+", query.strip()):
        if len(term) < 2:
            continue
        rows = connection.execute(
            "SELECT c.id, c.source_id, c.path, c.page, c.heading, c.text, c.generation, s.status"
            " FROM a3_knowledge_chunks c JOIN a3_knowledge_sources s ON s.id = c.source_id"
            " WHERE c.project_id IN (?, ?) AND s.status = 'active' AND c.text LIKE ? LIMIT ?",
            (project_id, REFERENCE_PROJECT, f"%{term}%", limit)).fetchall()
        if rows:
            return [KnowledgeChunk(id=row["id"], source_id=row["source_id"],
                                   source_path=_current_path(store, row["path"]), page=row["page"],
                                   heading=row["heading"] or "", text=row["text"],
                                   score=0.0, generation=row["generation"],
                                   status=row["status"]) for row in rows]
    return []


def cite(chunk: KnowledgeChunk, quote: str | None = None) -> Citation:
    return Citation(chunk_id=chunk.id, source_path=chunk.source_path, page=chunk.page,
                    heading=chunk.heading, generation=chunk.generation,
                    status=chunk.status, quote=quote or chunk.text[:160])


def source_status(store: AgentStore, source_id: str) -> str | None:
    with store._connect() as connection:
        row = connection.execute("SELECT status FROM a3_knowledge_sources WHERE id = ?",
                                 (source_id,)).fetchone()
    return row["status"] if row else None
