"""Shared strict SI engineering input primitives."""
from typing import Annotated
from pydantic import BaseModel, ConfigDict, Field

Positive = Annotated[float, Field(gt=0, allow_inf_nan=False)]
Nonnegative = Annotated[float, Field(ge=0, allow_inf_nan=False)]
Efficiency = Annotated[float, Field(gt=0, le=1, allow_inf_nan=False)]


class Input(BaseModel):
    model_config = ConfigDict(strict=True, extra='forbid', allow_inf_nan=False)
