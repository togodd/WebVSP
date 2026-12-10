"""Observational telemetry script for the v5 atomic LLM tool schemas (no hard gate).

Run from agent/backend: uv run python ../evals/measure_tool_schemas.py --output /tmp/webvsp-tool-schemas.json
"""
from __future__ import annotations

import argparse
import json
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1] / "backend"
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.agent3.toolset_v5 import build_v5_registry, openai_tool_schemas  # noqa: E402
from app.bootstrap import AppState  # noqa: E402
from app.config import Settings  # noqa: E402


def measure() -> dict:
    with tempfile.TemporaryDirectory() as td:
        state = AppState(Settings(home=Path(td)))
        try:
            runtime = SimpleNamespace(state=state, store=state.a3store, has_live_browser=lambda: False, browser_call=None)
            registry = build_v5_registry(runtime, "proj_measure")
            schemas = openai_tool_schemas(registry)
            compact = json.dumps(schemas, ensure_ascii=False, separators=(",", ":"))
            return {
                "tool_count": len(schemas),
                "tool_names": [s["function"]["name"] for s in schemas],
                "compact_bytes": len(compact.encode("utf-8")),
                "per_tool_bytes": {
                    s["function"]["name"]: len(json.dumps(s, ensure_ascii=False, separators=(",", ":")).encode("utf-8"))
                    for s in schemas
                },
            }
        finally:
            state.close()


def main() -> int:
    parser = argparse.ArgumentParser(description="Measure v5 atomic LLM tool schemas.")
    parser.add_argument("--output", type=Path, default=None, help="Optional JSON output path.")
    args = parser.parse_args()
    report = measure()
    text = json.dumps(report, indent=2, ensure_ascii=False)
    print(text)
    if args.output is not None:
        args.output.write_text(text + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
