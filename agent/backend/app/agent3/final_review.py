"""An output-only, single model attempt for deterministic final-draft repair."""
from __future__ import annotations

import os
from langchain.agents.middleware import AgentMiddleware


class FinalRepairRejected(RuntimeError):
    pass


class FinalReviewMiddleware(AgentMiddleware):
    def __init__(self, owner):
        self.owner = owner

    def wrap_model_call(self, request, handler):
        repair = getattr(self.owner, '_final_repair_active', False)
        if repair:
            if getattr(self.owner, '_final_repair_calls', 0):
                raise FinalRepairRejected('Only one output repair attempt is permitted.')
            self.owner._final_repair_calls = 1
            request = request.override(tools=[], tool_choice=None)
        phase = 'delivery' if repair else getattr(self.owner, '_engineering_phase', 'design')
        effort = os.environ.get('WEBVSP_AGENT_REASONING_'+phase.upper())
        if effort:
            if effort not in {'none', 'minimal', 'low', 'medium', 'high', 'xhigh'}:
                raise ValueError('Invalid phase reasoning effort')
            request = request.override(model_settings={**request.model_settings, 'reasoning_effort':effort})
        response = handler(request)
        if repair and any(getattr(message, 'tool_calls', None) for message in response.result or []):
            raise FinalRepairRejected('Output repair attempted a tool call; no action was dispatched.')
        return response

    def wrap_tool_call(self, request, handler):
        if getattr(self.owner, '_final_repair_active', False):
            raise FinalRepairRejected('Tools are disabled during output repair.')
        return handler(request)
