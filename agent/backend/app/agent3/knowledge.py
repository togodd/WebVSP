"""Knowledge base: local FTS5 index with source locations.

Ingest keeps the original file path and hash; search returns the chunk plus the
page/heading so an answer can cite where it came from. Vectors are a later
addition behind the same interface; keyword search is the baseline that must keep
working.
"""
from __future__ import annotations

import hashlib
import re
from pathlib import Path

from app.agent3.models import KnowledgeChunk, new_id
from app.agent3.store import AgentStore

SUPPORTED = {".md", ".markdown", ".txt", ".rst", ".csv", ".json", ".yaml", ".yml"}


def _chunks(text: str, size: int = 900, overlap: int = 120) -> list[tuple[str, int | None]]:
    """Split by heading blocks, then paragraphs, with page numbers when marked."""
    blocks = re.split(r"\n(?=#{1,6} )", text)
    out: list[tuple[str, int | None]] = []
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
            if len(para) <= size:
                out.append((f"{heading}\n{para}" if heading else para, None))
                continue
            start = 0
            while start < len(para):
                out.append((f"{heading}\n{para[start:start + size]}" if heading else para[start:start + size], None))
                start += size - overlap
    return out


def ingest(store: AgentStore, project_id: str, collection: str, path: Path) -> dict:
    path = path.resolve()
    if path.suffix.lower() not in SUPPORTED:
        raise ValueError(f"unsupported file type: {path.suffix}")
    data = path.read_text(encoding="utf-8", errors="replace")
    digest = hashlib.sha256(data.encode("utf-8")).hexdigest()
    source_id = new_id("ks_")
    with store._connect() as connection:
        connection.execute(
            "INSERT INTO a3_knowledge_sources (id, project_id, collection, path, sha256, version, status, created_at)"
            " VALUES (?, ?, ?, ?, ?, 1, 'active', datetime('now'))",
            (source_id, project_id, collection, str(path), digest),
        )
        count = 0
        for text, page in _chunks(data):
            chunk_id = new_id("kc_")
            connection.execute(
                "INSERT INTO a3_knowledge_chunks (id, source_id, project_id, path, page, heading, text)"
                " VALUES (?, ?, ?, ?, ?, '', ?)",
                (chunk_id, source_id, project_id, str(path), page, text),
            )
            connection.execute(
                "INSERT INTO a3_knowledge_fts (chunk_id, source_id, project_id, path, heading, text)"
                " VALUES (?, ?, ?, ?, '', ?)",
                (chunk_id, source_id, project_id, str(path), text),
            )
            count += 1
    return {"source_id": source_id, "path": str(path), "chunks": count, "sha256": digest}


def search(store: AgentStore, project_id: str, query: str, limit: int = 6) -> list[KnowledgeChunk]:
    terms = [term for term in re.split(r"\s+", query.strip()) if term]
    if not terms:
        return []
    match = " OR ".join(f'"{term}"' for term in terms)
    with store._connect() as connection:
        rows = connection.execute(
            "SELECT c.id, c.source_id, c.path, c.page, c.heading, c.text, bm25(a3_knowledge_fts) AS score"
            " FROM a3_knowledge_fts JOIN a3_knowledge_chunks c ON c.id = a3_knowledge_fts.chunk_id"
            " WHERE a3_knowledge_fts MATCH ? AND a3_knowledge_fts.project_id = ?"
            " ORDER BY score LIMIT ?",
            (match, project_id, limit),
        ).fetchall()
    return [KnowledgeChunk(id=row["id"], source_id=row["source_id"], source_path=row["path"],
                           page=row["page"], heading=row["heading"] or "",
                           text=row["text"], score=float(-row["score"])) for row in rows]
