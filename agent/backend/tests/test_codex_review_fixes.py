"""Regression tests for Codex review findings (P1-1, P1-2, P1-3, P2-1, P2-2)."""
from __future__ import annotations

from types import SimpleNamespace

import pytest


def _make_buildup_records(*, sweep_res: float, stab_res: float) -> dict:
    cg = [1.0, 0.0, 0.0]
    ref = {"sref": 10.0, "bref": 10.0, "cref": 1.0, "xcg": 1.0, "ycg": 0.0, "zcg": 0.0}
    stab_fields = {
        "FC_Sref_": 10.0, "FC_Bref_": 10.0, "FC_Cref_": 1.0,
        "FC_Xcg_": 1.0, "FC_Ycg_": 0.0, "FC_Zcg_": 0.0,
        "FC_Mach_": 0.1, "FC_AoA_": 2.0, "FC_Beta_": 0.0,
        "FC_ReCref_": 1e6, "FC_Vinf_": 34.0, "FC_Rho_": 1.225,
        "SM": 0.12, "X_np": 1.12,
    }
    return {
        "comp_mass": {
            "solver_build": "openvsp-3.55.0",
            "data": {
                "length_unit": "m",
                "mass_properties": {
                    "mass_kg": 50.0,
                    "cg": cg,
                },
            },
        },
        "parasite_drag": {
            "solver_build": "openvsp-3.55.0",
            "effective_inputs": {"LengthUnit": [2], "VelocityUnit": [1]},
            "results": {
                "objects": [
                    {
                        "name": "Parasite_Drag",
                        "fields": [
                            {"name": "FC_Sref", "value": [10.0]},
                            {"name": "FC_Vinf", "value": [34.0]},
                            {"name": "FC_Mach", "value": [0.1]},
                            {"name": "FC_Rho", "value": [1.225]},
                            {"name": "Re_L", "value": [1e6]},
                            {"name": "Total_CD_Total", "value": [0.02]},
                        ],
                    }
                ]
            },
        },
        "vspaero_sweep": {
            "solver_build": "openvsp-3.55.0",
            "data": {
                "reference": ref,
                "sweepInputs": {"Vinf": 34.0, "Rho": 1.225},
                "cases": [
                    {
                        "alpha_deg": 2.0,
                        "beta_deg": 0.0,
                        "mach": 0.1,
                        "reynolds": 1e6,
                        "cl": 0.5,
                        "cdi": 0.015,
                        "cmy": 0.0,
                        "log10_max_residual": sweep_res,
                        "invalid": False,
                    }
                ],
            },
        },
        "vspaero_stability": {
            "solver_build": "openvsp-3.55.0",
            "data": {
                "stability": [{"fields": stab_fields, "derivatives": {"CLa": 5.0, "CMa": -0.6}}],
                "convergence": [{"max_log10_residual": stab_res, "invalid": False} for _ in range(7)],
            },
        },
    }


def test_buildup_coarse_sweep_with_standard_stability_cannot_pass():
    """P1-1: coarse sweep (log10_max_residual > -2.0) must downgrade buildup status to exploratory."""
    from app.agent3.analysis.buildup import BuildupInput, build

    req = BuildupInput(alpha_deg=2.0, evidence={"vspaero_sweep": "e1"})
    ev = {k: f"ev_{k}" for k in ("comp_mass", "parasite_drag", "vspaero_sweep", "vspaero_stability")}

    coarse_summary = build(
        "a" * 64,
        "m",
        _make_buildup_records(sweep_res=-0.6, stab_res=-3.0),
        ev,
        req,
        [1.0, 0.0, 0.0],
    )
    assert coarse_summary["convergence_grade"] == "coarse"
    assert coarse_summary["standard_converged"] is False
    assert coarse_summary["status"] == "exploratory"

    std_summary = build(
        "a" * 64,
        "m",
        _make_buildup_records(sweep_res=-2.5, stab_res=-3.0),
        ev,
        req,
        [1.0, 0.0, 0.0],
    )
    assert std_summary["convergence_grade"] == "standard"
    assert std_summary["standard_converged"] is True
    assert std_summary["status"] == "pass"


