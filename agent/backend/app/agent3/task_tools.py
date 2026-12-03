"""Durable task stages, spending limits and deterministic engineering helpers."""
from __future__ import annotations

import json
import math
from typing import Any, Literal

from pydantic import Field, model_validator

from app.agent3.calculator import calculate_all
from app.agent3.tail_sizing import SizingError, size_tail
from app.agent3.models import ToolResult, ToolSpec
from app.agent3.task_state import EngineeringTaskStore, QuestionArgs, Schema, Stage, TaskStateError
from app.agent3.tools import Registry, ToolError


class Calculate(Schema):
    expression: str = Field(min_length=1, max_length=8000)
    variables: dict[str, float] = Field(default_factory=dict)


class AtmosphereArgs(Schema):
    delta_temperature_k: float = Field(default=0., ge=-100, le=100)
    altitude_m: float = Field(ge=-500, le=84852, description="Geopotential altitude in metres, US standard atmosphere.")
    speed_mps: float = Field(default=0, ge=0, le=2000, description="True airspeed in the model's units (m/s). Optional for sea-level density only.")
    cref_m: float | None = Field(default=None, gt=0, le=1000, description="Reference chord, to return the Reynolds number directly.")


class HoverPower(Schema):
    mass_kg: float = Field(gt=0, le=1e7)
    density_kg_m3: float = Field(gt=0, le=100, allow_inf_nan=False)
    rotor_diameter_m: float = Field(gt=0, le=100)
    installed_rotors: int = Field(ge=2, le=100)
    figure_of_merit: float = Field(gt=0, le=1)
    motor_efficiency: float = Field(gt=0, le=1)


class TaskContext(Schema):
    pass


class TaskUpdate(Schema):
    @model_validator(mode="before")
    @classmethod
    def parse_wire_json(cls, value):
        """Accept a provider's JSON-string form for list/version fields.

        Some OpenAI-compatible models serialize nested tool arguments as a
        string even when the published schema declares an array. The value is
        still validated field by field after this boundary parse; malformed
        strings remain INVALID_ARGUMENT and never reach the task store.
        """
        if not isinstance(value, dict):
            return value
        parsed = dict(value)
        for field in ("stages", "constraints", "evidence_refs"):
            if isinstance(parsed.get(field), str):
                try:
                    parsed[field] = json.loads(parsed[field])
                except ValueError:
                    pass
        version = parsed.get("expected_version")
        if isinstance(version, str) and version.isdigit():
            parsed["expected_version"] = int(version)
        return parsed

    task_id: str | None = Field(default=None, min_length=1)
    expected_version: int | None = Field(default=None, ge=1)
    objective: str | None = Field(default=None, min_length=1)
    constraints: list[str] | None = None
    status: Literal["active", "completed", "blocked", "waiting_browser"] | None = None
    summary: str | None = Field(default=None, min_length=1, max_length=2000)
    evidence_refs: list[str] | None = None
    checkpoint: dict[str, Any] | None = None
    stages: list[Stage] | None = Field(default=None,max_length=20)

    @model_validator(mode="after")
    def has_update(self):
        if not self.model_fields_set - {"task_id", "expected_version"}:
            raise ValueError("provide at least one task update")
        for field in ("objective", "constraints", "status", "summary", "evidence_refs", "stages"):
            if field in self.model_fields_set and getattr(self, field) is None:
                raise ValueError(f"{field} cannot be null")
        return self


class TaskBudget(Schema):
    task_id: str = Field(min_length=1)
    expected_version: int | None = Field(default=None, ge=1)
    analysis_limit: int | None = Field(default=None, ge=0, le=50)
    model_limit: int | None = Field(default=None, ge=0, le=500)
    tool_limit: int | None = Field(default=None, ge=0, le=2000)
    python_limit: int | None = Field(default=None, ge=0, le=100)
    solver_limit: int | None = Field(default=None, ge=0, le=2000)
    reason: str = Field(min_length=1, max_length=1000)

    @model_validator(mode="after")
    def has_limit(self):
        if all(getattr(self,key) is None for key in ('analysis_limit','model_limit','tool_limit','python_limit','solver_limit')):
            raise ValueError("provide at least one spending limit")
        if not self.reason.strip():
            raise ValueError("budget change requires a reason")
        return self


