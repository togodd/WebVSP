"""aerolib — Clean, self-documenting Python SDK for WebVSP conceptual aircraft design.

Usable standalone (`import app.engineering.aerolib as aero`) or inside `run_python`
(`import aerolib as aero`), where `aero.ledger` and `aero.artifacts` are bound to
the active project via a thread-safe context variable.

All physics functions use SI units unless explicitly converted with `aero.convert()`.
"""
from __future__ import annotations

import contextvars
import inspect
import json
import math
import os
import tempfile
import types
from dataclasses import dataclass
from fractions import Fraction
from pathlib import Path
from typing import Any

from app.engineering.airfoil_2d import analyze_airfoil_2d
from app.engineering.atmosphere import flight_point, isa_atmosphere
from app.engineering.loads_weight import analyze_loads_weight, class2_component_weights
from app.engineering.parameter_sweep import run_parameter_sweep
from app.engineering.performance import analyze_performance
from app.engineering.sizing import constraint_envelope
from app.engineering.sizing import mission_closure as _raw_mission_closure
from app.engineering.sizing_opti import pareto_tradeoff
from app.engineering.stability_dynamics import analyze_dynamics
from app.engineering.taxonomy import resolve_vehicle_taxonomy
from app.engineering.units import convert

_MAX_ARTIFACT_TEXT_BYTES = 5 * 1024 * 1024
_MAX_ARTIFACT_BINARY_BYTES = 32 * 1024 * 1024


@dataclass(frozen=True)
class _ProjectContext:
    project_id: str
    state: Any
    ledger_service: Any
    work_dir: Any = None
    written_paths: list[str] | None = None


_ACTIVE_CTX: contextvars.ContextVar[_ProjectContext | None] = contextvars.ContextVar(
    "webvsp_aerolib_ctx",
    default=None,
)


def bind_project_context(
    project_id: str,
    state: Any,
    ledger_service: Any,
    *,
    work_dir: Any = None,
    written_paths: list[str] | None = None,
) -> contextvars.Token[_ProjectContext | None]:
    """Bind the active project context for the current execution."""
    return _ACTIVE_CTX.set(
        _ProjectContext(
            project_id=project_id,
            state=state,
            ledger_service=ledger_service,
            work_dir=work_dir,
            written_paths=written_paths,
        )
    )


def reset_project_context(token: contextvars.Token[_ProjectContext | None]) -> None:
    _ACTIVE_CTX.reset(token)


def _ctx() -> _ProjectContext | None:
    return _ACTIVE_CTX.get()


def _require_ctx() -> _ProjectContext:
    ctx = _ACTIVE_CTX.get()
    if ctx is None:
        raise RuntimeError(
            "No active WebVSP project is bound. Run inside `run_python` or call `bind_project_context(...)`."
        )
    return ctx


def atmosphere(
    altitude_m: float,
    speed_m_s: float | None = None,
    chord_m: float | None = None,
) -> dict[str, Any]:
    """ISA 1976 atmospheric properties at `altitude_m` (plus mach, q_pa, re_per_m if `speed_m_s` given, and re_chord if `chord_m` given)."""
    base = dict(isa_atmosphere(float(altitude_m)))
    temp_k = float(base["T_k"])
    # US Standard Atmosphere 1976 Sutherland dynamic viscosity [Pa*s]
    mu_pa_s = 1.458e-6 * (temp_k**1.5) / (temp_k + 110.4)
    base["mu_pa_s"] = mu_pa_s
    if speed_m_s is not None:
        v = float(speed_m_s)
        fp = flight_point(float(altitude_m), v)
        re_per_m = (fp.rho_kg_m3 * v / mu_pa_s) if mu_pa_s > 0 else 0.0
        base.update(
            speed_m_s=fp.speed_m_s,
            mach=fp.mach,
            q_pa=fp.dynamic_pressure_pa,
            dynamic_pressure_pa=fp.dynamic_pressure_pa,
            re_per_m=re_per_m,
        )
        if chord_m is not None:
            base["chord_m"] = float(chord_m)
            base["re_chord"] = re_per_m * float(chord_m)
    return base


def _budget_quantity(value: float, label: str) -> Fraction:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or value < 0:
        raise ValueError(f"{label} must be a nonnegative finite number")
    return Fraction(str(value))


def battery_draw_kw(
    *,
    drive_efficiency: float,
    shaft_kw: float | None = None,
    thrust_kw: float | None = None,
    propeller_efficiency: float | None = None,
    auxiliary_kw: float = 0,
) -> float:
    """Battery kW for one steady operating point, given exactly one power boundary.

    For measured shaft power, omit propeller_efficiency. For useful thrust
    power T*V, supply it. Efficiencies are fractions. Auxiliary loads draw
    directly from the battery. This does not predict the power required.
    """
    if (shaft_kw is None) == (thrust_kw is None):
        raise ValueError("Supply either shaft_kw or thrust_kw (T*V), not both")

    def efficiency(value: float, label: str) -> Fraction:
        fraction = _budget_quantity(value, label)
        if not 0 < fraction <= 1:
            raise ValueError(f"{label} must be in (0, 1]")
        return fraction

    if shaft_kw is not None:
        if propeller_efficiency is not None:
            raise ValueError("Omit propeller_efficiency: measured shaft_kw already includes propeller losses")
        shaft = _budget_quantity(shaft_kw, "shaft_kw")
    else:
        if propeller_efficiency is None or thrust_kw is None:
            raise ValueError("thrust_kw requires propeller_efficiency to derive shaft power")
        shaft = _budget_quantity(thrust_kw, "thrust_kw") / efficiency(propeller_efficiency, "propeller_efficiency")
    return float(shaft / efficiency(drive_efficiency, "drive_efficiency") + _budget_quantity(auxiliary_kw, "auxiliary_kw"))


def transit_minutes(distance_km: float, ground_speed_m_s: float) -> float | None:
    """Time for one constant-groundspeed leg. None means no forward progress."""
    km = _budget_quantity(distance_km, "distance_km")
    if (isinstance(ground_speed_m_s, bool) or not isinstance(ground_speed_m_s, (float, int))
            or not math.isfinite(ground_speed_m_s)):
        raise ValueError("ground_speed_m_s must be finite")
    if not km:
        return 0.0
    if ground_speed_m_s <= 0:
        return None
    return float(km * 1000 / (60 * Fraction(str(ground_speed_m_s))))


