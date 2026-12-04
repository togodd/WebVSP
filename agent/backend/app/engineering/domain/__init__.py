"""Shared engineering contracts; native .vsp3 remains the geometry authority."""
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field

Positive = Annotated[float, Field(gt=0)]
Nonnegative = Annotated[float, Field(ge=0)]
Efficiency = Annotated[float, Field(gt=0, le=1)]
Digest = Annotated[str, Field(pattern=r'^[0-9a-f]{64}$')]
StableID = Annotated[str, Field(pattern=r'^[a-z][a-z0-9_.-]{2,119}$')]


class Strict(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True, allow_inf_nan=False)
