"""Isolated solver records: only a matching snapshot and complete grid are stored."""
from __future__ import annotations

from types import SimpleNamespace

import pytest

from app.agent3 import isolated_jobs
from app.agent3.isolated_jobs import compatible_sweep, sweep_record
from app.domain.schemas import TaskStatus, TaskType
from app.tasks.runner import TaskCancelled

INPUTS = {"snapshot_sha256": "a" * 64,
          "conditions": {"alpha_start_deg": -2, "alpha_end_deg": 4, "alpha_points": 3}}


@pytest.mark.parametrize(("field", "first", "second"), [
    ("Sref", 1.0, 2.0), ("MachStart", 0.1, 0.3), ("ThinGeomSet", 1, -1),
])
def test_reuse_matches_effective_requested_overrides(field, first, second):
    inputs = {**INPUTS, "solver_build": "b" * 64, "solver_overrides": {field: first}}
    task = SimpleNamespace(id="same", project_id="p", task_type=TaskType.isolated_vspaero, created_at=0,
                           status=TaskStatus.queued, payload={"mode": "sweep", "inputs": inputs})
    state = SimpleNamespace(database=SimpleNamespace(list_tasks=lambda _: [task]))
    assert compatible_sweep(state, "p", inputs) is task
    assert compatible_sweep(state, "p", {**inputs, "solver_overrides": {field: second}}) is None
    assert compatible_sweep(state, "p", {**inputs, "analysis_settings": {field: second}}) is task
    assert compatible_sweep(state, "p", {**inputs, "analysis_settings": {field: first}, "solver_overrides": {}}) is task
    # Matching bytes do not make a live run evidence for a candidate or vice versa.
    candidate = {**inputs, "candidate_ref": "candidate-a"}
    assert compatible_sweep(state, "p", candidate) is None
    task.payload["inputs"] = candidate
    assert compatible_sweep(state, "p", candidate) is task
    assert compatible_sweep(state, "p", {**candidate, "candidate_ref": "candidate-b"}) is None
    assert compatible_sweep(state, "p", inputs) is None
    task.status = TaskStatus.failed
    assert compatible_sweep(state, "p", candidate) is None


@pytest.mark.parametrize("stored_settings", [[], ["unexpected"], "text", False])
def test_reuse_skips_malformed_settings_without_masking_valid_jobs(stored_settings):
    inputs = {**INPUTS, "solver_build": "b" * 64}
    valid = SimpleNamespace(id="valid", project_id="p", task_type=TaskType.isolated_vspaero,
                            created_at=0, status=TaskStatus.running, payload={"mode": "sweep", "inputs": inputs})
    malformed = SimpleNamespace(**{**vars(valid), "id": "malformed", "created_at": 1,
                                   "payload": {"mode": "sweep", "inputs": {**inputs, "solver_overrides": stored_settings}}})
    state = SimpleNamespace(database=SimpleNamespace(list_tasks=lambda _: [valid, malformed]))
    assert compatible_sweep(state, "p", inputs) is valid


def solver(cases, exit_code=0, digest="a" * 64, root="R1"):
    return {"snapshotSha256": digest, "solver": {"exitCode": exit_code}, "rootId": root,
            "cases": cases, "reference": {"sref": 1, "bref": 2, "cref": 3},
            "geometryInputs": {}, "sweepInputs": {}}


def row(alpha, residual):
    return {"alpha_deg": alpha, "beta_deg": 0.0, "mach": 0.1, "reynolds": 1e6,
            "cl": 0.1, "cd": 0.01, "ld": 10.0, "log10_max_residual": residual,
            "history_id": f"H{alpha}"}


def test_records_each_grid_point_and_marks_residuals_not_certification():
    record = sweep_record(solver([row(-2, -4.0), row(1, -1.2), row(4, -4.0)]), INPUTS)
    assert [case["alpha"] for case in record["cases"]] == [-2, 1, 4]
    assert [case["converged"] for case in record["cases"]] == [True, False, True]
    assert record["provenance"] == "isolated_browser_snapshot"
    assert record["convergence_threshold"] == -3.0


def test_preserves_native_pitch_moment_and_reference_center():
    cases = [{**row(alpha, -4), "cmy": -.02 * alpha} for alpha in (-2, 1, 4)]
    result = solver(cases)
    result["reference"].update(xcg=1.25, ycg=0, zcg=-.3)
    record = sweep_record(result, INPUTS)
    assert [case["cmy"] for case in record["cases"]] == [.04, -.02, -.08]
    assert record["reference"]["xcg"] == 1.25
    result["cases"][0]["cmy"] = float("nan")
    with pytest.raises(ValueError, match="pitching moment"):
        sweep_record(result, INPUTS)


