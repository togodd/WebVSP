from app.agent3.governance import evaluate_policy


class AskForLiveEditsStore:
    def get_permission_policy(self, _project_id):
        return {"live_model_edit": "ask"}

    def granted_tools(self, _project_id, _thread_id):
        return set()


def test_apply_live_approval_reason_does_not_expose_candidate_reference():
    candidate_ref = "da2aa58a03eb46adb2c3e56f78914fec"
    decision, reason = evaluate_policy(
        AskForLiveEditsStore(),
        "project",
        None,
        "fs_write",
        {"action": "apply_live", "candidate_ref": candidate_ref},
    )

    assert decision == "ask"
    assert reason == "Apply candidate model to live viewport"
    assert candidate_ref not in reason
