"""Design snapshot decoding and host receipt validation."""

from __future__ import annotations

import base64
import binascii
import hashlib

from .common import ScopeError
from .limits import _MAX_BYTES, _SHA256


def _invalid_host(effect: str = "no_change", detail: str = "") -> ScopeError:
    message = "The browser did not provide a valid native design receipt."
    if detail:
        message = f"{message} ({detail})"
    return ScopeError(
        "INVALID_HOST_RESPONSE",
        message,
        "Inspect the originating browser and do not retry an uncertain write.",
        effect=effect,
    )


def _decode(encoded: str, digest: str) -> bytes:
    if not _SHA256.fullmatch(digest) or not encoded or len(encoded) > 4 * ((_MAX_BYTES + 2) // 3):
        raise _invalid_host()
    try:
        data = base64.b64decode(encoded, validate=True)
    except (ValueError, binascii.Error) as error:
        raise _invalid_host() from error
    if not data or len(data) > _MAX_BYTES or hashlib.sha256(data).hexdigest() != digest:
        raise _invalid_host()
    return data