def test_single_auto_from_mass_defaults_mass_set_to_zero_and_skips_excluded_point_mass(monkeypatch):
    """P1-3: single vspaero_stability matches batch auto_from_mass default mass_set=0 and skips incomplete CG."""
    from app.agent3.design import analysis_tool
    from app.agent3.design.analysis_options import AnalyzeInput, ReferenceSpec

    calls: list[tuple[str, object, list[str] | None]] = []

    def fake_analyze_one(tools, source, opt, *, extra_warnings=None):
        calls.append((opt.analysis, opt, extra_warnings))
        if opt.analysis == "comp_mass":
            excluded = (
                [{"name": "BatteryPack", "total_mass_stored": 15.0}]
                if opt.mass and opt.mass.mass_set == 4
                else []
            )
            payload = {
                "analysis": "comp_mass",
                "evidence_ref": "ev_cm",
                "digest": {
                    "mass_properties": {
                        "total_mass": 85.0 if excluded else 100.0,
                        "cg": [2.4, 0.0, 0.0] if excluded else [1.9, 0.0, 0.0],
                        **({"excluded_point_mass_geoms": excluded} if excluded else {}),
                    }
                },
            }
            return "ok", payload, "committed"
        payload = {
            "analysis": opt.analysis,
            "evidence_ref": "ev_stab",
            "digest": {"effective_setup": dict(opt.settings or {})},
        }
        return "ok", payload, "committed"

    monkeypatch.setattr(analysis_tool, "_analyze_one", fake_analyze_one)

    source = SimpleNamespace(id="cand_1", content_hash="b" * 64, metadata={})
    tools = SimpleNamespace(
        project_snapshot=lambda ref: source,
        state=SimpleNamespace(database=SimpleNamespace()),
        project_id="proj_1",
        runtime=SimpleNamespace(has_isolated_engine=lambda: True),
    )

    # Case 1: oml_set=4, mass_set omitted -> comp_mass must use mass_set=0 and inject complete CG [1.9, 0, 0]
    calls.clear()
    args_default = AnalyzeInput(
        snapshot_ref="cand_1",
        options={"analysis": "vspaero_stability"},
        reference=ReferenceSpec(length_unit="m", sref=10.0, bref=10.0, cref=1.0, oml_set=4, cg="auto_from_mass"),
    )
    res1 = analysis_tool.execute(tools, args_default)
    assert res1.ok
    assert calls[0][0] == "comp_mass"
    assert calls[0][1].mass.mass_set == 0
    assert calls[1][0] == "vspaero_stability"
    assert calls[1][1].settings["Xcg"] == pytest.approx(1.9)

    # Case 2: explicit mass_set=4 with excluded_point_mass_geoms -> skip CG injection & return warning
    calls.clear()
    args_excl = AnalyzeInput(
        snapshot_ref="cand_1",
        options={"analysis": "vspaero_stability"},
        reference=ReferenceSpec(
            length_unit="m", sref=10.0, bref=10.0, cref=1.0, oml_set=4, mass_set=4, cg="auto_from_mass"
        ),
    )
    res2 = analysis_tool.execute(tools, args_excl)
    assert res2.ok
    assert calls[0][1].mass.mass_set == 4
    assert "Xcg" not in (calls[1][1].settings or {})
    assert calls[1][2] and "outside mass_set" in calls[1][2][0].lower()
    assert "warning" in res2.summary.lower()
    assert "outside mass_set" in str(res2.data.get("cg_skipped_reason", "")).lower()
    assert "BatteryPack=15" in str(res2.data.get("cg_skipped_reason", ""))
    assert "mass_set=0" in str(res2.data.get("next_action", ""))


def test_quickref_presets_and_prop_kinds_match_executable_vspkit():
    """P2-1: every fuselage preset, prop kind, and add_wing_panels span note in SYSTEM_PROMPT matches vspkit."""
    import ast
    import re
    from pathlib import Path

    from app.agent3.context_assembler import SYSTEM_PROMPT

    repo = Path(__file__).resolve().parents[3]
    geom_src = (repo / "web/frontend/src/python/python/vspkit_geometry.py").read_text(encoding="utf-8")
    tree = ast.parse(geom_src)
    valid_presets: set[str] = set()
    for node in tree.body:
        if isinstance(node, ast.Assign) and any(isinstance(t, ast.Name) and t.id == "_FUSELAGE_PRESETS" for t in node.targets):
            assert isinstance(node.value, ast.Dict)
            valid_presets = {k.value for k in node.value.keys if isinstance(k, ast.Constant) and isinstance(k.value, str)}
    assert valid_presets == {"ga_cabin", "uav_slender", "evtol_cabin", "transport", "supersonic"}

    m_fuse = re.search(r"vk\.add_fuselage\([^\n]+preset=([^\)\n]+)", SYSTEM_PROMPT)
    assert m_fuse is not None
    listed_presets = set(re.findall(r'"([^"]+)"', m_fuse.group(1)))
    assert listed_presets and listed_presets <= valid_presets, (listed_presets, valid_presets)

    m_prop = re.search(r"vk\.add_prop_unit\([^\n]+kind=([^,\)\n]+)", SYSTEM_PROMPT)
    assert m_prop is not None
    listed_kinds = set(re.findall(r'"([^"]+)"', m_prop.group(1)))
    assert listed_kinds == {"tractor", "pusher", "tilt_rotor"}

    assert "semi_span" in SYSTEM_PROMPT
    assert "FULL mirrored span" in SYSTEM_PROMPT


