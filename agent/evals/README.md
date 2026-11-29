# Agent evaluation tools

`complex-cases.json` contains the maintained engineering cases. The evidence, preflight and
judge modules use only Node built-ins; their contract tests run as part of `npm test` in
`web/frontend`. They evaluate evidence and provider readiness; a successful turn alone does
not prove geometry correctness or durable file writes.

Maintained browser drivers live in [scripts/e2e](../../web/frontend/scripts/e2e/).
Run them in disposable browser contexts and temporary Agent homes. Never point test jobs at
production databases. Historical audit snapshots are indexed in
[the history note](../../docs/trace-observability/README.md).
