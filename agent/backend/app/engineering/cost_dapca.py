"""Raymer Ch. 18 DAPCA-IV conceptual aircraft cost estimator."""
from __future__ import annotations

from typing import Any

from .units import convert


def compute_dapca_iv(
    *,
    aircraft_class: str,
    oew_kg: float,
    v_max_m_s: float,
    production_qty: int = 100,
    cpi_factor: float = 1.38,
) -> dict[str, Any]:
    """Optional Raymer Ch. 18 DAPCA-IV conceptual cost model (explicit_assumption)."""
    if aircraft_class not in {"ga", "transport", "supersonic", "hybrid"}:
        return {
            "status": "not_applicable",
            "provenance": "explicit_assumption",
            "reason": f"DAPCA-IV historical labor regressions are calibrated for piloted metal/composite fixed-wing production aircraft, not '{aircraft_class}'.",
        }
    we_lb = max(200.0, float(convert(oew_kg, "kg", "lbm")))
    v_kt = max(60.0, float(convert(v_max_m_s, "m/s", "knot")))
    q = max(1, min(10000, int(production_qty)))

    h_eng = 4.86 * (we_lb ** 0.777) * (v_kt ** 0.894) * (q ** 0.163)
    h_tool = 5.99 * (we_lb ** 0.777) * (v_kt ** 0.696) * (q ** 0.263)
    h_mfg = 7.37 * (we_lb ** 0.820) * (v_kt ** 0.484) * (q ** 0.641)
    h_qc = 0.133 * h_mfg

    r_eng = 115.0 * cpi_factor
    r_tool = 118.0 * cpi_factor
    r_mfg = 98.0 * cpi_factor
    r_qc = 108.0 * cpi_factor

    c_dev = 91.3 * (we_lb ** 0.630) * (v_kt ** 1.300) * cpi_factor
    c_flt = 2498.0 * (we_lb ** 0.325) * (v_kt ** 0.822) * (4 ** 1.21) * cpi_factor
    c_mat = 22.1 * (we_lb ** 0.921) * (v_kt ** 0.621) * (q ** 0.799) * cpi_factor

    total_program_usd = h_eng * r_eng + h_tool * r_tool + h_mfg * r_mfg + h_qc * r_qc + c_dev + c_flt + c_mat
    unit_flyaway_usd = total_program_usd / q
    return {
        "status": "estimated",
        "provenance": "explicit_assumption",
        "production_qty": q,
        "cpi_factor": cpi_factor,
        "hours": {
            "engineering": round(h_eng, 0),
            "tooling": round(h_tool, 0),
            "manufacturing": round(h_mfg, 0),
            "quality_control": round(h_qc, 0),
        },
        "total_program_usd": round(total_program_usd, 0),
        "unit_flyaway_usd": round(unit_flyaway_usd, 0),
        "note": "Conceptual order-of-magnitude DAPCA-IV estimate (Raymer Ch. 18, excludes avionics & engine procurement).",
    }
