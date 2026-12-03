"""Five real offline Chromium/WASM construction -> SHA -> independent reopen oracles."""
import json
import os
from pathlib import Path
import subprocess


def test_native_components_five_independent_reopen_groups(tmp_path, monkeypatch):
    monkeypatch.setenv('WEBVSP_AGENT_HOME',str(tmp_path))
    monkeypatch.setenv('WEBVSP_DISABLE_AUTO_MEMORY','1')
    monkeypatch.setenv('WEBVSP_DISABLE_HOUSEKEEPING','1')
    root=Path(__file__).resolve().parents[3]
    env={**os.environ,'TMPDIR':'/tmp'}
    env.pop('WEBVSP_STAGE1_CASE',None)
    if not env.get('WEBVSP_TEST_CHROMIUM'):
        candidates=sorted((Path.home()/'.cache/ms-playwright').glob('chromium-*/chrome-linux*/chrome'))
        if candidates: env['WEBVSP_TEST_CHROMIUM']=str(candidates[-1])
    output=tmp_path/'stage1-native.json'
    result=subprocess.run(['node',str(root/'web/frontend/scripts/e2e/universal-stage1-native.mjs'),
        str(root/'web/frontend/scripts/e2e/fixtures/stage1'),str(output)],env=env,capture_output=True,text=True,timeout=600)
    assert result.returncode==0,result.stdout+result.stderr
    reports=json.loads(output.read_text())
    assert len(reports)==5
    assert {r['check']['case'] for r in reports}=={'duct_rotor','joint_audit','stack_engine','loft_wing_bay','summary_types'}
    for report in reports:
        assert len(report['sha256'])==64 and report['external_requests']==[]
        assert report['first']['geometry_count']==report['second']['geometry_count']
        assert report['check']['expected']
        from app.agent3.design.receipt_schemas import InspectionReceipt
        for receipt in report['summaries'].values():
            parsed = InspectionReceipt.model_validate(receipt)
            assert parsed.semantic_summary is not None
            assert parsed.semantic_summary.type.casefold() == parsed.geometry.type.casefold()
    duct,joint,stack,loft,types=[r['check']['metrics'] for r in reports]
    assert abs(duct['radial_tip_clearance']-.03)<1e-10
    assert len(duct['negative_cases'])==2
    assert {p['pose'] for p in joint['audit']['pairs']}=={'hover','cruise'}
    assert all(p['meets_bounds'] for p in joint['audit']['pairs'])
    assert stack['area_estimate']['method']=='native_PlanarSlice_tessellated_estimate'
    assert max(stack['area_estimate']['areas'])>0
    assert len(loft['control_groups'])==2 and types['bogie_id']
    # Capability promotion is permitted only after the live construction and reopen oracle.
    from app.engineering.capabilities import builtin_capabilities
    registry=builtin_capabilities()
    assert all(item.connected for name,item in registry.entries.items() if name.startswith('geometry.'))
    assert registry.entries['physics.ducted_fan'].connected  # Promoted by Stage 2 independent momentum benchmarks.
