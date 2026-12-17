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
    "tailsitter_prop",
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

_AIRFRAME_TOPOLOGY_ALIASES: dict[str, str] = {
    "conventional_tail": "conventional",
    "tube_and_wing": "conventional",
    "t_tail": "conventional",
    "cruciform": "conventional",
    "twin_tail": "conventional",
    "canard_delta": "canard",
    "delta_canard": "canard",
    "flying_wing": "tailless_flying_wing",
    "tailless": "tailless_flying_wing",
    "blended_wing_body": "bwb",
    "blended_wing": "bwb",
    "blended_wing_body_vtail": "vtail_ucav",
    "bwb_vtail": "vtail_ucav",
    "ucav": "vtail_ucav",
    "stealth_vtail": "vtail_ucav",
    "vtail": "vtail_ucav",
    "v_tail": "vtail_ucav",
    "tailsitter": "tailsitter_wing",
    "rotorcraft": "rotary_wing",
    "helicopter": "rotary_wing",
    "multicopter": "rotary_wing",
}
_VTOL_MODE_ALIASES: dict[str, str] = {
    "ctol": "none_ctol",
    "none": "none_ctol",
    "conventional": "none_ctol",
    "fixed_wing": "none_ctol",
    "runway": "none_ctol",
    "lift_and_cruise": "lift_cruise",
    "lift_plus_cruise": "lift_cruise",
    "tiltrotor": "tiltrotor_tiltwing",
    "tiltwing": "tiltrotor_tiltwing",
    "tilt_rotor": "tiltrotor_tiltwing",
    "tilt_wing": "tiltrotor_tiltwing",
    "multirotor": "multicopter",
    "quadcopter": "multicopter",
    "tailsitter": "tailsitter_ducted",
    "ducted_tailsitter": "tailsitter_ducted",
    "tailsitter_open_prop": "tailsitter_prop",
    "open_prop_tailsitter": "tailsitter_prop",
    "twin_prop_tailsitter": "tailsitter_prop",
    "quad_tailsitter": "tailsitter_prop",
    "prop_tailsitter": "tailsitter_prop",
    "jet_vtol": "jet_vtol_vectored",
    "vectored_thrust": "jet_vtol_vectored",
}
_PROPULSION_ARCH_ALIASES: dict[str, str] = {
    "electric": "electric_prop",
    "battery_electric": "electric_prop",
    "electric_propeller": "electric_prop",
    "electric_propulsion": "electric_prop",
    "electric_tiltrotor": "electric_prop",
    "tiltrotor": "electric_prop",
    "piston": "piston_prop",
    "piston_propeller": "piston_prop",
    "pusher_prop": "piston_prop",
    "hybrid": "hybrid_parallel",
    "hybrid_electric": "hybrid_parallel",
    "series_hybrid": "hybrid_series",
    "parallel_hybrid": "hybrid_parallel",
    "single_turbofan": "turbofan",
    "twin_turbofan": "turbofan",
    "single_engine_turbofan": "turbofan",
    "single_engine_dorsal_inlet": "turbofan",
    "jet": "turbojet",
    "afterburning_turbojet": "turbojet_afterburner",
    "afterburning_turbofan": "turbojet_afterburner",
    "twin_afterburning_turbofan": "turbojet_afterburner",
    "afterburner": "turbojet_afterburner",
    "glider": "unpowered",
    "sailplane": "unpowered",
    "none": "unpowered",
}
_SPEED_REGIME_ALIASES: dict[str, str] = {
    "subsonic": "low_subsonic",
    "low_speed": "low_subsonic",
    "transonic": "high_subsonic_transonic",
    "high_subsonic": "high_subsonic_transonic",
    "mach_transonic": "high_subsonic_transonic",
}
_AIRCRAFT_CLASS_ALIASES: dict[str, str] = {
    "drone": "uav",
    "cargo_uav": "uav",
    "uas": "uav",
    "ucav": "uav",
    "combat_uav": "uav",
    "stealth_uav": "uav",
    "recon_uav": "uav",
    "fighter": "supersonic",
    "light_fighter": "supersonic",
    "jet_fighter": "supersonic",
    "sailplane": "glider",
    "airliner": "transport",
    "cargo": "transport",
    "vtol": "evtol",
    "uam": "evtol",
    "air_taxi": "evtol",
    "rotorcraft": "helicopter",
    "general_aviation": "ga",
}
_PROPULSION_TYPE_ALIASES: dict[str, str] = {
    "battery_electric": "electric",
    "electric_prop": "electric",
    "piston": "fuel",
    "turboprop": "fuel",
    "turbofan": "fuel",
    "turbojet": "fuel",
    "jet": "fuel",
    "jet_fuel": "fuel",
    "turbine": "fuel",
    "hybrid_electric": "hybrid",
    "glider": "unpowered",
}

