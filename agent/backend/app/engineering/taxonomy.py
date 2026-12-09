"""Single-source four-dimensional orthogonal aircraft taxonomy (Phase P1-C).

Decouples airframe topology, VTOL mode, propulsion architecture, and speed regime
while preserving 100% backwards compatibility with the legacy `VehicleClass` (10)
and `VehiclePropulsion` (6) identifiers stored in existing SQLite ledgers.
"""
from __future__ import annotations

from typing import Any, Literal, get_args

AirframeTopology = Literal[
    "conventional",
    "canard",
    "tailless_flying_wing",
    "bwb",
    "vtail_ucav",
    "tailsitter_wing",
    "rotary_wing",
]
VtolMode = Literal[
    "none_ctol",
    "lift_cruise",
    "tiltrotor_tiltwing",
    "multicopter",
    "tailsitter_ducted",
    "jet_vtol_vectored",
    "helicopter",
]
PropulsionArchitecture = Literal[
    "electric_prop",
    "piston_prop",
    "turboprop",
    "ducted_fan",
    "turbofan",
    "turbojet",
    "turbojet_afterburner",
    "hybrid_series",
    "hybrid_parallel",
    "unpowered",
]
SpeedRegime = Literal[
    "low_subsonic",
    "high_subsonic_transonic",
    "supersonic",
]

AIRFRAME_TOPOLOGIES: tuple[str, ...] = get_args(AirframeTopology)
VTOL_MODES: tuple[str, ...] = get_args(VtolMode)
PROPULSION_ARCHITECTURES: tuple[str, ...] = get_args(PropulsionArchitecture)
SPEED_REGIMES: tuple[str, ...] = get_args(SpeedRegime)

_NO_HTAIL_TOPOLOGIES = frozenset({"tailless_flying_wing", "bwb", "vtail_ucav", "rotary_wing"})
_NO_VTAIL_TOPOLOGIES = frozenset({"tailless_flying_wing", "bwb", "rotary_wing"})


def has_horizontal_tail(topology: str) -> bool:
    """Return False for tailless flying wings, BWBs, V-tail UCAVs, and rotary-wing airframes."""
    return str(topology).strip().lower() not in _NO_HTAIL_TOPOLOGIES


def has_vertical_tail(topology: str) -> bool:
    """Return False for pure tailless flying wings, BWBs, and rotary-wing airframes."""
    return str(topology).strip().lower() not in _NO_VTAIL_TOPOLOGIES


def is_wingless(topology: str, vtol_mode: str) -> bool:
    """Return True for pure rotary-wing / multicopter / helicopter configurations without a main wing."""
    topo = str(topology).strip().lower()
    vtol = str(vtol_mode).strip().lower()
    return topo == "rotary_wing" or vtol in {"multicopter", "helicopter"}


def is_vtol(vtol_mode: str) -> bool:
    """Return True when the configuration performs vertical takeoff and landing."""
    return str(vtol_mode).strip().lower() != "none_ctol"


def _infer_speed_regime(cruise_mach: float, aircraft_class: str) -> str:
    if aircraft_class == "supersonic" or cruise_mach >= 1.05:
        return "supersonic"
    if cruise_mach >= 0.60:
        return "high_subsonic_transonic"
    return "low_subsonic"


def _infer_topology(aircraft_class: str, vtol_mode: str | None) -> str:
    if vtol_mode == "tailsitter_ducted":
        return "tailsitter_wing"
    if vtol_mode in {"multicopter", "helicopter"} or aircraft_class == "helicopter":
        return "rotary_wing"
    return "conventional"


def _infer_vtol_mode(aircraft_class: str, propulsion_type: str, n_rotors: int | None) -> str:
    if aircraft_class == "helicopter":
        return "multicopter" if (n_rotors is not None and n_rotors >= 2) else "helicopter"
    if aircraft_class == "evtol" or propulsion_type == "evtol":
        return "lift_cruise"
    return "none_ctol"


