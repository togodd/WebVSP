"""Regression tests for Phase 1 inspection, seam/geometry audit, mass/CG propagation, and honest convergence."""
from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
import pytest

_VSPKIT_DIR = str(Path(__file__).resolve().parents[3] / "web" / "frontend" / "src" / "python" / "python")
_AGENT_DIR = str(Path(__file__).resolve().parents[2])
if _AGENT_DIR not in sys.path:
    sys.path.insert(0, _AGENT_DIR)

from app.agent3.analysis.measurements import static_margin
from app.agent3.design.analysis_options import AnalyzeInput
from app.agent3.design.analysis_summary import summarize_comp_mass
from app.agent3.design.python_tool import _build_model_receipt, compact_python_data
from native_worker.render_audit import compute_geometry_audit, compute_seam_audit


def _box_part(name: str, ptype: str, mn: list[float], mx: list[float]) -> dict:
    x0, y0, z0 = mn
    x1, y1, z1 = mx
    verts = np.array(
        [
            [x0, y0, z0], [x1, y0, z0], [x1, y1, z0], [x0, y1, z0],
            [x0, y0, z1], [x1, y0, z1], [x1, y1, z1], [x0, y1, z1],
        ],
        dtype=np.float64,
    )
    tris = np.array(
        [
            [0, 1, 2], [0, 2, 3],
            [4, 6, 5], [4, 7, 6],
            [0, 4, 5], [0, 5, 1],
            [2, 6, 7], [2, 7, 3],
            [0, 3, 7], [0, 7, 4],
            [1, 5, 6], [1, 6, 2],
        ],
        dtype=np.int32,
    )
    return {
        "name": name,
        "type": ptype,
        "verts": verts,
        "tris": tris,
        "min": np.array(mn, dtype=np.float64),
        "max": np.array(mx, dtype=np.float64),
    }


def test_seam_audit_consistent_2cm_and_5cm_gaps_on_14m_aircraft():
    # Overall scale 14 m (main wing y in [-7, 7])
    wing = _box_part("MainWing", "Wing", [1.5, -7.0, 0.1], [3.3, 7.0, 0.3])
    fuse = _box_part("Fuselage", "Fuselage", [0.0, -0.3, -0.3], [5.2, 0.3, 0.3])
    overall_min = np.array([0.0, -7.0, -0.3])
    overall_max = np.array([5.5, 7.0, 0.6])

    for gap in (0.02, 0.05):
        tail = _box_part("HTail", "Wing", [4.8, -1.2, 0.3 + gap], [5.3, 1.2, 0.35 + gap])
        audit = compute_seam_audit([fuse, wing, tail], overall_min, overall_max)
        # Neither 2 cm nor 5 cm air gap may merge into 1 group or report status='contact'
        assert len(audit["assembly_groups"]) == 2
        assert audit["disconnected_group_count"] == 2
        assert "HTail" in audit["disconnected_parts"]
        ht_pair = next(p for p in audit["pairs"] if {p["part_a"], p["part_b"]} == {"Fuselage", "HTail"})
        assert ht_pair["status"] != "contact"
        assert ht_pair["min_surface_gap"] == pytest.approx(gap, abs=1e-3)


def test_prop_at_nose_is_not_false_positive_detached_or_floating_seam():
    fuse = _box_part("Fuselage", "Fuselage", [0.0, -0.28, -0.31], [5.2, 0.28, 0.31])
    wing = _box_part("MainWing", "Wing", [1.65, -7.0, 0.10], [3.46, 7.0, 0.56])
    # Nose prop sitting 3 cm ahead of nose (D = 1.25 m)
    prop = _box_part("TractorProp", "Propeller", [-0.09, -0.625, -0.05], [-0.03, 0.625, 0.05])
    overall_min = np.array([-0.09, -7.0, -0.31])
    overall_max = np.array([5.2, 7.0, 0.56])

    geom_audit = compute_geometry_audit([fuse, wing, prop], overall_min, overall_max)
    assert all(d["name"] != "TractorProp" for d in geom_audit["detached_parts"])

    seam_audit = compute_seam_audit([fuse, wing, prop], overall_min, overall_max)
    assert seam_audit["floating_seam_count"] == 0
    assert len(seam_audit["assembly_groups"]) == 1


