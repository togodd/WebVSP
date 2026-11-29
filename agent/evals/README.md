# Agent evaluation tools

`complex-cases.json` contains the maintained engineering cases. The evidence, preflight and
judge modules use only Node built-ins; their contract tests run as part of `npm test` in
`web/frontend`. They evaluate evidence and provider readiness; a successful turn alone does
not prove geometry correctness or durable file writes.

Maintained browser drivers live in [scripts/e2e](../../web/frontend/scripts/e2e/).
Run them in disposable browser contexts and temporary Agent homes. Never point test jobs at
production databases. Historical audit snapshots are indexed in
[the history note](../../docs/trace-observability/README.md).

## Conceptual-design optimization matrix

`conceptual-cases.json` defines C1–C8 and retains the existing A/B prompts as C6/C7.
`run_optimization.py` freezes the selected backend and skills before starting a temporary
backend. It publishes the dataset and a separate experiment in LangSmith, runs the actual
configured model through Chromium, and records local receipts plus independent assessments.
The script clears inherited proxy variables only in its evaluation process. It never changes
production provider settings or data. Only requested candidate-save paths are approved.

Start the compiled frontend preview on disposable port 5194, then run with the backend venv:

```sh
npm --prefix web/frontend run preview -- --host 127.0.0.1 --port 5194 --strictPort
agent/backend/.venv/bin/python agent/evals/run_optimization.py --variant v2 --output /tmp/webvsp-eval-new
agent/backend/.venv/bin/python agent/evals/verify_langsmith_trace.py /tmp/webvsp-eval-new
```

Set `WEBVSP_TEST_CHROMIUM` if Chromium is installed elsewhere. `--source` accepts a frozen
source tree containing `agent/backend/app` and `agent/skills`; `.eval-revision` identifies its
commit. `--port` defaults to 8766. Production ports 8090/8765 are refused. `--cases C1,C2`
selects a bounded subset; the default is all eight, once each, with an eight-minute turn
budget. A case that needs clarification is recorded as `waiting_question`; approval and
question handling remain product behavior. A successful native reopen alone does not prove
geometry requirements or aerodynamic results: independent dimension, lineage, convergence,
reference and fixture checks are separate. Missing checks fail explicitly.

`optimization_metrics.py` uses independent ISA/formula calculations and native file readbacks.
The supplied model is not its own independent judge; unconfigured judge/manual grading is
reported as pending. Single samples and overlapping experiment traffic do not establish a
statistically significant latency gain. Raw prompts/traces/files belong in the temporary
output, while reviewed, bounded reports belong in `docs/agent-optimization/`.

The native CompGeom/MassProps integration has a separate analytical sphere oracle:

```sh
WEBVSP_TEST_PAGE=http://127.0.0.1:5195 WEBVSP_TEST_CHROMIUM=/path/to/chrome \
  node web/frontend/scripts/e2e/comp-mass-browser-check.mjs
```

This check uses a Vite dev server on the disposable port and real WASM Workers; it does not
attach to or mutate a production Agent home.
