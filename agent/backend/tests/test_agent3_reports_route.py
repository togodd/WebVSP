"""The compatibility report route uses the current evidence builder."""
from __future__ import annotations


from fastapi.testclient import TestClient

from app.api.main import create_app
from app.config import Settings


def test_report_route_requires_sweep_evidence_and_returns_the_built_artifact(tmp_path):
    client = TestClient(create_app(Settings(tmp_path).ensure()))
    state = client.app.state.agent
    with client:
        project = client.post("/api/projects", json={"name": "report"}).json()
        missing = client.post("/api/agent3/report", params={"project_id": project["id"]})
        assert missing.status_code == 422
        assert "No completed sweep evidence" in missing.json()["detail"]

        snapshot = state.artifacts.create(
            artifact_id="base-source", project_id=project["id"], artifact_type="design_base_vsp3", data=b"frozen",
        )
        state.database.save_artifact(snapshot)
        metadata = {"analysis": "vspaero_sweep", "source_ref": snapshot.id, "snapshot_sha256": snapshot.content_hash}
        sweep = state.artifacts.create(
            artifact_id="sweep-evidence", project_id=project["id"], artifact_type="native_analysis_json",
            json_payload={**metadata, "solver_build": "build", "effective_inputs": {"sweep": {"RefFlag": 0}},
                          "data": {"cases": [{"alpha_deg": alpha, "cl": .1 + alpha, "cd": .01,
                                              "log10_max_residual": -3} for alpha in range(3)]}},
            metadata=metadata,
        )
        state.database.save_artifact(sweep)
        response = client.post("/api/agent3/report", params={"project_id": project["id"]})
        assert response.status_code == 200
        result = response.json()
        assert result["verified"] is True and result["pdf_artifact_id"] is None
        report = client.get(f"/api/artifacts/{result['html_artifact_id']}/raw")
        assert report.status_code == 200 and "sweep-evidence" in report.text