def test_vsp_inspect_default_limit_and_pagination_contract():
    """P2-2: default InspectCandidate limit is 50 and prompts/tool descriptions require following next_offset."""
    from pathlib import Path
    from app.agent3.context_assembler import SYSTEM_PROMPT
    from app.agent3.design.request_schemas import InspectCandidate

    req = InspectCandidate(candidate_ref="cand_1")
    assert req.limit == 50
    assert "next_offset" in SYSTEM_PROMPT

    repo = Path(__file__).resolve().parents[3]
    toolset_src = (repo / "agent/backend/app/agent3/toolset_v5.py").read_text(encoding="utf-8")
    ops_src = (repo / "agent/native_worker/ops_inspect.py").read_text(encoding="utf-8")
    assert "next_offset" in toolset_src
    assert 'int(query.get("limit") or 50)' in ops_src


def test_prompts_do_not_hardcode_oml_or_lifting_set_indices():
    """Codex review #1: SYSTEM_PROMPT and aero-stability-analysis skill must not hardcode oml_set=4/lifting_set=5."""
    import re
    from pathlib import Path
    from app.agent3.context_assembler import SYSTEM_PROMPT

    repo = Path(__file__).resolve().parents[3]
    skill_src = (repo / "agent/skills/aero-stability-analysis/SKILL.md").read_text(encoding="utf-8")
    for label, text in (("SYSTEM_PROMPT", SYSTEM_PROMPT), ("aero-stability-analysis/SKILL.md", skill_src)):
        assert not re.search(r'"oml_set"\s*:\s*\d+', text), f"Hardcoded oml_set in {label}"
        assert not re.search(r'"lifting_set"\s*:\s*\d+', text), f"Hardcoded lifting_set in {label}"
        assert "<sets.oml_set>" in text and "<sets.lifting_set>" in text, f"Missing placeholder in {label}"


def test_compact_tool_payload_preserves_all_50_geometry_ids_on_large_vsp_inspect():
    """Codex review #2: 50-wing (~60 KB) vsp_inspect payload keeps every geometry id/name/type/bbox instead of wiping the list."""
    import json
    from app.agent3.models import ToolResult
    from app.agent3.native_loop import _MAX_TOOL_RESULT_CHARS, _compact_tool_payload

    geoms = [
        {
            "id": f"G_WING_{i:02d}",
            "name": f"Wing_{i:02d}",
            "type": "Wing",
            "parent_id": "",
            "origin": [float(i), 0.0, 0.0],
            "bbox": {"min": [float(i), -5.0, -0.2], "max": [float(i) + 1.5, 5.0, 0.2]},
            "summary": {
                "type": "WING",
                "dimensions": {"TotalSpan": 10.0, "TotalArea": 12.0, "MAC": 1.2},
                "stored_mass_kg": 4.5,
                "copies": 2,
                "panels": [
                    {
                        "panel": p,
                        "span": 2.5,
                        "root_chord": 1.4,
                        "tip_chord": 1.0,
                        "sweep_le_deg": 5.0,
                        "dihedral_deg": 3.0,
                        "twist_deg": -1.0,
                        "airfoil": "NACA 2412",
                    }
                    for p in range(1, 5)
                ],
                "sections": [
                    {"xsec": s, "chord": 1.2, "airfoil": "NACA 2412", "twist_deg": 0.0, "camber": 0.02}
                    for s in range(5)
                ],
            },
        }
        for i in range(50)
    ]
    raw_data = {
        "candidate_ref": "cand_50",
        "snapshot_sha256": "a" * 64,
        "geometries": geoms,
        "vehicle_summary": {
            "named_sets": [{"index": 3, "name": "External_OML", "count": 50}],
            "total_stored_mass_kg": 225.0,
            "mass_scope": "stored",
        },
        "total": 50,
        "next_offset": None,
    }
    assert len(json.dumps(raw_data)) > _MAX_TOOL_RESULT_CHARS

    compacted = _compact_tool_payload(
        ToolResult(call_id="c1", ok=True, summary="Read native data from isolated candidate", data=raw_data)
    )
    assert len(compacted) <= _MAX_TOOL_RESULT_CHARS
    parsed = json.loads(compacted)
    out_data = parsed["data"]
    assert out_data["candidate_ref"] == "cand_50"
    assert out_data["total"] == 50
    assert out_data["next_offset"] is None
    assert isinstance(out_data["geometries"], list)
    assert len(out_data["geometries"]) == 50
    assert [g["id"] for g in out_data["geometries"]] == [f"G_WING_{i:02d}" for i in range(50)]
    assert all("bbox" in g and "name" in g and "type" in g for g in out_data["geometries"])
    assert "compaction_note" in out_data


