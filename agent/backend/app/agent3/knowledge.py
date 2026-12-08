"""Local retrieval: PDF pages, plus FTS5 and sqlite-vec fused by rank.

Text is split into chunks; PDFs keep their real page number, other files record the
chunk ordinal. Each chunk gets a local character-ngram embedding (no network model),
stored in a sqlite-vec table next to the FTS5 index. A query runs both and fuses the
rankings with reciprocal rank fusion, so an exact API name and a paraphrase both work.
"""
from __future__ import annotations

import hashlib
import re
import sqlite3
from contextlib import closing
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


def _split_sections(text: str) -> list[tuple[str, str]]:
    """(page, chunk) with page=None for non-paginated sources."""
    blocks = re.split(r"\n(?=#{1,6} )", text)
    out: list[tuple[str, str]] = []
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
                out.append((heading, body))
                continue
            start = 0
            while start < len(body):
                out.append((heading, body[start:start + CHUNK_SIZE]))
                start += CHUNK_SIZE - CHUNK_OVERLAP
    return out


def _split_text(text: str) -> list[tuple[int | None, str]]:
    """Compatibility text extractor used by media attachments."""
    return [(None, body) for _, body in _split_sections(text)]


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


def ingest(store: AgentStore, project_id: str, collection: str, path: Path) -> dict[str, Any]:
    from app.agent3.prior_knowledge import BUILTIN_PROJECT

    if project_id == BUILTIN_PROJECT:
        raise ValueError("Built-in engineering priors are read-only")
    path = path.resolve()
    if path.suffix.lower() in TEXT_SUFFIXES:
        chunks = [(None, heading, body) for heading, body in
                  _split_sections(path.read_text(encoding="utf-8", errors="replace"))]
    else:
        chunks = [(page, "", body) for page, body in extract(path)]
    if not chunks:
        raise ValueError("文件没有可索引的文本（扫描版 PDF 需要先 OCR）")
    digest = hashlib.sha256(path.read_bytes()).hexdigest()[:32]
    source_id = new_id("ks_")
    superseded_ids: list[str] = []
    connection = store._connect(load_vec=store.vec_enabled)
    try:
        connection.execute("BEGIN IMMEDIATE")
        gen_row = connection.execute(
            "SELECT MAX(generation) AS g FROM a3_knowledge_sources WHERE project_id = ? AND collection = ?",
            (project_id, collection),
        ).fetchone()
        generation = int(gen_row["g"] or 0) + 1
        connection.execute(
            "INSERT INTO a3_knowledge_sources (id, project_id, collection, path, sha256,"
            " version, status, created_at, generation)"
            " VALUES (?, ?, ?, ?, ?, 1, 'building', datetime('now'), ?)",
            (source_id, project_id, collection, str(path), digest, generation),
        )
        for ordinal, (page, heading, text) in enumerate(chunks, start=1):
            chunk_id = new_id("kc_")
            connection.execute(
                "INSERT INTO a3_knowledge_chunks (id, source_id, project_id, path, page,"
                " heading, text, generation, ordinal) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (chunk_id, source_id, project_id, str(path), page, heading, text, generation, ordinal),
            )
            connection.execute(
                "INSERT INTO a3_knowledge_fts (chunk_id, source_id, project_id, path, heading,"
                " text, generation) VALUES (?, ?, ?, ?, ?, ?, ?)",
                (chunk_id, source_id, project_id, str(path), heading, text, generation),
            )
        superseded_rows = connection.execute(
            "SELECT id FROM a3_knowledge_sources"
            " WHERE project_id = ? AND collection = ? AND path = ? AND id != ? AND status = 'active'",
            (project_id, collection, str(path), source_id),
        ).fetchall()
        superseded_ids = [str(r["id"]) for r in superseded_rows]
        if superseded_ids:
            placeholders = ",".join("?" for _ in superseded_ids)
            connection.execute(
                f"UPDATE a3_knowledge_sources SET status = 'superseded' WHERE id IN ({placeholders})",
                superseded_ids,
            )
            connection.execute(
                f"DELETE FROM a3_knowledge_fts WHERE source_id IN ({placeholders})",
                superseded_ids,
            )
            if store.vec_enabled:
                connection.execute(
                    f"DELETE FROM vec_chunks WHERE source_id IN ({placeholders})",
                    superseded_ids,
                )
        connection.execute(
            "UPDATE a3_knowledge_sources SET status = 'active' WHERE id = ?",
            (source_id,),
        )
        connection.commit()
    except Exception:
        connection.rollback()
        raise
    finally:
        connection.close()
    _index_vectors(store, project_id, source_id)
    return {"source_id": source_id, "path": str(path), "collection": collection,
            "generation": generation, "chunks": len(chunks), "sha256": digest,
            "paginated": path.suffix.lower() in PDF_SUFFIXES}


