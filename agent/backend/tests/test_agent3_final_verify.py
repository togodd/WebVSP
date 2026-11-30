from app.agent3.final_verify import audit_final_answer
from app.agent3.langchain_engine import LangChainRuntime
from app.agent3.models import Event


def test_a_save_claim_needs_a_verified_durable_receipt():
    assert audit_final_answer("已保存到 work/a.vsp3。", []) != []
    assert audit_final_answer("已保存到 work/a.vsp3。", [{
        "tool": "workspace_save_candidate", "ok": True,
        "data": {"durability_status": "verified", "effect_state": "committed"},
    }]) == []
    assert audit_final_answer("已保存到 work/a.vsp3。", [{
        "tool": "workspace_save_candidate", "ok": True,
        "data": {"durability_status": "unknown", "effect_state": "unknown"},
    }]) != []


def test_an_apply_claim_needs_a_committed_receipt():
    assert audit_final_answer("已应用到实时模型。", []) != []
    assert audit_final_answer("已应用到实时模型。", [{
        "tool": "design_candidate_apply", "ok": True, "data": {"effect_state": "committed"},
    }]) == []


def test_other_answers_are_not_flagged():
    assert audit_final_answer("The wing has three stations.", []) == []
    assert audit_final_answer("尚未保存，等待确认。", []) == []


def test_verification_warning_is_a_persistable_event_type():
    event = Event(thread_id="thread", seq=1, type="verification_warning", payload={"warnings": ["x"]})
    assert event.type == "verification_warning"


def test_runtime_appends_a_visible_warning_for_an_unverified_claim():
    class Store:
        def __init__(self):
            self.events = [Event(thread_id="t", seq=1, type="assistant_message",
                                 payload={"content": "已保存到 work/a.vsp3"}, run_id="r")]
        def list_events(self, thread_id):
            return self.events
        def append_event(self, thread_id, kind, payload, run_id):
            self.events.append(Event(thread_id=thread_id, seq=len(self.events) + 1,
                                     type=kind, payload=payload, run_id=run_id))

    runtime = object.__new__(LangChainRuntime)
    runtime.store = Store()
    runtime._audit_final_answer(type("Thread", (), {"id": "t"})(), type("Run", (), {"id": "r"})())
    assert [event.type for event in runtime.store.events[-2:]] == ["verification_warning", "assistant_message"]
    assert runtime.store.events[-1].payload["source"] == "runtime"


def test_aerodynamic_claim_requires_verified_quality_and_reference():
    from app.agent3.final_verify import audit_final_answer
    assert audit_final_answer('已验证气动升阻比。', [])
    assert not audit_final_answer('尚未验证气动升阻比。', [])
    assert not audit_final_answer('收敛尚未证实，不能声称已收敛。', [])
    receipt={'tool':'analysis_get_run','ok':True,'data':{'quality':{'grade':'verified'},'metrics':{'reference_is_verified_effective_config':True}}}
    assert not audit_final_answer('已验证气动升阻比。', [receipt])
    receipt['data']['quality']['grade']='unusable'
    assert audit_final_answer('已验证气动升阻比。', [receipt])


def test_explicit_unit_conversions_with_rounding_and_unicode():
    from app.agent3.final_verify import review_final_answer
    bad = review_final_answer('翼载 **91.64 N/m² = 934 Pa**；速度20 m/s = 20 kt。', [])
    assert [f.code for f in bad] == ['UNIT_CONVERSION', 'UNIT_CONVERSION']
    assert not review_final_answer('91.64 N/m² = 91.64 Pa；20 m/s = 72 km/h；重量1 kg = 9.81 N。', [])
    assert not review_final_answer('基线91.64 Pa，候选934 Pa；计算未完成。', [])


