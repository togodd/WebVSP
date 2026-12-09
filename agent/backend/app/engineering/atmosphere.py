"""Unified ISA 1976 atmosphere (ambiance) & shared propulsion/range physics primitives."""
from __future__ import annotations

from dataclasses import dataclass
from functools import lru_cache
from math import isfinite, log, sqrt
from typing import Any

from ambiance import Atmosphere

G0 = 9.80665
RHO0 = float(Atmosphere(0.0).density[0])
FUEL_LHV_WH_KG = 11900.0  # Jet-A / Avgas lower heating value (~42.8 MJ/kg)
DEFAULT_HYBRID_POWER_RATIO = 0.25


@dataclass(frozen=True, slots=True)
class FlightPoint:
    """Single-source ISA 1976 flight condition derived from `ambiance`."""

    altitude_m: float
    speed_m_s: float
    T_k: float
    p_pa: float
    rho_kg_m3: float
    a_m_s: float
    sigma: float
    dynamic_pressure_pa: float
    mach: float


@lru_cache(maxsize=2048)
def _isa_cached(h_mm: int) -> tuple[float, float, float, float]:
    atm = Atmosphere(h_mm / 1000.0)
    return (
        float(atm.temperature[0]),
        float(atm.pressure[0]),
        float(atm.density[0]),
        float(atm.speed_of_sound[0]),
    )


def isa_atmosphere(altitude_m: float) -> dict[str, float]:
    """US/ICAO Standard Atmosphere 1976 via `ambiance` (valid -5 km to 80 km, 1 mm cached)."""
    raw_h = float(altitude_m)
    if not isfinite(raw_h):
        raise ValueError(f"altitude_m must be finite, got {altitude_m!r}")
    h = max(-5000.0, min(80000.0, raw_h))
    temp, pres, rho, a = _isa_cached(round(h * 1000.0))
    return {
        "altitude_m": h,
        "T_k": temp,
        "p_pa": pres,
        "rho_kg_m3": rho,
        "a_m_s": a,
        "sigma": rho / RHO0,
    }


def flight_point(altitude_m: float, speed_m_s: float) -> FlightPoint:
    """Canonical flight condition (density, speed of sound, dynamic pressure, Mach) via `ambiance`."""
    atm = isa_atmosphere(altitude_m)
    v = float(speed_m_s)
    rho = atm["rho_kg_m3"]
    a = atm["a_m_s"]
    return FlightPoint(
        altitude_m=atm["altitude_m"],
        speed_m_s=v,
        T_k=atm["T_k"],
        p_pa=atm["p_pa"],
        rho_kg_m3=rho,
        a_m_s=a,
        sigma=atm["sigma"],
        dynamic_pressure_pa=0.5 * rho * v * v,
        mach=v / max(a, 1e-6),
    )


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
    hybrid_power_ratio: float = DEFAULT_HYBRID_POWER_RATIO,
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


def effective_tsfc_kg_n_hr(
    params: dict[str, Any], speed_m_s: float, propulsive_efficiency: float
) -> tuple[float, bool]:
    """Return `(equivalent_tsfc [kg/(N*hr)], uses_bsfc)` across jet/turboprop/piston engines."""
    engine_type = (params.get("engine_type") or "").strip().lower()
    bsfc = params.get("bsfc_kg_kw_hr")
    tsfc = params.get("tsfc_kg_n_hr")
    if engine_type == "jet":
        return float(tsfc if tsfc is not None else 0.07), False
    if engine_type in {"turboprop", "piston"} or (bsfc is not None and tsfc is None):
        bsfc_val = float(bsfc if bsfc is not None else 0.30)
        return (bsfc_val * speed_m_s) / (1000.0 * max(propulsive_efficiency, 1e-6)), True
    return float(tsfc if tsfc is not None else 0.07), False


def shroud_power_reduction_factor(
    shroud_area_ratio: float | None,
    *,
    lip_loss_factor: float = 0.90,
) -> float:
    """Single-source shrouded-fan hover power-reduction factor `K_P = P_open / P_shroud`.

    Ideal shrouded momentum theory gives `K_P = sqrt(2 * sigma_d)` where
    `sigma_d = A_exit / A_throat`; lip/tip/diffuser losses scale by `lip_loss_factor`
    and clamp to `[1.0, 1.55]` to avoid unphysical diffuser claims past separation.
    Returns `1.0` for unshrouded rotors (`shroud_area_ratio is None` or `<= 0`).
    """
    if shroud_area_ratio is None or float(shroud_area_ratio) <= 0.0:
        return 1.0
    sigma_d = min(1.8, max(0.5, float(shroud_area_ratio)))
    eta_lip = min(1.0, max(0.65, float(lip_loss_factor)))
    return min(1.55, max(1.0, eta_lip * sqrt(2.0 * sigma_d)))


def hover_power_per_weight_w_n(
    disk_loading_pa: float,
    rho_kg_m3: float,
    figure_of_merit: float,
    *,
    drivetrain_efficiency: float = 0.85,
    shroud_augmentation: float = 1.0,
) -> float:
    """Actuator-disk momentum hover power-to-weight ratio `P/W [W/N]`.

    For open rotors, `shroud_augmentation = 1.0`. For a ducted fan with exit-to-disk area
    ratio `sigma_d = A_e / A_d`, momentum theory gives ideal fixed-thrust power ratio
    `P_shroud / P_open = 1 / sqrt(2 * sigma_d)` (ideal power-reduction factor `sqrt(2) ≈ 1.414`
    at `sigma_d = 1`, corresponding to ideal fixed-power thrust gain `2^(1/3) ≈ 1.260`;
    real ducts with lip/diffuser losses typically achieve `shroud_augmentation ≈ 1.15..1.35`).
    """
    dl = max(0.0, float(disk_loading_pa))
    denom = (
        max(float(figure_of_merit), 1e-6)
        * max(float(drivetrain_efficiency), 1e-6)
        * max(float(shroud_augmentation), 1e-6)
    )
    return sqrt(dl / max(2.0 * float(rho_kg_m3), 1e-6)) / denom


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
