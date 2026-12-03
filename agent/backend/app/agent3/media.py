"""Private thread attachments and multimodal model content blocks.

Attachment bytes stay in a private SQLite table and are retrieved only by explicit
attachment IDs scoped to their owning thread. Public descriptors never contain bytes,
base64, extracted document text, or host file paths.
"""
from __future__ import annotations

import base64
import hashlib
import io
import mimetypes
import sqlite3
import struct
import unicodedata
import zlib
from pathlib import PurePosixPath
from typing import Any, Iterable

from app.agent3 import knowledge
from app.agent3.models import new_id
from app.agent3.store import AgentStore

MAX_IMAGE_BYTES = 10 * 1024 * 1024
MAX_DOCUMENT_BYTES = 20 * 1024 * 1024
MAX_ATTACHMENTS_PER_TURN = 8
MAX_TOTAL_ATTACHMENT_BYTES = 32 * 1024 * 1024
MAX_IMAGE_DIMENSION = 16_384
MAX_IMAGE_PIXELS = 100_000_000
MAX_EXTRACTED_TEXT = 12_000

TEXT_SUFFIXES = {".pdf", ".md", ".markdown", ".txt", ".rst", ".csv", ".py", ".json"}
_IMAGE_TYPES = {
    "png": ("image/png", ".png"),
    "jpeg": ("image/jpeg", ".jpg"),
    "webp": ("image/webp", ".webp"),
}
_PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
_JPEG_SOF = {0xC0, 0xC1, 0xC2, 0xC3, 0xC5, 0xC6, 0xC7,
             0xC9, 0xCA, 0xCB, 0xCD, 0xCE, 0xCF}


class AttachmentError(ValueError):
    """A safe, API-ready attachment validation or retrieval error."""

    def __init__(self, code: str, message: str, status_code: int = 422):
        super().__init__(message)
        self.code = code
        self.message = message
        self.status_code = status_code

    def as_detail(self) -> dict[str, str]:
        return {"code": self.code, "message": self.message}


def _ensure_schema(store: AgentStore) -> None:
    """Create this feature's table lazily without altering the shared store module."""
    with store._connect() as connection:
        connection.execute(
            "CREATE TABLE IF NOT EXISTS a3_thread_attachments ("
            "id TEXT PRIMARY KEY, thread_id TEXT NOT NULL, name TEXT NOT NULL,"
            "kind TEXT NOT NULL, content_type TEXT NOT NULL, size_bytes INTEGER NOT NULL,"
            "sha256 TEXT NOT NULL, width INTEGER, height INTEGER, text_content TEXT,"
            "content BLOB NOT NULL, created_at TEXT NOT NULL)"
        )
        connection.execute(
            "CREATE INDEX IF NOT EXISTS a3_thread_attachments_thread_idx "
            "ON a3_thread_attachments(thread_id, created_at, id)"
        )


def _safe_name(name: str) -> str:
    # Treat Windows and POSIX separators as path separators; a client filename is
    # display metadata only and is never used as a storage path.
    basename = PurePosixPath((name or "attachment").replace("\\", "/")).name
    cleaned = "".join(char for char in basename if not unicodedata.category(char).startswith("C"))
    return (cleaned.strip() or "attachment")[-120:]


def _parse_png_dimensions(data: bytes) -> tuple[int, int] | None:
    """Validate PNG chunk boundaries/CRCs without decoding pixel data."""
    if not data.startswith(_PNG_SIGNATURE):
        return None
    offset = len(_PNG_SIGNATURE)
    dimensions: tuple[int, int] | None = None
    saw_idat = False
    saw_iend = False
    while offset + 12 <= len(data):
        length = int.from_bytes(data[offset:offset + 4], "big")
        end = offset + 12 + length
        if end > len(data):
            return None
        kind = data[offset + 4:offset + 8]
        payload = data[offset + 8:offset + 8 + length]
        crc = int.from_bytes(data[offset + 8 + length:end], "big")
        if zlib.crc32(kind + payload) & 0xFFFFFFFF != crc:
            return None
        if kind == b"IHDR":
            if dimensions is not None or offset != len(_PNG_SIGNATURE) or length != 13:
                return None
            dimensions = struct.unpack(">II", payload[:8])
        elif kind == b"IDAT":
            if dimensions is None:
                return None
            saw_idat = True
        elif kind == b"IEND":
            if length != 0 or not saw_idat:
                return None
            saw_iend = True
            offset = end
            break
        offset = end
    if not saw_iend or dimensions is None or offset != len(data):
        return None
    return dimensions


