"""Private thread attachment storage, validation, and model block generation."""
from __future__ import annotations

import builtins
import io
import struct
import zlib

import pytest

from app.agent3 import media
from app.agent3.store import AgentStore


def _png(width: int = 2, height: int = 3) -> bytes:
    def chunk(kind: bytes, payload: bytes) -> bytes:
        crc = zlib.crc32(kind + payload) & 0xFFFFFFFF
        return struct.pack(">I", len(payload)) + kind + payload + struct.pack(">I", crc)

    header = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    pixels = b"".join(b"\x00" + b"\xff\x00\x00" * width for _ in range(height))
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", header)
            + chunk(b"IDAT", zlib.compress(pixels)) + chunk(b"IEND", b""))


@pytest.fixture()
def thread_store(tmp_path):
    store = AgentStore(tmp_path / "agent.db")
    thread = store.create_thread("project")
    return store, thread.id


def test_image_ingest_returns_safe_metadata_and_standard_image_block(thread_store):
    store, thread_id = thread_store
    original = _png()
    descriptor = media.ingest_thread_attachment(
        None, store, thread_id, "../private/photo.png", original, "image/jpeg")

    assert descriptor["kind"] == "image"
    assert descriptor["name"] == "photo.png"
    assert descriptor["content_type"] == "image/png"  # magic beats supplied MIME
    assert (descriptor["width"], descriptor["height"]) == (2, 3)
    assert "content" not in descriptor and "base64" not in descriptor and "path" not in descriptor

    blocks = media.build_attachment_content_blocks(store, thread_id,
                                                   [descriptor["attachment_id"]])
    assert blocks[0] == {"type": "text", "text": "Attached image: photo.png (2x3)"}
    assert blocks[1] == {"type": "image", "mime_type": "image/png",
                         "base64": __import__("base64").b64encode(original).decode("ascii")}
    listed = media.get_thread_attachments(store, thread_id)
    assert listed == [{key: value for key, value in descriptor.items() if key != "text"}]


def test_duplicate_attachment_ids_are_rejected(thread_store):
    store, thread_id = thread_store
    descriptor = media.ingest_thread_attachment(None, store, thread_id, "one.txt", b"one")
    attachment_id = descriptor["attachment_id"]
    with pytest.raises(media.AttachmentError) as error:
        media.build_attachment_content_blocks(store, thread_id, [attachment_id, attachment_id])
    assert error.value.code == "DUPLICATE_ATTACHMENT_ID"


def test_attachments_are_thread_scoped_and_selection_order_is_preserved(thread_store):
    store, thread_id = thread_store
    first = media.ingest_thread_attachment(None, store, thread_id, "one.txt", b"one")
    second = media.ingest_thread_attachment(None, store, thread_id, "two.txt", b"two")
    blocks = media.build_attachment_content_blocks(
        store, thread_id, [second["attachment_id"], first["attachment_id"]])
    assert [block["text"].splitlines()[0] for block in blocks] == [
        "Attached document: two.txt", "Attached document: one.txt"]

    other_thread = store.create_thread("project")
    with pytest.raises(media.AttachmentError) as error:
        media.build_attachment_content_blocks(store, other_thread.id, [first["attachment_id"]])
    assert error.value.code == "ATTACHMENT_NOT_FOUND"
    assert error.value.status_code == 404


def test_text_descriptor_does_not_expose_extracted_content_but_model_block_does(thread_store):
    store, thread_id = thread_store
    descriptor = media.ingest_thread_attachment(None, store, thread_id, "notes.txt",
                                                b"wing span 12.4", "text/plain")
    assert descriptor["kind"] == "document"
    assert "text" not in descriptor and "path" not in descriptor
    assert media.build_attachment_content_blocks(store, thread_id,
                                                 [descriptor["attachment_id"]]) == [
        {"type": "text", "text": "Attached document: notes.txt\n\nwing span 12.4"}]


def _without_pillow(monkeypatch):
    real_import = builtins.__import__

    def guarded_import(name, *args, **kwargs):
        if name == "PIL" or name.startswith("PIL."):
            raise ImportError("Pillow deliberately unavailable in fallback test")
        return real_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", guarded_import)


def test_jpeg_fallback_reads_dimensions_and_rejects_truncation(thread_store, monkeypatch):
    store, thread_id = thread_store
    _without_pillow(monkeypatch)
    # SOI, APP0, SOF0 with 7x5 dimensions, SOS, scan payload and EOI.
    jpeg = (b"\xff\xd8\xff\xe0\x00\x04AB"
            b"\xff\xc0\x00\x11\x08\x00\x05\x00\x07\x03\x01\x11\x00\x02\x11\x00\x03\x11\x00"
            b"\xff\xda\x00\x02scan-data\xff\xd9")
    descriptor = media.ingest_thread_attachment(None, store, thread_id, "photo.jpg", jpeg)
    assert descriptor["content_type"] == "image/jpeg"
    assert (descriptor["width"], descriptor["height"]) == (7, 5)
    with pytest.raises(media.AttachmentError) as error:
        media.ingest_thread_attachment(None, store, thread_id, "truncated.jpg", jpeg[:-2])
    assert error.value.code == "INVALID_IMAGE"


