# Agent3 browser bridge baseline

Run this against a disposable local Vite server with the existing WebVSP WASM assets. No backend or model provider is needed for this benchmark: Playwright stands in for the WebSocket peer, but the page dispatcher and OpenVSP WASM are real.

```sh
# In web/frontend, start Vite on a free loopback port (not a deployed service):
node node_modules/vite/bin/vite.js --host 127.0.0.1 --port 5197 --strictPort
# From the repository root, in another shell:
WEBVSP_TEST_CHROMIUM=/path/to/chromium node web/frontend/scripts/agent-bridge-benchmark.mjs \
  --page http://127.0.0.1:5197/ --iterations 20 --station --json
```

The benchmark separates page startup, fixture staging/open (including the normal view refresh), the first request per operation, and warm requests. It checks native parameter values, station ownership and model identity on every applicable response, and verifies wrong-project and stale-model rejection. `--help` lists fixture and scope overrides. The warm measurements below use the checked-in `wing.vsp3` (74,182 bytes) on Chromium 159 / OpenVSP 3.55.0, one request in flight, 20 samples per operation after two discarded warm-up iterations. These numbers are a comparison point, not a latency SLA.

| Browser RPC | Caller median / P95 | Median browser queue | Median browser execution | Native jobs | Median native wait |
|---|---:|---:|---:|---:|---:|
| `model_inspect` | 69.5 / 91.8 ms | 0.020 ms | 33.7 ms | 1 | 33.6 ms |
| `geometry_inspect` (five wing totals + sections) | 3,113 / 3,156 ms | 0.025 ms | 3,078 ms | 46 | 3,074 ms |
| `geometry_inspect` (outer station by ID; Sweep and Sweep_Location) | 2,354 / 2,440 ms | 0.025 ms | 2,320 ms | 35 | 2,318 ms |

The fixture returned TotalArea=78, TotalSpan=40, TotalChord=2.2 and outer station Sweep=15°, Sweep_Location=0. `native_wait_ms` is a **sum of per-job submit-to-result elapsed times**, including engine queue and page result polling. It is not C++ CPU time and can exceed wall time if jobs overlap. `native_jobs` counts submission attempts on the instrumented model/geometry inspection path only; other routes omit both native fields rather than claiming zero work. The fake peer measures serialized UTF-8 request and response bytes and caller wall time, not TCP bytes or backend/model latency.

With the optional Agent3 audit enabled, the same browser timing fields arrive on `browser_finished` together with backend round-trip `duration_ms` and UTF-8 request/response bytes. These measurements are outside the tool receipt, and the audit stores only bounded numeric timing/counter fields, not request arguments or result bodies. For the real Agent run `run_ba7deaa9e8e94613`, the three named wing totals were read with no misses and no mutation. Its `geometry_inspect` used two browser RPCs: the model guard (one native job, 127.5 ms backend time) and the geometry read (46 native jobs, 2,700.6 ms backend time, 0.04 ms page queue, 2,606.65 ms aggregate native wait). This supports prioritizing a native read batch rather than increasing the timeout on this fixture. It does not establish the cause of large-model load timeouts.

## Request lifecycle verification

The backend now uses one monotonic budget for sending and waiting. It refuses pre-cancelled requests, sends best-effort cancellation on the original socket after dispatch, and ignores late replies. The page checks its queue before starting a handler; cancellation or expiry there is a definite `no_change`. Beyond that point the bridge cannot interrupt or roll back a native write. A lost write receipt remains unknown; reconnect does not redirect an effectful request to a guessed replacement tab. Browser expiration uses a wall-clock deadline converted to a local monotonic deadline on receipt; the backend's own timeout does not depend on the page clock. Older pages can ignore the new fields, so sending a cancel never constitutes proof of no change.

The benchmark's `--verify-lifecycle` mode queues one expired and one cancelled text write behind a real WASM geometry read in the disposable browser. It checks `HOST_TIMEOUT` / `CANCELLED`, no handler execution, and zero resulting workspace files. Backend and frontend unit tests separately cover timeout after dispatch, a blocked socket send, reconnect, late replies, and the saved-file uncertainty guard.

Real Agent run `run_dbded8dd3cbd4ada` exercised the successful write path: isolated outer-panel Sweep 15° → 18°, live station still 15°, explicit save 103,901 bytes with `effect_state=committed`, `durability_status=verified`, and matching requested/persisted SHA-256. The saved file was in the disposable test browser, not the deployed workspace.

## V1 batched geometry read

With a rebuilt WASM engine and current frontend, add `--batched` to the benchmark command above. It fails unless the versioned route succeeds and each warm geometry sample uses exactly one native task. It checks model identity, duplicate station names, exact-name misses, coordinate and ID lookup, wrong-surface/bad-coordinate rejection, rejection of another station’s parameter ID, and dimensions independent of parameter name filters.

Re-run on the same 74,182-byte wing fixture (20 warm samples per operation, Chromium 159 / OpenVSP 3.55.0):

| Browser operation | Legacy median / P95 | Batched median / P95 | Native tasks per browser operation |
|---|---:|---:|---:|
| Wing totals + topology | 3,102 / 3,205 ms | 68.9 / 72.5 ms | 46 → 1 |
| Outer station by ID: Sweep and Sweep_Location | 2,374 / 2,490 ms | 70.2 / 76.0 ms | 35 → 1 |

These measurements are browser RPCs, not whole Agent turns. In real Agent run `run_a501feb2bad14283`, the 12 `geometry_inspect` calls each produced exactly one audited browser RPC with `native_jobs=1`. `model_inspect` was a separate discovery step. Readback confirmed wing totals 78/40/2.2, three station sweeps 0°/5°/15°, outer sweep location 0, and a deliberately absent parameter. On the two-geometry fixture `TestChordAdjust.vsp3`, all 10 warm geometry samples also used one task. The previous WASM was verified separately (run `run_05fa4e6585c54488`): its explicit unsupported-operation reply triggers the legacy route. A stale reference, native error, or malformed receipt does not trigger fallback.

The native read does not update the live model or pump GUI events. Its result is a live sample, not a frozen snapshot. It caps returned parameters, dimensions and topology, marks partial results explicitly, and does not infer absence after an incomplete scan. No changes were deployed to the running service.