_TAXONOMY_ALIAS_TABLES: dict[str, dict[str, str]] = {
    "airframe_topology": _AIRFRAME_TOPOLOGY_ALIASES,
    "vtol_mode": _VTOL_MODE_ALIASES,
    "propulsion_architecture": _PROPULSION_ARCH_ALIASES,
    "speed_regime": _SPEED_REGIME_ALIASES,
    "aircraft_class": _AIRCRAFT_CLASS_ALIASES,
    "propulsion_type": _PROPULSION_TYPE_ALIASES,
}


def _canonical_token(raw: str) -> str:
    return raw.strip().lower().replace("-", "_").replace(" ", "_").replace("/", "_")


def _fallback_propulsion_arch(tok: str) -> str:
    if "hybrid" in tok:
        return "hybrid_series" if "series" in tok else "hybrid_parallel"
    if "afterburn" in tok:
        return "turbojet_afterburner"
    if "turbofan" in tok:
        return "turbofan"
    if "turboprop" in tok:
        return "turboprop"
    if "turbojet" in tok or "jet" in tok:
        return "turbojet"
    if "ducted" in tok or "edf" in tok:
        return "ducted_fan"
    if "piston" in tok:
        return "piston_prop"
    if "electric" in tok or "battery" in tok or "tiltrotor" in tok:
        return "electric_prop"
    return tok


_CANONICAL_AIRCRAFT_CLASSES = frozenset({
    "ga", "uav", "transport", "evtol", "glider", "helicopter", "airship", "supersonic", "hybrid", "custom",
})


def _fallback_aircraft_class(tok: str) -> str:
    if "evtol" in tok or "uam" in tok:
        return "evtol"
    if "uav" in tok or "ucav" in tok or "uas" in tok or "drone" in tok:
        return "uav"
    if "fighter" in tok or "supersonic" in tok:
        return "supersonic"
    if "vtol" in tok:
        return "evtol"
    if "glider" in tok or "sailplane" in tok:
        return "glider"
    if "heli" in tok or "rotorcraft" in tok:
        return "helicopter"
    if "transport" in tok or "airliner" in tok:
        return "transport"
    if "hybrid" in tok:
        return "hybrid"
    return tok


def _fallback_airframe_topology(tok: str) -> str:
    if "bwb" in tok or "blended_wing" in tok:
        return "vtail_ucav" if ("vtail" in tok or "v_tail" in tok) else "bwb"
    if "flying_wing" in tok or "tailless" in tok:
        return "tailless_flying_wing"
    if "canard" in tok:
        return "canard"
    if "tailsitter" in tok:
        return "tailsitter_wing"
    if "vtail" in tok or "v_tail" in tok or "ucav" in tok:
        return "vtail_ucav"
    if "heli" in tok or "multicopter" in tok or "quadcopter" in tok or "rotary" in tok:
        return "rotary_wing"
    if any(k in tok for k in ("tiltrotor", "tilt_rotor", "tiltwing", "tilt_wing", "conventional", "high_wing")):
        return "conventional"
    return tok


def normalize_taxonomy_fields(data: Any) -> Any:
    """Normalize case, punctuation, and unambiguous aerospace synonyms into canonical taxonomy tokens."""
    if not isinstance(data, dict):
        return data
    out: dict[str, Any] | None = None
    for field, aliases in _TAXONOMY_ALIAS_TABLES.items():
        val = data.get(field)
        if not isinstance(val, str):
            continue
        tok = _canonical_token(val)
        mapped = aliases.get(tok, tok)
        if field == "propulsion_architecture" and mapped not in PROPULSION_ARCHITECTURES:
            mapped = _fallback_propulsion_arch(mapped)
        elif field == "aircraft_class" and mapped not in _CANONICAL_AIRCRAFT_CLASSES:
            mapped = _fallback_aircraft_class(mapped)
        elif field == "airframe_topology" and mapped not in AIRFRAME_TOPOLOGIES:
            mapped = _fallback_airframe_topology(mapped)
        if mapped != val:
            if out is None:
                out = dict(data)
            out[field] = mapped
    eng_raw = (out if out is not None else data).get("engine_type")
    if isinstance(eng_raw, str):
        eng_tok = _canonical_token(eng_raw)
        mapped_eng: str | None = eng_raw
        if eng_tok in {"", "none", "electric", "electric_prop", "ducted_fan", "electric_motor", "motor", "battery", "unpowered", "glider"}:
            mapped_eng = None
        elif eng_tok in {"turbofan", "turbojet", "turbojet_afterburner", "afterburning_turbofan", "afterburning_turbojet"}:
            mapped_eng = "jet"
        elif eng_tok in {"piston_prop", "recipro", "reciprocating"}:
            mapped_eng = "piston"
        if mapped_eng != eng_raw:
            if out is None:
                out = dict(data)
            out["engine_type"] = mapped_eng
    return out if out is not None else data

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
    if vtol_mode in {"tailsitter_ducted", "tailsitter_prop"}:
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
    if vtol_mode == "tailsitter_prop":
        return "electric_prop"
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
    src = normalize_taxonomy_fields(spec) if isinstance(spec, dict) else {}
    fb = normalize_taxonomy_fields(fallback_profile) if isinstance(fallback_profile, dict) else {}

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