def test_python_receipt_preserves_sets_and_trims_unchanged_readonly_boilerplate():
    summary = {
        "geometries": [{"id": "g1", "name": "Fuselage", "type": "Fuselage"}],
        "sets": [
            {"index": 0, "name": "All", "geometry_ids": ["g1"]},
            {"index": 3, "name": "Packaging", "geometry_ids": []},
            {"index": 4, "name": "OML", "geometry_ids": ["g1"]},
        ],
        "wings": [],
        "control_groups": [],
    }
    receipt = _build_model_receipt(summary, [{"id": "g1", "name": "Fuselage", "type": "Fuselage"}])
    assert "sets" in receipt
    assert any(s["name"] == "OML" and s["index"] == 4 for s in receipt["sets"])

    readonly_payload = {
        "snapshot_ref": "base_abc",
        "snapshot_sha256": "a" * 64,
        "snapshot_unchanged": True,
        "geometries": [{"id": "g1", "name": "Fuselage", "type": "Fuselage"}],
        "model_summary": summary,
        "model_receipt": receipt,
        "stdout": "checked ok\n",
        "value": "",
    }
    compacted = compact_python_data(readonly_payload)
    assert compacted["stdout"] == "checked ok\n"
    assert compacted["geometries"] == []
    assert compacted["model_summary"] == {}
    assert "model_receipt" not in compacted


def test_comp_mass_symmetric_copies_structured_without_false_alarm_warning():
    evidence = {
        "analysis": "comp_mass",
        "native_analysis": "CompGeom+MassProp",
        "snapshot_sha256": "a" * 64,
        "warnings": [],
        "data": {
            "totals": {"wet_area": 49.0},
            "mass_properties": {
                "mass_kg": 100.0,
                "cg": [2.5, 0.0, 0.0],
                "components": [
                    {"name": "MainWing_pm", "geom_id": "w1", "mass_kg": 11.0, "cg": [2.1, 2.0, 0.2]},
                    {"name": "MainWing_pm", "geom_id": "w1", "mass_kg": 11.0, "cg": [2.1, -2.0, 0.2]},
                ],
            },
            "components": [],
        },
    }
    digest = summarize_comp_mass(evidence, [])
    sym = digest["mass_properties"]["symmetric_point_mass_copies"]
    assert sym[0]["subtotal_mass_kg"] == 22.0
    assert not any("Mass-copy note" in w for w in digest.get("warnings") or [])


def test_analyze_options_oml_set_defaults_mass_set_all_and_wake_iter_16():
    parsed = AnalyzeInput.model_validate({
        "snapshot_ref": "base_1",
        "analyses": ["comp_mass", "vspaero_sweep"],
        "flow": {"vinf_m_s": 25.0, "alpha_start_deg": 0.0, "alpha_end_deg": 4.0, "alpha_points": 3},
        "reference": {"oml_set": 4, "lifting_set": 5},
    })
    assert parsed.batch_options["comp_mass"]["mass"]["geom_set"] == 4
    assert parsed.batch_options["comp_mass"]["mass"]["mass_set"] == 0
    assert parsed.options.settings["WakeNumIter"] == 16


def test_static_margin_separates_convergence_from_stability_and_flags_coarse_exploratory():
    ref = {"sref": 19.6, "bref": 14.0, "cref": 1.44}
    flow = {"alpha_deg": 4.0, "beta_deg": 0.0, "mach": 0.073, "reynolds": 2.4e6, "vinf": 25.0, "rho": 1.225}
    aft_cg = [2.58, 0.0, 0.04]
    x_np = 2.58 + (-0.268) * 1.44

    def _make_rec(res_val: float) -> dict:
        return {
            "data": {
                "stability": [{
                    "fields": {
                        "FC_Sref_": 19.6, "FC_Bref_": 14.0, "FC_Cref_": 1.44,
                        "FC_Xcg_": 2.58, "FC_Ycg_": 0.0, "FC_Zcg_": 0.04,
                        "FC_Mach_": 0.073, "FC_AoA_": 4.0, "FC_Beta_": 0.0,
                        "FC_ReCref_": 2.4e6, "FC_Vinf_": 25.0, "FC_Rho_": 1.225,
                        "SM": -0.268, "X_np": x_np,
                    }
                }],
                "convergence": [{"max_log10_residual": res_val} for _ in range(7)],
            }
        }

    coarse = static_margin(_make_rec(-0.60), ref, flow, aft_cg)
    assert coarse["status"] == "exploratory"
    assert coarse["standard_converged"] is False
    assert coarse["static_stability"] == "statically_unstable"

    tight = static_margin(_make_rec(-3.2), ref, flow, aft_cg)
    assert tight["status"] == "pass"
    assert tight["standard_converged"] is True
    assert tight["static_stability"] == "statically_unstable"


