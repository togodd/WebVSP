"""Design limits."""

from __future__ import annotations

import re
from typing import Annotated

from pydantic import StringConstraints

_BASE_TYPE = "design_base_vsp3"


_CANDIDATE_TYPE = "design_candidate_vsp3"


CANDIDATE_TYPE = _CANDIDATE_TYPE


_MAX_BYTES = (
    32 * 1024 * 1024
)  # Native snapshots are chunked above 3 MiB; this bounds artifact assembly.


_MAX_OPERATIONS = 128  # Keep in sync with designBridge.ts.


_SHA256 = re.compile(r"[a-f0-9]{64}")


_Name = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=64)
]


_LocalRef = Annotated[str, StringConstraints(pattern=r"^[A-Za-z][A-Za-z0-9_-]{0,31}$")]


_ANALYSIS_READBACK_KEYS = frozenset(
    {
        "MachStart",
        "BetaStart",
        "ReCref",
        "Vinf",
        "Rho",
        "Sref",
        "bref",
        "cref",
        "Xcg",
        "Ycg",
        "Zcg",
        "WakeNumIter",
        "RefFlag",
    }
)
