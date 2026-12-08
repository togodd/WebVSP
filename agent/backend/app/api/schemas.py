"""Validated request bodies for the public project API."""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field

from app.domain.schemas import ProjectStatus, UnitSystem


class CreateProject(BaseModel):
    name: str = Field(min_length=1, max_length=160)
    description: str = Field(default="", max_length=2000)
    unit_system: UnitSystem = "si"


class UpdateProject(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=160)
    description: str | None = Field(default=None, max_length=2000)
    status: ProjectStatus | None = None
    unit_system: UnitSystem | None = None


class HostCall(BaseModel):
    api: str = Field(min_length=1)
    args: dict[str, Any] = Field(default_factory=dict)
