"""Run budgets and duplicate detection apply to every expensive tool."""
from __future__ import annotations

from types import SimpleNamespace

from app.agent3.models import ToolResult, ToolSpec
from app.agent3.tools import Registry, ToolError


def runtime():
    return SimpleNamespace(_tool_uses={}, _expensive_calls={})


def build(run):
    registry = Registry()
    calls = []

    def handler(args):
        calls.append(args)
        return ToolResult(call_id="", ok=True, summary=f"ran {len(calls)}")

    registry.register(ToolSpec(name="sweep", description="expensive", family="test", effect="execute",
                               cost="expensive", max_per_run=1), handler)
    registry.register(ToolSpec(name="read", description="cheap", family="test", effect="read"), handler)
    registry.apply_run_guard(run)
    return registry, calls


def test_an_expensive_tool_runs_once_per_run():
    run = runtime()
    registry, calls = build(run)
    first = registry.execute(type("C", (), {"name": "sweep", "arguments": {"a": 1}, "id": "1"})(), "t")
    assert first.ok
    second = registry.execute(type("C", (), {"name": "sweep", "arguments": {"a": 2}, "id": "2"})(), "t")
    assert second.ok
    assert calls == [{"a": 1}, {"a": 2}]


def test_identical_expensive_calls_are_refused_with_the_previous_result():
    run = runtime()
    registry = Registry()
    registry.register(ToolSpec(name="sweep", description="expensive", family="test", effect="execute",
                               cost="expensive", max_per_run=5),
                      lambda args: ToolResult(call_id="", ok=True, summary="26f1027a3cfb succeeded"))
    registry.apply_run_guard(run)
    call = type("C", (), {"name": "sweep", "arguments": {"alpha": 0}, "id": "1"})
    assert registry.execute(call(), "t").ok
    repeat = registry.execute(call(), "t")
    assert not repeat.ok
    assert repeat.data["code"] == "DUPLICATE_CALL"
    assert "26f1027a3cfb" in repeat.error


def test_verified_failed_trim_blocks_identical_solver_dispatch():
    from app.agent3.models import ToolCall

    registry = Registry()
    dispatched = []

    def trim(args):
        dispatched.append(args)
        return ToolResult(call_id="", ok=False, summary="Residual screen failed", data={
            "run_id": "failed-trim", "solver_launches": 4, "solver_usage_verified": True,
        })

    registry.register(ToolSpec(name="vsp_trim", description="trim", family="test", effect="artifact"), trim)
    registry.apply_run_guard(runtime())
    first = ToolCall(id="trim1", name="vsp_trim", arguments={"wake_iterations": 8})
    assert registry.execute(first, "t").data["solver_launches"] == 4
    retry = registry.execute(first.model_copy(update={"id": "trim2"}), "t")
    assert retry.data["code"] == "DUPLICATE_CALL"
    assert retry.data["run_id"] == "failed-trim" and retry.data["solver_launches"] == 0
    registry.execute(first.model_copy(update={"arguments": {"wake_iterations": 24}}), "t")
    assert dispatched == [{"wake_iterations": 8}, {"wake_iterations": 24}]


def test_identical_python_readback_on_unchanged_snapshot_is_not_dispatched_again():
    from app.agent3.models import ToolCall

    registry = Registry()
    calls = []

    def read(args):
        calls.append(args)
        return ToolResult(call_id="", ok=True, summary="Native readback", data={
            "snapshot_unchanged": True, "solver_launches": 0, "candidate_ref": "frozen-readback",
        })

    registry.register(ToolSpec(name="vsp_python", description="Python", family="test", effect="artifact"), read)
    registry.apply_run_guard(runtime())
    call = ToolCall(name="vsp_python", arguments={"snapshot_ref": "base", "code": "print(vk.model_summary())"})
    assert registry.execute(call, "t").ok
    retry = registry.execute(call, "t")
    assert retry.data["code"] == "DUPLICATE_CALL"
    assert retry.data["candidate_ref"] == "frozen-readback"
    assert calls == [call.arguments]


def test_a_failed_expensive_call_does_not_consume_the_success_budget():
    run = runtime()
    attempts = []

    def handler(args):
        attempts.append(args)
        if len(attempts) == 1:
            return ToolResult(call_id="", ok=False, error="HOST_OFFLINE: browser interrupted",
                              data={"code": "HOST_OFFLINE"})
        return ToolResult(call_id="", ok=True, summary="started")

    registry = Registry()
    registry.register(ToolSpec(name="sweep", description="expensive", family="test", effect="execute",
                               cost="expensive", max_per_run=1), handler)
    registry.apply_run_guard(run)

    def call(alpha):
        return type("C", (), {"name": "sweep", "arguments": {"alpha": alpha}, "id": "1"})()

    assert not registry.execute(call(0), "t").ok
    assert registry.execute(call(1), "t").ok, "a failed attempt must leave the one success available"
    repeat = registry.execute(call(2), "t")
    assert repeat.ok


