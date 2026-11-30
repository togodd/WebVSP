"""Explicit provider/model capabilities; unknown models remain text-only."""
from __future__ import annotations
import json
import os


def capabilities(model: str, base_url: str = '') -> dict[str, bool]:
    try:
        catalog = json.loads(os.getenv('WEBVSP_AGENT_MODEL_CAPABILITIES', '{}'))
        entry = catalog.get(base_url.rstrip('/') + '|' + model, catalog.get(model, {}))
        vision = isinstance(entry, dict) and entry.get('vision') is True
    except (ValueError, AttributeError, TypeError):
        vision = False
    override = os.getenv('WEBVSP_AGENT_VISION')
    if override in {'0', '1'}:
        vision = override == '1'
    return {'vision': vision}
