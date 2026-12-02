"""The compatibility report route uses the current evidence builder."""
from __future__ import annotations

import tempfile
from pathlib import Path
from types import SimpleNamespace

from fastapi.testclient import TestClient

from app.agent3.engineering.tools import EngineeringTools
from app.api.main import create_app
from app.config import Settings


def test_report_route_requires_sweep_evidence_and_returns_the_built_artifact(monkeypatch):
    client = TestClient(create_app(Settings(Path(tempfile.mkdtemp())).ensure()))
    state = client.app.state.agent
    with client:
        project = client.post("/api/projects", json={"name": "report"}).json()
        missing = client.post("/api/agent3/report", params={"project_id": project["id"]})
        assert missing.status_code == 422
        assert "No completed sweep evidence" in missing.json()["detail"]

        sweep = state.artifacts.create(
            artifact_id="sweep-evidence",
            project_id=project["id"],
            artifact_type="aero_result",
            data=b'{"mode":"sweep"}',
            metadata={"mode": "sweep"},
        )
        state.database.save_artifact(sweep)

        def build_report(self, args):
            assert args.evidence_refs == ["sweep-evidence"]
            assert args.format == "html"
            return SimpleNamespace(
                ok=True,
                error=None,
                data={"artifact_ref": "report-1", "verified": True},
            )

        monkeypatch.setattr(EngineeringTools, "build_report", build_report)
        response = client.post("/api/agent3/report", params={"project_id": project["id"]})
        assert response.status_code == 200
        assert response.json() == {
            "html_artifact_id": "report-1",
            "pdf_artifact_id": None,
            "verified": True,
        }
