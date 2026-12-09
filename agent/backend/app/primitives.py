"""Zero-upward-dependency leaf primitives shared across config, models, compute, API, and agent3."""
from __future__ import annotations

from typing import Any, Literal, get_args

import httpx


class Cancelled(RuntimeError):
    """The caller aborted an in-flight host or model call; the result is discarded."""


# Canonical OpenVSP native analysis names and CAD export formats (SSOT across routes, compute, and design tools).
NativeAnalysisName = Literal[
    "vspaero_sweep",
    "vspaero_stability",
    "comp_mass",
    "parasite_drag",
    "wave_drag",
    "blade_element",
    "geometry_check",
    "surface_intersection",
    "fea_mesh",
    "export_cad",
    "planar_slice",
    "projection",
    "degen_geom",
    "surface_patches",
    "degen_geom_mesh",
    "eminton_lord",
]
NATIVE_SUPPORTED_ANALYSES: frozenset[str] = frozenset(get_args(NativeAnalysisName))

CadExportFormat = Literal[
    "step",
    "step_stitch",
    "iges",
    "stl",
    "obj",
    "degen_geom",
    "svg",
    "dxf",
    "cart3d",
    "gmsh",
    "plot3d",
    "selig_airfoil",
    "iges_stitch",
    "bem",
]
CAD_EXPORT_FORMATS: frozenset[str] = frozenset(get_args(CadExportFormat))

# Whole-aircraft builds and solvers need longer budgets than quick workspace/editor calls.
DESIGN_TIMEOUTS: dict[str, int] = {
    "engineering_design_render_views": 180,
    "engineering_design_native_analysis": 300,
    "engineering_design_python": 300,
    "engineering_model_inspect": 120,
    "engineering_model_open": 120,
    "engineering_design_candidate_create": 300,
    "engineering_design_candidate_inspect": 180,
    "engineering_design_candidate_apply": 180,
    "engineering_design_blank_base": 120,
    "engineering_design_snapshot": 120,
    "agent_workspace_write_bytes": 180,
}
DEFAULT_DESIGN_TIMEOUT = 45


def timeout_for(api: str) -> int:
    return DESIGN_TIMEOUTS.get(api, DEFAULT_DESIGN_TIMEOUT)


def same_origin_url(left: Any, right: Any) -> bool:
    """Return True iff two URLs share identical (scheme, host, port) for credential reuse."""
    if not isinstance(left, str) or not isinstance(right, str) or not left.strip() or not right.strip():
        return False
    try:
        x, y = httpx.URL(left), httpx.URL(right)
    except (ValueError, httpx.InvalidURL):
        return False
    if not x.scheme or not x.host or not y.scheme or not y.host:
        return False
    return (x.scheme, x.host, x.port) == (y.scheme, y.host, y.port)