def whole_units(available: float, per_unit: float, *, deductions: list[float] | tuple[float, ...] = ()) -> tuple[int, float]:
    """Return (count, remaining). Pass original decimal amounts, not float differences.

    `n, left = al.whole_units(gross, cost, deductions=[setup, reserve])`.
    A negative remainder with zero units means the fixed costs alone exceed the budget.
    """
    budget = _budget_quantity(available, "available")
    for amount in deductions:
        budget -= _budget_quantity(amount, "deduction")
    unit = _budget_quantity(per_unit, "per_unit")
    if not unit:
        raise ValueError("per_unit must be positive")
    if budget < 0:
        return 0, float(budget)
    count, remaining = divmod(budget, unit)
    return count, float(remaining)


def energy_schedule(
    usable_kwh: float,
    legs: list[tuple[float, float]],
    *,
    reserve: tuple[float, float] | None = None,
    reserve_kwh: float | None = None,
    deductions_kwh: list[float] | tuple[float, ...] = (),
    flexible_kw: float | None = None,
) -> dict[str, Any]:
    """Check a battery schedule in (minutes, battery kW) pairs, not a performance prediction.

    `legs` are fixed flying segments. Pass other known energy costs in
    `deductions_kwh` without subtracting them in floating point first. Their
    durations are unknown and not counted in scheduled_flying_min. Protect either a (minutes, kW) reserve
    or a fixed reserve_kwh, never both. Omit both for net energy. For maximum whole minutes at a
    flexible power, omit that segment from legs. A negative fixed margin means
    even zero flexible minutes is infeasible; scheduled times then return None.
    """
    def segment(pair: tuple[float, float]) -> tuple[Fraction, Fraction]:
        if not isinstance(pair, (list, tuple)) or len(pair) != 2:
            raise ValueError("Each leg and reserve must be a (minutes, battery_kw) pair")
        minutes = _budget_quantity(pair[0], "minutes")
        return minutes, minutes * _budget_quantity(pair[1], "battery_kw") / 60

    available = _budget_quantity(usable_kwh, "usable_kwh")
    fixed_min = fixed_kwh = Fraction(0)
    by_leg = []
    for leg in legs:
        duration, energy = segment(leg)
        fixed_min += duration
        fixed_kwh += energy
        by_leg.append(float(energy))
    if reserve is not None and reserve_kwh is not None:
        raise ValueError("Use reserve=(minutes, kW) OR reserve_kwh, not both. Omit both for net energy.")
    if reserve_kwh is not None:
        protected = _budget_quantity(reserve_kwh, "reserve_kwh")
    else:
        _, protected = segment(reserve if reserve is not None else (0, 0))
    deductions = sum((_budget_quantity(v, "deduction_kwh") for v in deductions_kwh), Fraction(0))
    fixed_kwh += deductions
    margin = available - fixed_kwh - protected
    result = {
        "usable_kwh": float(available), "leg_kwh_in_order": by_leg, "fixed_flying_min": float(fixed_min), "fixed_kwh": float(fixed_kwh),
        "deductions_kwh": float(deductions),
        "reserve_kwh": float(protected), "required_before_flexible_kwh": float(fixed_kwh + protected),
        "fixed_margin_kwh": float(margin), "fixed_feasible": margin >= 0,
    }
    if flexible_kw is not None:
        per_min = _budget_quantity(flexible_kw, "flexible_kw") / 60
        if not per_min:
            raise ValueError("Omit flexible_kw for a fixed plan. A finite time limit requires positive flexible_kw.")
        whole = margin // per_min if margin >= 0 else None
        result.update(
            max_whole_min=whole,
            scheduled_flying_min=None if whole is None else float(fixed_min + whole),
            remaining_above_reserve_kwh=None if whole is None else float(margin - whole * per_min),
        )
    return result


