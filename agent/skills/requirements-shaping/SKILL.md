---
name: requirements-shaping
description: Use when an engineering request needs its success criteria, inputs, constraints, assumptions, or unresolved decisions made explicit before evaluation or action.
version: 1.0.0
allowed-tools: []
---

# Requirements shaping

Shape requirements to fit the current request; do not force an unrelated template or
invent project-specific limits. A requirement is useful when its fulfilment can be
observed and checked.

1. State the intended outcome and an observable acceptance check for each requested
   deliverable or decision.
2. For relevant inputs, keep the value, unit, source, and status distinct: user-provided,
   measured, derived, or assumed. Preserve uncertainty instead of silently filling gaps.
3. Separate hard constraints, safety or policy boundaries, tolerances, and preferences.
   Identify which constraints are binding and which tradeoffs may be explored.
4. Check whether missing information changes the answer or action materially. Ask a
   concise question only when it does; otherwise choose a clearly disclosed, reversible
   assumption where a useful partial result is possible.
5. Confirm the scope of any requested action: target, permitted extent, and what must be
   read back or reviewed afterward. Never infer approval from a technical requirement.
6. Revisit the acceptance checks when new evidence narrows the task. Report unmet checks
   rather than redefining success after the fact.

Return a compact set of outcomes, inputs, constraints, assumptions, and checks that can
be traced to the request and available evidence.
