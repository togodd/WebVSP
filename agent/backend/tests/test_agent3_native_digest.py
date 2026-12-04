"""Compact native-analysis digests survive the model projection."""
from __future__ import annotations

import json

import pytest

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
    assert digest["rows"][0]["CMm_alpha"] == 12.9
    assert digest["rows"][0]["X_np"] == 0.52
    assert digest["rows"][0]["Cmq"] == -64.0
    assert digest["convergence"]["max_log10_residual"] == -4.0
    assert digest["convergence"]["grade"] == "tight"
    assert digest["convergence"]["acceptable"] is True
    assert digest["reference"]["Sref"] == 1.5
    assert digest["artifact_ref"] == "art-1"
    assert len(json.dumps(digest, ensure_ascii=False)) < 4000


def test_unconverged_stability_digest_suggests_vlm_and_more_wake_iterations():
    evidence = _stability_evidence()
    evidence["data"]["sweep_inputs"].update(GeomSet=0, ThinGeomSet=-1, WakeNumIter=5)
    evidence["data"]["convergence"] = [{"max_log10_residual": -1.2}]
    evidence["data"]["stability"][0]["fields"]["CD_Total"] = [-0.002]
    hint = analysis_digest(evidence, [])["convergence_hint"]
    assert hint["status"] == "invalid_nonphysical"
    assert hint["max_log10_residual"] == -1.2
    assert hint["negative_drag_cases"] == 1
    assert "mode='vlm'" in hint["actions"][0]
    assert "20-32" in hint["actions"][1]
    assert hint["nonfinite_cases"] == 0


def test_coarse_stability_is_labelled_instead_of_blocked():
    evidence = _stability_evidence()
    evidence["data"]["convergence"] = [{"max_log10_residual": -1.2}]
    digest = analysis_digest(evidence, [])
    assert digest["convergence"]["grade"] == "coarse"
    assert digest["convergence"]["acceptable"] is True
    assert digest["convergence"]["standard_converged"] is False
    assert digest["convergence_hint"]["status"] == "unconverged"


def test_coarse_sweep_keeps_useful_metrics_despite_the_native_strict_flag():
    evidence = _stability_evidence()
    evidence["analysis"] = "vspaero_sweep"
    evidence["data"] = {
        "cases": [{"alpha_deg": 2, "cl": .3, "cd": .02, "ld": 15, "log10_max_residual": -1.2,
                   "converged": False}],
        "sweep_inputs": {"GeomSet": -1, "ThinGeomSet": 0, "WakeNumIter": 20},
    }
    digest = analysis_digest(evidence, [])
    assert digest["convergence"]["grade"] == "coarse"
    assert digest["convergence"]["acceptable"] is True
    assert digest["cases"][0]["ld"] == 15
    assert digest["max_ld_case"] is None
    assert digest["convergence"]["standard_converged"] is False
    assert digest["convergence_hint"]["status"] == "unconverged"


def test_nonfinite_sweep_points_explain_thin_only_vlm_repair():
    evidence = _stability_evidence()
    evidence["analysis"] = "vspaero_sweep"
    evidence["data"] = {
        "cases": [{"alpha_deg": 0, "cl": None, "cd": None,
                   "log10_max_residual": None,
                   "invalid": "VSPAERO produced a non-finite coefficient for this case."}],
        "sweep_inputs": {"GeomSet": 4, "ThinGeomSet": 3, "RefFlag": 1, "Sref": 0},
    }
    hint = analysis_digest(evidence, [])['convergence_hint']
    assert hint['nonfinite_cases'] == 1
    assert 'GeomSet=-1' in hint['actions'][0]
    assert 'ThinGeomSet=<lifting-only set>' in hint['actions'][0]
    assert 'RefFlag=0' in hint['actions'][0]


def test_sweep_digest_flags_invalid_cases_and_has_no_hint_when_converged():
    evidence = _stability_evidence()
    evidence["analysis"] = "vspaero_sweep"
    evidence["data"] = {
        "cases": [
            {"alpha_deg": 0, "cl": .4, "cd": .03, "log10_max_residual": -3, "converged": True},
            {"alpha_deg": 2, "cl": float("nan"), "cd": -0.1, "log10_max_residual": 0, "converged": False,
             "invalid": "non-finite"},
        ],
        "sweep_inputs": {"GeomSet": 0, "ThinGeomSet": -1, "WakeNumIter": 8},
    }
    hint = analysis_digest(evidence, [])["convergence_hint"]
    assert hint["failed_cases"] == 1
    assert hint["negative_drag_cases"] == 1
    evidence["data"]["cases"] = [
        {"alpha_deg": 0, "cl": .4, "cd": .03, "log10_max_residual": -3, "converged": True}]
    evidence["data"]["sweep_inputs"].update(GeomSet=-1, ThinGeomSet=0, WakeNumIter=24)
    assert "convergence_hint" not in analysis_digest(evidence, [])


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