def _index_vectors(store: AgentStore, project_id: str, source_id: str) -> None:
    if not store.vec_enabled:
        return
    with store._connect(load_vec=True) as connection:
        rows = connection.execute(
            "SELECT id, text FROM a3_knowledge_chunks WHERE source_id = ?", (source_id,)).fetchall()
        if not rows:
            return
        try:
            vectors = embed_many([row["text"] for row in rows])
        except Exception:  # noqa: BLE001 - keep the source searchable through FTS
            return
        for row, vector in zip(rows, vectors, strict=False):
            connection.execute(
                "INSERT INTO vec_chunks (chunk_id, project_id, source_id, embedding)"
                " VALUES (?, ?, ?, ?)",
                (row["id"], project_id, source_id, _vector_bytes(vector)))


def reindex(store: AgentStore, project_id: str | None = None) -> dict[str, int]:
    """Rebuild vectors without wiping unrelated projects when project_id is scoped."""
    if not getattr(store, "vec_available", False):
        raise ValueError("the sqlite-vec extension is unavailable")
    base_query = (
        "SELECT c.id, c.project_id, c.source_id, c.text FROM a3_knowledge_chunks c"
        " JOIN a3_knowledge_sources s ON s.id = c.source_id WHERE s.status = 'active'"
    )
    params: tuple = ()
    query = base_query + (" AND c.project_id = ?" if project_id else "")
    if project_id:
        params = (project_id,)
    with closing(store._connect()) as connection:
        rows = connection.execute(query, params).fetchall()
        vec_row = connection.execute(
            "SELECT sql FROM sqlite_master WHERE name = 'vec_chunks'"
        ).fetchone()
    if not rows:
        return {"chunks": 0}
    try:
        vectors = embed_many([row["text"] for row in rows])
    except Exception as error:  # noqa: BLE001 - reported to the caller
        raise ValueError(f"embedding provider failed: {error}") from error
    if not vectors:
        return {"chunks": 0}
    dim = len(vectors[0])
    existing_sql = str(vec_row["sql"] or "") if vec_row is not None else ""
    table_matches_dim = bool(existing_sql and f"float[{dim}]" in existing_sql)

    if project_id and table_matches_dim:
        # Scoped update: preserve every other project and built-in reference vectors intact.
        with closing(store._connect(load_vec=True)) as connection, connection:
            connection.execute("DELETE FROM vec_chunks WHERE project_id = ?", (project_id,))
            connection.executemany(
                "INSERT INTO vec_chunks (chunk_id, project_id, source_id, embedding) VALUES (?, ?, ?, ?)",
                [(row["id"], row["project_id"], row["source_id"], _vector_bytes(vector))
                 for row, vector in zip(rows, vectors, strict=False)],
            )
        store.vec_enabled = True
        store.vec_mismatch = None
        return {"chunks": len(rows)}

    # Full rebuild required (global reindex OR embedding dimension changed): re-embed ALL active
    # chunks across all projects so no project or shared reference library is ever wiped.
    if project_id:
        with closing(store._connect()) as connection:
            rows = connection.execute(base_query).fetchall()
        try:
            vectors = embed_many([row["text"] for row in rows])
        except Exception as error:  # noqa: BLE001 - reported to the caller
            raise ValueError(f"embedding provider failed: {error}") from error
        if not vectors:
            return {"chunks": 0}
        dim = len(vectors[0])
    store.rebuild_vec_table(dim)
    with closing(store._connect(load_vec=True)) as connection, connection:
        connection.execute("DELETE FROM vec_chunks")
        connection.executemany(
            "INSERT INTO vec_chunks (chunk_id, project_id, source_id, embedding) VALUES (?, ?, ?, ?)",
            [(row["id"], row["project_id"], row["source_id"], _vector_bytes(vector))
             for row, vector in zip(rows, vectors, strict=False)],
        )
    return {"chunks": len(rows)}


def remove(store: AgentStore, source_id: str) -> None:
    from app.agent3.prior_knowledge import is_builtin_id

    if is_builtin_id(store, source_id):
        raise ValueError("Built-in engineering priors are read-only")
    with store._connect(load_vec=store.vec_enabled) as connection:
        connection.execute("UPDATE a3_knowledge_sources SET status = 'removed' WHERE id = ?",
                           (source_id,))
        connection.execute("DELETE FROM a3_knowledge_fts WHERE source_id = ?", (source_id,))
        if store.vec_enabled:
            connection.execute("DELETE FROM vec_chunks WHERE source_id = ?", (source_id,))


# --------------------------------------------------------------------- search