def test_webp_fallback_reads_dimensions_and_checks_riff_size(thread_store, monkeypatch):
    store, thread_id = thread_store
    _without_pillow(monkeypatch)
    dimensions = (2, 0, 0, 3, 0, 0)  # VP8X stores each size minus one, 24-bit LE
    chunk = b"VP8X" + (10).to_bytes(4, "little") + b"\x00\x00\x00\x00" + bytes(dimensions)
    riff_payload = b"WEBP" + chunk
    webp = b"RIFF" + len(riff_payload).to_bytes(4, "little") + riff_payload
    descriptor = media.ingest_thread_attachment(None, store, thread_id, "photo.webp", webp)
    assert descriptor["content_type"] == "image/webp"
    assert (descriptor["width"], descriptor["height"]) == (3, 4)
    with pytest.raises(media.AttachmentError) as error:
        media.ingest_thread_attachment(None, store, thread_id, "wrong-size.webp", webp + b"x")
    assert error.value.code == "INVALID_IMAGE"


def test_pdf_attachment_retains_existing_text_extraction(thread_store):
    reportlab = pytest.importorskip("reportlab.pdfgen.canvas")
    store, thread_id = thread_store
    output = io.BytesIO()
    canvas = reportlab.Canvas(output)
    canvas.drawString(72, 720, "Existing PDF extraction remains available")
    canvas.save()
    descriptor = media.ingest_thread_attachment(None, store, thread_id, "reference.pdf", output.getvalue())
    assert descriptor["kind"] == "document"
    blocks = media.build_attachment_content_blocks(store, thread_id, [descriptor["attachment_id"]])
    assert "Existing PDF extraction remains available" in blocks[0]["text"]


def test_image_claim_with_invalid_or_unsupported_magic_is_rejected(thread_store):
    store, thread_id = thread_store
    with pytest.raises(media.AttachmentError) as error:
        media.ingest_thread_attachment(None, store, thread_id, "fake.png", b"not really png")
    assert error.value.code == "UNSUPPORTED_TYPE"
    assert error.value.status_code == 415


def test_invalid_png_dimensions_and_oversize_payload_are_rejected(thread_store):
    store, thread_id = thread_store
    with pytest.raises(media.AttachmentError, match="dimensions"):
        media.ingest_thread_attachment(None, store, thread_id, "too-wide.png", _png(20_000, 1))
    with pytest.raises(media.AttachmentError) as error:
        media.ingest_thread_attachment(None, store, thread_id, "large.png",
                                       b"\x89PNG\r\n\x1a\n" + b"0" * media.MAX_IMAGE_BYTES)
    assert error.value.code == "ATTACHMENT_TOO_LARGE"
    assert error.value.status_code == 413


def test_known_nonvision_provider_gets_explicit_error_and_keeps_attachment(thread_store):
    store, thread_id = thread_store
    descriptor = media.ingest_thread_attachment(None, store, thread_id, "photo.png", _png())
    with pytest.raises(media.AttachmentError) as error:
        media.build_attachment_content_blocks(store, thread_id,
                                              [descriptor["attachment_id"]], supports_images=False)
    assert error.value.code == "VISION_UNSUPPORTED"
    assert "not analyzed" in error.value.message
    assert media.get_thread_attachments(store, thread_id)[0]["attachment_id"] == descriptor["attachment_id"]


def test_unknown_vision_support_is_not_silently_blocked(thread_store):
    store, thread_id = thread_store
    descriptor = media.ingest_thread_attachment(None, store, thread_id, "photo.png", _png())
    blocks = media.build_attachment_content_blocks(store, thread_id,
                                                   [descriptor["attachment_id"]], supports_images=None)
    assert blocks[-1]["type"] == "image"


def test_attachment_limits_and_document_suffix_validation(thread_store):
    store, thread_id = thread_store
    with pytest.raises(media.AttachmentError) as error:
        media.ingest_thread_attachment(None, store, thread_id, "payload.bin", b"data")
    assert error.value.code == "UNSUPPORTED_TYPE"

    ids = []
    for index in range(media.MAX_ATTACHMENTS_PER_TURN + 1):
        ids.append(media.ingest_thread_attachment(None, store, thread_id, f"{index}.txt", b"x")["attachment_id"])
    with pytest.raises(media.AttachmentError) as error:
        media.build_attachment_content_blocks(store, thread_id, ids)
    assert error.value.code == "TOO_MANY_ATTACHMENTS"
