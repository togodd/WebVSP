"""Frozen design base & snapshot capture operations."""

from __future__ import annotations

import base64
import binascii
import hashlib
from tempfile import SpooledTemporaryFile
from typing import Any

from app.agent3.models import ToolResult

from .common import ScopeError, _bind_model, _result
from .limits import _BASE_TYPE, _MAX_BYTES
from .operation_schemas import Snapshot
from .receipt_schemas import NativeSnapshot, SnapshotChunk
from .request_schemas import BlankBase, NewBase
from .validation import _decode, _invalid_host

_SNAPSHOT_CHUNK = 1024 * 1024


class OperationsTools:
    def _snapshot_bytes(self, receipt: Any) -> bytes:
        """Inline bytes for small receipts; bounded page reads for large ones."""
        encoded = getattr(receipt, "snapshot_base64", None)
        if encoded:
            return _decode(encoded, receipt.snapshot_sha256)
        digest = receipt.snapshot_sha256
        size = getattr(receipt, "snapshot_size", None)
        if not isinstance(size, int) or not 0 < size <= _MAX_BYTES:
            raise _invalid_host()
        try:
            existing = self.state.artifacts.read_bytes(digest)
        except OSError:
            existing = None
        if existing is not None and len(existing) == size and hashlib.sha256(existing).hexdigest() == digest:
            return existing
        hasher = hashlib.sha256()
        offset = 0
        # Spill large transfers to a temporary file instead of retaining every
        # base64 chunk and another full concatenation in the Agent runtime.
        with SpooledTemporaryFile(max_size=_SNAPSHOT_CHUNK) as output:
            while offset < size:
                length = min(_SNAPSHOT_CHUNK, size - offset)
                reply = self.browser("snapshot_read", {
                    "snapshot_sha256": digest, "offset": offset, "length": length,
                }, SnapshotChunk)
                if reply.size != size or len(reply.data_base64) > 4 * ((length + 2) // 3):
                    raise _invalid_host()
                try:
                    chunk = base64.b64decode(reply.data_base64, validate=True)
                except (ValueError, binascii.Error) as error:
                    raise _invalid_host() from error
                if len(chunk) != length or reply.eof != (offset + length == size):
                    raise _invalid_host()
                hasher.update(chunk)
                output.write(chunk)
                offset += length
            if hasher.hexdigest() != digest:
                raise _invalid_host()
            output.seek(0)
            return output.read()

    def snapshot(self, args: Snapshot) -> ToolResult:
        # The browser adapter captures the native file and checks identity + revision
        # before and after capture; the model_ref is validated before storing bytes.
        receipt: NativeSnapshot = self.browser("snapshot", {}, NativeSnapshot)
        if (
            receipt.identity.sessionId != receipt.context.sessionId
            or receipt.identity.sessionId != self.runtime._browser_session
        ):
            raise _invalid_host()
        bound_ref = _bind_model(self.project_id, receipt.identity)
        if args.model_ref is not None and args.model_ref != bound_ref:
            raise ScopeError(
                "STALE_MODEL",
                "The model reference no longer identifies the bound tab's model.",
                "Retry with snapshot_ref='live' to capture a fresh snapshot of the current model.",
            )
        result = {
            "base_revision": receipt.context.engineRevision,
            "model_ref": bound_ref,
            "model_name": receipt.model_name,
            **({"label": args.name} if args.name else {}),
            "geometry_count": receipt.geometry_count,
            "geometry_types": receipt.geometry_types,
        }
        model = self.live_model()
        if (
            model.identity != receipt.identity
            or model.context.engineRevision != receipt.context.engineRevision
        ):
            raise ScopeError(
                "STALE_MODEL",
                "The model changed between snapshot and geometry signature capture.",
                "Read the model again and take a new isolated snapshot.",
            )
        result["geometry_ids"] = [geom.id for geom in model.geometries]
        result["geometries"] = [
            {
                "id": geom.id,
                "name": geom.name,
                "type": geom.type,
                "parent_id": geom.parentId,
                "children": geom.childIds[:32],
            }
            for geom in model.geometries[:128]
        ]
        item = self.save(
            _BASE_TYPE,
            self._snapshot_bytes(receipt),
            {
                **result,
                "identity": receipt.identity.model_dump(),
            },
        )
        return _result(
            "Captured an isolated design base; the live model is unchanged",
            {
                **result,
                "base_ref": item.id,
                "snapshot_sha256": item.content_hash,
            },
            effect="committed",
        )

    def new_base(self, args: NewBase) -> ToolResult:
        """A genuinely empty native base, independent of the tab's current model."""
        receipt: BlankBase = self.browser("blank_base", {}, BlankBase)
        data = self._snapshot_bytes(receipt)
        description = {
            "source": "blank",
            "base_revision": 0,
            "model_ref": "blank",
            "model_name": args.name or "New model",
            "geometry_count": 0,
            "geometry_types": receipt.geometry_types,
            "identity": None,
        }
        item = self.save(_BASE_TYPE, data, description)
        return _result(
            "Created an empty isolated design base; the tab's current model was not read or changed",
            {
                "base_ref": item.id,
                "source": "blank",
                "snapshot_sha256": item.content_hash,
                "geometry_count": 0,
                "geometry_types": receipt.geometry_types,
                "hint": "Build candidates from this base_ref; promote the chosen one with fs_write(action='apply_live', candidate_ref=...).",
            },
            effect="committed",
        )
