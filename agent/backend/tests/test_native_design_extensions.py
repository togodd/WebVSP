"""Reject plausible-looking native receipts that disagree with requested physics."""
import pytest
from pydantic import TypeAdapter, ValidationError
from app.agent3.design.operation_schemas import Operation
from app.agent3.design.request_schemas import CreateCandidate, EditComponent
from app.agent3.design.receipt_schemas import ReadOperation
from app.agent3.design.validation import _verify_readback
from app.agent3.design.comp_mass import CompMassOptions
from app.agent3.design.analysis_tool import NativeInput, NativeReceipt


def test_airfoil_numeric_readback_is_verified():
    op = TypeAdapter(Operation).validate_python({'kind': 'set_airfoil_profile', 'target': {'geometry_id': 'wing'},
        'section': {'surface_index': 0, 'section_index': 0}, 'profile': {'family': 'naca5', 'code': '23012'}})
    receipt = {'kind': op.kind, 'geometry_id': 'wing', 'section_id': 'section',
        'details': {'family': 'naca5', 'shape': 16}, 'parameters': [
            {'name': key, 'parameter_ref': key, 'previous': 0, 'actual': value}
            for key, value in {'IdealCl': .3, 'CamberLoc': .15, 'ThickChord': .12}.items()]}
    _verify_readback([op], [ReadOperation.model_validate(receipt)])
    receipt['parameters'][-1]['actual'] = .2
    with pytest.raises(Exception, match='numeric parameters differ'):
        _verify_readback([op], [ReadOperation.model_validate(receipt)])


def test_edit_component_accepts_legacy_id_only_set_parameter_shorthand():
    edit = EditComponent.model_validate({
        'candidate_ref': 'candidate',
        'operations': [{
            'op': 'set_parameter',
            'parameter_ref': 'parm_id',
            'value': .7,
        }],
    })
    assert edit.operations[0].kind == 'set_parameter'
    assert edit.operations[0].target is None
    assert edit.operations[0].parameter.parameter_ref == 'parm_id'
    with pytest.raises(ValidationError, match='requires target'):
        EditComponent.model_validate({
            'candidate_ref': 'candidate',
            'operations': [{
                'kind': 'set_parameter',
                'parameter': {'name': 'Root_Chord'},
                'value': .7,
            }],
        })


def test_create_candidate_expands_common_add_geometry_parameter_shorthand():
    candidate = CreateCandidate.model_validate({
        'base_ref': 'base_' + 'a' * 32,
        'operations': [{
            'op': 'add_geometry',
            'type': 'wing',
            'name': 'MainWing',
            'params': {'span': 4, 'area': 2, 'taper': .6},
        }],
    })
    assert [operation.kind for operation in candidate.operations] == [
        'add_geometry', 'set_parameter', 'set_parameter', 'set_parameter', 'set_parameter',
    ]
    assert candidate.operations[0].ref == 'auto_geometry_0'
    assert [
        operation.parameter.name
        for operation in candidate.operations[1:]
    ] == ['Span', 'Root_Chord', 'Tip_Chord', 'Taper']
    assert [operation.value for operation in candidate.operations[1:]] == [2, .625, .375, .6]


def test_targetless_parameter_readback_must_name_its_owning_geometry():
    op = TypeAdapter(Operation).validate_python({
        'kind': 'set_parameter',
        'parameter': {'parameter_ref': 'parm_id'},
        'value': .7,
    })
    receipt = {
        'kind': 'set_parameter',
        'parameters': [{
            'parameter_ref': 'parm_id',
            'name': 'Root_Chord',
            'previous': .5,
            'actual': .7,
            'requested': .7,
        }],
    }
    with pytest.raises(Exception, match='owning geometry'):
        _verify_readback([op], [ReadOperation.model_validate(receipt)])
    receipt['geometry_id'] = 'wing'
    _verify_readback([op], [ReadOperation.model_validate(receipt)])


def test_stored_mass_requires_explicit_units_without_density_overrides():
    for args in [dict(length_unit='native', stored_mass_unit='kg'), dict(length_unit='m'),
                 dict(length_unit='m', stored_mass_unit='kg', densities_kg_m3={'wing': 1})]:
        with pytest.raises(ValidationError):
            CompMassOptions(mass_mode='stored', **args)
    assert CompMassOptions(mass_mode='stored', length_unit='ft', stored_mass_unit='lbm').stored_mass_unit == 'lbm'


@pytest.mark.parametrize('kind,values', [('int', [1.2]), ('double', ['1']), ('string', [1]), ('double', [float('nan')])])
def test_native_inputs_enforce_declared_numeric_type(kind, values):
    with pytest.raises(ValidationError):
        NativeInput(type=kind, values=values)


def test_nested_product_receipt_keeps_content_address_and_size():
    result = NativeReceipt.model_validate(dict(snapshot_sha256='a'*64, analysis='export_cad', native_analysis='ExportFile',
        effective_inputs={}, results=None, products=[dict(name='model.stl', snapshot_sha256='b'*64, snapshot_size=4000000)], warnings=[]))
    assert result.products[0].snapshot_base64 is None
    assert result.products[0].snapshot_size == 4000000
