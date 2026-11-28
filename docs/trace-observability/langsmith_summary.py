"""Summarize LangSmith traces without copying prompt or tool payload bodies.

The key is read from the gitignored agent/.env; nothing is written by this script.
Run it after an isolated audit: python3 docs/trace-observability/langsmith_summary.py
"""
from __future__ import annotations

import json
import os
import warnings
from collections import Counter, defaultdict
from pathlib import Path

from langsmith import Client

warnings.filterwarnings("ignore", category=DeprecationWarning)


def env_file(path: Path) -> dict[str, str]:
    values: dict[str, str] = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        if line and not line.lstrip().startswith("#") and "=" in line:
            key, value = line.split("=", 1)
            values[key.strip()] = value.strip()
    return values


def main() -> None:
    env = env_file(Path("agent/.env"))
    client = Client(api_key=env["LANGSMITH_API_KEY"], api_url=env.get("LANGSMITH_ENDPOINT"))
    project = os.environ.get("LANGSMITH_PROJECT", "webvsp-agent3-complex-audit")
    traces: dict[str, list] = defaultdict(list)
    for run in client.list_runs(project_name=project, limit=100):
        if run.trace_id:
            traces[str(run.trace_id)].append(run)
    summary = []
    for trace_id, runs in traces.items():
        roots = [run for run in runs if run.parent_run_id is None]
        root = roots[0] if roots else runs[0]
        kinds = Counter(run.run_type for run in runs)
        tools = sorted({run.name for run in runs if run.run_type == "tool"})
        errors = [run.name for run in runs if run.error]
        metadata = root.extra.get("metadata", {}) if isinstance(root.extra, dict) else {}
        summary.append({
            "trace_id": trace_id,
            "root": root.name,
            "started": root.start_time.isoformat() if root.start_time else None,
            "thread_id": metadata.get("thread_id") or metadata.get("configurable", {}).get("thread_id"),
            "runs": len(runs),
            "kinds": dict(kinds),
            "llm_calls": kinds.get("llm", 0),
            "tool_calls": kinds.get("tool", 0),
            "tools": tools,
            "errors": errors[:8],
            "total_tokens": sum((run.total_tokens or 0) for run in runs if run.run_type == "llm"),
        })
    summary.sort(key=lambda item: item["started"] or "")
    print(json.dumps({"project": project, "traces": summary}, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