def _parse_jpeg_dimensions(data: bytes) -> tuple[int, int] | None:
    if len(data) < 4 or data[:2] != b"\xff\xd8" or not data.endswith(b"\xff\xd9"):
        return None
    offset = 2
    while offset < len(data):
        while offset < len(data) and data[offset] == 0xFF:
            offset += 1
        if offset >= len(data):
            return None
        marker = data[offset]
        offset += 1
        if marker in (0xD8, 0xD9) or 0xD0 <= marker <= 0xD7 or marker == 0x01:
            continue
        if offset + 2 > len(data):
            return None
        length = int.from_bytes(data[offset:offset + 2], "big")
        if length < 2 or offset + length > len(data):
            return None
        if marker in _JPEG_SOF:
            if length < 7:
                return None
            height, width = struct.unpack(">HH", data[offset + 3:offset + 7])
            return width, height
        if marker == 0xDA:  # scan reached without a frame header
            return None
        offset += length
    return None


def _parse_webp_dimensions(data: bytes) -> tuple[int, int] | None:
    if (len(data) < 25 or data[:4] != b"RIFF" or data[8:12] != b"WEBP"
            or int.from_bytes(data[4:8], "little") + 8 != len(data)):
        return None
    chunk = data[12:16]
    if chunk == b"VP8X" and len(data) >= 30:
        return (1 + int.from_bytes(data[24:27], "little"),
                1 + int.from_bytes(data[27:30], "little"))
    if chunk == b"VP8 " and len(data) >= 30 and data[23:26] == b"\x9d\x01\x2a":
        width = int.from_bytes(data[26:28], "little") & 0x3FFF
        height = int.from_bytes(data[28:30], "little") & 0x3FFF
        return width, height
    if chunk == b"VP8L" and len(data) >= 25 and data[20] == 0x2F:
        b1, b2, b3, b4 = data[21:25]
        width = 1 + (b1 | ((b2 & 0x3F) << 8))
        height = 1 + ((b2 >> 6) | (b3 << 2) | ((b4 & 0x0F) << 10))
        return width, height
    return None


def _image_info(data: bytes) -> tuple[str, int, int]:
    """Sniff and minimally decode PNG/JPEG/WebP headers without trusting MIME."""
    image_type: str | None = None
    dimensions: tuple[int, int] | None = None
    if data.startswith(_PNG_SIGNATURE):
        image_type = "png"
        dimensions = _parse_png_dimensions(data)
    elif data.startswith(b"\xff\xd8\xff"):
        image_type = "jpeg"
        dimensions = _parse_jpeg_dimensions(data)
    elif len(data) >= 12 and data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        image_type = "webp"
        dimensions = _parse_webp_dimensions(data)

    if image_type is None:
        raise AttachmentError("UNSUPPORTED_TYPE", "Image attachments must be PNG, JPEG, or WebP", 415)
    if dimensions is None:
        raise AttachmentError("INVALID_IMAGE", "Image dimensions could not be read")
    width, height = dimensions
    if (width <= 0 or height <= 0 or width > MAX_IMAGE_DIMENSION or height > MAX_IMAGE_DIMENSION
            or width * height > MAX_IMAGE_PIXELS):
        raise AttachmentError("IMAGE_DIMENSIONS", "Image dimensions exceed the supported limit")

    from PIL import Image
    try:
        with Image.open(io.BytesIO(data)) as image:
            actual_format = (image.format or "").lower()
            expected = "jpeg" if image_type == "jpeg" else image_type
            if actual_format != expected or image.size != (width, height):
                raise AttachmentError("INVALID_IMAGE", "Image data does not match its header")
            image.verify()
    except AttachmentError:
        raise
    except Exception as error:  # noqa: BLE001 - untrusted decoder input
        raise AttachmentError("INVALID_IMAGE", "Image data is corrupt or incomplete") from error
    return _IMAGE_TYPES[image_type][0], width, height


def _extract_pdf(data: bytes) -> str:
    try:
        from pypdf import PdfReader

        reader = PdfReader(io.BytesIO(data))
        pages: list[str] = []
        consumed = 0
        for page in reader.pages:
            remaining = MAX_EXTRACTED_TEXT - consumed
            if remaining <= 0:
                break
            text = (page.extract_text() or "").strip()
            if text:
                text = text[:remaining]
                pages.append(text)
                consumed += len(text)
        return "\n\n".join(pages)
    except AttachmentError:
        raise
    except Exception as error:  # noqa: BLE001 - malformed PDFs are user input
        raise AttachmentError("ATTACHMENT_UNREADABLE", "PDF attachment could not be read") from error


