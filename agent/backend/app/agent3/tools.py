"""Tool registry: one contract for every action the agent can take.

A tool declares what it needs (parameters), where it runs, what kind of effect it
has, and whether it needs approval. The gateway enforces the policy, records a
receipt, and never lets the model call an unregistered name. Read tools run
immediately; write/execute tools stop at an approval event and resume later.
"""
from __future__ import annotations

import json
import re
import time
from typing import Any, Callable

from app.agent3.models import Approval, Effect, ToolCall, ToolResult, ToolSpec

EFFECT_POLICY: dict[Effect, bool] = {
    "read": False,
    "model": False,
    "network": True,
    "write": True,
    "execute": True,
    "artifact": False,
}


_NAME_SAFE = re.compile(r"[^A-Za-z0-9_-]")


def exposed_name(name: str) -> str:
    """Provider-safe function name: only letters, digits, `_` and `-` are allowed."""
    return _NAME_SAFE.sub("_", name)


class ToolError(RuntimeError):
    def __init__(self, message: str, *, code: str = "TOOL_ERROR", **data: Any):
        super().__init__(message)
        self.data = {"code": code, **data}


class Registry:
    def __init__(self) -> None:
        self._specs: dict[str, ToolSpec] = {}
        self._handlers: dict[str, Callable[[dict[str, Any]], ToolResult]] = {}
        self._originals: dict[str, Callable[[dict[str, Any]], ToolResult]] = {}
        self._validators: dict[str, Callable] = {}

    def register(self, spec: ToolSpec, handler: Callable[[dict[str, Any]], ToolResult], *, validator: Callable | None = None) -> None:
        self._specs[spec.name] = spec
        self._handlers[spec.name] = handler
        self._originals[spec.name] = handler
        if validator is not None:
            self._validators[spec.name] = validator

    def validate(self, name: str, arguments: dict[str, Any]) -> None:
        """Run semantic validation without effects, before approval or reservation."""
        if validator := self._validators.get(name):
            validator(arguments)

    def specs(self) -> list[ToolSpec]:
        return list(self._specs.values())

    def get(self, name: str) -> ToolSpec | None:
        return self._specs.get(name)

    def needs_approval(self, spec: ToolSpec, arguments: dict[str, Any] | None = None) -> bool:
        # These policies depend only on arguments, so checkpoint replay makes
        # exactly the same decision even when the filesystem has since changed.
        if arguments is not None:
            if spec.name == "workspace_save_candidate":
                return arguments.get("overwrite", False) is not False
            if spec.name == "workspace_write_text":
                return arguments.get("mode", "create") != "create"
        if spec.approval != "default":
            return spec.approval == "once"
        return spec.requires_approval or EFFECT_POLICY.get(spec.effect, True)

    def apply_run_guard(self, runtime: Any) -> None:
        """Wrap every handler with this run's budgets and duplicate detection."""
        for name, handler in list(self._originals.items()):
            self._handlers[name] = _guarded(self._specs[name], handler, runtime)

    def execute(self, call: ToolCall, thread_id: str) -> ToolResult:
        spec = self._specs.get(call.name)
        if spec is None:
            return ToolResult(call_id=call.id, ok=False, error=f"unknown tool: {call.name}")
        handler = self._handlers[call.name]
        started = time.perf_counter()
        try:
            result = handler(call.arguments)
            result.call_id = call.id
            result.duration_ms = round((time.perf_counter() - started) * 1000, 1)
            return result
        except Exception as error:  # noqa: BLE001 - reported to the model as an observation
            return ToolResult(call_id=call.id, ok=False, error=str(error)[:800],
                              data=error.data if isinstance(error, ToolError) else None,
                              duration_ms=round((time.perf_counter() - started) * 1000, 1))


# Pure functions: identical arguments always give the identical answer, so repeating the
# call cannot teach the caller anything. A model that loops on one of these burns the turn.
DETERMINISTIC_TOOLS = {"calculate", "tail_sizing", "atmosphere"}
# Native design routes have their own success/cache semantics.  They still need
# a bounded retry window when the same frozen input deterministically fails.
FAILURE_STRATEGY_TOOLS = {"vsp_analyze", "vsp_trim", "vsp_study", "vsp_python"}
# Reads that are stable until the candidate changes. A repeat with the same arguments
# inside one run is a loop, not new information; a successful mutation clears them.
STABLE_READS = {"design_candidate_inspect", "design_candidate_list"}
MUTATIONS = {"design_candidate_create", "design_component_edit", "design_candidate_apply",
             "design_candidate_apply_new_model", "design_new_base", "design_snapshot"}
