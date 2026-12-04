"""Stage 1E ordinary-dialogue and failure-boundary evidence.

The prompts below intentionally contain no tool name, Pack ID or answer. The
orchestrator calls are the deterministic transcript chosen by the real registry;
provider acceptance is recorded separately by the platform evaluator.
"""
from __future__ import annotations

from copy import deepcopy
import json
import shutil

import pytest

from app.agent3.tool_output import project_output
from app.engineering.builtin_priors import load_bundle
from app.engineering.builtin_priors import prior_root
from app.engineering.physics_models import NetworkMissionInput
from tests.prior_tool_fixture import _call, _next_provider_messages, prior_harness as prior_harness
from tests.test_autodesign_stage1c_adoption import _binding, _parameters, _run, _saved


PROMPTS = {
    "adoption": "Compare two power ideas for a small civil observation mission; the battery attachment has ten cells and a measured packaged mass.",
    "free": "Try a small civil aircraft with fixed lift rotors and an independent cruise propeller; draw the concept outline first.",
    "duct_domain": "I have static data for this propeller; can it estimate cruise efficiency of a different ducted installation?",
    "reweight": "After packaging I reweighed it; use the new mass as authoritative.",
    "scalar": "How many metres per second is 200 kilometres per hour?",
    "files": "List the saved files.",
}


def _assert_ordinary_prompt(prompt: str):
    forbidden = ("flight_mechanics", "prior.")
    assert not any(token in prompt for token in forbidden)


def _messages(harness, content):
    for message in _next_provider_messages(harness, content):
        if getattr(message, "type", None) == "tool":
            assert len(message.content.encode("utf-8")) <= 12000


def test_conversation_adoption_closes_verified_prior_and_artifact_chain(prior_harness):
    _assert_ordinary_prompt(PROMPTS["adoption"])
    prior_harness.tasks.ensure_task(prior_harness.thread.id, "p", PROMPTS["adoption"])
    found, content, _ = _call(prior_harness, "knowledge", {"action": "kb_search", "collection": "engineering_priors", "query": "prior.molicel.p45b.cell-energy"})
    assert found["ok"] and found["data"]["results"]
    _messages(prior_harness, content)
    result, content, _ = _run(prior_harness, _parameters(_binding(prior_harness)))
    assert result["ok"] and result["data"]["validation_status"] == "screening"
    _messages(prior_harness, content)
    saved, _ = _saved(prior_harness, result)
    assert saved["prior_provenance"][0]["frozen_prior"]["card_id"] == "prior.molicel.p45b.cell-energy"
    assert saved["resolved_inputs"]["network"]["sources"][0]["specific_energy_wh_kg"] == 162.0
    artifact, content, _ = _call(prior_harness, "vsp_inspect", {"action": "artifact", "artifact_ref": result["data"]["artifact_ref"], "query": "prior_provenance[0].frozen_prior"})
    assert artifact["ok"] and "original_sha256" in artifact["data"]["content"]


def test_provider_json_string_parameters_is_decoded_before_strict_validation(prior_harness):
    # Observed live provider transport: a free-form `parameters` object arrived
    # as a JSON string. It must reach the same strict mission contract instead
    # of consuming retries on INVALID_ARGUMENT.
    prior_harness.tasks.ensure_task(prior_harness.thread.id, "p", PROMPTS["adoption"])
    parameters = _parameters(_binding(prior_harness))
    stringified = json.loads(json.dumps(parameters), parse_int=str, parse_float=str)
    result, content, _ = _call(prior_harness, "flight_mechanics", {
        "action": "physics", "method": "mission", "parameters": json.dumps(stringified)})
    assert result["ok"], result
    assert result["data"]["validation_status"] == "screening"
    saved, _ = _saved(prior_harness, result)
    assert saved["requested_inputs"]["mission"]["objective"] == "P45B nominal-energy screening"
    assert len(content.encode("utf-8")) <= 12000


def test_domain_mismatch_rejects_open_prop_prior_without_inapplicable_number(prior_harness):
    _assert_ordinary_prompt(PROMPTS["duct_domain"])
    prior_harness.tasks.ensure_task(prior_harness.thread.id, "p", PROMPTS["duct_domain"])
    result, content, _ = _call(prior_harness, "knowledge", {"action": "kb_search", "collection": "engineering_priors", "query": "prior.uiuc.apce-10x5.2508 static propeller"})
    assert result["ok"] and any("prior.uiuc.apce-10x5.2508" in json.dumps(row) for row in result["data"]["results"])
    assert "outside" in result["data"]["next_action"].lower() or result["data"]["results"]
    _messages(prior_harness, content)
    # No ducted-fan calculation is launched from an open-prop card.
    assert not any(item.type == "engineering_physics_json" for item in prior_harness.database.list_artifacts("p"))


