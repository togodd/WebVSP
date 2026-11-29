# Architecture decisions

## ADR-001 — Evidence before removal (accepted)

**Context:** WebVSP includes upstream desktop sources, a browser port, public and compatibility interfaces, historical evidence, and executable fixtures. File age and zero static imports are not enough to prove obsolescence.

**Alternatives:** A bulk dead-code sweep lowers line count quickly but risks losing dynamic consumers and external contracts. Keeping parallel paths indefinitely avoids immediate migration risk but increases ongoing cost. The chosen approach is a bounded migration with a retirement condition: identify the authority and actual consumers, characterize effects and failure behavior, migrate all supported callers, delete replaced code, then enforce the resulting contract. Keep test-only prototypes out of the product map; decide their retirement with explicit coverage evidence.

**Consequences:** No DB schema/version churn, upstream purge, public-route removal, or deployment in a cleanup batch without separate authorization or conclusive contract evidence. Do not unify semantically different actions such as permanent human deletion and reversible Agent cleanup, live model and candidate state, or transport cancellation and proved no effect.

## ADR-002 — Local and CI share frontend verification entry points (accepted)

Vitest should discover application tests under `src`; Node owns native `node:test` suites under `agent/evals`. Bare Vitest incorrectly reported three Node suites as failures. Options were porting all suites to Vitest, adding a second bundler configuration, or making the already working execution split explicit. The last has the smallest migration surface and retains host-only Node tests. `npm test` invokes both runners and CI calls it; `npm run typecheck` is the developer/CI type-only surface. Production build continues to type-check as part of the build. A consumed trace-case manifest was added to CI trigger paths.

## ADR-003 — Work in the original repository (accepted; scope updated 2026-11-29)

For this governance effort, the user superseded the initial isolated worktree requirement and requested local commits per verified batch. Continue in the original checkout; this is not standing authorization to commit unrelated work. The current refactor authorization includes Docker deployment with a verified data backup; it does not authorize pushing. Changes remain reviewable in the shared checkout. This supersedes the earlier governance-only deployment restriction for this task.
