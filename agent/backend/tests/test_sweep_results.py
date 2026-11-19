"""Sweep parsing and compute-mode fields, with a canned host (no browser)."""
from __future__ import annotations

from app.api.main import AppState
from app.compute.host import RecordingHost
from app.config import Settings
from app.domain.schemas import Project
from app.tools.registry import ToolContext

CASES = [
    {"alpha": -2.0, "cl": 0.000022, "cd": 0.00064, "residual": -1.39},
    {"alpha": 0.0, "cl": 0.0, "cd": 0.00063, "residual": -11.97},
    {"alpha": 2.0, "cl": 0.0052, "cd": 0.00065, "residual": -1.42},
]


class SweepHost(RecordingHost):
    """A page that finished a three-case sweep, one history result per case."""

    def call(self, api, arguments):
        self.calls.append((api, dict(arguments)))
        if api == "GetAllResultsNames":
            return ["VSPAERO_History"]
        if api == "GetNumResults":
            return len(CASES)
        if api == "FindResultsID":
            index = int(arguments.get("index", 0))
            return f"history-{index}" if index < len(CASES) else ""
        if api == "GetDoubleResults":
            index = int(str(arguments["result_id"]).split("-")[-1])
            case = CASES[index]
            series = {
                "Alpha": [case["alpha"]] * 3,
                "Mach": [0.05] * 3,
                "CLtot": [case["cl"], case["cl"], case["cl"]],
                "CDtot": [0.001, case["cd"] * 1.1, case["cd"]],
                "CMytot": [-0.01] * 3,
                "L/D": [0.0, 0.0, 10.0],
                "log10( MaxResidual )": [0.5, -1.0, case["residual"]],
            }
            return series.get(arguments["data_name"], [])
        return None


def _state(tmp_path):
    state = AppState(Settings(tmp_path).ensure())
    state.database.save_project(Project(id="p1", name="x"))
    return state


def test_sweep_reads_the_last_row_of_each_case(tmp_path):
    state = _state(tmp_path)
    cases, warnings = state._run_sweep(SweepHost(), ToolContext(project_id="p1"), {"alpha_npts": 3})
    assert len(cases) == 3
    assert [case["alpha"] for case in cases] == [-2.0, 0.0, 2.0]
    assert [case["cl"] for case in cases] == [0.000022, 0.0, 0.0052]
    assert cases[0]["wake_iterations"] == 3
    # The -1.39 case keeps moving, but its CL is stable to <1%, so it counts as
    # settled; the -11.97 case converged outright.
    assert [case["converged"] for case in cases] == [True, True, True]
    assert cases[0]["residual_history"] == [0.5, -1.0, -1.39]
    assert cases[0]["cl_history"] == [0.000022, 0.000022, 0.000022]
    assert warnings == []
    assert not any("相同的 Alpha" in warning for warning in warnings)


def test_sweep_flags_duplicate_alpha(tmp_path):
    state = _state(tmp_path)

    class Duplicate(SweepHost):
        def call(self, api, arguments):
            if api == "GetDoubleResults" and arguments["data_name"] == "Alpha":
                self.calls.append((api, dict(arguments)))
                return [-2.0, -2.0]
            return super().call(api, arguments)

    cases, warnings = state._run_sweep(Duplicate(), ToolContext(project_id="p1"), {})
    assert any("相同的 Alpha" in warning for warning in warnings)


def test_compute_mode_reads_component_fields(tmp_path):
    state = _state(tmp_path)

    class Host(RecordingHost):
        def call(self, api, arguments):
            self.calls.append((api, dict(arguments)))
            if api == "GetAllDataNames":
                return ["Sref", "bref", "cref", "Label"]
            if api == "GetDoubleResults":
                return {"Sref": [1.4], "bref": [3.0], "cref": [0.47]}.get(arguments["data_name"], [])
            return None

    fields = state._read_result_fields(Host(), ToolContext(project_id="p1"), "comp-1")
    assert fields == {"Sref": [1.4], "bref": [3.0], "cref": [0.47]}
