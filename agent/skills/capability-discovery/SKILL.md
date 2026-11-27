---
name: capability-discovery
description: Use when a task depends on finding which tools, models, data sources, or observable outputs are available in the current project and run.
version: 1.0.0
allowed-tools: []
---

# Capability discovery

Discover from the current run; do not assume an integration exists because it exists in a
separate environment or project. Tool use is governed by runtime policy and available
permissions, not by this method.

1. Translate the request into concrete outcomes: what must be known, decided, or changed?
2. Inspect the current tool catalog and schemas. Group capabilities by what they observe,
   calculate, validate, or modify; note required inputs, side effects, approval needs, and
   returned evidence.
3. Match each outcome to an observable capability. Prefer focused, read-only inspection
   before calculations or changes. Reuse compatible results when their scope and inputs
   match the request.
4. Identify gaps explicitly. Separate an unavailable capability from missing input and
   from an operation that is merely not yet run. Do not fabricate a value, pretend a tool
   exists, or substitute a different measurement without saying so.
5. If several routes are available, select the smallest safe route that yields the
   evidence needed. Explain material tradeoffs without turning exploration into an
   unrelated execution plan.

Report the capabilities actually available, the evidence they can return, and the
remaining gap or next step in terms the requester can act on.
