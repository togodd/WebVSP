"""Compact native-analysis digests survive the model projection."""
from __future__ import annotations

import json

from app.agent3.design.analysis_tool import analysis_digest
from app.agent3.tool_output import project_output


def _stability_evidence():
    return {
        "analysis": "vspaero_stability",
        "native_analysis": "VSPAEROSweep",
        "snapshot_sha256": "a" * 64,
        "solver_launches": 1,
        "warnings": ["raw native units"],
        "data": {
            "sweep_inputs": {"Sref": 1.5, "bref": 3, "cref": 0.5, "Xcg": 2, "AlphaStart": -2,
                             "AlphaEnd": 4, "AlphaNpts": 4, "Vinf": 25, "RefFlag": 0},
            "solver": {"exitCode": 0, "version": "vspaero", "args": ["-stab"]},
            "convergence": [{"max_log10_residual": -12.5}, {"max_log10_residual": -4.0}],
            "stability": [{
            "id": "case-1",
            "fields": {
                "FC_AoA_": [-2], "CL_Total": [0.12], "CD_Total": [0.02], "CMy_Total": [-0.01],
                "CL_Alpha": [4.2], "CMm_Alpha": [12.9], "X_np": [0.52], "SM": [-0.03],
                "CMl_Beta": [0.02], "CMn_Beta": [0.003], "CMm_q": [-64.0], "CMn_r": [-0.002],
            },
            }],
        },
        "evidence": {"artifact_ref": "art-1"},
    }


def test_stability_digest_keeps_coefficients_and_stays_small():
    digest = analysis_digest(_stability_evidence(), [])
    assert digest["rows"][0]["CL"] == 0.12
    assert digest["rows"][0]["X_np"] == 0.52
    assert digest["rows"][0]["Cmq"] == -64.0
    assert digest["convergence"]["max_log10_residual"] == -4.0
    assert digest["reference"]["Sref"] == 1.5
    assert digest["artifact_ref"] == "art-1"
    assert len(json.dumps(digest, ensure_ascii=False)) < 4000


def test_sweep_digest_summarises_cases_without_spanwise_arrays():
    evidence = _stability_evidence()
    evidence["analysis"] = "vspaero_sweep"
    evidence["data"] = {
        "cases": [{"alpha_deg": 0, "cl": 0.4, "cd": 0.03, "cmy": -0.01, "converged": True}],
        "spanwise_loads": [{"id": "wing", "fields": {"cl": [0.1, 0.2, 0.3]}}],
        "reference": {"sref": 1.5, "bref": 3, "cref": 0.5},
        "solver": {"exitCode": 0, "version": "vspaero"},
    }
    digest = analysis_digest(evidence, [])
    assert digest["cases"][0]["cl"] == 0.4
    assert digest["spanwise"]["section_count"] == 1
    assert digest["spanwise"]["sections"][0]["cl_max"] == 0.3
    assert "spanwise_loads" not in json.dumps(digest)


def test_comp_mass_digest_keeps_totals_and_component_summary():
    evidence = _stability_evidence()
    evidence["analysis"] = "comp_mass"
    evidence["data"] = {
        "totals": {"wet_area": 4.7},
        "mass_properties": {"mass": 12.0, "cg": [1.0, 0, 0]},
        "components": [{"name": "Wing", "wet_area": 4.0, "mass": 5.0}],
        "wetted_reference_ratio": 2.2,
    }
    digest = analysis_digest(evidence, [])
    assert digest["totals"]["wet_area"] == 4.7
    assert digest["components"][0]["name"] == "Wing"
    assert digest["wetted_reference_ratio"] == 2.2


def test_projection_keeps_digest_when_raw_payload_is_oversized():
    payload = {
        "digest": _stability_evidence()["data"]["stability"],
        "data": {"cases": [{"index": index, "value": "x" * 100} for index in range(500)]},
    }
    text, truncated = project_output(payload)
    assert truncated is True
    assert "digest" in json.loads(text)
    assert "truncated" in json.loads(text)
