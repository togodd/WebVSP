from app.agent3.design.inspection import model_unit_evidence


def test_native_unit_selectors_are_reported_as_scoped_and_conflicting():
    evidence = model_unit_evidence(b'''<Vsp_Geometry><Vehicle><ParmContainer><STEPSettings><LenUnit Value="4"/></STEPSettings><IGESSettings><LenUnit Value="4"/></IGESSettings><Measure><LenUnit Value="6"/></Measure></ParmContainer></Vehicle><ParasiteDragMgr><ParmContainer><ParasiteDrag><LengthUnit Value="3"/></ParasiteDrag></ParmContainer></ParasiteDragMgr></Vsp_Geometry>''')
    assert evidence['model_length_unit'] is None
    assert evidence['status'] == 'conflicting_settings'
    assert evidence['settings']['Vehicle.STEPSettings.LenUnit'] == 'ft'
    assert evidence['settings']['ParasiteDrag.LengthUnit'] == 'in'


def test_native_unit_probe_does_not_infer_units_from_an_empty_file():
    assert model_unit_evidence(b'not an xml file')['model_length_unit'] is None


def test_workspace_inspection_counts_only_native_vehicle_parts():
    from types import SimpleNamespace

    import pytest

    from app.agent3.design.common import ScopeError
    from app.agent3.design.inspection import InspectionTools
    from app.agent3.design.receipt_schemas import InspectionReceipt
    from app.agent3.design.request_schemas import InspectCandidate

    data = b'<Vsp_Geometry><Vehicle><Geom><Geom><Set_List/></Geom></Geom></Vehicle></Vsp_Geometry>'
    item = SimpleNamespace(id='wsnap_a', content_hash='a'*64, metadata={'source': 'workspace_vsp3'})
    receipt = InspectionReceipt(snapshot_sha256=item.content_hash, total=1,
        geometries=[{'id': 'one', 'type': 'Wing', 'name': 'Wing'}],
        vehicle_summary={'named_sets': [], 'control_groups': [], 'vspaero_brief': {}, 'mass_scope': 'all'})
    ctx = SimpleNamespace(state=SimpleNamespace(artifacts=SimpleNamespace(read_bytes=lambda sha: data)),
        project_snapshot=lambda ref: item, payload=lambda art: {}, snapshot_label=lambda art: 'saved.vsp3',
        browser=lambda *args: receipt)
    args = InspectCandidate(candidate_ref=item.id, include=['summary'], limit=1)
    assert InspectionTools.inspect(ctx, args).data['total'] == 1
    receipt = receipt.model_copy(update={'total': 2, 'next_offset': 1})
    with pytest.raises(ScopeError):
        InspectionTools.inspect(ctx, args)


def test_wing_readback_retains_both_chords_and_span_definitions():
    from app.agent3.design.python_tool import compact_python_data

    wing = dict(id='main', area=12.8, span=11.2, projected_span=11.18465, ar=9.77316,
                span_squared_over_area=9.8, mac=1.174865, total_chord=1.142857)
    result = compact_python_data({'geometries': [], 'model_summary': {'wings': [wing]}, 'stdout': '', 'value': ''})
    assert result['model_summary']['wings'] == [wing]
