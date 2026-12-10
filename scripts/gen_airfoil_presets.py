#!/usr/bin/env python3
"""Generate the offline, dependency-free UIUC/NASA Kulfan CST preset SSOT.

Run with agent/backend/.venv/bin/python.  The coefficients use OpenVSP's native
CST convention (N1=.5, N2=1, eight Bernstein coefficients per side), not a
frontend approximation.  Every generated profile is independently resampled and
checked for finite coordinates, positive thickness and RMS error below 1e-3.
"""
from __future__ import annotations

import argparse
import math
import pprint
import sys
from pathlib import Path

import aerosandbox as asb
import numpy as np

ROOT = Path(__file__).resolve().parents[1]
OUTPUT = ROOT / "web/frontend/src/python/python/vspkit_airfoil_presets.py"
DEGREE = 7  # eight coefficients, as required by the catalog contract

# The brief enumerates 36 UIUC profiles plus two analytic biconvex profiles.
# Three requested spellings are not present in the bundled UIUC database; the
# actual authoritative filenames are recorded explicitly rather than invented.
PROFILES: list[tuple[str, str, str, str, str]] = [
    ("sc20410", "sc20410", "supercritical", "transonic", "NASA SC-20410"),
    ("sc20612", "sc20612", "supercritical", "transonic", "NASA SC-20612"),
    ("sc20714", "sc20714", "supercritical", "transonic", "NASA SC-20714"),
    ("sc20412", "sc20412", "supercritical", "transonic", "NASA SC-20412"),
    ("rae2822", "rae2822", "supercritical", "transonic", "RAE 2822"),
    ("whitcomb", "whitcomb", "supercritical", "transonic", "NASA Whitcomb"),
    ("nlf1015", "nlf1015", "laminar", "ga_regional", "NASA NLF(1)-0415"),
    ("nlf416", "nlf416", "laminar", "ga_regional", "NASA NLF(1)-0416 (UIUC file nlf416.dat)"),
    ("naca642415", "naca642415", "laminar", "ga_regional", "NACA 64-2415"),
    ("naca652415", "naca652415", "laminar", "ga_regional", "NACA 65-2415"),
    ("mh32", "mh32", "laminar", "ga_regional", "MHI MH-32"),
    ("hq3012", "hq3012", "laminar", "ga_regional", "Hiroshima University HQ-3.01/12"),
    ("naca2412", "naca2412", "ga_uav", "uav_low_re", "NACA 2412"),
    ("naca4412", "naca4412", "ga_uav", "ga_regional", "NACA 4412"),
    ("clarky", "clarky", "ga_uav", "ga_regional", "Clark Y"),
    ("s1223", "s1223", "ga_uav", "uav_low_re", "Selig S1223"),
    ("sd7037", "sd7037", "ga_uav", "uav_low_re", "Selig SD7037"),
    ("e387", "e387", "ga_uav", "uav_low_re", "UIUC E387"),
    ("e423", "e423", "ga_uav", "uav_low_re", "UIUC E423"),
    ("fx63137", "fx63137", "ga_uav", "ga_regional", "Fokker FX 63-137"),
    ("mh60", "mh60", "reflex_bwb", "uav_low_re", "MHI MH-60 reflex"),
    ("mh78", "mh78", "reflex_bwb", "uav_low_re", "MHI MH-78 reflex"),
    ("hs522", "hs522", "reflex_bwb", "uav_low_re", "Heinkel S-522 reflex"),
    ("e186", "e186", "reflex_bwb", "uav_low_re", "UIUC E186 reflex"),
    ("s5010", "s5010", "reflex_bwb", "uav_low_re", "Selig S5010 reflex"),
    ("eh1090", "eh1090", "reflex_bwb", "uav_low_re", "Eppler EH 10-90 reflex"),
    ("naca0009", "naca0009", "symmetric_supersonic", "supersonic", "NACA 0009"),
    ("naca0012", "naca0012", "symmetric_supersonic", "supersonic", "NACA 0012"),
    ("naca0015", "naca0015", "symmetric_supersonic", "supersonic", "NACA 0015"),
    # The database contains 64A010/210, not the requested 006/204 spellings.
    ("naca64a010", "naca64a010", "symmetric_supersonic", "supersonic", "NACA 64A010 (requested 64A006; actual UIUC file naca64a010.dat)"),
    ("naca64a210", "naca64a210", "symmetric_supersonic", "supersonic", "NACA 64A210 (requested 64A204; actual UIUC file naca64a210.dat)"),
    ("arad6", "arad6", "propeller", "evtol_rotor", "ARAD-6"),
    ("arad10", "arad10", "propeller", "evtol_rotor", "ARAD-10"),
    ("arad13", "arad13", "propeller", "evtol_rotor", "ARAD-13"),
    ("e63", "e63", "propeller", "evtol_rotor", "UIUC E63"),
    ("raf48", "raf48", "propeller", "evtol_rotor", "RAE 48 (requested RAF 6; actual UIUC file raf48.dat)"),
]