# These isolated builds have artifact effects and default to cheap cost, but a failed
# native build is still expensive. Do not extend this policy to other artifact tools.
FAILURE_GUARDED_BUILDS = {"design_candidate_create": "base_ref",
                          "design_component_edit": "candidate_ref"}


def _build_failure_key(name: str, args: dict[str, Any], runtime: Any) -> str:
    """Equivalent frozen inputs share failures, regardless of artifact ID or label.

    Resolve lineage refs to snapshot hashes so a freshly captured identical base cannot
    bypass the guard. A different snapshot remains retryable: native parameter validity
    can depend on its geometry/driver state. Unknown refs retain their original identity.
    """
    ref_field = FAILURE_GUARDED_BUILDS[name]
    normalized = {key: value for key, value in args.items() if key != "label"}
    database = getattr(getattr(runtime, "state", None), "database", None)
    if database is not None and isinstance(normalized.get(ref_field), str):
        item = database.get_artifact(normalized[ref_field])
        if item is not None:
            normalized[ref_field] = {"snapshot_sha256": item.content_hash}
    operations = normalized.get("operations")
    if isinstance(operations, list):
        # Notes are explicitly ignored by the native builder. Keep target IDs, order,
        # sections, groups and values intact so corrected operations can run.
        normalized["operations"] = [
            {key: value for key, value in operation.items() if key != "note"}
            if isinstance(operation, dict) else operation for operation in operations]
    return name + "\0" + json.dumps({
        "run_id": getattr(runtime, "_run_id", None) or getattr(runtime, "_browser_run", None),
        "arguments": normalized,
    }, sort_keys=True, default=str)


