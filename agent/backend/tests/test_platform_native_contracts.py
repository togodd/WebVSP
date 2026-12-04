"""L0: native receipts fail closed; compact messages remain bounded Unicode JSON."""
import json
from pydantic import TypeAdapter
import pytest
from app.agent3.design.operation_schemas import Operation
from app.agent3.design.request_schemas import CreateCandidate
from app.agent3.design.receipt_schemas import ReadOperation
from app.agent3.design.validation import _verify_readback
from app.agent3.engineering.contracts import ScopeError
from app.agent3.tool_output import project_output


@pytest.mark.parametrize('operation,details', [
    ({'kind':'set_driver_group','section_index':1,'drivers':[1,5,6]}, {'section_index':1,'drivers':[1,5,6]}),
    ({'kind':'rescale_wing','projected_span':5.0}, {'previous_area':2,'previous_projected_span':4,'area':2,'projected_span':5,'total_chord':.4}),
    ({'kind':'add_fea_struct'}, {'structure_id':'struct','structure_index':0,'requested_surface_index':0,'skin':True}),
    ({'kind':'add_fea_part','structure_index':0,'part_type':1}, {'structure_id':'struct','structure_index':0,'part_id':'part','part_type':1}),
    ({'kind':'configure_actuator_disk','diameter':1.0,'rpm':3000.0,'ct':.1,'cp':.05}, {'disk_id':'disk','RotorDiameter':1,'RotorRPM':3000,'RotorCT':.1,'RotorCP':.05}),
])
def test_advanced_native_operations_require_scope_and_matching_readback(operation, details):
    op = TypeAdapter(Operation).validate_python({**operation,'target':{'geometry_id':'wing'}})
    good = ReadOperation(kind=op.kind, geometry_id='wing', details=details)
    _verify_readback([op],[good])
    for bad in [good.model_copy(update={'geometry_id':'foreign'}), good.model_copy(update={'details':{}})]:
        with pytest.raises(ScopeError):
            _verify_readback([op],[bad])


def test_geometry_analysis_checks_both_native_targets_and_local_ref_order():
    op = {'kind':'add_geometry_analysis','primary':{'geometry_id':'wing'},'secondary':{'geometry_id':'body'}}
    parsed = TypeAdapter(Operation).validate_python(op)
    _verify_readback([parsed],[ReadOperation(kind=parsed.kind,details={'analysis_id':'analysis','primary':'wing','secondary':'body'})])
    with pytest.raises(ScopeError):
        _verify_readback([parsed],[ReadOperation(kind=parsed.kind,details={'analysis_id':'analysis','primary':'foreign','secondary':'body'})])
    with pytest.raises(ValueError, match='preceding'):
        CreateCandidate(base_ref='a'*32,operations=[{**op,'primary':{'ref':'future'}}])


def test_large_unicode_python_output_keeps_stdout_identity_and_usage_within_bytes():
    payload = {'ok':True,'summary':'返回结果','data':{'stdout':'飞机'*10000,'candidate_ref':'candidate',
        'snapshot_sha256':'a'*64,'solver_launches':2,'other':[{'value':'中'*500}]*100}}
    content, truncated = project_output(payload)
    data = json.loads(content)['data']
    assert truncated and len(content.encode()) <= 12000
    assert data['stdout'] and data['candidate_ref']=='candidate' and data['solver_launches']==2
    assert payload['data']['stdout'] == '飞机'*10000


def test_extremely_wide_digest_and_batch_stays_bounded_and_marks_reduction():
    payload = {'ok':True,'data':{'digest':{str(i):'中'*500 for i in range(100)},
        'analyses':[{'artifact_ref':'a','cases':list(range(400))}]*4,'artifact_ref':'full'}}
    content,truncated = project_output(payload)
    assert truncated and len(content.encode()) <= 12000
    data = json.loads(content)
    assert data['truncated'] and data['data']['artifact_ref']=='full'


def test_model_sets_and_candidate_children_are_validated_receipts():
    from app.agent3.design.receipt_schemas import InspectionReceipt
    from app.agent3.engineering.contracts import BrowserModel
    model = BrowserModel.model_validate({
        'identity': {'sessionId': 's', 'modelEpoch': '1'},
        'context': {'sessionId': 's', 'engineRevision': 1, 'engineVersion': 'v'},
        'fileName': 'x.vsp3', 'geometries': [], 'selectedGeometryIds': [],
        'sets': [{'index': 3, 'name': 'Wing', 'geometry_ids': ['g1']}],
    })
    assert model.sets[0].geometry_ids == ['g1']
    receipt = InspectionReceipt.model_validate({
        'snapshot_sha256': 'a' * 64, 'children': ['g2'],
        'sets': [{'index': 3, 'name': 'Wing', 'geometry_ids': ['g1']}], 'total': 0,
    })
    assert receipt.children == ['g2']
    assert receipt.sets[0].geometry_ids == ['g1']

def test_projection_keeps_section_ids_when_parameter_pages_are_large():
    from app.agent3.tool_output import project_output
    payload = {'data': {
        'geometry': {'id': 'wing', 'name': 'Wing', 'type': 'Wing'},
        'sections': [{'id': 'surface', 'xsecs': ['root', 'tip']}],
        'section_id': None,
        'parameters': [{'id': f'p{i}', 'name': 'Sweep', 'value': 1, 'group': 'XSec',
                        'groupName': 'XSec', 'active': True} for i in range(200)],
        'missing': [],
    }}
    text, truncated = project_output(payload)
    import json
    data = json.loads(text)['data']
    assert truncated and data['sections'] == [{'id': 'surface', 'xsecs': ['root', 'tip']}]
    assert data['geometry']['id'] == 'wing'



def test_compact_native_summary_contracts_survive_projection():
    from app.agent3.design.receipt_schemas import InspectionReceipt
    from app.agent3.engineering.contracts import ModelInspect, SemanticGeometry

    assert ModelInspect(include=['sets']).include == ['sets']
    semantic = SemanticGeometry.model_validate({
        'type': 'Wing', 'dimensions': {'TotalProjectedSpan': 5, 'TotalArea': 2.2},
        'mass_properties': {'PointMass': 2}, 'drivers': {'XSec_1': {'Sweep': 15}},
        'airfoils': [{'surface': 0, 'station': 0, 'shape': 7, 'Camber': .02}],
    })
    assert semantic.drivers['XSec_1']['Sweep'] == 15
    catalog = {
        'id': 'wing', 'name': 'Wing', 'type': 'Wing',
        'summary': {'type': 'Wing', 'dimensions': {'TotalArea': 2.2}, 'control_count': 1}
    }
    receipt = InspectionReceipt.model_validate({
        'snapshot_sha256': 'a' * 64, 'total': 1, 'geometries': [catalog],
        'vehicle_summary': {
            'named_sets': [{'index': 3, 'name': 'Lifting surfaces', 'geometry_ids': ['wing']}],
            'control_groups': [{'id': 'flaps', 'name': 'Flaps', 'ActiveFlag': 1, 'gains': {'Surf_flap_0_Gain': 1}}],
            'vspaero_brief': {'Sref': 2.2}, 'mass_scope': 'Stored point mass in kg',
        },
    })
    data = receipt.model_dump(exclude_none=True)
    data['geometries'][0]['drivers'] = [{'id': str(i), 'name': 'long' * 100} for i in range(40)]
    output, truncated = project_output({'ok': True, 'data': data})
    projected = json.loads(output)['data']
    assert truncated and len(output.encode()) <= 12000
    assert projected['geometries'] == [catalog]
    assert projected['vehicle_summary'] == data['vehicle_summary']
