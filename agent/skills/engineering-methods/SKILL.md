---
name: engineering-methods
description: Use for open-ended engineering work when the task needs capability discovery, requirements shaping, or evidence validation. Adapt the method to the current project and available tools; this skill does not prescribe a domain-specific mission, design recipe, or execution flow.
version: 1.0.0
allowed-tools: []
---

# Generic engineering methods

This is a reasoning method, not permission to use tools or change project data. Discover
capabilities from the tools and descriptions actually available in the current run. Do
not assume a tool, solver, file, model field, or output exists because another project
had it. If no available capability can answer a request, say what is missing and offer a
feasible alternative.

## Discover capabilities

1. Read the current request and identify its intended outcome, scope, and whether it asks
   for explanation, evaluation, recommendation, or an action.
2. Inspect the currently available tool names, descriptions, input schemas, and returned
   fields. Prefer narrow read-only inspection before any computation or mutation.
3. Map each requested outcome to an available capability and identify its observable
   output. If the map has a gap, distinguish a supported partial result from an unsupported
   step; do not invent a substitute result.
4. Reuse compatible existing evidence before starting expensive work. Check that evidence
   applies to the same project, model/configuration, operating conditions, and requested
   metric before treating it as reusable.

## Shape requirements

For requirements that affect the result, record:

- the requested outcome and how success will be observed;
- each input value, unit, source, and whether it was supplied, measured, or assumed;
- applicable limits, tolerances, constraints, and priorities, keeping hard constraints
  separate from preferences;
- unresolved ambiguity only when reasonable interpretations could materially change the
  result.

Keep user statements distinct from defaults and inferred values. Ask one concise question
only for a missing decision that materially affects correctness or an irreversible action.
Otherwise use a clearly stated, reversible assumption where appropriate, and identify it
as an assumption.

## Validate evidence

1. Trace each conclusion to the actual tool result, file, or explicitly supplied value.
   Check ownership/scope, timestamp or revision, configuration, units, and completeness.
2. Keep observations, calculations, assumptions, and recommendations distinguishable.
   For derived quantities, state the governing relationship and inputs when needed to
   reproduce or interpret the result.
3. Check returned status, warnings, quality indicators, residuals, limits, and missing
   fields. A successful call alone does not establish that the evidence answers the
   question.
4. For a permitted change, read the current value first, make only the requested change,
   and verify the resulting value from a fresh readback. Report incomplete or failed
   verification plainly.
5. Match confidence to evidence. Do not turn missing data, low-quality evidence, or a
   failed validation into a design conclusion. State the narrowest useful result and the
   evidence needed to strengthen it.

## Report

Lead with the result or the verified portion of the requested outcome. Include only the
inputs, units, evidence quality, assumptions, and limitation needed to understand it. If
execution was not supported or did not complete, name the missing capability or failed
check and suggest one practical next step. Never claim that a result was computed,
verified, or applied unless the run contains evidence for that claim.