def _fts(connection: sqlite3.Connection, project_id: str, query: str, limit: int, collection: str | None = None) -> list[tuple[str, int]]:
    terms = [term for term in re.split(r"\s+", query.strip()) if term]
    if not terms:
        return []
    match = " OR ".join('"' + term.replace('"', '""') + '"' for term in terms)
    rows = connection.execute(
        "SELECT f.chunk_id FROM a3_knowledge_fts f"
        " JOIN a3_knowledge_sources s ON s.id = f.source_id"
        " WHERE a3_knowledge_fts MATCH ? AND f.project_id IN (?, ?) AND s.status = 'active'"
        " AND (? IS NULL OR s.collection = ?) ORDER BY bm25(a3_knowledge_fts) LIMIT ?",
        (match, project_id, REFERENCE_PROJECT, collection, collection, limit)).fetchall()
    return [(row["chunk_id"], index) for index, row in enumerate(rows, start=1)]


def _dense(connection: sqlite3.Connection, project_id: str, query: str, limit: int, collection: str | None = None) -> list[tuple[str, int]]:
    try:
        vector = _vector_bytes(embed(query))
        # Filter inside the vec0 KNN query: private and shared chunks compete by
        # distance, and superseded vectors cannot take slots from active sources.
        scopes = (project_id, REFERENCE_PROJECT)
        rows = connection.execute(
            "SELECT chunk_id FROM vec_chunks WHERE embedding MATCH ? AND k = ?"
            " AND project_id IN (?, ?) AND source_id IN ("
            " SELECT id FROM a3_knowledge_sources WHERE project_id IN (?, ?) AND status = 'active'"
            " AND (? IS NULL OR collection = ?))"
            " ORDER BY distance",
            (vector, limit, *scopes, *scopes, collection, collection)).fetchall()
    except Exception:  # noqa: BLE001 - optional embedding service must not break lexical retrieval
        return []
    return [(row["chunk_id"], index) for index, row in enumerate(rows, start=1)]


def _fuse_scores(rankings: list[list[tuple[str, int]]], k: int = 60) -> dict[str, float]:
    scores: dict[str, float] = {}
    for ranking in rankings:
        for chunk_id, rank in ranking:
            scores[chunk_id] = scores.get(chunk_id, 0.0) + 1.0 / (k + rank)
    return dict(sorted(scores.items(), key=lambda item: item[1], reverse=True))


def search(store: AgentStore, project_id: str, query: str, limit: int = 6, collection: str | None = None) -> list[KnowledgeChunk]:
    from app.agent3 import prior_knowledge

    if collection == prior_knowledge.COLLECTION:
        return prior_knowledge.search(store, query, max(1, min(limit, 50)))
    with store._connect(load_vec=store.vec_enabled) as connection:
        fused = _fuse_scores([_fts(connection, project_id, query, limit * 3, collection),
                       _dense(connection, project_id, query, limit * 3, collection)])
        if not fused:
            return _substring(store, connection, project_id, query, limit, collection)
        out: list[KnowledgeChunk] = []
        for chunk_id in list(fused)[:limit]:
            row = connection.execute(
                "SELECT c.id, c.project_id, c.source_id, c.path, c.page, c.heading, c.text, c.generation,"
                " c.ordinal, s.status FROM a3_knowledge_chunks c"
                " JOIN a3_knowledge_sources s ON s.id = c.source_id WHERE c.id = ?",
                (chunk_id,)).fetchone()
            if row is None:
                continue
            out.append(KnowledgeChunk(
                id=row["id"], project_id=row["project_id"], source_id=row["source_id"],
                source_path=_current_path(store, row["path"]),
                page=row["page"], heading=row["heading"] or "", text=row["text"],
                score=fused[chunk_id], generation=row["generation"], status=row["status"]))
        return out


def _current_path(store: AgentStore, stored: str) -> str:
    """Report where a source lives now, not the machine that ingested it."""
    return str(store.resolve_data_path(stored))


def _escape_like(term: str) -> str:
    return term.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def _substring(store: AgentStore, connection: sqlite3.Connection, project_id: str,
               query: str, limit: int, collection: str | None = None) -> list[KnowledgeChunk]:
    for term in re.split(r"\s+", query.strip()):
        if len(term) < 2:
            continue
        escaped = f"%{_escape_like(term)}%"
        rows = connection.execute(
            "SELECT c.id, c.project_id, c.source_id, c.path, c.page, c.heading, c.text, c.generation, s.status"
            " FROM a3_knowledge_chunks c JOIN a3_knowledge_sources s ON s.id = c.source_id"
            " WHERE c.project_id IN (?, ?) AND s.status = 'active' AND c.text LIKE ? ESCAPE '\\'"
            " AND (? IS NULL OR s.collection = ?) LIMIT ?",
            (project_id, REFERENCE_PROJECT, escaped, collection, collection, limit)).fetchall()
        if rows:
            return [KnowledgeChunk(id=row["id"], project_id=row["project_id"], source_id=row["source_id"],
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
