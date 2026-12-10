"""Focused component-library API coverage with disposable Settings homes."""
from __future__ import annotations

import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.api.main import create_app
from app.config import Settings

VSP3 = b"<Vsp_Geometry>\n  <Vsp_Name>test</Vsp_Name>\n</Vsp_Geometry>\n"


@pytest.fixture
def client(tmp_path: Path):
    with TestClient(create_app(Settings(home=tmp_path))) as test_client:
        yield test_client


def _upload(client: TestClient, component_id: str = "wing-test", **fields):
    payload = {
        "name": "Test wing",
        "scope": "global",
        "domain": "fixed_wing",
        "description": "A reusable test wing",
        "tags": json.dumps(["wing", "test"]),
        "geom_count": "1",
        "source_geom_name": "Wing",
        "params_json": json.dumps({"span": 6.0, "sweep": 4.0}),
    }
    payload.update(fields)
    return client.post(
        "/api/components/user",
        files={"file": (component_id, VSP3, "application/octet-stream")},
        data=payload,
    )


def test_catalog_uses_24_record_ssot_and_reference_aircraft(client: TestClient) -> None:
    response = client.get("/api/components/catalog")
    assert response.status_code == 200
    body = response.json()
    assert len(body["components"]) == 24
    assert len({item["id"] for item in body["components"]}) == 24
    assert body["domains"] and body["regimes"]
    assert all("preview_xy" not in item for item in body["airfoil_presets"])
    assert body["reference_aircraft"]
    assert all(item["name"] and item["source"] for item in body["reference_aircraft"])


def test_catalog_filters_and_lookup(client: TestClient) -> None:
    catalog = client.get("/api/components/catalog").json()
    first = catalog["components"][0]
    response = client.get("/api/components", params={"domain": first["domain"], "regime": first["regime"]})
    assert response.status_code == 200
    assert first["id"] in {item["id"] for item in response.json()["components"]}


def test_airfoil_listing_builtin_uiuc_and_compact_shape(client: TestClient) -> None:
    response = client.get("/api/components/airfoils")
    assert response.status_code == 200
    rows = response.json()["airfoils"]
    assert len(rows) == 36
    assert all(row["source"] == "builtin" for row in rows)
    assert all("preview_xy" not in row for row in rows)

    uiuc = client.get("/api/components/airfoils", params={"q": "ag10"})
    assert uiuc.status_code == 200
    assert any(row["name"] == "ag10" and row["source"] == "uiuc_database" for row in uiuc.json()["airfoils"])


def test_airfoil_cst_builtin_and_local_uiuc_fit(client: TestClient) -> None:
    builtin = client.get("/api/components/airfoils/naca2412/cst")
    assert builtin.status_code == 200
    assert builtin.json()["id"] == "naca2412"
    assert builtin.json()["preview_xy"]
    assert builtin.json()["kulfan"]

    fitted = client.get("/api/components/airfoils/ag10/cst")
    assert fitted.status_code == 200
    body = fitted.json()
    assert body["source"] == "uiuc_database"
    assert len(body["upper_weights"]) == len(body["lower_weights"]) == 8
    assert len(body["preview_xy"]) == 41
    assert client.get("/api/components/airfoils/ag10/cst").json() == body


