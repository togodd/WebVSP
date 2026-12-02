"""ISA standard atmosphere: turn a speed into Mach, Reynolds and dynamic pressure.

VSPAERO takes MachStart and ReCref directly, but a design task starts from a speed and an
altitude. Deriving those without the local speed of sound and viscosity is guesswork, so
this module does the standard-atmosphere arithmetic explicitly.
"""
from __future__ import annotations

import math

G0 = 9.80665
R_AIR = 287.05287
GAMMA = 1.4
T0 = 288.15
P0 = 101325.0
LAPSE = 0.0065
TROPOPAUSE_M = 11000.0
T_TROPOPAUSE = T0 - LAPSE * TROPOPAUSE_M
P_TROPOPAUSE = P0 * (T_TROPOPAUSE / T0) ** (G0 / (R_AIR * LAPSE))
SUTHERLAND_C = 110.4
SUTHERLAND_MU0 = 1.716e-5
SUTHERLAND_T0 = 273.15


class AtmosphereError(ValueError):
    """The requested state is outside the standard-atmosphere model."""


# Layer bases in geopotential metres, lapse rate K/m (USSA 1976 lower atmosphere).
_LAYERS = [(0., -.0065), (11000., 0.), (20000., .001), (32000., .0028),
           (47000., 0.), (51000., -.0028), (71000., -.002)]


def standard_atmosphere(altitude_m: float, delta_temperature_k: float = 0.) -> dict[str, float]:
    """Geopotential altitude -500..84852 m; delta-T changes density, not ISA pressure."""
    if not math.isfinite(altitude_m) or not -500 <= altitude_m <= 84852:
        raise AtmosphereError('altitude_m must be between -500 and 84852 geopotential m')
    if not math.isfinite(delta_temperature_k) or not -100 <= delta_temperature_k <= 100:
        raise AtmosphereError('delta_temperature_k must be finite within -100..100 K')
    temperature, pressure = T0, P0
    for i, (base, lapse) in enumerate(_LAYERS):
        top = _LAYERS[i + 1][0] if i + 1 < len(_LAYERS) else 84852.
        end = min(altitude_m, top)
        height = end - base
        new_temperature = temperature + lapse * height
        pressure *= (new_temperature / temperature) ** (-G0 / (R_AIR * lapse)) if lapse else math.exp(-G0 * height / (R_AIR * temperature))
        temperature = new_temperature
        if altitude_m <= top:
            break
    temperature += delta_temperature_k
    density = pressure / (R_AIR * temperature)
    sound = math.sqrt(GAMMA * R_AIR * temperature)
    viscosity = SUTHERLAND_MU0 * (temperature / SUTHERLAND_T0) ** 1.5 * (SUTHERLAND_T0 + SUTHERLAND_C) / (temperature + SUTHERLAND_C)
    return {"altitude_m": altitude_m, "delta_temperature_k": delta_temperature_k, "temperature_k": temperature, "pressure_pa": pressure,
            "density_kg_m3": density, "sound_speed_mps": sound, "viscosity_pa_s": viscosity}


def flight_state(altitude_m: float, speed_mps: float, cref_m: float | None = None, delta_temperature_k: float = 0.) -> dict[str, float]:
    """Mach, Reynolds number (per metre or for cref) and dynamic pressure."""
    if not math.isfinite(speed_mps) or speed_mps < 0:
        raise AtmosphereError("speed_mps must be a finite, non-negative speed")
    state = standard_atmosphere(altitude_m, delta_temperature_k)
    mach = speed_mps / state["sound_speed_mps"]
    reynolds = state["density_kg_m3"] * speed_mps / state["viscosity_pa_s"]  # per metre
    result = {**{key: _round(value) for key, value in state.items()},
              "speed_mps": _round(speed_mps), "mach": _round(mach),
              "re_per_m": _round(reynolds),
              "dynamic_pressure_pa": _round(0.5 * state["density_kg_m3"] * speed_mps ** 2)}
    if cref_m is not None:
        if not math.isfinite(cref_m) or cref_m <= 0:
            raise AtmosphereError("cref_m must be a positive length")
        result["cref_m"] = _round(cref_m)
        result["reynolds"] = _round(reynolds * cref_m)
    return result


def _round(value: float) -> float:
    return round(value, 6)
