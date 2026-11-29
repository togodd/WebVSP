"""Validated request bodies for the public project API."""

from __future__ import annotations
from typing import Any
from pydantic import BaseModel, Field


class CreateProject(BaseModel):
    name: str = Field(min_length=1)
    description: str = ""


class HostCall(BaseModel):
    api: str = Field(min_length=1)
    args: dict[str, Any] = Field(default_factory=dict)
