# Agent backend

The aircraft preliminary-design agent: a Python service that runs the design
workflow, keeps every design revision and artifact, and coordinates long jobs.

OpenVSP/VSPAERO operations never start a second native runtime: they are sent to
the WebVSP page over its API bridge. If the page closes, host-bound work pauses;
pure-Python work can continue.

Implemented baseline: state model, artifact store, durable task runner, LangGraph
workflow, requirements analysis, concept sizing, page bridge, and geometry build.

## Run

```bash
python3 -m venv ../.venv
../.venv/bin/python -m pip install -e '.[dev]'
../.venv/bin/python -m uvicorn app.api.entry:app --reload --port 8765
```

## Test

```bash
../.venv/bin/python -m pytest
```

Data lives under `WEBVSP_AGENT_HOME` (default `agent/.data`): `agent.db` for the
domain state, `artifacts/` for the files it points at.
