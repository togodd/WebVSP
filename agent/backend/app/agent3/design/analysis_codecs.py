"""Registry of analysis-specific contracts, evidence views and comparison policies."""
from collections.abc import Callable
from dataclasses import dataclass

from .analysis_comparators import (
    mass_comparison,
    stability_comparison,
    sweep_comparison,
)
from .analysis_options import ANALYSES, NativeOptions, _normalize_native_options
from .analysis_summary import (
    summarize_comp_mass,
    summarize_eminton_lord,
    summarize_fea_mesh,
    summarize_generic,
    summarize_geometry_check,
    summarize_parasite_drag,
    summarize_planar_slice,
    summarize_stability,
    summarize_sweep,
    summarize_wave_drag,
)
from .fltk_import import import_workspace_sweep


@dataclass(frozen=True)
class AnalysisCodec:
    applicable_to: str
    prepare: Callable[[NativeOptions], NativeOptions] = _normalize_native_options
    summarize: Callable = summarize_generic
    compare: Callable | None = None
    uses_solver: bool = False
    import_workspace: Callable | None = None


_CODECS = {name: AnalysisCodec('Native analysis results and declared inputs', summarize=summarize_generic) for name in ANALYSES}
_CODECS.update({
    'comp_mass': AnalysisCodec(
        'Identical units, density assumptions, slicing and approximation',
        summarize=summarize_comp_mass,
        compare=mass_comparison,
    ),
    'parasite_drag': AnalysisCodec(
        'Native component build-up for the declared flow and empirical correlations',
        summarize=summarize_parasite_drag,
    ),
    'wave_drag': AnalysisCodec(
        'Equivalent-area approximation at the declared Mach number',
        summarize=summarize_wave_drag,
    ),
    'eminton_lord': AnalysisCodec(
        'Eminton-Lord supersonic wave-drag integral for supplied cross-sectional area distribution',
        summarize=summarize_eminton_lord,
    ),
    'planar_slice': AnalysisCodec(
        'Planar cross-sectional area slices (including optional MeasureDuct=1 internal flowpath)',
        summarize=summarize_planar_slice,
    ),
    'geometry_check': AnalysisCodec(
        'Native OpenVSP GeometryAnalysis checks (interference, packaging, tipover/tipback, clearance, visibility)',
        summarize=summarize_geometry_check,
    ),
    'fea_mesh': AnalysisCodec(
        'Native OpenVSP FeaMeshAnalysis topology counts and optional CalculiX/NASTRAN/Gmsh/STEP exports',
        summarize=summarize_fea_mesh,
    ),
    'vspaero_sweep': AnalysisCodec(
        'Converged steady cases with common flow, references and solver setup',
        summarize=summarize_sweep,
        compare=sweep_comparison,
        uses_solver=True,
        import_workspace=import_workspace_sweep,
    ),
    'vspaero_stability': AnalysisCodec(
        'One converged base point and six matching perturbations',
        summarize=summarize_stability,
        compare=stability_comparison,
        uses_solver=True,
    ),
})


def get_codec(name: str) -> AnalysisCodec | None:
    return _CODECS.get(name)