def test_api_hint_ignores_short_names_and_handles_vspkit_errors(monkeypatch):
    import types
    if _VSPKIT_DIR not in sys.path:
        sys.path.insert(0, _VSPKIT_DIR)
    fake_vsp = types.SimpleNamespace(Max=lambda a, b: max(a, b), Min=lambda a, b: min(a, b))
    monkeypatch.setitem(sys.modules, "openvsp", fake_vsp)
    import importlib
    import vspkit_inspect
    monkeypatch.setattr(vspkit_inspect, "vsp", fake_vsp)
    fake_vk = types.SimpleNamespace(add_wing=lambda name, span, area: None)
    monkeypatch.setitem(sys.modules, "vspkit", fake_vk)

    assert vspkit_inspect.api_hint(NameError("name 'x' is not defined")) == ""
    hint = vspkit_inspect.api_hint(TypeError("add_wing() missing 1 required positional argument: 'area'"))
    assert "vk.add_wing(name, span, area)" in hint
    importlib.invalidate_caches()


def test_safe_vsp_module_vec3d_sequence_and_getuwtess01_2arg(monkeypatch):
    import types
    monkeypatch.setitem(sys.modules, "openvsp", types.SimpleNamespace())
    from native_worker.ops_model import _SafeVspModule

    class FakeVec3d:
        def __init__(self, x, y, z):
            self._x, self._y, self._z = x, y, z
        def x(self): return self._x
        def y(self): return self._y
        def z(self): return self._z

    seen = []
    def fake_tess(gid, surf, u, w):
        seen.append((gid, surf, u, w))
        return "ok"

    raw = types.SimpleNamespace(__name__="openvsp", vec3d=FakeVec3d, GetUWTess01=fake_tess)
    safe = _SafeVspModule(raw)
    v = safe.vec3d(1.0, 2.0, 3.0)
    assert len(v) == 3
    assert list(v) == [1.0, 2.0, 3.0]
    assert v[1] == 2.0
    assert v.to_list() == [1.0, 2.0, 3.0]
    assert safe.GetUWTess01("g1", 0) == "ok"
    assert seen == [("g1", 0, 0, 0)]


def test_python_input_accepts_optional_script_path():
    from app.agent3.design.python_tool import PythonInput

    inline = PythonInput(snapshot_ref="blank", code="print(1)")
    assert inline.script_path is None
    from_file = PythonInput(snapshot_ref="blank", code="print(1)", script_path="/work/build.py")
    assert from_file.script_path == "/work/build.py"


def test_inspection_accepts_combined_sets_and_links_include():
    from types import SimpleNamespace
    from app.agent3.design.inspection import InspectionTools
    from app.agent3.design.receipt_schemas import InspectionReceipt
    from app.agent3.design.request_schemas import InspectCandidate

    sha = "a" * 64
    item = SimpleNamespace(id="base_1", content_hash=sha, metadata={"geometry_count": 1, "geometries": [{"id": "g1"}]})

    class FakeTools(InspectionTools):
        def project_snapshot(self, ref): return item
        def payload(self, it): return {"snapshot_sha256": it.content_hash}
        def snapshot_label(self, it): return "test"
        def browser(self, op, body, schema):
            return schema.model_validate({
                "snapshot_sha256": sha,
                "geometries": [{"id": "g1", "type": "Fuselage", "name": "Fuselage"}],
                "sets": [{"index": 0, "name": "All", "geometry_ids": ["g1"]}],
                "links": [],
                "total": 1,
                "next_offset": None,
            })

    res = FakeTools().inspect(InspectCandidate(candidate_ref="base_1", include=["sets", "links"]))
    assert res.ok
    assert res.data["links"] == []
    assert len(res.data["geometries"]) == 1



