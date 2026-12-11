"""Core frozen-snapshot and geometry-section schemas."""

from __future__ import annotations

from pydantic import Field

from .common import Identifier, Strict
from .limits import _Name


class Snapshot(Strict):
    model_ref: Identifier | None = Field(
        default=None,
        description="Optional model_ref; omitted freezes the current bound tab's live model.",
    )
    name: _Name | None = Field(default=None, description="Optional label for the frozen base.")


class Section(Strict):
    surface_index: int = Field(default=0, ge=0, le=999)
    section_index: int = Field(
        ge=0,
        le=999,
        description="Zero-based native station index, including wing station 0.",
    )
