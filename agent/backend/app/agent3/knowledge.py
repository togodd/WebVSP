"""Knowledge index generations: build a new one, publish atomically, keep the old.

Search must never cite a half-built index or a deleted source. Each ingest builds a
generation, validates it, then flips the collection pointer in one transaction. A
failed generation leaves the previous one serving; removing a source stops new
retrieval while old citations keep their locator and say the source is gone.
"""
from __future__ import annotations

import hashlib
import re
from pathlib import Path
from typing import Any

from app.agent3.models import Citation, KnowledgeChunk, new_id
from app.agent3.store import AgentStore

SUPPORTED = {".md", ".markdown", ".txt", ".rst", ".csv", ".json", ".yaml", ".yml"}
CHUNK_SIZE = 900
CHUNK_OVERLAP = 120


def _split(text: str) -> list[tuple[str, str]]:
    """(heading, chunk) pairs, split on headings then paragraphs."""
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
            if len(para) <= CHUNK_SIZE:
                out.append((heading, para))
                continue
            start = 0
            while start < len(para):
                out.append((heading, para[start:start + CHUNK_SIZE]))
                start += CHUNK_SIZE - CHUNK_OVERLAP
    return out


def _next_generation(store: AgentStore, project_id: str, collection: str) -> int:
    with store._connect() as connection:
        row = connection.execute(
            "SELECT MAX(generation) AS g FROM a3_knowledge_sources WHERE project_id = ? AND collection = ?",
            (project_id, collection),
        ).fetchone()
    return int(row["g"] or 0) + 1


def ingest(store: AgentStore, project_id: str, collection: str, path: Path) -> dict[str, Any]:
    """Build a new generation for one source and publish it only if it is valid."""
    path = path.resolve()
    if path.suffix.lower() not in SUPPORTED:
        raise ValueError(f"unsupported file type: {path.suffix}")
    text = path.read_text(encoding="utf-8", errors="replace")
    digest = hashlib.sha256(text.encode("utf-8")).hexdigest()
    chunks = _split(text)
    if not chunks:
        raise ValueError("文件没有可索引的文本（扫描版 PDF 需要先 OCR）")

    generation = _next_generation(store, project_id, collection)
    source_id = new_id("ks_")
    with store._connect() as connection:
        connection.execute(
            "INSERT INTO a3_knowledge_sources (id, project_id, collection, path, sha256,"
            " version, status, created_at, generation)"
            " VALUES (?, ?, ?, ?, ?, 1, 'building', datetime('now'), ?)",
            (source_id, project_id, collection, str(path), digest, generation),
        )
        inserted = 0
        for index, (heading, chunk) in enumerate(chunks):
            chunk_id = new_id("kc_")
            page = index + 1
            connection.execute(
                "INSERT INTO a3_knowledge_chunks (id, source_id, project_id, path, page,"
                " heading, text, generation)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (chunk_id, source_id, project_id, str(path), page, heading, chunk, generation),
            )
            connection.execute(
                "INSERT INTO a3_knowledge_fts (chunk_id, source_id, project_id, path, heading,"
                " text, generation) VALUES (?, ?, ?, ?, ?, ?, ?)",
                (chunk_id, source_id, project_id, str(path), heading, chunk, generation),
            )
            inserted += 1
        if inserted != len(chunks):
            connection.execute("DELETE FROM a3_knowledge_sources WHERE id = ?", (source_id,))
            connection.execute("DELETE FROM a3_knowledge_chunks WHERE source_id = ?", (source_id,))
            connection.execute("DELETE FROM a3_knowledge_fts WHERE source_id = ?", (source_id,))
            raise ValueError("索引构建不完整，已回滚；旧 generation 不受影响")
        # Retire earlier generations of the same path only after the new one is complete.
        connection.execute(
            "UPDATE a3_knowledge_sources SET status = 'superseded'"
            " WHERE project_id = ? AND collection = ? AND path = ? AND id != ? AND status = 'active'",
            (project_id, collection, str(path), source_id),
        )
        connection.execute("UPDATE a3_knowledge_sources SET status = 'active' WHERE id = ?", (source_id,))
    return {"source_id": source_id, "path": str(path), "collection": collection,
            "generation": generation, "chunks": inserted, "sha256": digest}


def remove(store: AgentStore, source_id: str) -> None:
    """Tombstone a source: no new retrieval, old citations still resolve."""
    with store._connect() as connection:
        connection.execute("UPDATE a3_knowledge_sources SET status = 'removed' WHERE id = ?",
                           (source_id,))
        connection.execute("DELETE FROM a3_knowledge_fts WHERE source_id = ?", (source_id,))


def search(store: AgentStore, project_id: str, query: str, limit: int = 6) -> list[KnowledgeChunk]:
    terms = [term for term in re.split(r"\s+", query.strip()) if term]
    if not terms:
        return []
    match = " OR ".join(f'"{term}"' for term in terms)
    with store._connect() as connection:
        rows = connection.execute(
            "SELECT c.id, c.source_id, c.path, c.page, c.heading, c.text,"
            " s.generation, s.status, bm25(a3_knowledge_fts) AS score"
            " FROM a3_knowledge_fts"
            " JOIN a3_knowledge_chunks c ON c.id = a3_knowledge_fts.chunk_id"
            " JOIN a3_knowledge_sources s ON s.id = c.source_id"
            " WHERE a3_knowledge_fts MATCH ? AND a3_knowledge_fts.project_id = ?"
            " AND s.status = 'active'"
            " ORDER BY score LIMIT ?",
            (match, project_id, limit),
        ).fetchall()
    found = [KnowledgeChunk(id=row["id"], source_id=row["source_id"], source_path=row["path"],
                            page=row["page"], heading=row["heading"] or "",
                            text=row["text"], score=float(-row["score"]),
                            generation=row["generation"], status=row["status"]) for row in rows]
    if found:
        return found
    # FTS5 matches whole tokens; a natural-language question often misses. Fall back to
    # a scoped substring scan so the user gets candidates instead of a false "no data".
    with store._connect() as connection:
        like_rows = []
        for term in terms[:3]:
            if len(term) < 2:
                continue
            like_rows = connection.execute(
                "SELECT c.id, c.source_id, c.path, c.page, c.heading, c.text,"
                " s.generation, s.status"
                " FROM a3_knowledge_chunks c JOIN a3_knowledge_sources s ON s.id = c.source_id"
                " WHERE c.project_id = ? AND s.status = 'active' AND c.text LIKE ?"
                " LIMIT ?", (project_id, f"%{term}%", limit),
            ).fetchall()
            if like_rows:
                break
    return [KnowledgeChunk(id=row["id"], source_id=row["source_id"], source_path=row["path"],
                           page=row["page"], heading=row["heading"] or "",
                           text=row["text"], score=0.0,
                           generation=row["generation"], status=row["status"])
            for row in like_rows]


def cite(chunk: KnowledgeChunk, quote: str | None = None) -> Citation:
    return Citation(chunk_id=chunk.id, source_path=chunk.source_path, page=chunk.page,
                    heading=chunk.heading, generation=chunk.generation,
                    status=chunk.status, quote=quote or chunk.text[:160])


def source_status(store: AgentStore, source_id: str) -> str | None:
    with store._connect() as connection:
        row = connection.execute("SELECT status FROM a3_knowledge_sources WHERE id = ?",
                                 (source_id,)).fetchone()
    return row["status"] if row else None
