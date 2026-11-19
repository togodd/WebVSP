# Agent backend

The aircraft preliminary-design agent: a Python service that runs the design
workflow, keeps every design revision and artifact, and executes long jobs
(OpenVSP, VSPAERO, optimization, reporting) outside the browser.

This is Phase 0 of the plan: the state model, artifact store, durable task
runner, the minimal LangGraph workflow and its HTTP API. OpenVSP and VSPAERO
adapters arrive in later phases.

## Run

```bash
python3 -m venv ../.venv
../.venv/bin/python -m pip install -e '.[dev]'
../.venv/bin/python -m uvicorn app.api.main:app --reload --port 8765
```

## Test

```bash
../.venv/bin/python -m pytest
```

Data lives under `WEBVSP_AGENT_HOME` (default `agent/.data`): `agent.db` for the
domain state, `artifacts/` for the files it points at.