def _guarded(spec: ToolSpec, handler: Callable[[dict[str, Any]], ToolResult],
             runtime: Any) -> Callable[[dict[str, Any]], ToolResult]:
    """Ration expensive work and stop an identical expensive call from repeating.

    Cheap reads are left alone: polling status or re-reading a file can legitimately
    return something new. The budget lives on the runtime, so it resets per run.
    """
    def run(args: dict[str, Any]) -> ToolResult:
        task_store = getattr(runtime, 'tasks', None)
        thread_id = getattr(runtime, '_thread_id', None)
        task = task_store.current(thread_id) if task_store and thread_id else None
        if task and task.get('locked_packs'):
            from app.engineering.pack_loader import load_registry
            try:
                load_registry().verify_locks(task['locked_packs'])
            except ValueError as error:
                raise ToolError(str(error), code='PACK_LOCK_MISMATCH') from error
        metrics = runtime.__dict__.setdefault("_tool_progress", {}).setdefault(spec.name, {"attempted": 0, "dispatched": 0, "succeeded": 0, "no_progress": 0})
        metrics["attempted"] += 1
        seen: dict[str, str] = runtime.__dict__.setdefault("_expensive_calls", {})
        failures: dict[str, int] = runtime.__dict__.setdefault("_expensive_failures", {})
        key = spec.name + "\0" + json.dumps(args, sort_keys=True, default=str)
        # Analysis reuse is keyed by the frozen snapshot/configuration in the tool,
        # not by model_ref (a live model reference survives in-place edits).
        repeated = ((spec.cost == "expensive")
                    or spec.name in DETERMINISTIC_TOOLS or spec.name in STABLE_READS)
        study = spec.name in {"vsp_trim", "vsp_study"}
        if study and key in seen:
            metrics["no_progress"] += 1
            raise ToolError(
                f"This exact native study already ran. Read its evidence with vsp_inspect(action='run', run_id={seen[key]!r}).",
                code="DUPLICATE_CALL", run_id=seen[key], solver_launches=0, solver_usage_verified=True,
            )
        if spec.name == "vsp_python" and key in seen:
            metrics["no_progress"] += 1
            raise ToolError(
                "The same Python already returned an unchanged snapshot. Use its readback or inspect the frozen candidate; "
                "for native control gains, use vsp_inspect(action='candidate', include=['summary']).",
                code="DUPLICATE_CALL", candidate_ref=seen[key], solver_launches=0, solver_usage_verified=True,
            )
        build = spec.name in FAILURE_GUARDED_BUILDS
        # Successful no-change edits are replayable only for equivalent operations.
        no_change: dict[str, ToolResult] = runtime.__dict__.setdefault("_no_change_edits", {})
        is_edit = spec.name == "design_component_edit"
        failure_key = _build_failure_key(spec.name, args, runtime) if build else key
        no_change_key = failure_key if is_edit else ""
        if no_change_key and no_change_key in no_change:
            metrics["no_progress"] += 1
            return no_change[no_change_key].model_copy(deep=True)
        if repeated and key in seen:
            metrics["no_progress"] += 1
            raise ToolError(
                f"{spec.name} 已用相同参数执行过；结果：{seen[key]}。不要重复调用，"
                "请使用该结果，或换参数后说明原因。", code="DUPLICATE_CALL",
                previous_result=seen[key])
        if (repeated or build) and failures.get(failure_key, 0) >= 2:
            metrics["no_progress"] += 1
            # Echo the last real reason: "change your inputs" is useless without it.
            previous = (runtime.__dict__.get("_last_failure") or {}).get(failure_key)
            raise ToolError(
                f"{spec.name} 对相同原生输入已失败两次，重复不会改变结果。"
                + (f"上次失败原因：{previous}" if previous else "")
                + " 请按该原因修改操作（参数名、站位、形状或数值），或换一个不同的快照。",
                code="DUPLICATE_FAILURE", attempts=failures[failure_key], previous_error=previous,
                stage="preflight", retryable=False, effect_state="no_change",
                solver_launches=0, solver_usage_verified=True,
                next_action="Change the frozen snapshot or normalized inputs using the stated failure repair.")
        metrics["dispatched"] += 1
        try:
            result = handler(args)
        except Exception:
            metrics["no_progress"] += 1
            # Registry.execute turns raised handler failures into observations too.
            # Count them for isolated builds just like an explicit failed result.
            if build:
                failures[failure_key] = failures.get(failure_key, 0) + 1
            raise
        changed = (result.data or {}).get("changed") if isinstance(result.data, dict) else None
        if study and isinstance(result.data, dict) and result.data.get("solver_usage_verified") is True:
            if run_id := result.data.get("run_id"):
                seen[key] = run_id
        if spec.name == "vsp_python" and result.ok and args.get("max_solver_launches", 0) == 0:
            data = result.data or {}
            if data.get("snapshot_unchanged") and data.get("solver_launches") == 0 and data.get("candidate_ref"):
                seen[key] = data["candidate_ref"]
        if spec.name in MUTATIONS and result.ok and changed is not False:
            # A successful mutation can stale earlier reads; a reported no-op cannot.
            for stale in [item for item in seen if item.split("\0", 1)[0] in STABLE_READS]:
                seen.pop(stale, None)
            # The final object is new evidence: keep one post-mutation verification
            # window even when the model already spent its inspection budget.
        if is_edit and result.ok and changed is False:
            no_change[no_change_key] = result.model_copy(deep=True)
        if result.ok:
            metrics["succeeded"] += 1
            if changed is False:
                metrics["no_progress"] += 1
            if build:
                failures.pop(failure_key, None)
            if repeated:
                seen[key] = (result.summary or "ok")[:200]
        else:
            metrics["no_progress"] += 1
            if repeated or build:
                # Failed builds do not consume a success budget; only equivalent inputs are stopped.
                failures[failure_key] = failures.get(failure_key, 0) + 1
                runtime.__dict__.setdefault("_last_failure", {})[failure_key] = str(result.error or result.data or "")[:300]
        return result
    return run


def approval_for(run_id: str, thread_id: str, call: ToolCall, reason: str,
                 project_id: str = "") -> Approval:
    return Approval(thread_id=thread_id, run_id=run_id, call=call, reason=reason,
                    project_id=project_id)