class TailSizing(Schema):
    """Solve one tail-sizing mode; every missing input is named, never invented."""

    solve: Literal["tail_arm", "horizontal_area", "vertical_area", "both_areas", "evaluate"]
    wing_area: float = Field(gt=0, description="Wing reference area S_w, in caller units squared.")
    mac: float = Field(gt=0, description="Wing mean aerodynamic chord, same length unit.")
    span: float = Field(gt=0, description="Wing span b, same length unit.")
    target_v_h: float | None = Field(default=None, gt=0, le=3, description="Target horizontal tail volume V_H.")
    target_v_v: float | None = Field(default=None, gt=0, le=0.5, description="Target vertical tail volume V_V.")
    tail_arm: float | None = Field(default=None, gt=0, description="Horizontal tail arm l_h (wing to tail quarter chord).")
    vertical_tail_arm: float | None = Field(default=None, gt=0, description="Vertical tail arm; defaults to tail_arm.")
    horizontal_area: float | None = Field(default=None, gt=0)
    vertical_area: float | None = Field(default=None, gt=0)
    fuselage_length: float | None = Field(default=None, gt=0, description="Used to derive the arm when tail_arm is omitted and tail_arm_fraction is set.")
    tail_arm_fraction: float | None = Field(default=None, gt=0, le=1, description="Arm as a fraction of fuselage length, e.g. 0.65.")
    horizontal_aspect_ratio: float | None = Field(default=None, gt=0, le=20, description="If set, span/chord are derived from the solved area.")
    vertical_aspect_ratio: float | None = Field(default=None, gt=0, le=20)
    horizontal_taper: float | None = Field(default=None, gt=0, le=1)
    vertical_taper: float | None = Field(default=None, gt=0, le=1)