def test_analyze_one_persists_extra_warnings_in_evidence_and_cache_hit():
    """Codex review #3: auto_from_mass skip warning is saved into persisted native_analysis_json and preserved on cache hit."""
    import hashlib
    import json
    from app.agent3.design import analysis_tool
    from app.agent3.design.analysis_options import NativeOptions
    from app.agent3.design.analysis_tool import NativeReceipt
    from app.agent3.design.receipt_schemas import SolverBuild

    saved_blobs: dict[str, bytes] = {}
    saved_items: list[SimpleNamespace] = []
    browser_launches = 0
    sha = "c" * 64

    def fake_save(kind, data, meta, parent):
        digest = hashlib.sha256(data).hexdigest()
        saved_blobs[digest] = data
        item = SimpleNamespace(
            id=f"art_{len(saved_items) + 1}",
            type=kind,
            content_hash=digest,
            size_bytes=len(data),
            metadata=dict(meta),
        )
        saved_items.append(item)
        return item

    def fake_browser(api, payload, schema):
        nonlocal browser_launches
        if api == "solver_build":
            return SolverBuild(solver_build="d" * 64)
        browser_launches += 1
        return NativeReceipt(
            analysis="vspaero_stability",
            native_analysis="VSPAEROComputeGeometry",
            snapshot_sha256=sha,
            solver_launches=1,
            warnings=[],
            effective_inputs={},
            results={},
            data={
                "stability": [{"fields": {"SM": 0.1, "X_np": 1.1}, "derivatives": {"CLa": 4.8, "CMa": -0.5}}],
                "convergence": [{"max_log10_residual": -3.0, "invalid": False} for _ in range(7)],
            },
            products=[],
        )

    source = SimpleNamespace(id="cand_1", content_hash=sha, metadata={})
    tools = SimpleNamespace(
        project_id="proj_1",
        browser=fake_browser,
        payload=lambda src: {"snapshot_sha256": src.content_hash},
        snapshot_label=lambda src: "uav",
        save=fake_save,
        state=SimpleNamespace(
            database=SimpleNamespace(
                list_artifacts=lambda pid: list(saved_items),
                get_artifact=lambda aid: next((x for x in saved_items if x.id == aid), None),
            ),
            artifacts=SimpleNamespace(read_bytes=lambda h: saved_blobs[h]),
        ),
    )

    warn_msg = "WARNING: Skipped auto-injecting comp_mass CG into vspaero_stability because BatteryPack=15 was outside mass_set."
    opt = NativeOptions(analysis="vspaero_stability")

    # 1. Fresh run with warning persists warning into native_analysis_json artifact & digest
    sum1, pay1, eff1 = analysis_tool._analyze_one(tools, source, opt, extra_warnings=[warn_msg])
    assert eff1 == "committed"
    assert browser_launches == 1
    assert "warning" in sum1.lower()
    assert any("Skipped auto-injecting comp_mass CG" in w for w in pay1["digest"]["warnings"])

    ev_item = saved_items[-1]
    persisted_json = json.loads(saved_blobs[ev_item.content_hash].decode("utf-8"))
    assert warn_msg in persisted_json["warnings"]

    # 2. Identical warned call hits cache and STILL exposes persisted warning
    sum2, pay2, eff2 = analysis_tool._analyze_one(tools, source, opt, extra_warnings=[warn_msg])
    assert eff2 == "no_change"
    assert pay2.get("cache_hit") is True
    assert browser_launches == 1
    assert "warning" in sum2.lower()
    assert any("Skipped auto-injecting comp_mass CG" in w for w in pay2["digest"]["warnings"])

    # 3. Normal warning-free call does NOT collide with the warned cache entry
    sum3, pay3, eff3 = analysis_tool._analyze_one(tools, source, opt)
    assert eff3 == "committed"
    assert browser_launches == 2
    assert not any("Skipped auto-injecting comp_mass CG" in w for w in pay3["digest"]["warnings"])
