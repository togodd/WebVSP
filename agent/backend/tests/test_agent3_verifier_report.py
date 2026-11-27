"""Verification gates the word "verified", and reports cite it."""
from __future__ import annotations

import json
import tempfile
import zipfile
from io import BytesIO
from pathlib import Path

from fastapi.testclient import TestClient

from app.agent3 import report as report_module
from app.agent3 import verifier
from app.api.main import create_app
from app.config import Settings


def _client() -> TestClient:
    return TestClient(create_app(Settings(Path(tempfile.mkdtemp())).ensure()))


def _project(client: TestClient) -> str:
    return client.post("/api/projects", json={"name": "verifier"}).json()["id"]


def _sizing(error: float = 0.0, status: str = "satisfied") -> dict:
    return {
        "wing_area_m2": 1.4, "span_m": 3.74, "aspect_ratio": 9.99,
        "stall_speed_mps": 9.76, "cruise_power_w": 40.0,
        "mass": {"total_kg": 5.79, "closure_error_fraction": error},
        "constraints": [{"name": "mass_budget", "status": status}, {"name": "mass_closure", "status": "satisfied"}],
    }


def test_geometry_and_sweep_checks():
    geometry = {"id": "g1", "metadata": {"checks": {"wing.span": True, "wing.area": True}}}
    assert verifier.verify_geometry(geometry).status == "pass"
    assert verifier.verify_geometry({"metadata": {"checks": {"wing.span": False}}}).status == "fail"
    assert verifier.verify_geometry(None).status == "inconclusive"

    sweep = {"cases": [{"cl": 0.42, "cd": .03, "converged": True}, {"cl": 0.68, "cd": .04, "converged": True}],
             "reference": {"sref": 1.4}}
    assert verifier.verify_sweep(sweep, 0.42).status == "pass"
    uncovered = verifier.verify_sweep(sweep, 0.95)
    assert uncovered.status == "inconclusive"
    assert "不在扫描范围" in uncovered.detail
    no_reference = verifier.verify_sweep({"cases": [{"cl": 0.4, "converged": True}], "reference": {}}, 0.4)
    assert no_reference.status == "fail"


def test_mass_closure_and_constraints_decide_sizing():
    assert verifier.verify_sizing(_sizing(), None).status == "pass"
    assert verifier.verify_sizing(_sizing(error=0.33), None).status == "fail"
    assert verifier.verify_sizing(_sizing(status="violated"), None).status == "fail"
    assert verifier.verify_sizing({"wing_area_m2": 1}, {}).status == "inconclusive"
    assert verifier.verify_sizing(_sizing(status="inconclusive"), None).status == "inconclusive"
    assert verifier.verify_sizing(_sizing(), {"aircraft": {"wingspan_limit": 4}}).status == "inconclusive"
    assert verifier.verify_sweep({"cases": [{"converged": True}], "reference": {"sref": 1}}, .4).status == "inconclusive"


def test_performance_without_coverage_is_not_verified():
    assert verifier.verify_performance(None).status == "inconclusive"
    assert verifier.verify_performance({"constraints": []}).status == "inconclusive"
    assert verifier.verify_performance({"constraints": [
        {"name": "cruise_cl_coverage", "status": "inconclusive"}]}).status == "inconclusive"
    assert verifier.verify_performance({"lift_to_drag": 14, "endurance_h": 2,
                                        "constraints": [{"name": "cruise_cl_coverage",
                                                         "status": "satisfied"}]}).status == "pass"


def test_verifier_endpoint_reports_each_stage():
    with _client() as client:
        pid = _project(client)
        state = client.app.state.agent
        state.database.save_sizing(pid, None, _sizing())
        body = client.get("/api/agent3/verifier", params={"project_id": pid}).json()
        names = {item["name"]: item["status"] for item in body["items"]}
        assert names["sizing"] == "pass"
        assert names["aero"] == "inconclusive"
        assert body["ready"] is False
        state.database.save_sizing(pid, None, {"wing_area_m2": 1})
        newer = client.get("/api/agent3/verifier", params={"project_id": pid}).json()
        assert next(row for row in newer["items"] if row["name"] == "sizing")["status"] == "inconclusive"


def test_report_includes_verification_and_exports_a_package():
    with _client() as client:
        pid = _project(client)
        state = client.app.state.agent
        state.database.save_sizing(pid, None, _sizing())
        state.database.save_artifact(state.artifacts.create(
            artifact_id="geo-1", project_id=pid, artifact_type="geometry_vsp3",
            data=b"model", metadata={"checks": {"wing.span": True}}))

        data, verification = report_module.collect(state, pid)
        html = report_module.render_html(data)
        assert "验证状态" in html
        assert "1.4 m²" in html
        assert "未通过或未验证" in data.summary
        pdf = report_module.render_pdf(data)
        assert pdf[:4] == b"%PDF"

        payload = report_module.build_package(data, [
            {"name": "geometry.vsp3", "sha256": "abc", "bytes": b"model"}])
        with zipfile.ZipFile(BytesIO(payload)) as archive:
            assert {"report.html", "design_state.json", "manifest.json"} <= set(archive.namelist())
            manifest = json.loads(archive.read("manifest.json"))
            assert manifest["verified"] is False

        built = client.post("/api/agent3/report", params={"project_id": pid}).json()
        assert built["pdf_artifact_id"]
        raw = client.get(f"/api/artifacts/{built['html_artifact_id']}/raw")
        assert raw.status_code == 200
        assert "验证状态" in raw.text
