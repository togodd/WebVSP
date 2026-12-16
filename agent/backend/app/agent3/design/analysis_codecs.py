"""Registry of analysis-specific contracts and evidence views."""
from collections.abc import Callable
from dataclasses import dataclass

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
    prepare: Callable[[NativeOptions], NativeOptions] = _normalize_native_options
    summarize: Callable = summarize_generic
    uses_solver: bool = False
    import_workspace: Callable | None = None


_CODECS = {name: AnalysisCodec(summarize=summarize_generic) for name in ANALYSES}
_CODECS.update({
    "comp_mass": AnalysisCodec(summarize=summarize_comp_mass),
    "parasite_drag": AnalysisCodec(summarize=summarize_parasite_drag),
    "wave_drag": AnalysisCodec(summarize=summarize_wave_drag),
    "eminton_lord": AnalysisCodec(summarize=summarize_eminton_lord),
    "planar_slice": AnalysisCodec(summarize=summarize_planar_slice),
    "geometry_check": AnalysisCodec(summarize=summarize_geometry_check),
    "fea_mesh": AnalysisCodec(summarize=summarize_fea_mesh),
    "vspaero_sweep": AnalysisCodec(
        summarize=summarize_sweep,
        uses_solver=True,
        import_workspace=import_workspace_sweep,
    ),
    "vspaero_stability": AnalysisCodec(
        summarize=summarize_stability,
        uses_solver=True,
    ),
})


def get_codec(name: str) -> AnalysisCodec | None:
    return _CODECS.get(name)
