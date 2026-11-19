"""Execute a generated plan.

Each step is a tool call with recorded input and output. The executor is generic: it
does not know the design workflow, only how to run the tools a plan names. A failed
step stops the plan; a step that needs confirmation reports `blocked` instead of
running.
"""
from __future__ import annotations

from typing import Any

from app.agent.design_doc import Change, apply_to_requirements, recompute, sizing_of
from app.agent.task_plan import Plan, Step
from app.domain.schemas import Requirements, TaskType


def _optimize(step: Step, requirements: Requirements, cases: list[dict[str, Any]],
              eta_prop: float | None) -> dict[str, Any]:
    args = step.args
    param = args["param"]
    objective = args["objective"]
    low = float(args["low"])
    high = float(args["high"])
    count = max(2, int(args.get("steps", 7)))
    baseline = sizing_of(requirements)
    # The sizing sizes energy to meet the required endurance, so endurance would be
    # constant at every speed. Score with the baseline energy instead: a real
    # trade-off between speed and power.
    baseline_energy = baseline.energy_wh
    eta = (eta_prop or 0.78) * 0.85
    best: dict[str, Any] | None = None
    candidates: list[dict[str, Any]] = []
    for index in range(count):
        value = low + (high - low) * index / (count - 1)
        try:
            updated = apply_to_requirements(requirements, [Change(name=param, new=value)])
            sizing, performance = recompute(updated, cases, eta_prop=eta_prop)
        except ValueError:
            continue
        power = ((performance or {}).get("cruise_power_w")
                 or sizing.cruise_power_w or 1e-6)
        endurance_est = baseline_energy * eta / max(float(power), 1e-6)
        metrics = {
            "lift_to_drag": (performance or {}).get("lift_to_drag", sizing.lift_to_drag),
            "endurance_h": round(endurance_est, 4),
            "range_km": round(sizing.cruise_speed_mps * endurance_est * 3.6, 4),
            "cruise_power_w": round(float(power), 4),
        }
        score = metrics.get({"ld": "lift_to_drag", "endurance": "endurance_h",
                             "range": "range_km"}[objective])
        row = {"value": round(value, 3), "score": round(score, 4) if score is not None else None,
               **{key: round(float(val), 4) for key, val in metrics.items() if val is not None}}
        candidates.append(row)
        if score is not None and (best is None or score > best["score"]):
            best = {**row, "param": param}
    if best is None:
        raise ValueError("no candidate could be evaluated")
    return {"param": param, "objective": objective, "best": best, "candidates": candidates}


def run_plan(plan: Plan, state: Any, requirements: Requirements | None,
             cases: list[dict[str, Any]], *, apply_best: bool = False) -> dict[str, Any]:
    """Run the steps in order; return the plan with each step's status and result."""
    eta_prop = requirements.propulsion.propeller_efficiency if requirements else None
    best: dict[str, Any] | None = None
    for step in plan.steps:
        if step.status != "pending":
            continue
        step.status = "running"
        try:
            if step.tool == "inspect":
                host = state.hosts.host
                if host is None:
                    raise ValueError("需要连接页面才能读取导入的模型")
                snapshot = host.call("model_snapshot", {})
                geoms = snapshot.get("geoms") or []
                step.result = {"geoms": geoms, "count": len(geoms),
                               "summary": f"{len(geoms)} 个几何：" + ", ".join(
                                   geom.get("name", "?") for geom in geoms[:10])}
            elif step.tool == "query_param":
                host = state.hosts.host
                if host is None:
                    raise ValueError("需要连接页面才能读取模型参数")
                name = step.args.get("name")
                step.result = {"name": name,
                               "note": "参数读取需要几何 id；先用 inspect 选择几何"}
            elif step.tool == "optimize":
                if requirements is None:
                    raise ValueError("优化需要先确认需求")
                step.result = _optimize(step, requirements, cases, eta_prop)
                best = step.result["best"]
            elif step.tool == "apply_best":
                if best is None:
                    step.status = "skipped"
                    step.result = {"note": "没有可用的最优点"}
                    continue
                if not apply_best:
                    step.status = "blocked"
                    step.result = {"note": f"建议 {best['param']} = {best['value']}",
                                   "best": best}
                    continue
                applied = state.apply_design_changes(
                    plan.project_id,
                    [{"name": best["param"], "new": best["value"]}],
                    f"优化结果：{best['param']} = {best['value']}", "agent")
                step.result = {"applied": applied.get("summary"), "revision": applied.get("revision", {}).get("id")}
            elif step.tool == "analysis":
                task = state.runner.submit(
                    project_id=plan.project_id,
                    task_type=TaskType.vspaero,
                    payload=dict(step.args),
                )
                step.result = {"task_id": task.id, "status": task.status,
                               "note": "分析已提交，完成后回来读取结果"}
                step.status = "done"
                return {"plan": plan.model_dump(mode="json"), "waiting_task": task.id}
            step.status = "done"
        except Exception as error:  # noqa: BLE001 - the plan reports the failure
            step.status = "failed"
            step.error = str(error)
            return {"plan": plan.model_dump(mode="json"), "failed": step.id, "error": str(error)}
    return {"plan": plan.model_dump(mode="json")}