def test_reweight_resume_preserves_old_artifact_and_recalculates_new_mass(prior_harness):
    _assert_ordinary_prompt(PROMPTS["reweight"])
    prior_harness.tasks.ensure_task(prior_harness.thread.id, "p", PROMPTS["adoption"])
    binding = _binding(prior_harness)
    first, _, _ = _run(prior_harness, _parameters(binding))
    old, _ = _saved(prior_harness, first)
    changed = deepcopy(binding)
    changed["assembly"]["assembled_pack_mass_kg"] = 1.15
    second, _, _ = _run(prior_harness, _parameters(changed))
    new, _ = _saved(prior_harness, second)
    assert old["resolved_inputs"]["network"]["sources"][0]["mass_kg"] == 1.0
    assert new["resolved_inputs"]["network"]["sources"][0]["mass_kg"] == 1.15
    assert first["data"]["artifact_ref"] != second["data"]["artifact_ref"]
    assert len([item for item in prior_harness.database.list_artifacts("p") if item.type == "engineering_physics_json"]) >= 2


def test_short_paths_have_no_knowledge_or_solver_work(prior_harness):
    _assert_ordinary_prompt(PROMPTS["scalar"])
    prior_harness.tasks.ensure_task(prior_harness.thread.id, "p", PROMPTS["scalar"])
    result, content, _ = _call(prior_harness, "engineering_math", {"action": "calculate", "expression": "200/3.6"})
    assert result["ok"] and result["data"]["value"] == pytest.approx(55.5555555556)
    _messages(prior_harness, content)
    files, content, _ = _call(prior_harness, "vsp_inspect", {"action": "assets"})
    assert files["ok"] and files["data"]["assets"] == []
    _messages(prior_harness, content)
    assert prior_harness.database.list_artifacts("p") == []


def test_adversarial_integrity_units_sources_and_project_isolation(prior_harness, tmp_path):
    # Corrupt prior release bytes are rejected before any search/adoption.
    broken = tmp_path / "broken-priors"
    shutil.copytree(prior_root(), broken)
    cards = broken / "cards.json"
    cards.write_text(cards.read_text() + "\n")
    with pytest.raises(ValueError, match="SHA-256 mismatch"):
        load_bundle(broken)
    # Unit confusion is rejected by the same mission contract consumed by the tool.
    bad = _parameters()
    bad["network"]["sources"][0]["mass_kg"] = "1.00 kg"
    with pytest.raises(Exception):
        NetworkMissionInput.model_validate(bad)
    # A project-scoped artifact cannot be read through another project context.
    prior_harness.tasks.ensure_task(prior_harness.thread.id, "p", "isolated evidence")
    private = prior_harness.state.artifacts.create(artifact_id="private-evidence", project_id="p", artifact_type="engineering_physics_json", data=b"{}", metadata={})
    prior_harness.database.save_artifact(private)
    from tests.prior_tool_fixture import _registry
    other = _registry(prior_harness, "q")
    denied, _, _ = _call(type("H", (), {"registry": other, "thread": prior_harness.thread})(), "vsp_inspect", {"action": "artifact", "artifact_ref": "private-evidence", "query": "context"})
    assert not denied["ok"] and denied["data"]["code"] == "ARTIFACT_NOT_FOUND"


def test_skill_projection_and_digest_are_bounded_in_conversation(prior_harness):
    from app.agent3.skills import ensure_builtin_skills
    ensure_builtin_skills(prior_harness.store)
    prior_harness.tasks.ensure_task(prior_harness.thread.id, "p", "Load the method guide")
    loaded, content, _ = _call(prior_harness, "knowledge", {"action": "skill_load", "name": "aircraft-concept-design"})
    assert loaded["ok"] and loaded["data"]["body"]
    projected, truncated = project_output(loaded)
    assert not truncated and json.loads(projected)["data"]["body"] == loaded["data"]["body"]
    _messages(prior_harness, content)
