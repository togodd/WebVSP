# Agent evaluation tools

For the current 12-case matrix use `v2-benchmark-cases.json` and the serial wrapper:

```sh
WEBVSP_EVAL_FRONTEND=http://127.0.0.1:5197 \
  agent/backend/.venv/bin/python agent/evals/run_v2_benchmark.py --output /tmp/webvsp-v2-new
```

The wrapper freezes backend and skill sources once for the whole matrix, then creates a
fresh home and Chromium per experiment. C1/C5/C12 repeat three times (18 experiments in
total). Each manifest records the backend/skills content digest as well as Git revision;
the shared frontend must remain unchanged while the matrix runs. Remote reconciliation
errors are recorded without skipping later cases. `driver_exit=0` means the driver finished,
not that engineering requirements passed. The independent judge remains null.

The production Agent uses `temperature=0.0` and defaults to `reasoning_effort=low`.
Use `--reasoning-effort none` for an explicit same-model no-reasoning experiment;
omitting the flag preserves the configured/provider default. Each case records requested
global/phase effort. Actual provider usage, including reasoning tokens, remains the
measurement: a requested setting alone does not prove the provider honored it.

The current manifest separates engineering checks from efficiency acceptance: C1/C2/C8
allow 4 model calls and less than 30 seconds; C5/C6 allow 12 and less than 150 seconds;
C7 has two dependent turns with three saved revisions and allows 16 model calls; C9 allows
18 model calls and 300 local-tool seconds for its full-aircraft construction and stability
solve; the other cases allow 16
model calls. The harness timeout is a collection
limit, not a relaxed performance target. Report `acceptance`, Python failure rate and schema
lookups alongside the engineering result. Cached remote spans can be reconciled again
without replaying a model or native operation. Missing LangSmith aggregate counters fall
back to recorded callback usage; conflicting nonzero usage sources remain failures.

`acceptance` is the hard gate for deterministic engineering checks, model-call budget,
Python failure rate below 15%, per-tool reliability, zero high-frequency schema lookups,
bounded local tool time and no truncation-induced re-solves. It reports every tool's
call/success/failure rate and flags tools at or above 25% failure after at least three calls.
`provider_observability` separately reports `llm_wait_s`, `local_tool_s`, wall time and
orchestration overhead with `acceptance_metric: false`; upstream delay never changes the
engineering result. `sla` remains a compatibility alias.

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
agent/backend/.venv/bin/python agent/evals/enrich_evidence.py /tmp/webvsp-eval-new
agent/backend/.venv/bin/python agent/evals/verify_langsmith_trace.py /tmp/webvsp-eval-new
agent/backend/.venv/bin/python agent/evals/publish_assessments.py /tmp/webvsp-eval-new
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
output, while reviewed, bounded reports belong in `docs/agent-optimization/`. Archive raw
evaluation outputs and their frozen homes outside the checkout before removing `/tmp`.
The user has explicitly left the independent judge unconfigured: `judge_score` stays null.
Native numeric/dimension checks do not validate every engineering sentence. A fixture
failure is unscored rather than published as a pass. Trace queries checkpoint per case;
`--cases C1,C3` bounds remote queries, and a quota/query failure leaves reconciliation
unavailable. Existing complete results are preserved.

The browser driver checks authoritative thread state for approval interrupts, since a run
may remain running while the thread waits for approval. Each case starts fresh Chromium.
Original results from the earlier driver must retain their fixture/approval limitations.
Experiments with an approval-recovery sidecar record each intervention separately and cannot
be used for unqualified latency comparisons.

After recording any resource/driver interruptions, rerun enrichment before publishing.
`summarize_optimization.py --output /tmp/report.json /tmp/webvsp-eval-new` builds a bounded
index; it never aggregates incompatible runs into a headline success rate. Published
feedback separates deterministic checks, observed tool receipt rate and reconciled traces;
`independent_engineering_judge` remains unscored by user decision.

Measure the actual LangChain tool-schema JSON offline (temporary databases only):

```sh
agent/backend/.venv/bin/python agent/evals/measure_tool_schemas.py --output /tmp/schema.json
```

The native CompGeom/MassProps integration has a separate analytical sphere oracle:

```sh
WEBVSP_TEST_PAGE=http://127.0.0.1:5195 WEBVSP_TEST_CHROMIUM=/path/to/chrome \
  node web/frontend/scripts/e2e/comp-mass-browser-check.mjs
```

This check uses a Vite dev server on the disposable port and real WASM Workers; it does not
attach to or mutate a production Agent home.
