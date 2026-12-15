from app.agent3.design.inspection import model_unit_evidence


def test_native_unit_selectors_are_reported_as_scoped_and_conflicting():
    evidence = model_unit_evidence(b'''<Vsp_Geometry><Vehicle><ParmContainer><STEPSettings><LenUnit Value="4"/></STEPSettings><IGESSettings><LenUnit Value="4"/></IGESSettings><Measure><LenUnit Value="6"/></Measure></ParmContainer></Vehicle><ParasiteDragMgr><ParmContainer><ParasiteDrag><LengthUnit Value="3"/></ParasiteDrag></ParmContainer></ParasiteDragMgr></Vsp_Geometry>''')
    assert evidence['model_length_unit'] is None
    assert evidence['status'] == 'conflicting_settings'
    assert evidence['settings']['Vehicle.STEPSettings.LenUnit'] == 'ft'
    assert evidence['settings']['ParasiteDrag.LengthUnit'] == 'in'


def test_native_unit_probe_does_not_infer_units_from_an_empty_file():
    assert model_unit_evidence(b'not an xml file')['model_length_unit'] is None