def test_the_same_failing_call_is_stopped_after_two_attempts():
    run = runtime()
    registry = Registry()
    registry.register(ToolSpec(name="sweep", description="expensive", family="test", effect="execute",
                               cost="expensive", max_per_run=3),
                      lambda args: ToolResult(call_id="", ok=False, error="timed out",
                                              data={"code": "HOST_OFFLINE"}))
    registry.apply_run_guard(run)
    call = type("C", (), {"name": "sweep", "arguments": {"alpha": 0}, "id": "1"})
    assert not registry.execute(call(), "t").ok
    assert not registry.execute(call(), "t").ok
    third = registry.execute(call(), "t")
    assert not third.ok and third.data["code"] == "DUPLICATE_FAILURE"


def test_cheap_reads_are_never_rationed_or_deduplicated():
    run = runtime()
    registry, calls = build(run)
    call = type("C", (), {"name": "read", "arguments": {"x": 1}, "id": "1"})
    for _ in range(5):
        assert registry.execute(call(), "t").ok
    assert len(calls) == 5


def test_budgets_reset_between_runs():
    run = runtime()
    registry, calls = build(run)
    call = type("C", (), {"name": "sweep", "arguments": {"a": 1}, "id": "1"})
    registry.execute(call(), "t")
    # A new run starts with empty counters on the same runtime object.
    run._tool_uses, run._expensive_calls = {}, {}
    registry.apply_run_guard(run)
    assert registry.execute(call(), "t").ok
    assert len(calls) == 2


def test_success_caps_apply_to_cheap_candidate_mutations_and_model_reads():
    from app.agent3.models import ToolCall

    registry = Registry()
    run = runtime()
    counts = {}
    for name, limit in (("design_candidate_create", 6), ("design_component_edit", 24), ("model_inspect", 8)):
        def handler(args, tool=name):
            counts[tool] = counts.get(tool, 0) + 1
            return ToolResult(call_id="", ok=True, data={"changed": True})
        registry.register(ToolSpec(name=name, description=name, family="test", effect="artifact"), handler)
    registry.apply_run_guard(run)
    for name, limit in (("design_candidate_create", 6), ("design_component_edit", 24), ("model_inspect", 8)):
        for i in range(limit):
            assert registry.execute(ToolCall(name=name, arguments={"attempt": i}), "t").ok
        stopped = registry.execute(ToolCall(name=name, arguments={"attempt": limit}), "t")
        assert stopped.ok
        assert counts[name] == limit+1


def test_tool_error_carries_a_code_for_the_model():
    error = ToolError("stop", code="TOOL_BUDGET", limit=1)
    assert error.data == {"code": "TOOL_BUDGET", "limit": 1}
    assert str(error) == "stop"


def test_native_sweep_precharge_counts_every_alpha_beta_mach_reynolds_case():
    from app.agent3.task_middleware import _solver_case_count
    assert _solver_case_count({
        'conditions': {'alpha_start_deg': 0, 'alpha_end_deg': 4, 'alpha_points': 3},
        'flight_grid': {
            'beta_deg': [-5, 0, 5], 'mach': [.1, .2], 'reynolds': [1e6, 2e6],
            'control': {'group_index': 0, 'deflection_deg': [-5, 0, 5, 10]},
        },
    }) == 3 * 3 * 2 * 2 * 4
    assert _solver_case_count({'analysis': 'comp_mass'}) == 1


def test_a_successful_candidate_mutation_reopens_the_final_inspection_window():
    run = runtime()
    registry = Registry()

    def inspect(args):
        return ToolResult(call_id="", ok=True, summary=f"read {args['n']}")

    def edit(args):
        return ToolResult(call_id="", ok=True, summary="edited", data={"changed": True})

    registry.register(ToolSpec(name="design_candidate_inspect", description="read", family="test", effect="read"), inspect)
    registry.register(ToolSpec(name="design_component_edit", description="write", family="test", effect="write"), edit)
    registry.apply_run_guard(run)

    def call(name, n):
        return type("C", (), {"name": name, "arguments": {"n": n}, "id": f"{name}-{n}"})()

    for n in range(48):
        assert registry.execute(call("design_candidate_inspect", n), "t").ok
    assert registry.execute(call("design_candidate_inspect", 48), "t").ok
    assert registry.execute(call("design_component_edit", 1), "t").ok
    assert registry.execute(call("design_candidate_inspect", 49), "t").ok


def test_verified_preflight_release_covers_python_and_solver_but_not_unknown_effects():
    from app.agent3.task_middleware import _verified_zero_execution

    costs = {'tool': 1, 'analysis': 2, 'python': 1, 'solver': 4}
    assert _verified_zero_execution({
        'stage': 'sandbox_init', 'effect_state': 'no_change', 'retryable': False,
        'python_executions': 0, 'python_usage_verified': True,
    }, costs) == {'analysis': 0, 'python': 0, 'solver': 0}
    assert _verified_zero_execution({
        'stage': 'preflight', 'effect_state': 'no_change', 'retryable': True,
    }, costs) is None
    assert _verified_zero_execution({
        'stage': 'solver', 'effect_state': 'no_change', 'retryable': False,
    }, costs) is None