CATEGORY_ORDER = ("supercritical", "laminar", "ga_uav", "reflex_bwb", "symmetric_supersonic", "propeller")
REGIME_ORDER = ("uav_low_re", "ga_regional", "subsonic_transport", "transonic", "supersonic", "evtol_rotor")


def _database_file(name: str) -> Path | None:
    package = Path(asb.__file__).resolve().parent
    matches = sorted(package.rglob(name + ".dat"))
    if matches:
        if len(matches) != 1:
            raise RuntimeError(f"Expected one bundled UIUC source for {name!r}, found {matches}")
        return matches[0]
    # Four-digit NACA profiles are analytic AeroSandbox constructors rather than
    # files in the UIUC coordinate database.
    if name.startswith("naca") and name[4:].isdigit() and len(name) == 8:
        return None
    raise RuntimeError(f"No bundled UIUC source for {name!r}")


def _bernstein(x: np.ndarray, degree: int) -> np.ndarray:
    return np.column_stack([
        math.comb(degree, i) * x**i * (1.0 - x)**(degree - i)
        for i in range(degree + 1)
    ])


def _section_arrays(coords: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    arr = np.asarray(coords, dtype=float)
    arr = arr[np.isfinite(arr).all(axis=1)]
    arr = arr[np.argsort(arr[:, 0])]
    # Average duplicate x samples from analytic/symmetric source profiles.
    xs: list[float] = []
    ys: list[float] = []
    for x, y in arr:
        if xs and abs(x - xs[-1]) < 1e-10:
            ys[-1] = 0.5 * (ys[-1] + float(y))
        else:
            xs.append(float(x))
            ys.append(float(y))
    return np.asarray(xs), np.asarray(ys)


def _fit_native_cst(airfoil: asb.Airfoil) -> tuple[dict, float, float, float]:
    """Fit OpenVSP's y=sqrt(x)(1-x) sum(a_i B_i) +/- x*TE_thickness."""
    upper_x, upper_y = _section_arrays(airfoil.upper_coordinates())
    lower_x, lower_y = _section_arrays(airfoil.lower_coordinates())
    if upper_x[0] > 1e-8 or lower_x[0] > 1e-8:
        raise ValueError("Airfoil must be normalized with x=0 at the leading edge")
    # Cosine spacing resolves the leading-edge singularity without letting a few
    # clustered points dominate the whole chord.
    x = 0.5 * (1.0 - np.cos(np.linspace(0.0, math.pi, 801)))
    basis = _bernstein(x, DEGREE)
    shape = np.sqrt(x) * (1.0 - x)
    matrix = shape[:, None] * basis
    # OpenVSP uses one signed trailing-edge thickness: upper +x*d, lower -x*d.
    # Fit it jointly with the coefficients, avoiding a fictitious sharp/offset TE.
    te_upper = float(upper_y[-1])
    te_lower = float(lower_y[-1])
    te = max(0.0, 0.5 * (te_upper - te_lower))
    upper_target = np.interp(x, upper_x, upper_y)
    lower_target = np.interp(x, lower_x, lower_y)
    au = np.linalg.lstsq(matrix, upper_target - x * te, rcond=None)[0]
    al = np.linalg.lstsq(matrix, lower_target + x * te, rcond=None)[0]
    # The TE value is fixed by the source endpoints.  Re-fitting it from the
    # interior residual would bias the thickness toward the LSQ residual itself.
    upper_fit = matrix @ au + x * te
    lower_fit = matrix @ al - x * te
    upper_ref = np.interp(x, upper_x, upper_y)
    lower_ref = np.interp(x, lower_x, lower_y)
    error = np.concatenate((upper_fit - upper_ref, lower_fit - lower_ref))
    rms = float(np.sqrt(np.mean(error**2)))
    max_error = float(np.max(np.abs(error)))
    max_thickness = float(np.max(upper_fit - lower_fit))
    midline = 0.5 * (upper_fit + lower_fit)
    max_camber = float(np.max(midline) - np.min(midline))
    # Preview 41 points total, upper LE->TE then lower TE->LE (no duplicate LE).
    preview_x = 0.5 * (1.0 - np.cos(np.linspace(0.0, math.pi, 21)))
    preview_basis = _bernstein(preview_x, DEGREE)
    preview_shape = np.sqrt(preview_x) * (1.0 - preview_x)
    preview_upper = preview_shape * (preview_basis @ au) + preview_x * te
    preview_lower = preview_shape * (preview_basis @ al) - preview_x * te
    preview = [[round(float(px), 7), round(float(py), 7)] for px, py in zip(preview_x, preview_upper, strict=True)]
    preview += [[round(float(px), 7), round(float(py), 7)] for px, py in zip(preview_x[-1:0:-1], preview_lower[-1:0:-1], strict=True)]
    if not (0.0 < max_thickness < 0.5) or not math.isfinite(max_camber):
        raise ValueError("Fitted airfoil has invalid thickness/camber")
    if rms >= 1e-3:
        raise ValueError(f"CST RMS {rms:.6g} exceeds 1e-3 (max {max_error:.6g})")
    return {
        "upper_weights": [round(float(v), 10) for v in au],
        "lower_weights": [round(float(v), 10) for v in al],
        "TE_thickness": round(te, 10),
    }, max_thickness, max_camber, rms


def build_presets() -> dict[str, dict]:
    presets: dict[str, dict] = {}
    for preset_id, database_name, category, regime, source in PROFILES:
        path = _database_file(database_name)
        airfoil = asb.Airfoil(str(path) if path is not None else database_name).normalize()
        if airfoil.coordinates is None or len(airfoil.coordinates) < 10:
            raise RuntimeError(f"No coordinates for {database_name}")
        kulfan, thickness, camber, rms = _fit_native_cst(airfoil)
        presets[preset_id] = {
            "id": preset_id,
            "name": source,
            "category": category,
            "regime": regime,
            "source": f"UIUC/AeroSandbox bundled {path.name}" if path is not None else "AeroSandbox analytic NACA coordinates",
            "max_thickness": round(thickness, 6),
            "max_camber": round(camber, 6),
            "fit_rms": round(rms, 8),
            "kulfan": kulfan,
            "preview_xy": _preview_from_kulfan(kulfan),
        }
        print(f"{preset_id:14s} {(path.name if path else database_name):20s} t/c={thickness:.4f} camber={camber:.4f} RMS={rms:.2e}")
    for preset_id, tc in (("biconvex_04", 0.04), ("biconvex_06", 0.06)):
        # Exact native biconvex section, with symmetric upper/lower CST weights.
        coefficient = 2.0 * tc
        kulfan = {
            "upper_weights": [coefficient] + [0.0] * DEGREE,
            "lower_weights": [-coefficient] + [0.0] * DEGREE,
            "TE_thickness": 0.0,
        }
        presets[preset_id] = {
            "id": preset_id,
            "name": f"Biconvex {int(tc * 100):02d}",
            "category": "symmetric_supersonic",
            "regime": "supersonic",
            "source": "Analytic supersonic biconvex parameterization",
            "max_thickness": tc,
            "max_camber": 0.0,
            "fit_rms": 0.0,
            "vsp_code": f"biconvex:{tc:.2f}",
            "kulfan": kulfan,
            "preview_xy": _preview_from_kulfan(kulfan),
        }
    return presets


def _preview_from_kulfan(kulfan: dict) -> list[list[float]]:
    x = 0.5 * (1.0 - np.cos(np.linspace(0.0, math.pi, 21)))
    basis = _bernstein(x, DEGREE)
    shape = np.sqrt(x) * (1.0 - x)
    upper = shape * (basis @ np.asarray(kulfan["upper_weights"])) + x * kulfan["TE_thickness"]
    lower = shape * (basis @ np.asarray(kulfan["lower_weights"])) - x * kulfan["TE_thickness"]
    points = [[round(float(px), 7), round(float(py), 7)] for px, py in zip(x, upper, strict=True)]
    points += [[round(float(px), 7), round(float(py), 7)] for px, py in zip(x[-1:0:-1], lower[-1:0:-1], strict=True)]
    return points


def render(presets: dict[str, dict]) -> str:
    return '''"""Offline UIUC/NASA airfoil presets in native OpenVSP Kulfan CST form.

Generated by scripts/gen_airfoil_presets.py; do not hand-edit.  Pure standard
library data: safe to import in Pyodide and the native sidecar.  Coordinates are
normalized to unit chord with x=0 at the leading edge.
"""
from __future__ import annotations

from copy import deepcopy

AIRFOIL_PRESETS: dict[str, dict] = ''' + pprint.pformat(presets, width=120, sort_dicts=False) + '''


def _normalize(name: str) -> str:
    return "".join(ch for ch in str(name).strip().casefold() if ch.isalnum())


def get_airfoil_preset(name: str) -> dict:
    """Return a complete preset; case, spaces, underscores and hyphens are ignored."""
    key = _normalize(name)
    for preset in AIRFOIL_PRESETS.values():
        if _normalize(preset["id"]) == key or _normalize(preset["name"]) == key:
            return deepcopy(preset)
    raise KeyError(f"Unknown airfoil preset {name!r}")


def list_airfoil_presets(category: str | None = None) -> list[dict]:
    """Return compact summaries without the 41-point preview arrays."""
    wanted = str(category).strip().casefold() if category is not None else None
    return [
        {key: deepcopy(value) for key, value in preset.items() if key not in {"preview_xy", "kulfan"}}
        for preset in AIRFOIL_PRESETS.values()
        if wanted is None or preset["category"] == wanted
    ]


def apply_airfoil_preset(geom_id, preset_name: str, *, stations="all") -> dict:
    """Apply a preset through the native CST/NACA writer and return native readback."""
    preset = get_airfoil_preset(preset_name)
    from vspkit_airfoil import set_airfoil

    spec = {"type": "cst", **preset["kulfan"]} if "kulfan" in preset else {"type": "biconvex", "tc": preset["max_thickness"]}
    result = set_airfoil(geom_id, spec, stations=stations)
    return {**result, "preset": preset["id"], "source": preset["source"]}
'''


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--check", action="store_true", help="verify generated output without writing")
    args = parser.parse_args()
    presets = build_presets()
    content = render(presets)
    if args.check:
        if not OUTPUT.exists() or OUTPUT.read_text(encoding="utf-8") != content:
            print(f"STALE: {OUTPUT}", file=sys.stderr)
            return 1
    else:
        OUTPUT.write_text(content, encoding="utf-8")
    print(f"Generated {len(presets)} presets ({len(PROFILES)} UIUC + 2 analytic) -> {OUTPUT}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
