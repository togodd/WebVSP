"""ISA standard atmosphere: turn a speed into Mach, Reynolds and dynamic pressure.

VSPAERO takes MachStart and ReCref directly, but a design task starts from a speed and an
altitude. Deriving those without the local speed of sound and viscosity is guesswork, so
this module does the standard-atmosphere arithmetic explicitly.
"""
from __future__ import annotations

import math
from dataclasses import dataclass

G0 = 9.80665
R_AIR = 287.05287
GAMMA = 1.4
T0 = 288.15
P0 = 101325.0
RHO0 = 1.225
LAPSE = 0.0065
TROPOPAUSE_M = 11000.0
T_TROPOPAUSE = T0 - LAPSE * TROPOPAUSE_M
P_TROPOPAUSE = P0 * (T_TROPOPAUSE / T0) ** (G0 / (R_AIR * LAPSE))
SUTHERLAND_C = 110.4
SUTHERLAND_MU0 = 1.716e-5
SUTHERLAND_T0 = 273.15


class AtmosphereError(ValueError):
    """The requested state is outside the standard-atmosphere model."""


def _temperature(altitude: float) -> float:
    if altitude <= TROPOPAUSE_M:
        return T0 - LAPSE * altitude
    return T_TROPOPAUSE  # isothermal above the tropopause


def standard_atmosphere(altitude_m: float) -> dict[str, float]:
    """Temperature, pressure, density and speed of sound at an ISA altitude."""
    if not math.isfinite(altitude_m) or altitude_m < -500 or altitude_m > 20000:
        raise AtmosphereError("altitude_m must be between -500 and 20000 m")
    if altitude_m <= TROPOPAUSE_M:
        temperature = T0 - LAPSE * altitude_m
        pressure = P0 * (temperature / T0) ** (G0 / (R_AIR * LAPSE))
    else:
        temperature = T_TROPOPAUSE
        pressure = P_TROPOPAUSE * math.exp(-G0 * (altitude_m - TROPOPAUSE_M) / (R_AIR * T_TROPOPAUSE))
    density = pressure / (R_AIR * temperature)
    sound = math.sqrt(GAMMA * R_AIR * temperature)
    viscosity = SUTHERLAND_MU0 * (temperature / SUTHERLAND_T0) ** 1.5 * (SUTHERLAND_T0 + SUTHERLAND_C) / (temperature + SUTHERLAND_C)
    return {"altitude_m": altitude_m, "temperature_k": temperature, "pressure_pa": pressure,
            "density_kg_m3": density, "sound_speed_mps": sound, "viscosity_pa_s": viscosity}


def flight_state(altitude_m: float, speed_mps: float, cref_m: float | None = None) -> dict[str, float]:
    """Mach, Reynolds number (per metre or for cref) and dynamic pressure."""
    if not math.isfinite(speed_mps) or speed_mps < 0:
        raise AtmosphereError("speed_mps must be a finite, non-negative speed")
    state = standard_atmosphere(altitude_m)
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