def test_four_alpha_native_digest_survives_extreme_projection():
    evidence = _stability_evidence()
    evidence['data']['stability'] *= 4
    evidence['data']['stability'][0]['fields']['CMy_Alpha'] = [0.0]
    evidence['data']['stability'][0]['fields']['CMm_Alpha'] = [19.0]
    digest = analysis_digest(evidence,[{'name':'case.adb','artifact_ref':'adb'}])
    assert digest['rows'][0]['CMy_alpha'] == 0
    assert len(json.dumps(digest).encode()) < 4000
    payload = {'data':{'digest':digest,'results':[{'x':'z'*2000}]*500},'body':'x'*200000}
    projected,_ = project_output(payload)
    assert json.loads(projected)['data']['digest'] == digest


def test_nonfinite_browser_error_preserves_failure_and_repairs_next_action():
    from types import SimpleNamespace
    from app.agent3.design.analysis_tool import AnalyzeInput, execute
    from app.agent3.engineering.contracts import ScopeError, _failure

    def browser(api, args, schema):
        if api == 'solver_build':
            return SimpleNamespace(solver_build='b' * 64)
        raise ScopeError('ISOLATED_OPERATION_FAILED', 'VSPAERO field CLtot: non-finite', 'Reconnect',
                         solver_launches=1)

    tools = SimpleNamespace(project_id='project', browser=browser,
                            project_snapshot=lambda _: SimpleNamespace(content_hash='a' * 64),
                            payload=lambda _: {}, snapshot_label=lambda _: 'Wing',
                            state=SimpleNamespace(database=SimpleNamespace(list_artifacts=lambda _: [])))
    with pytest.raises(ScopeError) as failed:
        execute(tools, AnalyzeInput(snapshot_ref='source', options={
            'analysis': 'vspaero_sweep', 'settings': {'GeomSet': 4, 'RefFlag': 1},
            'conditions': {'alpha_start_deg': 0, 'alpha_end_deg': 0, 'alpha_points': 1},
        }))
    result = _failure(failed.value)
    assert not result.ok and result.data['solver_launches'] == 1
    assert 'GeomSet=-1' in result.data['next_action'] and 'RefFlag=0' in result.data['next_action']
    assert 'do not repeat identical inputs' in result.data['next_action']


def test_identical_native_solve_reuses_hash_verified_artifact():
    import hashlib
    from types import SimpleNamespace
    from app.agent3.design.analysis_tool import AnalyzeInput,NativeReceipt,execute
    from app.domain.schemas import Artifact
    records, blobs, calls = [], {}, []
    source = SimpleNamespace(id='source',content_hash='a'*64)
    def save(kind,data,metadata,parent):
        digest = hashlib.sha256(data).hexdigest()
        blobs[digest] = data
        item = Artifact(id='r'+str(len(records)),project_id='project',type=kind,
                        content_hash=digest,size_bytes=len(data),path='unused',metadata=metadata)
        records.append(item)
        return item
    def browser(api,args,schema):
        calls.append(api)
        if api == 'solver_build': return SimpleNamespace(solver_build='b'*64)
        return NativeReceipt(snapshot_sha256='a'*64,analysis='vspaero_stability',native_analysis='VSPAEROSweep',
                             effective_inputs={},results=None,products=[],warnings=[],solver_launches=1,
                             data=_stability_evidence()['data'])
    tools = SimpleNamespace(project_id='project',project_snapshot=lambda _:source,browser=browser,
        payload=lambda _: {},snapshot_label=lambda _:'Wing',_snapshot_bytes=lambda _:b'',save=save,
        state=SimpleNamespace(database=SimpleNamespace(list_artifacts=lambda _:records,get_artifact=lambda _:None),
                              artifacts=SimpleNamespace(read_bytes=lambda digest:blobs[digest])))
    args = AnalyzeInput(snapshot_ref='source',options={
        'analysis':'vspaero_stability',
        'conditions':{'alpha_start_deg':0,'alpha_end_deg':0,'alpha_points':1}})
    first,second = execute(tools,args),execute(tools,args)
    assert first.data['solver_launches'] == 1
    assert second.data['cache_hit'] is True and second.data['solver_launches'] == 0
    assert calls.count('native_analysis') == 1
    blobs[records[0].content_hash] = b'tampered'
    execute(tools,args)
    assert calls.count('native_analysis') == 2