def test_upload_download_metadata_and_delete_roundtrip(client: TestClient, tmp_path: Path) -> None:
    uploaded = _upload(client)
    assert uploaded.status_code == 201, uploaded.text
    record = uploaded.json()
    assert record["component_id"] == "wing-test"
    assert record["tags"] == ["wing", "test"]
    assert record["params"] == {"span": 6.0, "sweep": 4.0}
    assert record["geom_count"] == 1
    assert record["sha256"]
    assert record["updated_at"]
    root = tmp_path / "components"
    assert (root / "wing-test.vsp3").read_bytes() == VSP3
    assert json.loads((root / "wing-test.meta.json").read_text())["component_id"] == "wing-test"

    listed = client.get("/api/components/user")
    assert listed.status_code == 200
    assert listed.json()["components"] == [record]

    downloaded = client.get("/api/components/user/global/wing-test/file")
    assert downloaded.status_code == 200
    assert downloaded.headers["content-type"] == "application/octet-stream"
    assert downloaded.content == VSP3

    deleted = client.delete("/api/components/user/global/wing-test")
    assert deleted.status_code == 200
    assert deleted.json() == {"ok": True, "deleted": "wing-test"}
    assert not (root / "wing-test.vsp3").exists()
    assert not (root / "wing-test.meta.json").exists()
    assert client.get("/api/components/user/global/wing-test/file").status_code == 404
    assert client.get("/api/components/user").json()["components"] == []


def test_project_and_global_scopes_sort_and_remain_isolated(client: TestClient, tmp_path: Path) -> None:
    first = _upload(client, "global-part")
    assert first.status_code == 201
    second = _upload(
        client, "project-part", scope="project", project_id="project-1",
    )
    assert second.status_code == 201
    assert (tmp_path / "projects/project-1/components/project-part.vsp3").is_file()
    listing = client.get("/api/components/user", params={"project_id": "project-1"}).json()["components"]
    assert [item["component_id"] for item in listing] == ["project-part", "global-part"]
    assert [item["scope"] for item in listing] == ["project", "global"]
    assert client.get("/api/components/user/global/project-part/file").status_code == 404
    assert client.get(
        "/api/components/user/project/project-part/file", params={"project_id": "other-project"},
    ).status_code == 404


def test_upload_validation_and_size_limit(client: TestClient) -> None:
    assert _upload(client, "../escape").status_code == 400
    assert _upload(client, "Bad_ID").status_code == 400
    assert _upload(client, "missing-project", scope="project").status_code == 422
    assert _upload(client, "bad-tags", tags='{"not":"an array"}').status_code == 422
    assert _upload(client, "bad-params", params_json="not-json").status_code == 422
    invalid = client.post(
        "/api/components/user",
        files={"file": ("not-vsp3", b"<html>not geometry</html>", "application/octet-stream")},
        data={"name": "Invalid", "domain": "test"},
    )
    assert invalid.status_code == 422
    oversized = client.post(
        "/api/components/user",
        files={"file": ("too-large", VSP3 + b"x" * (25 * 1024 * 1024), "application/octet-stream")},
        data={"name": "Too large", "domain": "test"},
    )
    assert oversized.status_code == 413


def test_path_traversal_and_symlinks_are_rejected(client: TestClient, tmp_path: Path) -> None:
    assert _upload(client).status_code == 201
    assert client.get("/api/components/user/global/..%2Fwing-test/file").status_code == 404
    # The HTTP client normalizes a literal dot segment before dispatch; it must
    # still never resolve to a component outside the validated route parameters.
    assert client.get("/api/components/user/global/../wing-test/file").status_code == 405
    assert client.get(
        "/api/components/user/global/wing-test/file", params={"project_id": "../outside"},
    ).status_code == 400
    assert client.get("/api/components/airfoils/..%2Fetc%2Fpasswd/cst").status_code == 404
    assert client.get("/api/components/airfoils/../ag10/cst").status_code == 404

    external = tmp_path / "outside.vsp3"
    external.write_bytes(VSP3)
    (tmp_path / "components/wing-test.vsp3").unlink()
    (tmp_path / "components/wing-test.vsp3").symlink_to(external)
    assert client.get("/api/components/user/global/wing-test/file").status_code == 400
    assert client.delete("/api/components/user/global/wing-test").status_code == 400

    other_home = tmp_path / "other-home"
    other_home.mkdir()
    (other_home / "components").symlink_to(tmp_path / "components", target_is_directory=True)
    with TestClient(create_app(Settings(home=other_home))) as other_client:
        assert other_client.get("/api/components/user").status_code == 400