def test_power_chain_and_steady_level_flight_checks_are_scoped():
    from app.agent3.final_verify import review_final_answer
    assert {f.code for f in review_final_answer('P_aero=12 kW，P_shaft=10 kW，P_elec=8 kW。', [])} == {'POWER_CHAIN'}
    assert not review_final_answer('P_aero=8 kW，P_shaft=10 kW，P_elec=12 kW。', [])
    assert not review_final_answer('爬升 T/W=0.2, L/D=10。', [])
    assert {f.code for f in review_final_answer('定常平飞所需 T/W=0.2, L/D=10。', [])} == {'LEVEL_FLIGHT'}
    assert not review_final_answer('定常平飞所需 T/W=0.1, L/D=10。', [])
    table = '定常平飞\n| Case | T/W | L/D |\n|---|---|---|\n|cruise|0.02|12|'
    assert {f.code for f in review_final_answer(table, [])} == {'LEVEL_FLIGHT'}


def test_static_signs_and_directional_claim_need_actual_evidence():
    from app.agent3.final_verify import review_final_answer
    assert {f.code for f in review_final_answer('正 Cm0 表示低头。', [])} == {'MOMENT_SIGN'}
    assert not review_final_answer('正 Cm0 表示抬头。不能说正 Cm0 表示低头。', [])
    assert {f.code for f in review_final_answer('Cmalpha<0 因此纵向静不稳定。', [])} == {'STATIC_SIGN'}
    assert {f.code for f in review_final_answer('无垂尾，所以航向不稳定。', [])} == {'LATERAL_EVIDENCE'}
    assert not review_final_answer('无垂尾不代表航向不稳定；尚未评估横航向导数。', [])
    assert review_final_answer('已验证舵面配平。', [
        {'tool':'stability_trim','ok':True,'data':{'trim_alpha_deg':3}}])
    assert not review_final_answer('已验证舵面配平。', [
        {'tool':'vsp_trim_solve','ok':True,'data':{'report':{'converged':True}}}])


def test_native_residual_gate_and_durable_path_hash():
    from app.agent3.final_verify import review_final_answer
    native = {'tool':'vsp_analyze','ok':True,'data':{'analysis':'vspaero_sweep','data':{
        'reference':{'sref':10,'bref':5,'cref':2},'cases':[{'log10_max_residual':-1.9}]}}}
    assert not review_final_answer('已验证气动收敛。', [native])
    native['data']['data']['cases'][0]['log10_max_residual']=-0.2
    assert {f.code for f in review_final_answer('已验证气动收敛。', [native])} == {'AERO_UNVERIFIED'}
    native['data']['data']['cases'][0]['log10_max_residual']=0.0
    assert review_final_answer('已验证气动收敛。', [native])
    saved={'tool':'workspace_save_candidate','ok':True,'data':{'durability_status':'verified',
        'effect_state':'committed','path':'a.vsp3','durable_sha256':'a'*64}}
    findings=review_final_answer('已保存到 b.vsp3。SHA-256: '+'b'*64, [saved])
    assert {f.code for f in findings}=={'SAVE_PATH','SAVE_HASH'}
    assert not review_final_answer('已保存到 /work/a.vsp3。SHA-256: '+'a'*64, [saved])


def test_quoted_wrong_conversion_and_installed_margin_do_not_trigger_repair():
    from app.agent3.final_verify import review_final_answer
    assert not review_final_answer('不能写成91.64 N/m² = 934 Pa。错误示例：91.64 N/m² = 934 Pa。', [])
    assert not review_final_answer('定常平飞L/D=10，带裕度装机T/W=0.2。', [])


def test_saved_geometry_is_checked_only_for_the_saved_candidate():
    from app.agent3.final_verify import review_final_answer
    receipts=[{'tool':'design_component_edit','ok':True,'data':{'candidate_ref':'c','totals':[
        {'name':'Wing','totals':{'TotalSpan':9.}}]}},
        {'tool':'workspace_save_candidate','ok':True,'data':{'candidate_ref':'c','durability_status':'verified',
            'effect_state':'committed','path':'a.vsp3'}}]
    assert {f.code for f in review_final_answer('已保存到 a.vsp3，Wing.TotalSpan=10。',receipts)}=={'SAVED_GEOMETRY'}
    assert not review_final_answer('已保存到 a.vsp3，Wing.TotalSpan=9。',receipts)