def _infer_propulsion_architecture(
    aircraft_class: str,
    propulsion_type: str,
    engine_type: str | None,
    cruise_mach: float,
    vtol_mode: str,
) -> str:
    if propulsion_type == "unpowered" or aircraft_class == "glider":
        return "unpowered"
    if vtol_mode == "tailsitter_ducted":
        return "ducted_fan"
    if vtol_mode == "jet_vtol_vectored":
        return "turbojet"
    if propulsion_type == "hybrid" or aircraft_class == "hybrid":
        return "hybrid_parallel"
    if propulsion_type in {"electric", "evtol"}:
        return "electric_prop"
    if propulsion_type == "fuel":
        if engine_type == "turboprop":
            return "turboprop"
        if engine_type == "piston":
            return "piston_prop"
        if engine_type == "jet" or aircraft_class == "supersonic" or cruise_mach >= 0.55:
            return "turbojet_afterburner" if (aircraft_class == "supersonic" or cruise_mach >= 1.2) else "turbofan"
        return "piston_prop"
    return "electric_prop"


def resolve_vehicle_taxonomy(
    spec: dict[str, Any] | None = None,
    *,
    fallback_profile: dict[str, Any] | None = None,
    cruise_mach: float | None = None,
) -> dict[str, Any]:
    """Resolve explicit or legacy-inferred 4D vehicle taxonomy without breaking legacy callers."""
    src = spec or {}
    fb = fallback_profile or {}

    def _pick(key: str, default: Any = None) -> Any:
        val = src.get(key)
        if val is not None:
            return val
        fb_val = fb.get(key)
        return fb_val if fb_val is not None else default

    ac_class = str(_pick("aircraft_class", "ga")).strip().lower()
    prop_type = str(_pick("propulsion_type", "electric")).strip().lower()
    eng_raw = _pick("engine_type")
    engine_type = str(eng_raw).strip().lower() if eng_raw is not None else None
    n_rotors_raw = _pick("n_rotors")
    n_rotors = int(n_rotors_raw) if isinstance(n_rotors_raw, (int, float)) and not isinstance(n_rotors_raw, bool) else None
    mach_val = (
        float(cruise_mach)
        if cruise_mach is not None
        else float(_pick("cruise_mach", 0.18))
    )

    explicit_vtol = _pick("vtol_mode")
    vtol_mode = str(explicit_vtol).strip().lower() if explicit_vtol is not None else _infer_vtol_mode(ac_class, prop_type, n_rotors)
    if vtol_mode not in VTOL_MODES:
        raise ValueError(f"Unsupported vtol_mode {vtol_mode!r}; expected one of {VTOL_MODES}")

    explicit_topo = _pick("airframe_topology")
    topology = str(explicit_topo).strip().lower() if explicit_topo is not None else _infer_topology(ac_class, vtol_mode)
    if topology not in AIRFRAME_TOPOLOGIES:
        raise ValueError(f"Unsupported airframe_topology {topology!r}; expected one of {AIRFRAME_TOPOLOGIES}")

    explicit_prop = _pick("propulsion_architecture")
    prop_arch = (
        str(explicit_prop).strip().lower()
        if explicit_prop is not None
        else _infer_propulsion_architecture(ac_class, prop_type, engine_type, mach_val, vtol_mode)
    )
    if prop_arch not in PROPULSION_ARCHITECTURES:
        raise ValueError(f"Unsupported propulsion_architecture {prop_arch!r}; expected one of {PROPULSION_ARCHITECTURES}")

    explicit_speed = _pick("speed_regime")
    speed_regime = (
        str(explicit_speed).strip().lower()
        if explicit_speed is not None
        else _infer_speed_regime(mach_val, ac_class)
    )
    if speed_regime not in SPEED_REGIMES:
        raise ValueError(f"Unsupported speed_regime {speed_regime!r}; expected one of {SPEED_REGIMES}")

    return {
        "airframe_topology": topology,
        "vtol_mode": vtol_mode,
        "propulsion_architecture": prop_arch,
        "speed_regime": speed_regime,
        "has_horizontal_tail": has_horizontal_tail(topology),
        "has_vertical_tail": has_vertical_tail(topology),
        "is_wingless": is_wingless(topology, vtol_mode),
        "is_vtol": is_vtol(vtol_mode),
    }
