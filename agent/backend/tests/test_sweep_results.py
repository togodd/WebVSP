"""Sweep parsing and compute-mode fields, with a canned host (no browser)."""
from __future__ import annotations

from app.api.main import AppState
from app.compute.host import RecordingHost
from app.config import Settings
from app.domain.schemas import Project
from app.tools.registry import ToolContext


def _state(tmp_path):
    return AppState(Settings(tmp_path).ensure())


def test_sweep_parses_cases_and_flags_unconverged(tmp_path):
    state = _state(tmp_path)
    state.database.save_project(Project(id="p1", name="x"))
    host = RecordingHost(results={
        "SetAnalysisInputDefaults": None,
        "SetIntAnalysisInput": None,
        "SetDoubleAnalysisInput": None,
        "ExecAnalysis": "sweep-id",
        "GetAllResultsNames": ["VSPAERO_History"],
        "FindResultsID": "history-1",
        "GetDoubleResults": None,
    })

    fields = {
        "Alpha": [-2.0, 0.0, 2.0],
        "Mach": [0.05, 0.05, 0.05],
        "CLtot": [0.1, 0.2, 0.3],
        "CDtot": [0.01, 0.02, 0.03],
        "CMytot": [-0.01, -0.02, -0.03],
        "L/D": [10.0, 10.0, 10.0],
        "log10( MaxResidual )": [-4.0, -4.0, -4.0],
    }

    class Host(RecordingHost):
        def call(self, api, arguments):
            self.calls.append((api, dict(arguments)))
            if api == "GetDoubleResults":
                return fields.get(arguments["data_name"], [])
            return host.results.get(api)

    context = ToolContext(project_id="p1")
    cases, warnings = state._run_sweep(Host(), context, {"alpha_npts": 3})
    assert len(cases) == 3
    assert [case["alpha"] for case in cases] == [-2.0, 0.0, 2.0]
    assert [case["cl"] for case in cases] == [0.1, 0.2, 0.3]
    assert all(case["converged"] for case in cases)
    assert warnings == []


def test_sweep_reports_constant_alpha_and_non_convergence(tmp_path):
    state = _state(tmp_path)
    state.database.save_project(Project(id="p1", name="x"))
    fields = {
        "Alpha": [-2.0, -2.0],
        "Mach": [0.05, 0.05],
        "CLtot": [0.0, -0.005],
        "CDtot": [0.0006, 0.0007],
        "log10( MaxResidual )": [0.5, 0.4],
    }

    class Host(RecordingHost):
        def call(self, api, arguments):
            self.calls.append((api, dict(arguments)))
            if api == "GetDoubleResults":
                return fields.get(arguments["data_name"], [])
            if api == "GetAllResultsNames":
                return ["VSPAERO_History"]
            if api == "FindResultsID":
                return "history-1"
            return None

    cases, warnings = state._run_sweep(Host(), ToolContext(project_id="p1"), {"alpha_npts": 2})
    assert len(cases) == 2
    assert not any(case["converged"] for case in cases)
    assert any("相同的 Alpha" in warning for warning in warnings)
    assert any("收敛阈值" in warning for warning in warnings)


def test_compute_mode_reads_component_fields(tmp_path):
    state = _state(tmp_path)
    state.database.save_project(Project(id="p1", name="x"))

    class Host(RecordingHost):
        def call(self, api, arguments):
            self.calls.append((api, dict(arguments)))
            if api == "GetAllDataNames":
                return ["Sref", "bref", "cref", "Label"]
            if api == "GetDoubleResults":
                return {"Sref": [1.4], "bref": [3.0], "cref": [0.47]}.get(arguments["data_name"], [])
            if api == "FindResultsID":
                return "comp-1"
            return None

    fields = state._read_result_fields(Host(), ToolContext(project_id="p1"), "comp-1")
    assert fields == {"Sref": [1.4], "bref": [3.0], "cref": [0.47]}
