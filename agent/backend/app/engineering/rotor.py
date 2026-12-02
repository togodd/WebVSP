"""Ideal momentum-theory hover power in SI."""
from __future__ import annotations

import math


def ideal_hover_power(thrust_n: float, density_kg_m3: float, disk_area_m2: float) -> float:
    """Induced power for one equivalent, uniformly loaded actuator disk."""
    return thrust_n**1.5 / math.sqrt(2 * density_kg_m3 * disk_area_m2)
