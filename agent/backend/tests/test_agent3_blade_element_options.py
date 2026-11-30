from app.agent3.design.analysis_tool import NativeInput, NativeOptions, _normalize_native_options


def test_blade_element_normalizes_native_export_contract():
    options = NativeOptions(
        analysis="blade_element",
        inputs={"PropID": NativeInput(type="string", values=["ABC123"])},
    )
    normalized = _normalize_native_options(options)
    assert normalized.inputs["PropID"].values == ["ABC123"]
    assert normalized.inputs["ExportBEMFlag"].model_dump() == {"type": "int", "values": [1]}
    assert normalized.inputs["BEMFileName"].values == ["/work/blade_element.bem"]


def test_blade_element_requires_a_native_geometry_id_string():
    options = NativeOptions(analysis="blade_element")
    try:
        _normalize_native_options(options)
    except ValueError as error:
        assert "PropID" in str(error)
    else:
        raise AssertionError("BladeElement without a native property ID must be rejected")
