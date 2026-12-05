"""Interactive decision tool; project design state lives in design_ledger."""
from __future__ import annotations

from typing import Any

from app.agent3.models import ToolSpec
from app.agent3.task_state import QuestionArgs
from app.agent3.tools import Registry, ToolError


def register_task_tools(registry: Registry, runtime: Any, project_id: str) -> None:
    del runtime, project_id

    def ask(args):
        QuestionArgs.model_validate(args)
        raise ToolError(
            "ask_user must be intercepted by LangChain human-in-the-loop middleware.",
            code="ASK_USER_INTERRUPT_REQUIRED",
        )

    registry.register(
        ToolSpec(
            name="ask_user",
            description="Pause for a decision with 2-3 choices (label <=80, description <=240); required=false allows skip.",
            family="task",
            effect="read",
            approval="auto",
            parameters=QuestionArgs.model_json_schema(),
        ),
        ask,
        validator=QuestionArgs.model_validate,
    )
