"""Regression tests for the WebVSP adversarial-audit baseline closing pass."""
from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient
from pydantic import ValidationError

from app.agent3.analysis.buildup import BuildupInput, build
from app.agent3.design.render_tool import RenderReceipt
from app.agent3.engineering_python import (
    check_engineering_script_safety,
    detect_python_runtime,
    run_engineering_python,
)
from app.agent3.fs_tools import execute_fs_read
from app.agent3.routes.uploads import safe_project_dir
from app.agent3.store import AgentStore
from app.agent3.task_state import EngineeringTaskStore
from app.agent3.toolset_v5 import RenderV5Input, build_v5_registry
from app.api.main import create_app
from app.config import Settings
from app.engineering import aerolib
from app.engineering.performance import analyze_performance


def test_engineering_sandbox_allows_json_load_blocks_unsafe_loaders_and_vsp3_writes(tmp_path: Path) -> None:
    # AST gate: allow json.load while blocking binary/pickle/ML loaders and aliases.
    check_engineering_script_safety("import json\nwith open('/work/in.json') as f:\n    data = json.load(f)\n")
    check_engineering_script_safety("from json import load\nwith open('/work/in.json') as f:\n    data = load(f)\n")

    for blocked in (
        "np.load('/work/a.npy')",
        "import numpy as n\nn.load('/work/a.npy')",
        "from numpy import load\nload('/work/a.npy')",
        "import pickle\npickle.load(open('/work/a.pkl', 'rb'))",
        "x = np\nx.load('/work/a.npy')",
        "import aerosandbox.numpy as anp\nanp.load('/work/a.npy')",
    ):
        with pytest.raises(ValueError):
            check_engineering_script_safety(blocked)

    # Real subprocess run: json.load succeeds; direct .vsp3 binary write fails cleanly without polluting files_written.
    app = create_app(Settings(home=tmp_path))
    with TestClient(app):
        state = app.state.agent
        work_dir = tmp_path / "work"
        work_dir.mkdir(parents=True, exist_ok=True)
        (work_dir / "payload.json").write_text(json.dumps({"wing_span_m": 12.5}), encoding="utf-8")
        rt = SimpleNamespace(state=state)

        ok_res = run_engineering_python(
            "import json\nwith open('/work/payload.json') as fh:\n    RESULT = json.load(fh)\n",
            runtime=rt,
            project_id="proj_json_test",
            work_dir=work_dir,
            allow_work_write=True,
        )
        assert ok_res["ok"] is True, ok_res
        assert json.loads(ok_res["value"]) == {"wing_span_m": 12.5}

        vsp_res = run_engineering_python(
            "with open('/work/bad.vsp3', 'wb') as fh:\n    fh.write(b'bad')\n",
            runtime=rt,
            project_id="proj_json_test",
            work_dir=work_dir,
            allow_work_write=True,
        )
        assert vsp_res["ok"] is False
        assert "Direct .vsp3 writes are disabled in engineering Python" in vsp_res["error"]
        assert not (work_dir / "bad.vsp3").exists()

        caught_res = run_engineering_python(
            "try:\n    open('/work/bad.vsp3', 'wb')\nexcept PermissionError as exc:\n    RESULT = str(exc)\n",
            runtime=rt,
            project_id="proj_json_test",
            work_dir=work_dir,
            allow_work_write=True,
        )
        assert caught_res["ok"] is True, caught_res
        assert "Direct .vsp3 writes are disabled in engineering Python" in json.loads(caught_res["value"])
        assert caught_res["files_written"] == []


def test_detect_python_runtime_ignores_local_vk_variable() -> None:
    eng_code = "import aerolib as al\nvk = 1.5e-5\nre = 30.0 * 1.2 / vk\nprint(re)\n"
    assert detect_python_runtime(eng_code, has_explicit_snapshot=False) == "engineering"
    assert detect_python_runtime("vk = 1.5e-5\nprint(vk)\n", has_explicit_snapshot=False) == "engineering"
    assert detect_python_runtime("vk.add_wing('MainWing', span=10.0)\n", has_explicit_snapshot=False) == "vsp"
    assert detect_python_runtime("import vspkit as vk\nvk.add_wing('MainWing', span=10.0)\n", has_explicit_snapshot=False) == "vsp"
    assert detect_python_runtime("import openvsp as vsp\nal = 5.0\n", has_explicit_snapshot=False) == "vsp"


def test_current_candidate_survives_later_fs_write_save_candidate(tmp_path: Path) -> None:
    store = AgentStore(tmp_path / "agent.db")
    thread = store.create_thread("proj_cand", "Producer Precedence")
    run = store.create_run(thread.id)

    sha = "a" * 64
    ev_py = store.append_event(
        thread.id,
        "tool_result",
        {
            "tool": "run_python",
            "ok": True,
            "data": {
                "effect_state": "committed",
                "candidate_ref": "cand_1",
                "snapshot_sha256": sha,
            },
        },
        run.id,
    )
    ev_save = store.append_event(
        thread.id,
        "tool_result",
        {
            "tool": "fs_write",
            "ok": True,
            "data": {
                "action": "save_candidate",
                "effect_state": "committed",
                "candidate_ref": "cand_1",
                "snapshot_sha256": sha,
                "durability_status": "verified",
            },
        },
        run.id,
    )

    assert store.current_candidate(thread.id, run.id, ev_py.seq, "cand_1", sha) is True
    assert store.current_candidate(thread.id, run.id, ev_save.seq, "cand_1", sha) is False