def test_batch_analyses_share_one_frozen_source_and_return_one_compact_result():
    import hashlib
    from types import SimpleNamespace
    from app.agent3.design.analysis_tool import AnalyzeInput, NativeReceipt, execute
    from app.domain.schemas import Artifact
    records, blobs, calls, snapshots = [], {}, [], []

    def save(kind, data, metadata, parent):
        digest = hashlib.sha256(data).hexdigest()
        blobs[digest] = data
        item = Artifact(id='r' + str(len(records)), project_id='project', type=kind,
                        content_hash=digest, size_bytes=len(data), path='unused', metadata=metadata)
        records.append(item)
        return item

    def browser(api, args, schema):
        calls.append(api)
        if api == 'solver_build':
            return SimpleNamespace(solver_build='b' * 64)
        analysis = args['options']['analysis']
        data = (_stability_evidence()['data'] if analysis == 'vspaero_stability'
                else {'totals': {'wet_area': 1.0}, 'mass_properties': {'mass': 2.0}, 'components': []})
        return NativeReceipt(snapshot_sha256='a' * 64, analysis=analysis, native_analysis='Native',
                             effective_inputs={}, results=None, products=[], warnings=[], solver_launches=1,
                             data=data)

    source = SimpleNamespace(id='source', content_hash='a' * 64)
    tools = SimpleNamespace(
        project_id='project',
        project_snapshot=lambda ref: snapshots.append(ref) or source,
        browser=browser, payload=lambda _: {}, snapshot_label=lambda _: 'Wing',
        _snapshot_bytes=lambda _: b'', save=save,
        state=SimpleNamespace(
            database=SimpleNamespace(list_artifacts=lambda _: records, get_artifact=lambda _: None),
            artifacts=SimpleNamespace(read_bytes=lambda digest: blobs[digest]),
        ),
    )
    mass = {'length_unit': 'm', 'mass_mode': 'effective_solid', 'densities_kg_m3': {'g': 1000}}
    args = AnalyzeInput(snapshot_ref='source', options={
                            'analysis': 'vspaero_stability',
                            'mass': mass,
                            'conditions': {'alpha_start_deg': 0, 'alpha_end_deg': 0, 'alpha_points': 1}},
                        analyses=['vspaero_stability', 'comp_mass'])
    result = execute(tools, args)
    assert snapshots == ['source']
    assert result.data['analysis_count'] == 2
    assert [item['analysis'] for item in result.data['batch']] == ['vspaero_stability', 'comp_mass']
    assert result.data['solver_launches'] == 2
    assert all(item['digest']['snapshot_sha256'] == 'a' * 64 for item in result.data['batch'])
    assert all('data' not in item and 'results' not in item for item in result.data['batch'])
    assert calls.count('native_analysis') == 2
    assert {record.type for record in records} == {'native_analysis_json'}


def test_batch_vspaero_requires_an_alpha_grid_before_browser_dispatch():
    from pydantic import ValidationError
    from app.agent3.design.analysis_tool import AnalyzeInput

    mass = {'length_unit': 'm', 'mass_mode': 'effective_solid', 'densities_kg_m3': {'g': 1000}}
    stability = AnalyzeInput(snapshot_ref='source', options={'analysis': 'comp_mass', 'mass': mass},
                             analyses=['comp_mass', 'vspaero_stability'])
    assert stability.resolved()[1].conditions.model_dump() == {
        'alpha_start_deg': 0.0, 'alpha_end_deg': 0.0, 'alpha_points': 1}
    with pytest.raises(ValidationError, match="vspaero_sweep requires"):
        AnalyzeInput(snapshot_ref='source', options={'analysis': 'vspaero_sweep'})
    valid = AnalyzeInput(snapshot_ref='source', options={
        'analysis': 'comp_mass',
        'mass': mass,
        'conditions': {'alpha_start_deg': -2, 'alpha_end_deg': 4, 'alpha_points': 4}},
        analyses=['comp_mass', 'vspaero_sweep'])
    assert [item.analysis for item in valid.resolved()] == ['comp_mass', 'vspaero_sweep']


