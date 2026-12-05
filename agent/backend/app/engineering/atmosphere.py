"""Geopotential SI flight conditions using ICAO 1993 ambiance."""

from math import isfinite, sqrt

from ambiance import Atmosphere
from ambiance.ambiance import CONST


def standard_atmosphere(altitude_m: float, delta_temperature_k: float = 0.) -> dict[str, float]:
    """Preserve the engineering input convention of geopotential metres and ISA offset."""
    if not isfinite(altitude_m) or not -500 <= altitude_m <= 84852:
        raise ValueError('altitude_m must be between -500 and 84852 geopotential m')
    if not isfinite(delta_temperature_k) or not -100 <= delta_temperature_k <= 100:
        raise ValueError('delta_temperature_k must be finite within -100..100 K')
    isa = Atmosphere(Atmosphere.geop2geom_height(altitude_m))
    pressure = float(isa.pressure[0])
    temperature = float(isa.temperature[0]) + delta_temperature_k
    return {
        'altitude_m': altitude_m,
        'delta_temperature_k': delta_temperature_k,
        'temperature_k': temperature,
        'pressure_pa': pressure,
        'density_kg_m3': pressure / (CONST.R * temperature),
        'sound_speed_mps': sqrt(CONST.kappa * CONST.R * temperature),
        'viscosity_pa_s': CONST.beta_s * temperature**1.5 / (temperature + CONST.S),
    }
