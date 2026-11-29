---
name: evidence-validation
description: Use when an engineering answer or decision must be checked against source, configuration, units, completeness, quality, or readback evidence.
version: 1.0.0
allowed-tools: []
---

# Evidence validation

Validate the evidence relevant to the current claim. A tool response, saved file, or
successful operation is not by itself proof that the requested conclusion is correct.

1. For each material claim, locate its source: direct observation, tool output, supplied
   input, or calculation. Do not mix these categories.
2. Check that the evidence applies to the right project, model or revision, case, metric,
   and time scope. Confirm units and reference quantities before comparing values.
3. Inspect completeness and quality indicators, warnings, failed cases, residuals, and
   missing fields. Use the weakest applicable condition to qualify the claim.
4. For a calculation, identify the relationship and verify the required inputs are valid
   and dimensionally compatible. Use a second independent check when practical and
   proportionate.
5. For a change, compare with the pre-change state and obtain a fresh readback after the
   operation. If no readback exists, report that verification is incomplete.
6. If evidence conflicts, preserve the conflict and describe what would resolve it; do
   not choose whichever value better supports a preferred answer.
7. State a conclusion only at the level supported. Mark assumptions and inferences, avoid
   unsupported causal explanations, and name the smallest next check for unresolved risk.

Present the result with its evidence source, relevant conditions, limitations, and
verification status so another reviewer can reproduce the reasoning.