def test_batch_mass_and_manual_reference_are_validated_before_browser_dispatch():
    from pydantic import ValidationError
    from app.agent3.design.analysis_tool import AnalyzeInput

    with pytest.raises(ValidationError, match="requires options.mass"):
        AnalyzeInput(snapshot_ref='source', options={'analysis': 'comp_mass'})
    manual = AnalyzeInput(snapshot_ref='source', options={
        'analysis': 'vspaero_sweep',
        'conditions': {'alpha_start_deg': 0, 'alpha_end_deg': 2, 'alpha_points': 2},
        'settings': {'Sref': 1.5, 'bref': 3.0, 'cref': 0.5},
    })
    assert manual.options.settings['RefFlag'] == 0
    with pytest.raises(ValidationError, match="RefFlag=0"):
        AnalyzeInput(snapshot_ref='source', options={
            'analysis': 'vspaero_sweep',
            'conditions': {'alpha_start_deg': 0, 'alpha_end_deg': 2, 'alpha_points': 2},
            'settings': {'Sref': 1.5, 'RefFlag': 1},
        })
    thin = AnalyzeInput(snapshot_ref='source', options={
        'analysis': 'vspaero_stability',
        'conditions': {'alpha_start_deg': 0, 'alpha_end_deg': 0, 'alpha_points': 1},
        'settings': {'GeomSet': 3, 'ThinGeomSet': 3},
    })
    assert thin.options.settings == {'GeomSet': 3, 'ThinGeomSet': 3}  # Native preflight diagnoses explicit overlap.


def test_stability_accepts_small_alpha_grids_while_combined_sweep_keeps_coverage():
    from pydantic import ValidationError
    from app.agent3.design.analysis_tool import AnalyzeInput

    stability = AnalyzeInput(snapshot_ref='source', options={
        'analysis': 'vspaero_stability',
        'conditions': {'alpha_start_deg': -2, 'alpha_end_deg': 4, 'alpha_points': 4},
    })
    assert stability.options.conditions.alpha_points == 4
    defaulted = AnalyzeInput(snapshot_ref='source', options={'analysis': 'vspaero_stability'})
    assert defaulted.options.conditions.model_dump() == {
        'alpha_start_deg': 0.0, 'alpha_end_deg': 0.0, 'alpha_points': 1}
    with pytest.raises(ValidationError, match="at most 5"):
        AnalyzeInput(snapshot_ref='source', options={
            'analysis': 'vspaero_stability',
            'conditions': {'alpha_start_deg': -5, 'alpha_end_deg': 5, 'alpha_points': 6},
        })
    batch = AnalyzeInput(snapshot_ref='source', options={
        'analysis': 'vspaero_sweep',
        'conditions': {'alpha_start_deg': -2, 'alpha_end_deg': 4, 'alpha_points': 4},
    }, analyses=['vspaero_sweep', 'vspaero_stability'])
    sweep, stability = batch.resolved()
    assert sweep.conditions.alpha_points == 4
    assert stability.conditions.alpha_start_deg == stability.conditions.alpha_end_deg == 0
    assert stability.conditions.alpha_points == 1


def test_pitch_aerocenter_accepts_multiple_alpha_cases_but_rate_modes_do_not():
    from pydantic import ValidationError
    from app.agent3.design.analysis_tool import AnalyzeInput

    pitch = AnalyzeInput(snapshot_ref='source', options={
        'analysis': 'vspaero_stability',
        'stability_mode': 'pitch',
        'conditions': {'alpha_start_deg': -2, 'alpha_end_deg': 4, 'alpha_points': 4},
    })
    assert pitch.options.conditions.alpha_points == 4
    with pytest.raises(ValidationError, match='one native flight case'):
        AnalyzeInput(snapshot_ref='source', options={
            'analysis': 'vspaero_stability',
            'stability_mode': 'roll_rate',
            'conditions': {'alpha_start_deg': -2, 'alpha_end_deg': 4, 'alpha_points': 4},
        })
    with pytest.raises(ValidationError, match='Pitch aerodynamic-center mode'):
        AnalyzeInput(snapshot_ref='source', options={
            'analysis': 'vspaero_sweep',
            'stability_mode': 'pitch',
            'conditions': {'alpha_start_deg': 0, 'alpha_end_deg': 2, 'alpha_points': 2},
        })


