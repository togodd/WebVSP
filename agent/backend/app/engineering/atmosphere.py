"""Unified ISA 1976 atmosphere (ambiance) & shared propulsion/range physics primitives."""
from __future__ import annotations

from math import log

from ambiance import Atmosphere

G0 = 9.80665
RHO0 = float(Atmosphere(0.0).density[0])
FUEL_LHV_WH_KG = 11900.0  # Jet-A / Avgas lower heating value (~42.8 MJ/kg)


def isa_atmosphere(altitude_m: float) -> dict[str, float]:
    """US/ICAO Standard Atmosphere 1976 via `ambiance` (valid -5 km to 80 km)."""
    h = max(-5000.0, min(80000.0, float(altitude_m)))
    atm = Atmosphere(h)
    temp = float(atm.temperature[0])
    pres = float(atm.pressure[0])
    rho = float(atm.density[0])
    a = float(atm.speed_of_sound[0])
    return {
        "altitude_m": h,
        "T_k": temp,
        "p_pa": pres,
        "rho_kg_m3": rho,
        "a_m_s": a,
        "sigma": rho / RHO0,
    }


def core_lapse(engine_type: str, sigma: float) -> float:
    """Unified altitude thrust/power lapse factor with 11 km stratosphere break for jets."""
    s = max(0.01, float(sigma))
    eng = (engine_type or "piston").strip().lower()
    if eng == "piston":
        return max(0.0, (s - 0.117) / 0.883)
    if eng == "jet":
        sigma_11 = 0.29708
        return (s ** 0.70) if s >= sigma_11 else (sigma_11 ** 0.70) * (s / sigma_11)
    return s ** 0.85


def propulsion_lapse(
    propulsion_type: str,
    engine_type: str | None,
    sigma: float,
    *,
    hybrid_power_ratio: float = 0.35,
) -> float:
    """Unified sea-level-to-altitude lapse factor across all 5 propulsion architectures."""
    prop = (propulsion_type or "electric").strip().lower()
    if prop in {"electric", "evtol", "unpowered"}:
        return 1.0
    eng = (engine_type or ("jet" if prop == "fuel" else "turboprop")).strip().lower()
    base = core_lapse(eng, sigma)
    if prop == "hybrid":
        hp = min(max(float(hybrid_power_ratio), 0.0), 0.95)
        return hp * 1.0 + (1.0 - hp) * base
    return base


def fuel_breguet_range_km(
    w_start_kg: float,
    w_end_kg: float,
    v_cruise_m_s: float,
    ld_cruise: float,
    engine_type: str,
    tsfc_kg_n_hr: float,
    bsfc_kg_kw_hr: float,
    eta_p: float,
) -> float:
    if w_start_kg <= w_end_kg or w_end_kg <= 0 or ld_cruise <= 0 or v_cruise_m_s <= 0:
        return 0.0
    ratio = w_start_kg / w_end_kg
    if engine_type == "jet":
        c_t = tsfc_kg_n_hr / 3600.0
        if c_t <= 0:
            return 0.0
        range_m = (v_cruise_m_s / (G0 * c_t)) * ld_cruise * log(ratio)
    else:
        c_p = bsfc_kg_kw_hr / (1000.0 * 3600.0)
        if c_p <= 0 or eta_p <= 0:
            return 0.0
        range_m = (eta_p / (G0 * c_p)) * ld_cruise * log(ratio)
    return max(0.0, range_m / 1000.0)


def electric_battery_range_km(
    battery_kg: float,
    mtow_kg: float,
    ld_cruise: float,
    specific_energy_wh_kg: float,
    eta_total: float,
    reserve_fraction: float,
    hover_energy_wh: float = 0.0,
) -> float:
    if battery_kg <= 0 or mtow_kg <= 0 or ld_cruise <= 0:
        return 0.0
    usable_wh = max(0.0, battery_kg * specific_energy_wh_kg * (1.0 - reserve_fraction) - hover_energy_wh)
    usable_j = usable_wh * 3600.0
    range_m = (usable_j * eta_total * ld_cruise) / (mtow_kg * G0)
    return max(0.0, range_m / 1000.0)
