"""Thin compatibility facade re-exporting multi-propulsion sizing and IPOPT Pareto modules."""
from .sizing import G, constraint_envelope, mission_closure, source_cards
from .sizing_opti import analytical_sensitivity, pareto_tradeoff

__all__ = [
    "G",
    "analytical_sensitivity",
    "constraint_envelope",
    "mission_closure",
    "pareto_tradeoff",
    "source_cards",
]