def _extract_document(name: str, data: bytes) -> tuple[str, str]:
    suffix = PurePosixPath(name).suffix.lower()
    if suffix not in TEXT_SUFFIXES:
        raise AttachmentError(
            "UNSUPPORTED_TYPE", "Attachments support text, Markdown, PDF, JSON, and Python files", 415)
    if suffix == ".pdf":
        extracted = _extract_pdf(data)
        mime_type = "application/pdf"
    else:
        extracted = data.decode("utf-8", errors="replace")
        mime_type = mimetypes.guess_type(name)[0] or "text/plain"
        if not mime_type.startswith("text/") and suffix in {".json", ".py"}:
            mime_type = "text/plain"
    # Keep the same useful text extraction shape as the previous thread endpoint.
    chunks = knowledge._split_text(extracted)
    text = "\n\n".join(chunk for _, chunk in chunks)[:MAX_EXTRACTED_TEXT]
    # Empty text files and scanned PDFs were accepted by the previous attachment
    # endpoint. Preserve them as metadata-only attachments rather than inventing OCR.
    return mime_type, text


def ingest_thread_attachment(
    state: Any,
    store: AgentStore,
    thread_id: str,
    name: str,
    data: bytes,
    content_type: str | None = None,
) -> dict[str, Any]:
    """Validate, persist, and return non-sensitive metadata for one thread upload.

    Image type is determined from file magic, not the supplied Content-Type. Supported
    image bytes stay private in SQLite; document extraction is deferred until explicitly
    requested as model content so descriptors do not leak document text into history.
    """
    del state  # storage is in the agent DB; state is kept in the helper signature for callers.
    if not isinstance(data, bytes) or not data:
        raise AttachmentError("EMPTY_ATTACHMENT", "Attachment is empty")
    safe_name = _safe_name(name)
    supplied_type = (content_type or "").split(";", 1)[0].strip().lower()
    image_magic = (data.startswith(_PNG_SIGNATURE) or data.startswith(b"\xff\xd8\xff")
                   or (len(data) >= 12 and data[:4] == b"RIFF" and data[8:12] == b"WEBP"))
    suffix = PurePosixPath(safe_name).suffix.lower()
    image_claimed = supplied_type.startswith("image/") or suffix in {".png", ".jpg", ".jpeg", ".webp"}

    width: int | None = None
    height: int | None = None
    text_content: str | None = None
    if image_magic or image_claimed:
        if len(data) > MAX_IMAGE_BYTES:
            raise AttachmentError("ATTACHMENT_TOO_LARGE", "Image attachment exceeds the 10 MiB limit", 413)
        actual_type, width, height = _image_info(data)
        kind = "image"
        mime_type = actual_type
    else:
        if len(data) > MAX_DOCUMENT_BYTES:
            raise AttachmentError("ATTACHMENT_TOO_LARGE", "Document attachment exceeds the 20 MiB limit", 413)
        mime_type, text_content = _extract_document(safe_name, data)
        kind = "document"
        if supplied_type and supplied_type.startswith(("text/", "application/")) and mime_type != "application/pdf":
            # Never let a caller-provided MIME string turn decoded text into active content.
            mime_type = "text/plain"

    _ensure_schema(store)
    if store.get_thread(thread_id) is None:
        raise AttachmentError("THREAD_NOT_FOUND", "Thread not found", 404)
    attachment_id = new_id("att_")
    digest = hashlib.sha256(data).hexdigest()
    with store._connect() as connection:
        connection.execute(
            "INSERT INTO a3_thread_attachments "
            "(id, thread_id, name, kind, content_type, size_bytes, sha256, width, height, "
            "text_content, content, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, datetime('now'))",
            (attachment_id, thread_id, safe_name, kind, mime_type, len(data), digest,
             width, height, text_content, sqlite3.Binary(data)),
        )
    return {
        "attachment_id": attachment_id,
        "name": safe_name,
        "kind": kind,
        "content_type": mime_type,
        "size_bytes": len(data),
        "sha256": digest,
        **({"width": width, "height": height} if kind == "image" else {}),
    }


def _fetch_rows(store: AgentStore, thread_id: str, attachment_ids: Iterable[str]) -> list[sqlite3.Row]:
    ids = list(attachment_ids)
    if len(ids) > MAX_ATTACHMENTS_PER_TURN:
        raise AttachmentError("TOO_MANY_ATTACHMENTS", "A turn may include at most 8 attachments", 413)
    if not ids:
        return []
    if len(set(ids)) != len(ids):
        raise AttachmentError("DUPLICATE_ATTACHMENT_ID", "Attachment IDs must be unique")
    _ensure_schema(store)
    if sum(len(item) for item in ids) > 4096:
        raise AttachmentError("INVALID_ATTACHMENT_ID", "Attachment ID is invalid")
    placeholders = ",".join("?" for _ in ids)
    with store._connect() as connection:
        fetched = connection.execute(
            f"SELECT * FROM a3_thread_attachments WHERE thread_id = ? AND id IN ({placeholders})",
            (thread_id, *ids),
        ).fetchall()
    by_id = {row["id"]: row for row in fetched}
    missing = [item for item in ids if item not in by_id]
    if missing:
        raise AttachmentError("ATTACHMENT_NOT_FOUND", "Attachment was not found for this thread", 404)
    ordered = [by_id[item] for item in ids]
    total = sum(int(row["size_bytes"]) for row in ordered)
    if total > MAX_TOTAL_ATTACHMENT_BYTES:
        raise AttachmentError("ATTACHMENT_TOTAL_TOO_LARGE", "Attachments exceed the 32 MiB turn limit", 413)
    return ordered


