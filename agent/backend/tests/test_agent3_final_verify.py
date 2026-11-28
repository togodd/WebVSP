from app.agent3.final_verify import audit_final_answer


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