def test_bundle_roundtrip_ingested_knowledge_and_task_receipts_and_vec_search(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("WEBVSP_EMBED_PROVIDER", "lexical")
    app = create_app(Settings(home=tmp_path))
    with TestClient(app) as client:
        state = app.state.agent
        pid = client.post("/api/projects", json={"name": "Ingest Roundtrip"}).json()["id"]

        # Create a file under settings.knowledge_dir and ingest via /api/agent3/knowledge/ingest.
        doc_path = state.settings.knowledge_dir / "aero_notes" / "transonic_airfoil.md"
        doc_path.parent.mkdir(parents=True, exist_ok=True)
        doc_path.write_text(
            "# Supercritical Transonic Airfoil\n\nKorn factor 0.95 increases drag divergence Mach for supercritical sections.\n",
            encoding="utf-8",
        )
        ingest_resp = client.post(
            "/api/agent3/knowledge/ingest",
            json={"project_id": pid, "collection": "specs", "path": str(doc_path)},
        )
        assert ingest_resp.status_code == 200, ingest_resp.text

        # Seed a thread, artifact, engineering task, and a3_task_receipt referencing the artifact & project IDs.
        thread = state.a3store.create_thread(pid, "Task Receipt Thread")
        art = state.artifacts.create(
            artifact_id="art_src_receipt_1",
            project_id=pid,
            artifact_type="design_candidate_vsp3",
            data=b"<Vsp_Geometry/>",
            metadata={"label": "v1"},
        )
        state.database.save_artifact(art)
        tasks = EngineeringTaskStore(state.a3store)
        task = tasks.ensure_task(thread.id, pid, "Verify receipt remapping")
        tasks.save_kv_receipt(
            task["id"],
            "pinned_approval",
            {"project_id": pid, "candidate_ref": art.id, "thread_id": thread.id},
        )

        # Export & import bundle -> must return HTTP 200 (never 400 on knowledge_dir path).
        exp = client.post(f"/api/projects/{pid}/bundle/export")
        assert exp.status_code == 200, exp.text
        imp = client.post(
            "/api/projects/bundle/import",
            files={"file": ("bundle.zip", exp.content, "application/zip")},
        )
        assert imp.status_code == 200, imp.text
        new_pid = imp.json()["project"]["id"]
        assert new_pid != pid

        # Verify imported knowledge source content & search (including vec_chunks when sqlite-vec is enabled).
        sources = client.get(f"/api/agent3/knowledge/sources?project_id={new_pid}").json()
        assert len(sources) == 1
        src_id = sources[0]["id"]
        content_resp = client.get(f"/api/agent3/knowledge/sources/{src_id}/content?project_id={new_pid}")
        assert content_resp.status_code == 200, content_resp.text
        assert "Supercritical Transonic Airfoil" in content_resp.json()["body"]

        search_resp = client.post(
            "/api/agent3/knowledge/search",
            json={"project_id": new_pid, "query": "supercritical drag divergence", "limit": 5},
        )
        assert search_resp.status_code == 200, search_resp.text
        assert len(search_resp.json()["results"]) >= 1
        if state.a3store.vec_enabled:
            with state.a3store.open_connection(load_vec=True) as conn:
                vec_count = conn.execute(
                    "SELECT COUNT(*) FROM vec_chunks WHERE project_id = ?", (new_pid,)
                ).fetchone()[0]
            assert vec_count >= 1

        # Verify a3_task_receipts JSON IDs were remapped to the imported project/thread/artifact IDs.
        new_threads = state.a3store.list_threads(new_pid)
        assert len(new_threads) == 1
        new_arts = state.database.list_artifacts(new_pid)
        assert len(new_arts) == 1
        new_task = tasks.current(new_threads[0].id)
        assert new_task is not None and new_task["id"] != task["id"]
        receipt = tasks.pop_kv_receipt(new_task["id"], "pinned_approval")
        assert receipt == {
            "project_id": new_pid,
            "candidate_ref": new_arts[0].id,
            "thread_id": new_threads[0].id,
        }


def test_imperial_buildup_and_performance_exploratory_status() -> None:
    ft_to_m = 0.3048
    slug_ft3 = 1.225 * (ft_to_m ** 3) / 14.5939029372
    sref_ft2 = 120.0
    cref_ft = 4.0
    vinf_ft_s = 100.0
    re_per_ft = 6.3e5
    re_cref = re_per_ft * cref_ft
    records = {
        "comp_mass": {
            "data": {
                "length_unit": "ft",
                "mass_properties": {"mass_kg": 900.0, "cg": [8.0, 0.0, 0.0]},
            }
        },
        "vspaero_sweep": {
            "solver_build": "b" * 64,
            "data": {
                "reference": {"sref": sref_ft2, "bref": 30.0, "cref": cref_ft, "xcg": 8.0, "ycg": 0.0, "zcg": 0.0},
                "sweepInputs": {"Vinf": vinf_ft_s, "Rho": slug_ft3},
                "cases": [
                    {
                        "alpha_deg": 2.0,
                        "beta_deg": 0.0,
                        "mach": 0.09,
                        "reynolds": re_cref,
                        "cl": 0.45,
                        "cdi": 0.011,
                        "cmy": -0.02,
                        "log10_max_residual": -3.5,
                    }
                ],
            },
        },
        "parasite_drag": {
            "effective_inputs": {"LengthUnit": [4], "VelocityUnit": [0]},
            "results": {
                "objects": [
                    {
                        "name": "Parasite_Drag",
                        "fields": [
                            {"name": "FC_Sref", "value": [sref_ft2]},
                            {"name": "FC_Vinf", "value": [vinf_ft_s]},
                            {"name": "FC_Mach", "value": [0.09]},
                            {"name": "FC_Rho", "value": [slug_ft3]},
                            {"name": "Re_L", "value": [re_per_ft]},
                            {"name": "Total_CD_Total", "value": [0.026]},
                        ],
                    }
                ]
            },
        },
    }
    out = build(
        "c" * 64,
        "ft",
        records,
        {},
        BuildupInput(alpha_deg=2.0),
        None,
    )
    assert out["drag"]["parasite"] == pytest.approx(0.026)
    assert out["drag"]["total"] == pytest.approx(0.037)
    assert out["condition"]["vinf_unit"] == "ft/s"

    # Placeholder defaults -> exploratory; post-buildup Mach >= 0.7 without wave drag -> exploratory.
    default_perf = analyze_performance({"aircraft_class": "ga", "propulsion_type": "electric"})
    assert default_perf["status"] == "exploratory"
    buildup_no_wave = analyze_performance(
        {
            "aircraft_class": "transport",
            "propulsion_type": "fuel",
            "engine_type": "jet",
            "mtow_kg": 75000.0,
            "sref_m2": 122.0,
            "aspect_ratio": 9.5,
            "cd0": 0.020,
            "cruise_altitude_m": 11000.0,
            "v_cruise_m_s": 235.0,
        },
        buildup={"drag": {"parasite": 0.020}},
    )
    assert buildup_no_wave["status"] == "exploratory"


def test_toolset_v5_validation_docs_uploads_and_reports(tmp_path: Path) -> None:
    # RenderV5Input rejects silhouette_view with non-ortho_4view preset.
    with pytest.raises(ValidationError, match="silhouette_view"):
        RenderV5Input.model_validate({
            "snapshot_ref": "snap_1",
            "view_preset": "detail_4view",
            "silhouette_view": "top_ortho",
        })

    # RenderReceipt clamps >16 incoming warnings cleanly.
    receipt = RenderReceipt.model_validate({
        "snapshot_sha256": "d" * 64,
        "width": 512,
        "height": 512,
        "bounds": {"min": [0, 0, 0], "max": [1, 1, 1]},
        "grid_spacing": 1.0,
        "length_unit": "m",
        "warnings": [f"w{i}" for i in range(25)],
        "image": {
            "name": "views.png",
            "snapshot_sha256": "e" * 64,
            "snapshot_base64": "AQID",
            "snapshot_size": 3,
        },
    })
    assert len(receipt.warnings) == 16

    # aerolib.help() reflects real return keys & valid classes.
    help_text = aerolib.help()
    assert "ld_max_2d" in help_text
    assert "lateral_directional" in help_text
    assert "overall_mil_level" in help_text
    assert "static_margin_at_aft_cg" in help_text
    assert "'fighter'" not in help_text
    assert "roll_subsidence" not in help_text

    # Reserved 'builtin' rejected in safe_project_dir.
    with pytest.raises(HTTPException) as exc_info:
        safe_project_dir(tmp_path / "uploads", "builtin")
    assert exc_info.value.status_code == 403

    # toolset_v5 wraps ValidationError cleanly across handlers and /docs/api/vspkit 0-match renders hints.
    app = create_app(Settings(home=tmp_path))
    with TestClient(app) as client:
        pid = client.post("/api/projects", json={"name": "V5 Surface"}).json()["id"]
        usage = client.get(f"/api/agent3/usage?project_id={pid}").json()
        assert usage["context_budget"] == 128_000

        rt = SimpleNamespace(state=app.state.agent, store=app.state.agent.a3store)
        reg = build_v5_registry(rt, pid)
        for tool_name in ("fs_read", "fs_write", "ask_user", "inspect_live", "vsp_inspect"):
            handler = reg._handlers[tool_name]
            res = handler({"unexpected_bad_field": 1})
            assert res.ok is False
            assert "errors.pydantic.dev" not in (res.error or "")

        vspkit_miss = execute_fs_read(rt, pid, {"path": "/docs/api/vspkit", "pattern": "nonexistent_xyz_helper"})
        assert vspkit_miss.ok is True
        content = vspkit_miss.data["content"]
        assert "Hint:" in content
        assert "Available functions:" in content