@pytest.mark.parametrize("result", [
    solver([row(-2, -4.0), row(1, -4.0)]),                      # incomplete grid
    solver([row(-2, -4.0), row(9, -4.0), row(4, -4.0)]),        # wrong angles
    solver([row(-2, -4.0), row(1, -4.0), row(4, -4.0)], exit_code=127),
    solver([row(-2, -4.0), row(1, -4.0), row(4, -4.0)], digest="b" * 64),
    solver([row(-2, float("nan")), row(1, -4.0), row(4, -4.0)]),
])
def test_rejects_results_that_do_not_match_the_captured_run(result):
    with pytest.raises(ValueError):
        sweep_record(result, INPUTS)


def test_override_mismatch_names_the_setting_and_values():
    result = solver([row(-2, -4.0), row(1, -1.2), row(4, -4.0)])
    result["sweepInputs"] = {"Sref": 100}
    with pytest.raises(ValueError, match=r'Sref.*100.*78'):
        sweep_record(result, {**INPUTS, "analysis_settings": {"Sref": 78}})


def test_geometry_set_overrides_are_checked_against_the_mesh_inputs():
    result = solver([row(-2, -4.0), row(1, -1.2), row(4, -4.0)])
    result["geometryInputs"] = {"GeomSet": 1, "ThinGeomSet": -1}
    result["sweepInputs"] = {"GeomSet": 1, "ThinGeomSet": 1}
    record = sweep_record(result, {**INPUTS, "analysis_settings": {"ThinGeomSet": -1}})
    assert record["geometry_inputs"]["ThinGeomSet"] == -1


@pytest.mark.parametrize('mode', ['success', 'invalid_result', 'cancelled', 'not_audited', 'wrong_project', 'audit_unavailable'])
def test_background_collection_audit_matches_its_origin(monkeypatch, mode):
    calls, stored, audits = [], [], []
    raw = solver([row(-2, -4), row(1, -4), row(4, -4)], digest='b' * 64 if mode == 'invalid_result' else 'a' * 64)

    def browser(state, session, project, run, api, args):
        assert (session, project, run, args) == ('tab', 'p', 'run', {'job_ref': 'job'})
        calls.append(api)
        return {'status': 'succeeded', 'result': raw}

    def append(thread, run, kind, metadata):
        if mode == 'audit_unavailable':
            raise OSError('audit storage unavailable')
        audits.append((thread, run, kind, metadata))

    monkeypatch.setattr(isolated_jobs, 'call_browser', browser)
    payload = {'inputs': INPUTS, 'agent_run_id': 'run', 'browser_session_id': 'tab', 'job_ref': 'job'}
    if mode != 'not_audited':
        payload['audit_origin'] = {'call_id': 'my-call', 'attempt_id': 'my-attempt'}
    context = SimpleNamespace(task=SimpleNamespace(id='task', project_id='p', payload=payload),
                              cancelled=mode == 'cancelled', progress=lambda *_: None,
                              raise_if_cancelled=lambda: None)
    state = SimpleNamespace(a3store=SimpleNamespace(get_run=lambda _: SimpleNamespace(id='run', thread_id='th'),
                            get_thread=lambda _: SimpleNamespace(project_id='other' if mode == 'wrong_project' else 'p'),
                            append_audit=append),
                            artifacts=SimpleNamespace(create=lambda **kwargs: SimpleNamespace(id=kwargs['artifact_id'])),
                            database=SimpleNamespace(save_artifact=stored.append))
    if mode == 'invalid_result':
        with pytest.raises(ValueError, match='snapshot'):
            isolated_jobs.collect_isolated_sweep(state, context)
        assert not stored
    elif mode == 'cancelled':
        with pytest.raises(TaskCancelled):
            isolated_jobs.collect_isolated_sweep(state, context)
        assert not stored
    else:
        assert isolated_jobs.collect_isolated_sweep(state, context)['artifact_id'] == stored[0].id
    if mode in {'not_audited', 'wrong_project', 'audit_unavailable'}:
        assert not audits
        return
    collections=[r for r in audits if r[2].startswith('solver_collection_')]
    assert [(thread, run, kind) for thread, run, kind, _ in collections] == [
        ('th', 'run', 'solver_collection_started'), ('th', 'run', 'solver_collection_finished')]
    start, end = (item[3] for item in collections)
    browser=[r for r in audits if r[2].startswith('browser_')]
    assert [r[2] for r in browser]==['browser_started','browser_finished']
    assert browser[0][3]['rpc_id']==browser[1][3]['rpc_id']
    assert all(r[3]['call_id']=='my-call' and r[3]['attempt_id']=='my-attempt' for r in browser)
    for key, expected in {'task_id': 'task', 'call_id': 'my-call', 'attempt_id': 'my-attempt'}.items():
        assert start[key] == end[key] == expected
    assert start['collection_id'] == end['collection_id']
    assert end['status_checks'] == int(mode != 'cancelled')
    assert end['cancel_requests'] == int(mode == 'cancelled')
    assert end['outcome'] == {'success': 'artifact_stored', 'invalid_result': 'failed', 'cancelled': 'cancelled'}[mode]
    assert not ({'result', 'message', 'snapshot_sha256', 'job_ref', 'browser_session_id'} & end.keys())
    if stored:
        assert end['artifact_id'] == stored[0].id and end['cases'] == 3