def mission_closure(
    mission: dict[str, Any] | None = None,
    buildup: dict[str, Any] | None = None,
    load_cases: list[dict[str, Any]] | None = None,
    cl_max: float = 1.4,
    *,
    sref_m2: float | None = None,
    mass_kg: float | None = None,
    cd0: float | None = None,
    aspect_ratio: float | None = None,
    oswald_e: float = 0.80,
    baseline: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Evaluate mission mass/energy closure from a native `buildup` dict OR conceptual kwargs (`mass_kg`, `sref_m2`, `cd0`, `aspect_ratio`, `oswald_e`, `cl_max`).

    Note: `al.buildup(...)` already computes `mission_closure` automatically once `vsp_analyze` has run.
    For pre-3D conceptual sizing, prefer `al.tradeoff(...)` or pass conceptual `mass_kg`, `sref_m2`, `cd0`, `aspect_ratio`.
    """
    import math

    eff_buildup: dict[str, Any] = dict(buildup) if isinstance(buildup, dict) else {}
    eff_loaded: list[dict[str, Any]] = list(load_cases) if load_cases else []
    eff_cl_max = float(cl_max) if cl_max is not None else float((mission or {}).get("cl_max") or 1.4)

    if sref_m2 is not None or mass_kg is not None or cd0 is not None or aspect_ratio is not None:
        if sref_m2 is None or mass_kg is None or cd0 is None:
            return {
                "status": "unverified",
                "reason": (
                    "Conceptual mission_closure requires `mass_kg`, `sref_m2`, `cd0` (and optional `aspect_ratio`, `oswald_e`, `cl_max`) "
                    "alongside `mission={'propulsion_type': ..., 'segments': [...]}`. Or use `al.tradeoff(...)` for pre-3D sizing."
                ),
            }
        sref = float(sref_m2)
        ar = float(aspect_ratio) if aspect_ratio is not None and float(aspect_ratio) > 0 else 10.0
        bref = math.sqrt(ar * sref)
        cref = sref / bref if bref > 0 else 1.0
        k_ind = 1.0 / (math.pi * max(0.3, float(oswald_e)) * ar)
        cd0_val = float(cd0)
        cl_ref = 0.5
        cdi_ref = k_ind * cl_ref * cl_ref
        eff_buildup.setdefault("length_unit", "m")
        eff_buildup.setdefault("reference", {"sref": sref, "bref": bref, "cref": cref})
        eff_buildup.setdefault(
            "drag",
            {"parasite": cd0_val, "induced": cdi_ref, "total": cd0_val + cdi_ref},
        )
        eff_buildup.setdefault("lift", cl_ref)
        eff_buildup.setdefault("mass", {"mass_kg": float(mass_kg)})
        eff_buildup.setdefault("condition", {"status": "conceptual"})
        if not eff_loaded:
            eff_loaded = [{"name": "mtow", "mass_kg": float(mass_kg), "items": []}]

    drag_block = eff_buildup.get("drag")
    ref_block = eff_buildup.get("reference")
    if (
        not isinstance(drag_block, dict)
        or not isinstance(drag_block.get("total"), (int, float))
        or not isinstance(ref_block, dict)
        or ref_block.get("sref") is None
        or not eff_loaded
    ):
        return {
            "status": "unverified",
            "reason": (
                "mission_closure needs either a complete native `al.buildup(...)` dict + `load_cases` "
                "OR conceptual kwargs `mass_kg=..., sref_m2=..., cd0=..., aspect_ratio=...` (plus `mission` with `segments`). "
                "For pre-3D conceptual sizing, use `al.tradeoff(...)` instead."
            ),
        }
    return _raw_mission_closure(mission, eff_buildup, eff_loaded, eff_cl_max, baseline=baseline)


def electric_mission(
    *, empty_kg: float, payload_kg: float, battery_kg: float, pack_wh_kg: float,
    usable_fraction: float, sref_m2: float, aspect_ratio: float, cd0: float,
    oswald_e: float, cl_max: float, propeller_efficiency: float, drive_efficiency: float,
    legs: list[tuple[float, float, float]], reserve: tuple[float, float, float] | None = None,
    altitude_m: float = 0, auxiliary_kw: float = 0, state_of_health: float = 1,
) -> dict[str, Any]:
    """Screen one fixed-wing electric loading. Each leg and optional reserve is (minutes, TAS m/s, climb m/s).

    Empty mass excludes payload and battery. Use installed pack Wh/kg, and a usable
    window BEFORE reserve. All legs use one representative ISA altitude, steady
    unbanked flight and a parabolic polar; no regeneration or takeoff transients.
    An invalid flight point has no energy margin. This is not native evidence.
    """
    def positive(value: float, name: str) -> Fraction:
        amount = _budget_quantity(value, name)
        if not amount:
            raise ValueError(f"{name} must be positive")
        return amount

    def fraction(value: float, name: str) -> Fraction:
        amount = positive(value, name)
        if amount > 1:
            raise ValueError(f"{name} must be in (0, 1]")
        return amount

    battery = positive(battery_kg, "battery_kg")
    mass = positive(empty_kg, "empty_kg") + _budget_quantity(payload_kg, "payload_kg") + battery
    nominal = battery * positive(pack_wh_kg, "pack_wh_kg") / 1000
    usable = nominal * fraction(usable_fraction, "usable_fraction") * fraction(state_of_health, "state_of_health")
    efficiency = fraction(propeller_efficiency, "propeller_efficiency") * fraction(drive_efficiency, "drive_efficiency")
    _budget_quantity(auxiliary_kw, "auxiliary_kw")
    positive(sref_m2, "sref_m2")
    positive(aspect_ratio, "aspect_ratio")
    positive(cd0, "cd0")
    positive(cl_max, "cl_max")
    if fraction(oswald_e, "oswald_e") < Fraction(3, 10):
        raise ValueError("The conceptual polar requires oswald_e >= 0.3")
    if (isinstance(altitude_m, bool) or not isinstance(altitude_m, (int, float))
            or not math.isfinite(altitude_m) or not -5000 <= altitude_m <= 80000):
        raise ValueError("altitude_m must be within the ISA range [-5000, 80000]")
    if not isinstance(legs, (list, tuple)) or not legs:
        raise ValueError("Supply at least one task leg before reserve")

    segments = []
    profile = list(legs)
    if reserve is not None:
        profile.append(reserve)
    for i, leg in enumerate(profile):
        if not isinstance(leg, (list, tuple)) or len(leg) != 3:
            raise ValueError("Each leg and reserve must be (minutes, speed_m_s, climb_m_s)")
        minutes, speed, climb = leg
        positive(minutes, "minutes")
        positive(speed, "speed_m_s")
        if isinstance(climb, bool) or not isinstance(climb, (int, float)) or not abs(climb) < speed:
            raise ValueError("climb_m_s must have magnitude below speed_m_s")
        protected = i == len(legs)
        segments.append({
            "name": "reserve" if protected else f"leg_{i + 1}", "kind": "reserve" if protected else "cruise",
            "duration_s": minutes * 60, "speed_m_s": speed, "climb_m_s": climb, "altitude_m": altitude_m,
        })
    result = {
        "status": "screening", "loaded_kg": float(mass), "battery_kg": battery_kg,
        "empty_kg": empty_kg, "payload_kg": payload_kg, "sref_m2": sref_m2, "aspect_ratio": aspect_ratio,
        "nominal_kwh": float(nominal), "usable_kwh": float(usable),
        "task_min": sum(leg[0] for leg in legs), "reserve_min": reserve[0] if reserve is not None else 0,
    }
    # Use the same CL check, polar and climb power as ledger closure. Count the
    # timed reserve once and add battery-side loads AFTER propulsion losses.
    closure = mission_closure(
        mission={"propulsion_type": "electric", "energy_available_wh": float(usable * 1000),
                 "propulsive_efficiency": float(efficiency), "assumption_source": "explicit_assumption",
                 "segments": segments},
        mass_kg=float(mass), sref_m2=sref_m2, aspect_ratio=aspect_ratio, cd0=cd0,
        oswald_e=oswald_e, cl_max=cl_max,
    )
    if not closure.get("segments"):
        return {
            **result, **closure, "segments": [], "peak_battery_kw": None,
            "task_kwh": None, "reserve_kwh": None, "required_kwh": None,
            "margin_kwh": None, "positive_margin": False,
        }

    rows = []
    pairs = []
    for point, leg, (minutes, _, _) in zip(closure["segments"], segments, profile, strict=True):
        power = point["source_power_w"] / 1000 + auxiliary_kw
        pairs.append((minutes, power))
        rows.append({"name": leg["name"], "minutes": minutes, "speed_m_s": leg["speed_m_s"],
                     "climb_m_s": leg["climb_m_s"], "required_cl": point["required_cl"],
                     "cd": point["cd"], "battery_kw": power})
    schedule = energy_schedule(float(usable), pairs[:len(legs)], reserve=pairs[-1] if reserve is not None else None)
    for row, energy in zip(rows[:len(legs)], schedule["leg_kwh_in_order"], strict=True):
        row["kwh"] = energy
    if reserve is not None:
        rows[-1]["kwh"] = schedule["reserve_kwh"]
    # Segment receipts round source power to milliwatts. Do not promote a
    # rounding-scale surplus into a demonstrated positive energy margin.
    resolution = 0.0000005 * (result["task_min"] + result["reserve_min"]) / 60
    return {
        **result, "segments": rows, "peak_battery_kw": max(power for _, power in pairs),
        "task_kwh": schedule["fixed_kwh"], "reserve_kwh": schedule["reserve_kwh"],
        "required_kwh": schedule["required_before_flexible_kwh"], "margin_kwh": schedule["fixed_margin_kwh"],
        "positive_margin": schedule["fixed_margin_kwh"] > resolution,
    }


def airfoil(
    name: str | None = None,
    *,
    reynolds: float = 1e6,
    mach: float = 0.15,
    alpha_min_deg: float = -6.0,
    alpha_max_deg: float = 18.0,
    alpha_points: int = 25,
    n_weights_per_side: int = 6,
    sweep_c4_deg: float = 0.0,
    coordinates: list[list[float]] | None = None,
    kulfan_parameters: dict[str, Any] | None = None,
    save: bool = True,
) -> dict[str, Any]:
    """Run NeuralFoil 2D viscous polar + Kulfan CST fit (`kulfan_parameters` ready for `vspkit.set_airfoil`)."""
    spec: dict[str, Any] = {
        "reynolds": reynolds,
        "mach": mach,
        "alpha_min_deg": alpha_min_deg,
        "alpha_max_deg": alpha_max_deg,
        "alpha_points": alpha_points,
        "n_weights_per_side": n_weights_per_side,
        "sweep_c4_deg": sweep_c4_deg,
    }
    if name is not None:
        spec["name"] = name
    if coordinates is not None:
        spec["coordinates"] = coordinates
    if kulfan_parameters is not None:
        spec["kulfan_parameters"] = kulfan_parameters

    ctx = _ctx()
    if save and ctx is not None:
        report = ctx.ledger_service.airfoil(ctx.project_id, {"airfoil": spec})
        studies = report.get("airfoil_studies") or []
        return studies[-1] if studies else report
    return analyze_airfoil_2d(spec)


def _apply_aliases(data: dict[str, Any], aliases: dict[str, str]) -> dict[str, Any]:
    out = dict(data)
    for alias_key, canonical_key in aliases.items():
        if alias_key in out and canonical_key not in out:
            out[canonical_key] = out.pop(alias_key)
    return out


def screen(spec: Any = None, *, save: bool = True, **kwargs: Any) -> dict[str, Any]:
    """Run Raymer multi-propulsion T/W-W/S constraint envelope screening (pure electric, fuel, hybrid, eVTOL)."""
    if spec is not None and not isinstance(spec, dict) and hasattr(spec, "model_dump"):
        payload = {**spec.model_dump(mode="json", exclude_none=True), **kwargs}
    else:
        payload = {**(spec or {}), **kwargs}
    # Normalize common conceptual parameter aliases so LLMs don't trip on induced_factor / assumption_source.
    ar_raw = payload.pop("aspect_ratio", None)
    e_raw = payload.pop("oswald_e", None)
    if "induced_factor" not in payload and ar_raw is not None:
        ar = float(ar_raw)
        e = float(e_raw) if e_raw is not None else 0.80
        if ar > 0 and e > 0:
            payload["induced_factor"] = 1.0 / (math.pi * e * ar)
    payload.setdefault("assumption_source", "user_input")
    if isinstance(payload.get("conditions"), list):
        norm_conds = []
        for cond in payload["conditions"]:
            if isinstance(cond, dict):
                norm_conds.append(
                    _apply_aliases(
                        cond,
                        {"cruise_altitude_m": "altitude_m", "v_cruise_m_s": "speed_m_s"},
                    )
                )
            else:
                norm_conds.append(cond)
        payload["conditions"] = norm_conds
    ctx = _ctx()
    if ctx is not None:
        if save:
            report = ctx.ledger_service.screen(ctx.project_id, payload)
            return report.get("constraint_envelope") or report
        current = ctx.ledger_service.repo.read(ctx.project_id)
        return constraint_envelope(
            ctx.ledger_service.validate_screen_input(payload),
            buildup=current.get("buildup"),
        )
    if spec is not None and not isinstance(spec, dict) and hasattr(spec, "model_dump"):
        return constraint_envelope(spec, buildup=None)
    raise RuntimeError(
        "Standalone screen() without a bound project requires passing a validated ScreenInput or running inside `run_python`."
    )


def tradeoff(
    study: dict[str, Any] | None = None,
    *,
    candidates: list[dict[str, Any]] | None = None,
    version: int | None = None,
    save: bool = True,
    **kwargs: Any,
) -> dict[str, Any]:
    """Run continuous AeroSandbox IPOPT sizing optimization & 2D Pareto front (optionally reconciling 3D candidates)."""
    study_dict = {**(study or {}), **kwargs} if (study or kwargs) else None
    if study_dict is not None:
        study_dict = _apply_aliases(
            study_dict,
            {
                "cruise_altitude_m": "altitude_m",
                "v_cruise_m_s": "speed_m_s",
                "max_payload_kg": "payload_mass_kg",
                "battery_wh_kg": "battery_specific_energy_wh_kg",
            },
        )
        study_dict.setdefault("assumption_source", "user_input")
    ctx = _ctx()
    if save and ctx is not None:
        body: dict[str, Any] = {}
        if version is not None:
            body["version"] = version
        if study_dict is not None:
            body["study"] = study_dict
        if candidates is not None:
            body["candidates"] = candidates
        report = ctx.ledger_service.tradeoff(ctx.project_id, body)
        return report.get("tradeoff") or report
    if study_dict is None:
        raise ValueError("Provide sizing study parameters for tradeoff().")
    return pareto_tradeoff(study_dict, buildup=None)


def sweep(spec: dict[str, Any] | None = None, *, version: int | None = None, save: bool = True, **kwargs: Any) -> dict[str, Any]:
    """Run a 2-variable conceptual parameter sweep / carpet-plot study."""
    payload = {**(spec or {}), **kwargs}
    ctx = _ctx()
    if ctx is not None:
        if save:
            body = {**payload, **({"version": version} if version is not None else {})}
            report = ctx.ledger_service.sweep(ctx.project_id, body)
            return report.get("parameter_sweep") or report
        return run_parameter_sweep(ctx.ledger_service.validate_sweep_input(payload))
    return run_parameter_sweep(payload)


def loads_weight(
    spec: dict[str, Any] | None = None,
    *,
    buildup: dict[str, Any] | None = None,
    wb: dict[str, Any] | None = None,
    version: int | None = None,
    save: bool = True,
    **kwargs: Any,
) -> dict[str, Any]:
    """Compute Class II component weights, CG potato travel, FAR-23/25 V-n diagram & `vspkit_mass_plan`."""
    payload = _apply_aliases(
        {**(spec or {}), **kwargs},
        {
            "cruise_altitude_m": "altitude_m",
            "speed_m_s": "v_cruise_m_s",
            "max_payload_kg": "payload_mass_kg",
        },
    )
    ctx = _ctx()
    if save and ctx is not None and buildup is None and wb is None:
        body: dict[str, Any] = {"loads": payload}
        if version is not None:
            body["version"] = version
        report = ctx.ledger_service.loads_weight(ctx.project_id, body)
        return report.get("loads_weight") or report
    return analyze_loads_weight(payload, buildup=buildup, wb=wb)


def dynamics(
    buildup: dict[str, Any] | None = None,
    *,
    wb: dict[str, Any] | None = None,
    version: int | None = None,
    save: bool = True,
    **kwargs: Any,
) -> dict[str, Any]:
    """Solve 4-DOF longitudinal/lateral dynamic modes (SciPy eig), MIL-F-8785C ratings & full-envelope trim."""
    ctx = _ctx()
    if save and ctx is not None and buildup is None and wb is None:
        body: dict[str, Any] = {}
        if version is not None:
            body["version"] = version
        if kwargs:
            body["dynamics"] = kwargs
        report = ctx.ledger_service.dynamics(ctx.project_id, body)
        return report.get("dynamics") or report
    return analyze_dynamics(buildup, wb=wb, opts=kwargs or None)


def performance(
    spec: dict[str, Any] | None = None,
    *,
    buildup: dict[str, Any] | None = None,
    wb: dict[str, Any] | None = None,
    mission_closure_data: dict[str, Any] | None = None,
    version: int | None = None,
    save: bool = True,
    **kwargs: Any,
) -> dict[str, Any]:
    """Compute cross-configuration conceptual performance (flight envelope, payload-range, climb/ceiling, field, cost)."""
    payload = _apply_aliases(
        {**(spec or {}), **kwargs},
        {
            "altitude_m": "cruise_altitude_m",
            "speed_m_s": "v_cruise_m_s",
            "payload_mass_kg": "max_payload_kg",
            "battery_specific_energy_wh_kg": "battery_wh_kg",
        },
    )
    ctx = _ctx()
    if save and ctx is not None and buildup is None and wb is None and mission_closure_data is None:
        body: dict[str, Any] = {"performance": payload}
        if version is not None:
            body["version"] = version
        report = ctx.ledger_service.performance(ctx.project_id, body)
        return report.get("performance") or report
    return analyze_performance(
        payload,
        buildup=buildup,
        weight_balance=wb,
        mission_closure=mission_closure_data,
    )


def buildup(
    *,
    snapshot_ref: str | None = None,
    evidence: dict[str, str] | None = None,
    alpha_deg: float | None = None,
    required_cl: float | None = None,
    cd_wave: float | None = None,
    include_dynamics: bool = True,
    loads: dict[str, Any] | None = None,
    dynamics_options: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Synthesize native MassProp, ParasiteDrag, WaveDrag & VSPAERO evidence into the project ledger buildup."""
    ctx = _require_ctx()
    if alpha_deg is None and required_cl is None and isinstance(evidence, dict) and "vspaero_sweep" in evidence:
        raise ValueError(
            "buildup() with `vspaero_sweep` evidence requires `alpha_deg` (e.g. alpha_deg=2.0) "
            "or `required_cl` (e.g. required_cl=0.55) to select the design operating point."
        )
    body: dict[str, Any] = {"include_dynamics": include_dynamics}
    if snapshot_ref is not None:
        body["snapshot_ref"] = snapshot_ref
    if evidence is not None:
        body["evidence"] = evidence
    if alpha_deg is not None:
        body["alpha_deg"] = alpha_deg
    if required_cl is not None:
        body["required_cl"] = required_cl
    if cd_wave is not None:
        body["cd_wave"] = cd_wave
    if loads is not None:
        body["loads"] = loads
    if dynamics_options is not None:
        body["dynamics"] = dynamics_options
    return ctx.ledger_service.buildup(ctx.project_id, body)


class _LedgerClient:
    """Ergonomic, version-safe handle to the active project's engineering ledger."""

    def get(self) -> dict[str, Any]:
        ctx = _require_ctx()
        return ctx.ledger_service.read(ctx.project_id)

    def update(self, **kwargs: Any) -> dict[str, Any]:
        ctx = _require_ctx()
        return ctx.ledger_service.update(ctx.project_id, kwargs)

    def bind(self, spec_id: str, evidence_ref: str | None = None) -> dict[str, Any]:
        ctx = _require_ctx()
        payload: dict[str, Any] = {"spec_id": spec_id}
        if evidence_ref is not None:
            payload["evidence_ref"] = evidence_ref
        return ctx.ledger_service.bind(ctx.project_id, payload)

    def rollback(self, candidate_ref: str, *, decision_note: str | None = None, length_unit: str | None = None) -> dict[str, Any]:
        ctx = _require_ctx()
        payload: dict[str, Any] = {"candidate_ref": candidate_ref}
        if decision_note is not None:
            payload["decision_note"] = decision_note
        if length_unit is not None:
            payload["length_unit"] = length_unit
        return ctx.ledger_service.rollback(ctx.project_id, payload)

    def compare(self, candidate_a: str, candidate_b: str) -> dict[str, Any]:
        ctx = _require_ctx()
        return ctx.ledger_service.compare_nodes(ctx.project_id, candidate_a, candidate_b)

    def import_csv(self, name: str, csv_text: str, **kwargs: Any) -> dict[str, Any]:
        ctx = _require_ctx()
        return ctx.ledger_service.import_csv(ctx.project_id, {"name": name, "csv_text": csv_text, **kwargs})

    def help(self, topic: str | None = None) -> str:
        return help(topic or "ledger")


class _ArtifactClient:
    """Read project analysis JSON/CSV/text artifacts directly in Python without round-trip tool loops."""

    def help(self, topic: str | None = None) -> str:
        return help(topic or "artifacts")

    def list(self, kind: str | None = None, limit: int = 30) -> list[dict[str, Any]]:
        if limit <= 0:
            return []
        ctx = _require_ctx()
        rows = ctx.state.database.list_artifacts(ctx.project_id)
        out: list[dict[str, Any]] = []
        for item in reversed(rows):
            if kind and item.type != kind:
                continue
            meta = item.metadata or {}
            out.append({
                "artifact_ref": item.id,
                "type": item.type,
                "analysis": meta.get("analysis"),
                "label": meta.get("label") or meta.get("name"),
                "snapshot_sha256": (meta.get("snapshot_sha256") or "")[:12] or None,
                "size_bytes": item.size_bytes,
            })
            if len(out) >= limit:
                break
        return out

    def read_bytes(self, artifact_ref: str) -> bytes:
        """Read raw bytes (up to 32 MiB) of a project artifact (e.g., STEP/STL/IGES/BEM/CSV/PNG)."""
        ctx = _require_ctx()
        artifacts_store = getattr(ctx.state, "artifacts", None)
        if artifacts_store is None:
            raise RuntimeError("Artifact storage is unavailable in this runtime.")
        item = ctx.state.database.get_artifact(artifact_ref)
        if item is None or item.project_id != ctx.project_id:
            raise KeyError(f"Unknown project artifact_ref: {artifact_ref!r}")
        if (item.size_bytes or 0) > _MAX_ARTIFACT_BINARY_BYTES:
            raise ValueError(f"Artifact {artifact_ref!r} exceeds 32 MiB binary read limit ({item.size_bytes} B).")
        return bytes(artifacts_store.read_bytes(item.content_hash))

    def read_text(self, artifact_ref: str) -> str:
        ctx = _require_ctx()
        artifacts_store = getattr(ctx.state, "artifacts", None)
        if artifacts_store is None:
            raise RuntimeError("Artifact storage is unavailable in this runtime.")
        item = ctx.state.database.get_artifact(artifact_ref)
        if item is None or item.project_id != ctx.project_id:
            raise KeyError(f"Unknown project artifact_ref: {artifact_ref!r}")
        if (item.size_bytes or 0) > _MAX_ARTIFACT_TEXT_BYTES:
            raise ValueError(f"Artifact {artifact_ref!r} exceeds 5 MiB text read limit ({item.size_bytes} B).")
        raw = artifacts_store.read_bytes(item.content_hash)
        return raw.decode("utf-8", errors="replace")

    def read_json(self, artifact_ref: str) -> Any:
        return json.loads(self.read_text(artifact_ref))

    def save_to_work(self, artifact_ref: str, path: str, *, overwrite: bool = True) -> dict[str, Any]:
        """Export any project artifact (CAD STEP/STL/IGES, solver CSV/polar, PNG) into `/work/...`."""
        ctx = _require_ctx()
        if ctx.work_dir is None:
            raise PermissionError("No project /work directory is available for exporting artifacts.")
        text = str(path or "").strip()
        if not text or "\x00" in text or "\\" in text:
            raise ValueError(f"Invalid workspace path: {path!r}")
        if text.startswith("/work/"):
            rel = text[len("/work/"):]
        elif text.startswith("/"):
            raise PermissionError(f"Path {path!r} is outside /work.")
        else:
            rel = text
        parts = [p for p in rel.split("/") if p]
        if not parts or any(p in {".", ".."} for p in parts):
            raise ValueError(f"Invalid relative workspace path: {path!r}")
        root = Path(ctx.work_dir).resolve()
        cursor = root
        for part in parts:
            cursor = cursor / part
            if cursor.is_symlink():
                raise PermissionError("Symlinks are forbidden inside /work.")
        target = cursor.resolve()
        if target == root or root not in target.parents:
            raise PermissionError(f"Path {path!r} escapes /work.")
        if target.is_dir():
            raise IsADirectoryError(f"/work/{'/'.join(parts)} is a directory.")
        if target.exists() and not overwrite:
            raise FileExistsError(f"/work/{'/'.join(parts)} already exists (pass overwrite=True).")
        raw = self.read_bytes(artifact_ref)
        target.parent.mkdir(parents=True, exist_ok=True)
        tmp_path: Path | None = None
        try:
            fd, tmp_name = tempfile.mkstemp(prefix=".webvsp_tmp_", dir=str(target.parent))
            tmp_path = Path(tmp_name)
            with os.fdopen(fd, "wb") as handle:
                handle.write(raw)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(tmp_path, target)
            tmp_path = None
        finally:
            if tmp_path is not None:
                try:
                    tmp_path.unlink(missing_ok=True)
                except OSError:
                    pass
        work_path = f"/work/{'/'.join(parts)}"
        if ctx.written_paths is not None and work_path not in ctx.written_paths:
            ctx.written_paths.append(work_path)
        return {"ok": True, "path": work_path, "artifact_ref": artifact_ref, "byte_count": len(raw)}


ledger = _LedgerClient()
artifacts = _ArtifactClient()


_PUBLIC_EXPORTS: dict[str, Any] = {
    "atmosphere": atmosphere,
    "convert": convert,
    "airfoil": airfoil,
    "screen": screen,
    "tradeoff": tradeoff,
    "sweep": sweep,
    "loads_weight": loads_weight,
    "class2_component_weights": class2_component_weights,
    "dynamics": dynamics,
    "performance": performance,
    "buildup": buildup,
    "battery_draw_kw": battery_draw_kw,
    "transit_minutes": transit_minutes,
    "whole_units": whole_units,
    "energy_schedule": energy_schedule,
    "electric_mission": electric_mission,
    "mission_closure": mission_closure,
    "resolve_vehicle_taxonomy": resolve_vehicle_taxonomy,
    "ledger": ledger,
    "artifacts": artifacts,
}


def make_sandbox_module() -> types.ModuleType:
    """Create a fresh per-execution public-only module facade (no private context handles)."""
    mod = types.ModuleType("aerolib")
    mod.__doc__ = __doc__
    for name, value in _PUBLIC_EXPORTS.items():
        if name == "ledger":
            setattr(mod, name, _LedgerClient())
        elif name == "artifacts":
            setattr(mod, name, _ArtifactClient())
        else:
            setattr(mod, name, value)
    mod.help = help
    return mod


_HELP_RECIPES: dict[str, str] = {
    "atmosphere": (
        "Fields: altitude_m, speed_m_s=None, chord_m=None\n"
        "Returns: {T_k, p_pa, rho_kg_m3, a_m_s, mu_pa_s, mach, q_pa, re_per_m, re_chord}\n"
        "Example: atm = al.atmosphere(1500.0, 28.0, chord_m=0.35)"
    ),
    "airfoil": (
        "Fields: name='naca2412', reynolds=5e5, mach=0.08, alpha_min_deg=-6, alpha_max_deg=18, alpha_points=25, n_weights_per_side=6, sweep_c4_deg=0.0, save=True\n"
        "Returns: {summary: {cl_max, cd_min, cm0, mach_dd, cl_max_3d_est, ld_max}, kulfan_parameters: {upper_weights, lower_weights, TE_thickness, leading_edge_weight}}\n"
        "Example: af = al.airfoil('sd7062', reynolds=5e5, mach=0.08)"
    ),
    "tradeoff": (
        "Pre-3D continuous Pareto sizing optimizer (IPOPT + Reverse-Mode AD). Pass kwargs directly:\n"
        "Required: propulsion_type ('electric'|'fuel'|'hybrid'|'unpowered'), altitude_m, speed_m_s, duration_s, payload_mass_kg, ar_bounds=[lo,hi], ws_bounds=[lo,hi], cl_max, thrust_weight_available, oswald_e, empty_weight_fraction, propulsive_efficiency, reserve_fraction, cd0, assumption_source.\n"
        "Propulsion-specific: electric -> battery_specific_energy_wh_kg; fuel -> engine_type ('piston'|'turboprop'|'jet') + bsfc_kg_kw_hr or tsfc_kg_n_hr.\n"
        "Returns: {pareto_front: [...], sensitivity: {design_point: {mtow_kg, sref_m2, span_m, cl, cd, ld, propulsion_mass_fraction, ...}, ranked_sensitivities: [{variable, value, d_mtow_dx, d_objective_dx, elasticity_mtow, ...}]}, status}\n"
        "Example: tr = al.tradeoff(propulsion_type='electric', altitude_m=1500, speed_m_s=28, duration_s=7200, payload_mass_kg=2.0, ar_bounds=[8,16], ws_bounds=[80,250], cl_max=1.4, thrust_weight_available=0.35, oswald_e=0.82, empty_weight_fraction=0.45, propulsive_efficiency=0.75, reserve_fraction=0.15, battery_specific_energy_wh_kg=260, cd0=0.028, assumption_source='user_input + prior')"
    ),
    "screen": (
        "Constraint envelope screening over wing_loadings_pa. Conditions accept only name, altitude_m, speed_m_s, climb_m_s (no load_factor; labels do not change the physics):\n"
        "Required: conditions=[{'name':'cruise','altitude_m':1500,'speed_m_s':28,'climb_m_s':0}], wing_loadings_pa=[80,120,160,200], cl_max, induced_factor (or aspect_ratio + oswald_e), thrust_weight_available, assumption_source, options={'propulsion_type':'electric','cd0':0.028}.\n"
        "Returns: {status, wing_loading_pa: [...], curves: [{name, cl, thrust_weight: [...], ...}], required_thrust_weight: [...], feasible: [bool,...], cd0, hover}\n"
        "Note: Before 3D ParasiteDrag exists, pass options={'propulsion_type':..., 'cd0': <est>}."
    ),
    "buildup": (
        "1-call post-vsp_analyze multi-physics closure (aero polar + mass + stability + mission closure + optional 4-DOF dynamics & Class II loads).\n"
        "First call al.ledger.update(baseline_ref=cand_ref, length_unit='m', specs=[...], mission={...}, load_cases=[...]), then:\n"
        "Example: bu = al.buildup(snapshot_ref=cand_ref, alpha_deg=2.0, include_dynamics=True, loads={'aircraft_class':'uav','category':'normal','mtow_kg':28.0,'sref_m2':1.6,'aspect_ratio':16.0,'taper_ratio':0.55,'t_c_ratio':0.15,'sweep_c4_deg':0.0,'fuselage_length_m':3.6,'fuselage_diameter_m':0.36,'htail_area_m2':0.32,'vtail_area_m2':0.22,'altitude_m':3000,'v_cruise_m_s':25,'cl_max':1.4,'payload_mass_kg':5.0,'battery_mass_kg':9.0})\n"
        "Returns: {status, drag: {parasite, induced, wave, total}, lift, ld, mass: {mass_kg, cg}, stability: {static_margin, x_np, x_cg, cl_alpha, cm_alpha, ...}, dynamics: {longitudinal, lateral, trim}, mission_closure: {status, endurance_hr, range_km, ...}, loads_weight: {empty_mass_kg, vn_envelope, ...}}"
    ),
    "loads_weight": (
        "Class II component weight buildup + FAR-23/25 V-n structural flight envelope.\n"
        "Key fields: aircraft_class ('uav'|'ga'|'transport'|'evtol'|'fighter'|'glider'), category ('normal'|'utility'|'aerobatic'|'transport'), mtow_kg, sref_m2, aspect_ratio, taper_ratio, t_c_ratio, sweep_c4_deg, fuselage_length_m, fuselage_diameter_m, htail_area_m2, vtail_area_m2, altitude_m, v_cruise_m_s, cl_max, payload_mass_kg, fuel_mass_kg or battery_mass_kg.\n"
        "Returns: {status, class2_weights: {breakdown_kg, empty_weight_fraction, mtow_target_kg, n_limit, n_ultimate}, cg_potato: {status, points}, vn_envelope: {speeds_m_s, load_factors, wing_root_bending}, warnings}"
    ),
    "dynamics": (
        "4-DOF longitudinal/lateral dynamic modes (SciPy eig), MIL-F-8785C ratings & full-envelope trim.\n"
        "Usually run automatically via `al.buildup(..., include_dynamics=True)`.\n"
        "Standalone: dyn = al.dynamics(buildup=bu) -> {longitudinal: {short_period, phugoid}, lateral: {dutch_roll, roll_subsidence, spiral}, trim, mil_f_8785c_ratings}"
    ),
    "performance": (
        "Cross-configuration performance (Payload-Range, Field/VTOL, Climb/Ceiling, V-h envelope, eVTOL transition, Korn M_dd, DAPCA-IV cost).\n"
        "Key fields: aircraft_class ('uav'|'ga'|'transport'|'evtol'|'fighter'|'glider'|'helicopter'), propulsion_type, engine_type, mtow_kg, sref_m2, aspect_ratio, cd0, oswald_e, cl_max, cruise_altitude_m, v_cruise_m_s (plus optional battery_energy_wh or fuel_mass_kg, max_power_kw or max_thrust_n, 4D taxonomy).\n"
        "Returns: {payload_range, climb_ceiling, field_performance, flight_envelope, summary}\n"
        "Example: pf = al.performance(aircraft_class='uav', propulsion_type='electric', mtow_kg=12.0, sref_m2=1.0, aspect_ratio=12.0, cd0=0.028, oswald_e=0.82, cl_max=1.4, cruise_altitude_m=1500, v_cruise_m_s=28.0, battery_energy_wh=900)"
    ),
    "ledger": (
        "Methods:\n"
        "  al.ledger.get() -> current project design ledger\n"
        "  al.ledger.update(baseline_ref=cand_ref, length_unit='m', decision_note='...',\n"
        "    specs=[{'id':'mtow','name':'Max MTOW','quantity':'mass','upper':60.0,'unit':'kg'}],\n"
        "    mission={'name':'cruise','propulsion_type':'electric','energy_available_wh':2500,'propulsive_efficiency':0.75,'reserve_fraction':0.15,'assumption_source':'user_input','segments':[{'name':'cruise','kind':'cruise','altitude_m':3000,'speed_m_s':25,'duration_s':21600}]},\n"
        "    load_cases=[{'name':'mtow','items':[]}])\n"
        "  Allowed spec quantities: 'span','area','mass','xcg','ycg','zcg','drag','l_d','static_margin','mission_energy','mission_fuel','range' (no extra keys like 'source').\n"
        "  IMPORTANT: Never put payload_kg/range_km inside `mission`. When payload/fuel/battery are ALREADY modeled inside OpenVSP CompMass (`add_packaging_bay`/`set_mass_props`), pass `load_cases=[{'name':'mtow','items':[]}]` so `al.buildup` does NOT double-count mass or shift Xcg away from `vspaero_stability`!\n"
        "  al.ledger.rollback(candidate_ref, decision_note='...') / al.ledger.compare(candidate_a, candidate_b)"
    ),
    "artifacts": (
        "Methods:\n"
        "  al.artifacts.list(kind=None, limit=30) -> list recent project artifacts\n"
        "  al.artifacts.read_json(artifact_ref) -> parsed JSON evidence\n"
        "  al.artifacts.read_text(artifact_ref) / read_bytes(artifact_ref)\n"
        "  al.artifacts.save_to_work(artifact_ref, '/work/out.stp', overwrite=True)"
    ),
    "whole_units": "count, remaining = al.whole_units(gross, per_unit, deductions=[setup, reserve])",
    "energy_schedule": (
        "al.energy_schedule(24, [(6, 42), (8, 15)], reserve=(15, 18), flexible_kw=22). "
        "For fixed costs given as energy, pass deductions_kwh=[cost, ...] instead of pre-subtracting. "
        "Check the original plan separately with all flying legs included and no flexible_kw."
    ),
    "electric_mission": (
        "Fixed-wing estimate without optimization. Example (assumptions, not design defaults):\n"
        "al.electric_mission(empty_kg=225, payload_kg=80, battery_kg=100, pack_wh_kg=190, "
        "usable_fraction=0.85, sref_m2=11, aspect_ratio=10, cd0=0.032, oswald_e=0.8, cl_max=1.5, "
        "propeller_efficiency=0.8, drive_efficiency=0.93, auxiliary_kw=0.4, altitude_m=250, "
        "legs=[(4, 28, 2), (36, 32, 0)], reserve=(12, 30, 0))\n"
        "Returns loaded_kg, nominal_kwh, usable_kwh, segments (battery_kw/kwh), task_kwh, reserve_kwh, "
        "required_kwh, margin_kwh. If margin_kwh is None inspect reason and segment. Recalculate for changed loading."
    ),
    "mission_closure": (
        "Usually run automatically inside `al.buildup(...)` after `vsp_analyze`. For standalone pre-3D sizing use `al.tradeoff(...)`.\n"
        "Standalone call: al.mission_closure(mission={'name':'cruise_mission','propulsion_type':'electric','energy_available_wh':900,'propulsive_efficiency':0.78,'reserve_fraction':0.15,'assumption_source':'user_input','segments':[{'name':'cruise','kind':'cruise','altitude_m':1500,'speed_m_s':28,'duration_s':7200}]}, sref_m2=1.0, mass_kg=12.0, cd0=0.028, aspect_ratio=12.0, oswald_e=0.82, cl_max=1.4)"
    ),
}


def help(topic: str | None = None) -> str:
    """Return concise signatures, field specs, and runnable examples for `aerolib`."""
    if topic:
        clean = str(topic).strip()
        if not clean or clean.startswith("_"):
            names = ", ".join(sorted(_PUBLIC_EXPORTS))
            return f"Unknown aerolib topic {topic!r}. Available: {names}"
        if "." in clean:
            parent_name, method_name = clean.split(".", 1)
            parent_obj = _PUBLIC_EXPORTS.get(parent_name)
            if parent_obj is not None and not method_name.startswith("_") and hasattr(parent_obj, method_name):
                sub = getattr(parent_obj, method_name)
                if callable(sub):
                    recipe = _HELP_RECIPES.get(parent_name)
                    body = f"{parent_name}.{method_name}{inspect.signature(sub)}\n{(inspect.getdoc(sub) or '').strip()}"
                    return f"{body}\n\n{recipe}" if recipe else body
        target = _PUBLIC_EXPORTS.get(clean)
        if target is None and hasattr(ledger, clean):
            target = getattr(ledger, clean)
        if target is None and hasattr(artifacts, clean):
            target = getattr(artifacts, clean)
        if target is None:
            names = ", ".join(sorted(_PUBLIC_EXPORTS))
            return f"Unknown aerolib topic {topic!r}. Available: {names}"
        recipe = _HELP_RECIPES.get(clean)
        if inspect.isfunction(target) or inspect.ismethod(target):
            body = f"{clean}{inspect.signature(target)}\n{(inspect.getdoc(target) or '').strip()}"
            return f"{body}\n\n{recipe}" if recipe else body
        methods = [
            f"  .{m}{inspect.signature(getattr(target, m))} — {(inspect.getdoc(getattr(target, m)) or '').splitlines()[0] if inspect.getdoc(getattr(target, m)) else ''}"
            for m in dir(target)
            if not m.startswith("_") and callable(getattr(target, m))
        ]
        body = f"{clean}:\n" + "\n".join(methods)
        return f"{body}\n\n{recipe}" if recipe else body

    lines = [
        "aerolib (SI units; import aerolib as al):",
        "Fixed-wing electric concept: al.electric_mission per loading. Check margin_kwh is not None before formatting.\n"
        "For explicit optimization studies: al.atmosphere -> al.airfoil -> al.tradeoff (or al.screen)",
        "Typical post-vsp_analyze workflow: al.ledger.update -> al.buildup(snapshot_ref=..., include_dynamics=True, loads=...) -> al.performance",
        "",
    ]
    for name, obj in _PUBLIC_EXPORTS.items():
        if callable(obj):
            doc = (inspect.getdoc(obj) or "").splitlines()[0] if inspect.getdoc(obj) else ""
            lines.append(f"- al.{name}{inspect.signature(obj)} — {doc}")
        else:
            mnames = [m for m in dir(obj) if not m.startswith("_") and callable(getattr(obj, m))]
            lines.append(f"- al.{name}: {', '.join(mnames)}")
    lines.append("")
    lines.append("Quick Reference & Return Keys (no need to call al.help() repeatedly):")
    for key in ("electric_mission", "atmosphere", "airfoil", "tradeoff", "screen", "buildup", "loads_weight", "dynamics", "performance", "ledger", "artifacts"):
        lines.append(f"\n[{key}]\n{_HELP_RECIPES[key]}")
    return "\n".join(lines)


__all__ = [
    "airfoil",
    "artifacts",
    "atmosphere",
    "bind_project_context",
    "buildup",
    "class2_component_weights",
    "convert",
    "dynamics",
    "electric_mission",
    "energy_schedule",
    "help",
    "ledger",
    "loads_weight",
    "make_sandbox_module",
    "mission_closure",
    "performance",
    "reset_project_context",
    "resolve_vehicle_taxonomy",
    "screen",
    "sweep",
    "tradeoff",
    "battery_draw_kw",
    "transit_minutes",
    "whole_units",
]
