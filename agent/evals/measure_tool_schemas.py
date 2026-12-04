"""Measure actual OpenAI-bound schemas without deployment data or network calls.

Run from agent/backend: uv run python ../evals/measure_tool_schemas.py OUTPUT
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[2]
MAX_SCHEMA_BYTES = 40_000
MAX_TOOLS = 18
sys.path.insert(0, str(ROOT/'agent/backend'))

from langchain_core.utils.function_calling import convert_to_openai_tool

from app.agent3.langchain_engine import _tool_from_spec
from app.agent3.model_tools import ACTIONS, model_specs, provider_tool_schema
from app.agent3.store import AgentStore
from app.agent3.tools_impl import build_registry
from app.store.sqlite_store import Database


def measure():
    with tempfile.TemporaryDirectory(prefix='webvsp-schema-') as home:
        root = Path(home)
        database = Database(root/'data.db')
        database.init()
        def unavailable(*args, **kwargs):
            raise AssertionError('Schema measurement cannot dispatch native work')
        owner = SimpleNamespace(state=SimpleNamespace(database=database), store=AgentStore(root/'agent.db'),
                                _browser_binding=True, _browser_session='measurement', browser_call=unavailable)
        registry = build_registry(owner, 'measurement')
        specs = model_specs(registry)
        definitions = [convert_to_openai_tool(provider_tool_schema(_tool_from_spec(spec, registry, 'measurement'))) for spec in specs]
        def encode(value):
            return json.dumps(value, ensure_ascii=False, separators=(',', ':')).encode('utf-8')

        encoded = encode(definitions)
        missing = [(tool, action, target) for tool, actions in ACTIONS.items() for action, target in actions.items()
                   if target != '__schema__' and registry.get(target) is None]
        report = {'count': len(definitions), 'bytes': len(encoded), 'sha256': hashlib.sha256(encoded).hexdigest(),
                  'encoding': 'UTF-8 compact JSON, same separators as the HTTP request',
                  'default_separators_bytes': len(json.dumps(definitions, ensure_ascii=False).encode('utf-8')),
                  'tools': [{'name': spec.name, 'bytes': len(encode(definition))}
                            for spec, definition in zip(specs, definitions)], 'unavailable_actions': missing}
        assert report['count'] <= MAX_TOOLS and not missing, report
        assert report['bytes'] <= MAX_SCHEMA_BYTES, report
        return report


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('path', nargs='?', type=Path)
    parser.add_argument('--output', type=Path)
    args = parser.parse_args()
    output = args.output or args.path
    if output is None:
        parser.error('Provide --output PATH')
    report = measure()
    output.write_text(json.dumps(report, indent=2)+'\n')
    print(json.dumps(report))
