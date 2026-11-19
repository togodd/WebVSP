"""PDF and design package contain the same data as the HTML report."""
from __future__ import annotations

import io
import json
import zipfile

from app.agent.report import collect
from app.agent.report_package import available, build_package, render_pdf

SIZING = {"wing_area_m2": 1.4009, "span_m": 3.0, "aspect_ratio": 6.424,
          "stall_speed_mps": 9.201, "cruise_power_w": 118.9,
          "mass": {"energy_storage_kg": 1.689}, "constraints": []}
PERF = {"required_cl": 0.4179, "lift_to_drag": 14.17, "cruise_power_w": 45.5,
        "endurance_h": 5.19, "range_km": 261.6}
CONSTRAINTS = {"items": [{"source": "sizing", "name": "stall_speed", "status": "satisfied",
                          "measured": 9.201, "limit": 18.0}],
               "blocking": [], "ready_to_freeze": True}


def _data():
    return collect({"id": "p1", "name": "UAV", "stage": "performance"}, None, None,
                   SIZING, None, None, PERF, CONSTRAINTS, [], [])


def test_pdf_starts_with_a_pdf_header():
    if not available():
        return
    pdf = render_pdf(_data())
    assert pdf is not None
    assert pdf[:4] == b"%PDF"
    assert len(pdf) > 1000


def test_package_contains_report_state_and_manifest():
    payload = build_package(
        _data(),
        [{"id": "a1", "type": "performance", "name": "performance-a1.json",
          "sha256": "abc", "bytes": b'{"lift_to_drag": 14.17}'}],
        {"id": "r1", "status": "approved"},
        runtime={"openvsp": "WebVSP WASM"},
    )
    with zipfile.ZipFile(io.BytesIO(payload)) as archive:
        names = set(archive.namelist())
        assert {"report.html", "design_state.json", "revisions.json",
                "evidence.json", "manifest.json", "artifacts/performance-a1.json"} <= names
        state = json.loads(archive.read("design_state.json"))
        assert state["project_id"] == "p1"
        assert state["sizing"]["wing_area_m2"] == 1.4009
        manifest = json.loads(archive.read("manifest.json"))
        assert manifest["revision"]["id"] == "r1"
        assert manifest["artifacts"][0]["sha256"] == "abc"


def test_report_endpoint_writes_pdf(tmp_path):
    from fastapi.testclient import TestClient

    from app.api.main import create_app
    from app.config import Settings
    from app.domain.schemas import Project

    with TestClient(create_app(Settings(tmp_path).ensure())) as client:
        state = client.app.state.agent
        state.database.save_project(Project(id="p1", name="UAV"))
        state.database.save_sizing("p1", None, SIZING)
        body = client.post("/api/projects/p1/agent/report", json={"pdf": True}).json()
        assert body["pdf_artifact_id"]
        raw = client.get(f"/api/artifacts/{body['pdf_artifact_id']}/raw")
        assert raw.status_code == 200
        assert raw.content[:4] == b"%PDF"
        assert "application/pdf" in raw.headers["content-type"]


def test_design_package_endpoint_returns_a_zip(tmp_path):
    from fastapi.testclient import TestClient

    from app.api.main import create_app
    from app.config import Settings
    from app.domain.schemas import Project

    with TestClient(create_app(Settings(tmp_path).ensure())) as client:
        state = client.app.state.agent
        state.database.save_project(Project(id="p1", name="UAV"))
        state.database.save_sizing("p1", None, SIZING)
        body = client.post("/api/projects/p1/agent/design-package").json()
        raw = client.get(f"/api/artifacts/{body['artifact_id']}/raw")
        assert raw.status_code == 200
        assert raw.content[:2] == b"PK"
        with zipfile.ZipFile(io.BytesIO(raw.content)) as archive:
            assert "report.html" in archive.namelist()