def get_thread_attachments(store: AgentStore, thread_id: str,
                           attachment_ids: Iterable[str] | None = None) -> list[dict[str, Any]]:
    """List safe attachment metadata, optionally selecting IDs in the caller's order."""
    _ensure_schema(store)
    if attachment_ids is None:
        with store._connect() as connection:
            rows = connection.execute(
                "SELECT * FROM a3_thread_attachments WHERE thread_id = ? ORDER BY created_at, id",
                (thread_id,),
            ).fetchall()
    else:
        rows = _fetch_rows(store, thread_id, attachment_ids)
    return [
        {"attachment_id": row["id"], "name": row["name"], "kind": row["kind"],
         "content_type": row["content_type"], "size_bytes": row["size_bytes"],
         "sha256": row["sha256"],
         **({"width": row["width"], "height": row["height"]} if row["kind"] == "image" else {})}
        for row in rows
    ]


def build_attachment_content_blocks(
    store: AgentStore,
    thread_id: str,
    attachment_ids: Iterable[str],
    *,
    supports_images: bool | None = None,
) -> list[dict[str, str]]:
    """Build standard LangChain text/image blocks for a validated list of IDs.

    `supports_images=None` means provider capability is unknown: preserve the user's
    attachment and let the configured provider accept it or return its normal error.
    Call with False only when the provider is known not to support vision.
    """
    rows = _fetch_rows(store, thread_id, attachment_ids)
    image_rows = [row for row in rows if row["kind"] == "image"]
    if image_rows and supports_images is False:
        raise AttachmentError(
            "VISION_UNSUPPORTED",
            "The configured model does not support image input; the image was retained but not analyzed.",
            422,
        )
    blocks: list[dict[str, str]] = []
    for row in rows:
        name = str(row["name"])
        if row["kind"] == "image":
            raw = bytes(row["content"])
            # Revalidate at retrieval: persistent data might have been tampered with.
            mime_type, width, height = _image_info(raw)
            if mime_type != row["content_type"] or (width, height) != (row["width"], row["height"]):
                raise AttachmentError("INVALID_IMAGE", "Stored image metadata failed validation")
            blocks.append({"type": "text", "text": f"Attached image: {name} ({width}x{height}); attachment_id={row['id']}"})
            blocks.append({"type": "image", "base64": base64.b64encode(raw).decode("ascii"),
                           "mime_type": mime_type})
        else:
            text = row["text_content"]
            if text is None:
                text = _extract_document(name, bytes(row["content"]))[1]
            blocks.append({"type": "text", "text": f"Attached document: {name}\n\n{text}"})
    return blocks


def engineering_image_block(state: Any, project_id: str, descriptor: dict) -> dict:
    """Opt-in vision reads only a verified PNG artifact owned by this project."""
    artifact = state.database.get_artifact(descriptor.get('artifact_ref', ''))
    if artifact is None or artifact.project_id != project_id or artifact.type != 'engineering_views_png':
        raise AttachmentError('IMAGE_SCOPE', 'Engineering image is not owned by this project')
    if artifact.size_bytes > MAX_IMAGE_BYTES:
        raise AttachmentError('IMAGE_SIZE', 'Engineering image exceeds the vision bound')
    raw = state.artifacts.read_bytes(artifact.content_hash)
    if len(raw) != artifact.size_bytes or hashlib.sha256(raw).hexdigest() != artifact.content_hash:
        raise AttachmentError('INVALID_IMAGE', 'Engineering image hash differs')
    mime, _, _ = _image_info(raw)
    return {'type': 'image', 'base64': base64.b64encode(raw).decode('ascii'), 'mime_type': mime}


def read_image_attachment(store: AgentStore, thread_id: str, attachment_id: str) -> bytes:
    """Explicit scoped read for deterministic measurements, with integrity checking."""
    row = _fetch_rows(store, thread_id, [attachment_id])[0]
    raw = bytes(row['content'])
    if row['kind'] != 'image' or hashlib.sha256(raw).hexdigest() != row['sha256']:
        raise AttachmentError('INVALID_IMAGE', 'Image integrity check failed')
    _image_info(raw)
    return raw
