from types import SimpleNamespace

import pytest
from pydantic import ValidationError

from app.agent3.design.comp_mass import CompMassInput, CompMassReceipt, calculate
from app.agent3.design.model_schema import compact_design_schema
from app.agent3.design.request_schemas import CreateCandidate


def test_mass_requires_physical_units_and_explicit_density():
    for args in [{'length_unit':'native','densities_kg_m3':{'geom':1}}, {'length_unit':'m','densities_kg_m3':{'geom':-1}}]:
        with pytest.raises(ValidationError):CompMassInput(candidate_ref='candidate',**args)
    assert CompMassInput(candidate_ref='candidate',length_unit='native').densities_kg_m3 is None


def test_comp_mass_receipt_must_match_exact_frozen_snapshot():
    fields={'snapshot_sha256':'b'*64,'length_unit':'m','components':[{'name':'sphere','wet_area':12.5,'theoretical_area':12.5,'wet_volume':4.1,'theoretical_volume':4.1}],
        'totals':{'wet_area':12.5,'theoretical_area':12.5,'wet_volume':4.1,'theoretical_volume':4.1},'mass_properties':None,'density_assumptions':{},'wetted_reference_ratio':None,'warnings':[]}
    owner=SimpleNamespace(project_snapshot=lambda _:SimpleNamespace(id='candidate',content_hash='a'*64),payload=lambda _: {},snapshot_label=lambda _:'sphere',browser=lambda *args:CompMassReceipt.model_validate(fields))
    with pytest.raises(Exception,match='identity or assumptions mismatch'):
        calculate(owner,CompMassInput(candidate_ref='candidate',length_unit='m'))


def test_compact_model_schema_preserves_strict_server_validation():
    import json
    original=CreateCandidate.model_json_schema()
    compact=compact_design_schema(original)
    assert len(json.dumps(compact))<5000
    valid={'base_ref':'base_'+'a'*32,'operations':[{'kind':'add_geometry','ref':'wing','type':'WING'}]}
    assert CreateCandidate.model_validate(valid).operations[0].ref=='wing'
    valid['operations']=[{'kind':'set_parameter','target':{'ref':'unresolved'},'parameter':{'name':'Span'},'value':1,'delta':2}]
    with pytest.raises(ValidationError):CreateCandidate.model_validate(valid)
