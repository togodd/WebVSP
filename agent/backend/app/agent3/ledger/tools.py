"""Model-facing project engineering ledger tool registration."""
from __future__ import annotations

from pydantic import ValidationError

from app.agent3.analysis.buildup import BuildupInput
from app.agent3.models import ToolResult, ToolSpec
from app.agent3.tools import Registry, ToolError

from .contracts import (
    ExternalCurveInput,
    LedgerBind,
    LedgerUpdate,
    ScreenInput,
    TradeoffInput,
)
from .contracts_physics import (
    AirfoilActionInput,
    DynamicsActionInput,
    LoadsWeightActionInput,
    PerformanceActionInput,
    SweepActionInput,
)
from .repo import SQLiteLedgerRepo
from .service import LedgerService

_EMPTY_SCHEMA = {"type": "object", "properties": {}, "required": [], "additionalProperties": False}
_ROLLBACK_SCHEMA = {
    "type": "object",
    "properties": {
        "version": {"type": "integer", "minimum": 0},
        "baseline_ref": {"type": "string", "minLength": 1, "maxLength": 100},
        "length_unit": {"type": ["string", "null"], "enum": ["m", "ft", None]},
        "decision_note": {"type": ["string", "null"], "maxLength": 400},
    },
    "required": ["baseline_ref"],
    "additionalProperties": False,
}
_COMPARE_NODES_SCHEMA = {
    "type": "object",
    "properties": {
        "candidate_a": {"type": "string", "minLength": 1, "maxLength": 100},
        "candidate_b": {"type": "string", "minLength": 1, "maxLength": 100},
    },
    "required": ["candidate_a", "candidate_b"],
    "additionalProperties": False,
}


def register(registry: Registry, runtime, project_id: str) -> None:
    service = LedgerService(SQLiteLedgerRepo(runtime.state.database), runtime.state, runtime=runtime)

    def wrap(action: str, handler):
        def call(args):
            try:
                data = handler(args)
            except (ValueError, ValidationError) as error:
                raise ToolError(str(error), code="LEDGER_ERROR") from error
            return ToolResult(call_id="", ok=True, summary=f"Project engineering ledger ({action})", data=data)
        return call

    entries = [
        ("get", _EMPTY_SCHEMA, "read", lambda args: service.read(project_id), None),
        ("update", LedgerUpdate.model_json_schema(), "artifact", lambda args: service.update(project_id, args), LedgerUpdate.model_validate),
        ("buildup", BuildupInput.model_json_schema(), "artifact", lambda args: service.buildup(project_id, args), BuildupInput.model_validate),
        ("screen", ScreenInput.model_json_schema(), "artifact", lambda args: service.screen(project_id, args), ScreenInput.model_validate),
        ("tradeoff", TradeoffInput.model_json_schema(), "artifact", lambda args: service.tradeoff(project_id, args), TradeoffInput.model_validate),
        ("airfoil", AirfoilActionInput.model_json_schema(), "artifact", lambda args: service.airfoil(project_id, args), AirfoilActionInput.model_validate),
        ("loads_weight", LoadsWeightActionInput.model_json_schema(), "artifact", lambda args: service.loads_weight(project_id, args), LoadsWeightActionInput.model_validate),
        ("dynamics", DynamicsActionInput.model_json_schema(), "artifact", lambda args: service.dynamics(project_id, args), DynamicsActionInput.model_validate),
        ("performance", PerformanceActionInput.model_json_schema(), "artifact", lambda args: service.performance(project_id, args), PerformanceActionInput.model_validate),
        ("sweep", SweepActionInput.model_json_schema(), "artifact", lambda args: service.sweep(project_id, {"version": args["version"], **(args.get("sweep") or {})}), SweepActionInput.model_validate),
        ("bind", LedgerBind.model_json_schema(), "artifact", lambda args: service.bind(project_id, args), LedgerBind.model_validate),
        ("import_csv", ExternalCurveInput.model_json_schema(), "artifact", lambda args: service.import_csv(project_id, args), ExternalCurveInput.model_validate),
        ("rollback", _ROLLBACK_SCHEMA, "artifact", lambda args: service.rollback(project_id, {**args, "candidate_ref": args.get("candidate_ref") or args.get("baseline_ref")}), None),
        ("compare_nodes", _COMPARE_NODES_SCHEMA, "read", lambda args: service.compare_nodes(project_id, args["candidate_a"], args["candidate_b"]), None),
    ]
    for action, schema, effect, handler, validator in entries:
        registry.register(
            ToolSpec(
                name=f"ledger_{action}",
                family="ledger",
                description=f"Project engineering ledger ({action}).",
                parameters=schema,
                effect=effect,
                approval="auto",
            ),
            wrap(action, handler),
            validator=validator,
        )
