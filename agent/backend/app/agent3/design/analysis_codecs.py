"""Registry of analysis-specific contracts, evidence views and comparison policies."""
from collections.abc import Callable
from dataclasses import dataclass

from .analysis_comparators import mass_comparison, stability_comparison, sweep_comparison
from .analysis_options import ANALYSES, NativeOptions, _normalize_native_options
from .analysis_summary import analysis_digest
from .fltk_import import import_workspace_sweep


@dataclass(frozen=True)
class AnalysisCodec:
    applicable_to: str
    prepare: Callable[[NativeOptions], NativeOptions] = _normalize_native_options
    summarize: Callable = analysis_digest
    compare: Callable | None = None
    uses_solver: bool = False
    import_workspace: Callable | None = None


_CODECS = {name: AnalysisCodec('Native analysis results and declared inputs') for name in ANALYSES}
_CODECS.update({
    'comp_mass': AnalysisCodec('Identical units, density assumptions, slicing and approximation', compare=mass_comparison),
    'parasite_drag': AnalysisCodec('Native component build-up for the declared flow and empirical correlations'),
    'wave_drag': AnalysisCodec('Equivalent-area approximation at the declared Mach number'),
    'vspaero_sweep': AnalysisCodec('Converged steady cases with common flow, references and solver setup',
                                  compare=sweep_comparison, uses_solver=True, import_workspace=import_workspace_sweep),
    'vspaero_stability': AnalysisCodec('One converged base point and six matching perturbations',
                                      compare=stability_comparison, uses_solver=True),
})


def get_codec(name: str) -> AnalysisCodec | None:
    return _CODECS.get(name)
