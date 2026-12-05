"""Model-facing project engineering ledger tool registration."""
from __future__ import annotations

from pydantic import ValidationError

from app.agent3.analysis.buildup import BuildupInput
from app.agent3.models import ToolResult, ToolSpec
from app.agent3.tools import Registry, ToolError
from .contracts import ExternalCurveInput, LedgerBind, LedgerUpdate, ScreenInput, TradeoffInput
from .contracts_physics import AirfoilActionInput, DynamicsActionInput, LoadsWeightActionInput
from .repo import SQLiteLedgerRepo
from .service import LedgerService

_EMPTY_SCHEMA = {"type": "object", "properties": {}, "required": [], "additionalProperties": False}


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
        ("get", _EMPTY_SCHEMA, "read", lambda args: service.read(project_id)),
        ("update", LedgerUpdate.model_json_schema(), "artifact", lambda args: service.update(project_id, args)),
        ("buildup", BuildupInput.model_json_schema(), "artifact", lambda args: service.buildup(project_id, args)),
        ("screen", ScreenInput.model_json_schema(), "artifact", lambda args: service.screen(project_id, args)),
        ("tradeoff", TradeoffInput.model_json_schema(), "artifact", lambda args: service.tradeoff(project_id, args)),
        ("airfoil", AirfoilActionInput.model_json_schema(), "artifact", lambda args: service.airfoil(project_id, args)),
        ("loads_weight", LoadsWeightActionInput.model_json_schema(), "artifact", lambda args: service.loads_weight(project_id, args)),
        ("dynamics", DynamicsActionInput.model_json_schema(), "artifact", lambda args: service.dynamics(project_id, args)),
        ("bind", LedgerBind.model_json_schema(), "artifact", lambda args: service.bind(project_id, args)),
        ("import_csv", ExternalCurveInput.model_json_schema(), "artifact", lambda args: service.import_csv(project_id, args)),
        ("report", _EMPTY_SCHEMA, "read", lambda args: service.report(project_id)),
    ]
    for action, schema, effect, handler in entries:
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
        )
