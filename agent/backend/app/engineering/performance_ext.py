"""Cross-configuration conceptual performance facade (Phase A · M4 / C4).

Re-exports modular solvers for the four C4 vehicle regimes:
  - Glider: `performance_glider.py`
  - Helicopter: `performance_helicopter.py`
  - Parallel Hybrid: `performance_hybrid.py`
  - Supersonic: `performance_supersonic.py`
  - Shared ISA atmosphere & Breguet range helpers: `atmosphere.py`
"""
from __future__ import annotations

from .atmosphere import (
    FUEL_LHV_WH_KG as FUEL_LHV_WH_KG,
    G0 as G0,
    RHO0 as RHO0,
    electric_battery_range_km as electric_battery_range_km,
    fuel_breguet_range_km as fuel_breguet_range_km,
    isa_atmosphere as isa_atmosphere,
)
from .performance_glider import (
    analyze_glider_performance as analyze_glider_performance,
)
from .performance_helicopter import (
    _heli_shaft_power_w as _heli_shaft_power_w,
    analyze_helicopter_performance as analyze_helicopter_performance,
)
from .performance_hybrid import (
    analyze_hybrid_performance as analyze_hybrid_performance,
)
from .performance_supersonic import (
    _supersonic_cd_wave as _supersonic_cd_wave,
    _supersonic_k as _supersonic_k,
    analyze_supersonic_performance as analyze_supersonic_performance,
)

R_AIR = 287.05287
GAMMA_AIR = 1.4
T0 = 288.15
P0 = 101325.0