def test_changed_wake_settings_do_not_reuse_a_coarse_receipt(monkeypatch):
    from types import SimpleNamespace
    from app.agent3.design import analysis_tool

    prior = {'ok': True, 'data': {'analysis': 'vspaero_stability',
        'digest': {'snapshot_sha256': 'a' * 64,
                   'convergence': {'acceptable': True, 'grade': 'coarse'}}}}
    tools = SimpleNamespace(
        project_snapshot=lambda _: SimpleNamespace(content_hash='a' * 64),
        runtime=SimpleNamespace(_thread_id='thread', _run_id='run',
            store=SimpleNamespace(run_tool_results=lambda *_: [SimpleNamespace(payload=prior)])),
    )
    observed = []
    def analyze(_tools, _source, options):
        observed.append(options.settings)
        return 'Reran requested native configuration', {'solver_launches': 1}, 'committed'
    monkeypatch.setattr(analysis_tool, '_analyze_one', analyze)
    args = analysis_tool.AnalyzeInput(snapshot_ref='source', options={
        'analysis': 'vspaero_stability', 'settings': {'WakeNumIter': 32, 'NumWakeNodes': 80}})
    result = analysis_tool.execute(tools, args)
    assert result.data['solver_launches'] == 1
    assert observed == [{'WakeNumIter': 32, 'NumWakeNodes': 80}]


def test_export_cad_verification_populates_stl_counts_and_digest_metadata():
    from app.agent3.design.analysis_tool import _verify_export_product

    ascii_stl = (
        b"solid wing\n"
        b"  facet normal 0 0 1\n    outer loop\n      vertex 0 0 0\n      vertex 1 0 0\n      vertex 0 1 0\n    endloop\n  endfacet\n"
        b"  facet normal 0 0 -1\n    outer loop\n      vertex 0 0 0\n      vertex 0 1 0\n      vertex 1 0 0\n    endloop\n  endfacet\n"
        b"endsolid wing\n"
    )
    verified = _verify_export_product("model.stl", ascii_stl)
    assert verified == {
        "format": "ascii_stl",
        "nonempty": True,
        "triangle_count": 2,
        "size_bytes": len(ascii_stl),
    }
    digest = analysis_digest(
        {"analysis": "export_cad", "native_analysis": "DegenGeom", "snapshot_sha256": "a" * 64},
        [{"name": "model.stl", "artifact_ref": "art1", "size_bytes": len(ascii_stl), "sha256": "b" * 64, "verification": verified}],
    )
    assert digest["products"][0]["verification"]["triangle_count"] == 2
    assert digest["products"][0]["verification"]["nonempty"] is True
    assert digest["products"][0]["size_bytes"] == len(ascii_stl)


def test_bem_product_reports_native_header_and_rejects_nonfinite_values():
    from app.agent3.design.analysis_tool import _verify_export_product

    data = (
        b"...BEM Propeller...\nNum_Sections: 12\nNum_Blade: 3\nDiameter: 1.600000\n"
        b"Normal: 0.000000, 0.000000, -1.000000\n"
    )
    assert _verify_export_product("blade_element.bem", data) == {
        "format": "bem", "valid_header": True, "size_bytes": len(data),
        "sections": 12, "blades": 3, "diameter": 1.6, "normal": [0., 0., -1.],
    }
    invalid = data.replace(b"-1.000000", b"nan")
    assert _verify_export_product("blade_element.bem", invalid)["valid_header"] is False


def test_blade_element_accepts_prop_id_and_rejects_conflicting_native_binding():
    from app.agent3.design.analysis_tool import NativeOptions, _normalize_native_options

    args = NativeOptions(analysis="blade_element", prop_id="native-prop")
    resolved = _normalize_native_options(args)
    assert resolved.inputs["PropID"].values == ["native-prop"]
    assert resolved.inputs["ExportBEMFlag"].values == [1]
    assert resolved.inputs["BEMFileName"].values == ["/work/blade_element.bem"]
    conflict = NativeOptions(analysis="blade_element", prop_id="native-prop",
                             inputs={"PropID": {"type": "string", "values": ["another-prop"]}})
    with pytest.raises(ValueError, match="same native propeller"):
        _normalize_native_options(conflict)




def test_native_settings_fail_closed_for_unknown_or_unsupported_fields():
    from app.agent3.design.analysis_tool import NativeOptions
    with pytest.raises(ValueError, match='Unknown ParasiteDrag'):
        NativeOptions(analysis='parasite_drag', settings={'Unknown': 2})
    with pytest.raises(ValueError, match='does not accept'):
        NativeOptions(analysis='wave_drag', settings={'Mach': .5})
    si = NativeOptions(analysis='parasite_drag', settings={
        'Altitude': 200, 'Vinf': 18, 'Sref': 1.5,
        'LengthUnit': 2, 'VelocityUnit': 1, 'AltLengthUnit': 1})
    assert si.settings['RefFlag'] == 0
