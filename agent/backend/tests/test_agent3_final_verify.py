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