def register_task_tools(registry: Registry, runtime: Any, project_id: str) -> None:
    tasks = getattr(runtime, "tasks", None)
    if tasks is None:
        tasks = EngineeringTaskStore(runtime.store)

    def current(task_id: str | None = None):
        thread_id = getattr(runtime, "_thread_id", None)
        if not thread_id:
            raise ToolError("No active thread.", code="TASK_CONTEXT_REQUIRED")
        task = tasks.current(thread_id)
        if task is not None and task["project_id"] != project_id:
            raise ToolError("Task belongs to another project.", code="TASK_SCOPE_MISMATCH")
        if task_id is not None:
            if task is None or task["id"] != task_id:
                raise ToolError(
                    "Use the current task ID from runtime_data or task_update(action='get'). Skip updates if there is no task.",
                    code="TASK_SCOPE_MISMATCH", task_id=task["id"] if task else None,
                )
            if task["status"] in {"completed", "stopped"}:
                raise ToolError("Task has already ended.", code="TASK_FINISHED")
        return task

    def emit(task):
        active_run = getattr(runtime, "_active_run", None)
        run_id = getattr(active_run, "id", active_run)
        runtime.store.append_event(runtime._thread_id, "task_progress", {"task": task}, run_id)

    def calculator(args):
        parsed = Calculate.model_validate(args)
        try:
            # Return every name the working line assigned: one call should settle the
            # numbers instead of the caller re-running it to read the intermediates.
            outcome = calculate_all(parsed.expression, parsed.variables)
        except ValueError as error:
            raise ToolError(str(error), code="CALCULATION_ERROR") from error
        assigned = outcome["assigned"]
        preview = [f"{name if len(name) <= 32 else name[:31] + '…'}={value:.10g}"
                   for name, value in list(assigned.items())[:6]]
        if len(assigned) > len(preview):
            preview.append(f"… ({len(assigned)} assigned)")
        final = f"value={outcome['value']:.10g}"
        return ToolResult(call_id="", ok=True, summary=", ".join([*preview, final]) if assigned else str(outcome["value"]),
                          data={"expression": parsed.expression, "variables": parsed.variables,
                                "value": outcome["value"], "assigned": assigned})

    def hover_power(args):
        from app.engineering.conceptual import G
        from app.engineering.rotor import ideal_hover_power

        model = HoverPower.model_validate(args)
        weight = model.mass_kg * G
        disk_area = math.pi * (model.rotor_diameter_m / 2)**2
        scenarios = {}
        for label, count in (("normal", model.installed_rotors), ("one_rotor_out", model.installed_rotors - 1)):
            area = count * disk_area
            if 2 * model.density_kg_m3 * area == 0:
                raise ToolError("Density and disk area are too small for a finite power calculation.", code="INVALID_ARGUMENT")
            ideal = ideal_hover_power(weight, model.density_kg_m3, area)
            shaft = ideal / model.figure_of_merit
            electrical = shaft / model.motor_efficiency
            if not math.isfinite(electrical):
                raise ToolError("Hover power exceeds the numeric range.", code="INVALID_ARGUMENT")
            scenarios[label] = {
                "active_rotors": count, "disk_area_m2": area, "ideal_aerodynamic_w": ideal,
                "shaft_w": shaft, "electrical_w": electrical,
            }
        return ToolResult(call_id="", ok=True, summary="Ideal hover power and one-rotor-out estimates", data={
            "inputs": model.model_dump(), "weight_n": weight, **scenarios,
            "scope": "Steady hover with equal loading and noninteracting disks. No control, thrust margin or cruise prediction.",
        })

    def context(args):
        TaskContext.model_validate(args)
        return ToolResult(call_id="", ok=True, summary="Current engineering task.", data={"task": current()})

    def update(args):
        parsed = TaskUpdate.model_validate(args)
        task = current(parsed.task_id)
        if task is None:
            raise ToolError("No active task in this thread.", code="TASK_CONTEXT_REQUIRED")
        if task["status"] in {"completed", "stopped"}:
            raise ToolError("Task has already ended.", code="TASK_FINISHED")
        if parsed.task_id is None and task["status"] != "active":
            raise ToolError("Pass the task ID explicitly to update a suspended task.", code="TASK_NOT_ACTIVE")
        fields = parsed.model_dump(exclude_unset=True)
        fields.pop("task_id", None)
        fields["expected_version"] = parsed.expected_version or task["version"]
        summary = fields.pop("summary", None)
        status = fields.get("status")
        stages=fields.get('stages',task['stages'])
        if stages is not None and sum(stage['status']=='in_progress' for stage in stages)>1:
            raise ToolError('Only one stage may be in progress.',code='INVALID_PLAN')
        if status == "completed" and (not stages or any(stage["status"] != "completed" for stage in stages)):
            raise ToolError("Complete all durable task stages before completing the task.", code="TASK_INCOMPLETE")
        if status == "blocked" and not (summary and summary.strip()):
            raise ToolError("Describe the concrete blocker in summary.", code="TASK_BLOCKER_REQUIRED")
        if summary is not None:
            checkpoint = fields.get("checkpoint", task.get("checkpoint")) or {}
            fields["checkpoint"] = {**checkpoint, "summary": summary.strip()}
        try:
            updated = tasks.update(task["id"], **fields)
        except TaskStateError as error:
            if "stale task version" not in str(error):
                raise
            if parsed.expected_version is not None:
                raise ToolError(
                    "Task version changed. Read task_update(action='get') before retrying.",
                    code="TASK_VERSION_CONFLICT",
                ) from error
            # A concurrent plan update moved the version after the model read
            # it. These updates are field patches, so rebase on the current version
            # instead of failing the call and forcing a redundant task_context.
            latest = current(task["id"])
            if parsed.task_id is None and latest["status"] != "active":
                raise ToolError("The task is no longer active.", code="TASK_NOT_ACTIVE") from error
            fields["expected_version"] = latest["version"]
            updated = tasks.update(task["id"], **fields)
            emit(updated)
            return ToolResult(call_id="", ok=True, summary=(summary or "Task updated.")
                              + f" (rebased on version {latest['version']} after a concurrent plan/usage update)",
                              data={"task": updated,
                                    "note": "A todo/usage update changed the task version; this patch was applied to the latest version.",
                                    "rebased_from": parsed.expected_version, "rebased_to": latest["version"],
                                    "result_version": updated["version"]})
        emit(updated)
        data = {"task": updated}
        if status == "completed" and not updated["evidence_refs"]:
            data["warning"] = "No evidence references were recorded; describe verification limits in the response."
        return ToolResult(call_id="", ok=True, summary=summary or "Task updated.", data=data)

    def budget(args):
        parsed = TaskBudget.model_validate(args)
        task = current(parsed.task_id)
        limits = {key: value for key, value in parsed.model_dump().items()
                  if key in {"analysis_limit", "model_limit", "tool_limit", "python_limit", "solver_limit"} and value is not None}
        for name, value in limits.items():
            if value < task["budget"][name.replace("_limit", "_used")]:
                raise ToolError("A budget limit cannot be below usage already consumed.", code="TASK_BUDGET_BELOW_USAGE")
        previous = {key: task["budget"][key] for key in ("analysis_limit", "analysis_used", "model_limit", "model_used")}
        updated = tasks.update(task["id"], budget={**task["budget"], **limits},
                               expected_version=parsed.expected_version or task["version"])
        emit(updated)
        return ToolResult(call_id="", ok=True, summary="Approved task budget updated.",
                          data={"task": updated, "previous": previous, "changed": limits, "reason": parsed.reason})

    def ask(args):
        QuestionArgs.model_validate(args)
        raise ToolError("ask_user must be intercepted by LangChain human-in-the-loop middleware.",
                        code="ASK_USER_INTERRUPT_REQUIRED")

    def atmosphere(args):
        from app.agent3.atmosphere import AtmosphereError, flight_state

        parsed = AtmosphereArgs.model_validate(args)
        try:
            values = flight_state(parsed.altitude_m, parsed.speed_mps, parsed.cref_m, parsed.delta_temperature_k)
        except AtmosphereError as error:
            raise ToolError(str(error), code="INVALID_INPUT") from error
        return ToolResult(call_id="", ok=True, summary="Standard atmosphere and flight state", data={"values": values})

    def tail_sizing(args):
        parsed = TailSizing.model_validate(args)
        try:
            solved = size_tail(**parsed.model_dump(exclude_none=True))
        except SizingError as error:
            raise ToolError(str(error), code=error.code, **error.details) from error
        data = solved.as_dict()
        summary = "Tail sizing: " + ", ".join(
            f"{key}={value:g}" for key, value in solved.values.items() if key.startswith(("tail_arm", "horizontal_area", "vertical_area", "volume")))
        return ToolResult(call_id="", ok=True, summary=summary, data=data)

    for name, description, schema, handler, effect, approval in [
        ("calculate", "Scalar arithmetic or newline assignments; returns all variables. Named math functions supported; no lists, comparisons, imports or Python statements. pi/e/tau are constants; use oswald for efficiency. State units/assumptions; prefer dedicated engineering tools.", Calculate, calculator, "read", "auto"),
        ("hover_power", "Calculate normal and one-rotor-out hover power for equal-diameter rotors, using explicit SI inputs.", HoverPower, hover_power, "read", "auto"),
        ("task_context", "Read the current engineering task, durable stages, constraints, budget, checkpoint and evidence references.", TaskContext, context, "read", "auto"),
        ("task_update", "Update durable task stages, constraints, evidence and status. stages use content/status (pending, in_progress, completed); at most one in progress. Completion requires all stages completed; blocked requires summary.", TaskUpdate, update, "write", "auto"),
        ("task_budget", "Request approval to change task spending limits. Explain why; limits cannot be below consumed usage, analysis maximum 50 and model maximum 500.", TaskBudget, budget, "write", "once"),
        ("atmosphere", "ISA standard atmosphere: from altitude and true airspeed return temperature, density, speed of sound, "
                       "viscosity, plus Mach, Reynolds per metre (or the Reynolds number when cref is given) and dynamic pressure. "
                       "Use it to fill VSPAERO's MachStart and ReCref from a cruise condition instead of guessing them.",
         AtmosphereArgs, atmosphere, "read", "auto"),
        ("tail_sizing", "Size a tail from volume coefficients: V_H = S_h*l_h/(S_w*MAC), V_V = S_v*l_v/(S_w*b). "
                        "Modes: tail_arm (needs horizontal_area), horizontal_area (needs tail_arm), vertical_area, "
                        "both_areas, or evaluate (needs area+arm and returns the achieved V_H/V_V). "
                        "An arm can be derived from fuselage_length × tail_arm_fraction. With an aspect ratio it also "
                        "returns tail span/chord. Advisory warnings flag out-of-range V_H, area ratio, span ratio or arm/MAC; "
                        "they never block a design. Inputs are caller units and must be consistent.",
         TailSizing, tail_sizing, "read", "auto"),
        ("ask_user", "Pause for one decision. Send exactly 2 or 3 choices. Labels <= 80 chars, descriptions <= 240. Use required=false if the user may skip. Put context in question.", QuestionArgs, ask, "read", "auto"),
    ]:
        registry.register(ToolSpec(name=name, description=description, family="task", effect=effect,
                                   approval=approval, parameters=schema.model_json_schema()), handler, validator=schema.model_validate)