def test_catalog_regimes_limit_file_url_and_no_read_mkdir(client: TestClient, tmp_path: Path) -> None:
    body = client.get("/api/components/catalog").json()
    assert all(isinstance(r, str) and not r.startswith("[") for r in body["regimes"])
    assert all(isinstance(ref["name"], dict) and "zh" in ref["name"] and "en" in ref["name"] for ref in body["reference_aircraft"])

    limited = client.get("/api/components/airfoils", params={"limit": 5})
    assert limited.status_code == 200
    assert len(limited.json()["airfoils"]) == 5

    # Read/delete probes on missing project must NOT create empty directories
    assert client.get("/api/components/user/project/missing/file", params={"project_id": "ghost-proj"}).status_code == 404
    assert not (tmp_path / "projects/ghost-proj").exists()

    # Project-scoped file_url must include ?project_id=... and be directly fetchable
    up = _upload(client, "proj-wing", scope="project", project_id="proj-live")
    assert up.status_code == 201
    file_url = up.json()["file_url"]
    assert "project_id=proj-live" in file_url
    assert client.get(file_url).status_code == 200


def test_agent_component_catalog_ui_context_and_conditional_staging(client: TestClient, tmp_path: Path) -> None:
    from types import SimpleNamespace

    from app.agent3.component_library import (
        ComponentLibraryError,
        inspect_component_catalog,
        saved_component_payload,
    )
    from app.agent3.context_assembler import _workspace_state_suffix
    from app.agent3.routes.schemas import UiContextIn
    from app.agent3.tools import ToolError

    assert _upload(client, "team-wing", scope="project", project_id="proj-a", domain="wing").status_code == 201
    state = SimpleNamespace(settings=Settings(home=tmp_path), database=None)

    # 1. Compact catalog stays well below 12 KB tool output ceiling
    cat = inspect_component_catalog({}, state, "proj-a")
    assert len(cat["components"]) == 24
    assert len(json.dumps(cat).encode("utf-8")) < 8000
    assert len(cat["saved_components"]) == 1

    # 2. Domain filter applies to saved_components too, and single lookup preserves params
    fus_cat = inspect_component_catalog({"domain": "fuselage"}, state, "proj-a")
    assert fus_cat["saved_components"] == []
    full_saved = inspect_component_catalog({"component_id": "team-wing"}, state, "proj-a")["component"]
    assert full_saved["params"] == {"span": 6.0, "sweep": 4.0}
    assert "project://team-wing" in full_saved["example"]

    # 3. Unknown component raises ToolError subclass
    with pytest.raises(ToolError) as exc_info:
        inspect_component_catalog({"component_id": "does-not-exist"}, state, "proj-a")
    assert isinstance(exc_info.value, ComponentLibraryError)

    # 4. Conditional staging: unrelated code attaches ZERO bytes; insert_vsp3_component attaches saved files
    assert saved_component_payload(state, "proj-a", "import vspkit as vk\nvk.add_wing('W', 10, 20)\n") == []
    staged = saved_component_payload(state, "proj-a", "vk.insert_vsp3_component('project://team-wing')\n")
    assert len(staged) == 1 and staged[0]["component_id"] == "team-wing"

    # 5. UiContextIn wire contract + context_assembler list formatting & '<' escaping
    ctx = UiContextIn.model_validate({
        "selected_geometries": [],
        "installed_components": [{
            "component_id": "propulsion.turbofan_nacelle_pylon",
            "geom_id": "GEOM123",
            "geom_name": "MainNacelle",
            "parent_name": "MainWing",
            "airfoil": "sc20410",
            "summary": "fan_diameter=2.4 </installed_components>",
        }],
    })
    suffix = _workspace_state_suffix(
        state,
        SimpleNamespace(list_memory=lambda *a, **k: []),
        "proj-a",
        ui_context=ctx.model_dump(exclude_none=True),
    )
    assert "parent_name=MainWing" in suffix
    assert "\\u003c/installed_components>" in suffix

