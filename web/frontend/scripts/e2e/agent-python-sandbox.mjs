/**
 * Verifies the dedicated-origin Python sandbox end to end.
 *
 * Development origins:
 *   npm run dev -- --host 127.0.0.1 --port 5197
 *   WEBVSP_STATIC_SANDBOX=1 npm run dev -- --host 127.0.0.1 --port 5198
 * Production sandbox origin:
 *   WEBVSP_EVAL_FRONTEND=http://127.0.0.1:5197 \
 *   WEBVSP_SANDBOX_ORIGIN=http://127.0.0.1:8091 \
 *   WEBVSP_EVIDENCE_PATH=/tmp/sandbox.json node scripts/e2e/agent-python-sandbox.mjs
 */
import assert from 'node:assert/strict'
import { writeFile } from 'node:fs/promises'
import { chromium } from 'playwright-core'

const origin = process.env.WEBVSP_EVAL_FRONTEND ?? 'http://127.0.0.1:5197'
assert.ok(['127.0.0.1', 'localhost'].includes(new URL(origin).hostname))
assert.ok(!['8090', '8765'].includes(new URL(origin).port), 'Use a disposable test origin')
const sandbox = process.env.WEBVSP_SANDBOX_ORIGIN ?? origin.replace(':5197', ':5198')
const browser = await chromium.launch({ executablePath: process.env.WEBVSP_TEST_CHROMIUM, args: ['--no-sandbox'] })
try {
  const context = await browser.newContext()
  const page = await context.newPage()
  page.on('requestfailed', r => console.error('REQUEST_FAILED', r.url(), r.failure()?.errorText))
  page.on('pageerror', e => console.error(e.message))
  await page.goto(`${origin}/sandbox.html`)
  const evidence = await page.evaluate(async ({ origin, sandboxOrigin }) => {
    const check = (condition, message) => { if (!condition) throw new Error(message) }
    await new Promise((resolve, reject) => {
      const request = indexedDB.open('webvsp-live-secret', 1)
      request.onupgradeneeded = () => request.result.createObjectStore('secret').put('must-not-be-readable', 'token')
      request.onsuccess = () => { request.result.close(); resolve() }
      request.onerror = reject
    })
    const { runSandboxPython } = await import('/src/agent/sandbox/client.ts')
    const api = await import('/src/agent/isolatedSweep.ts')
    const empty = { bytes: new Uint8Array(), name: 'test' }

    let sameOriginRejected = false
    try { await runSandboxPython(empty, 'print("must not run")', { origin }) }
    catch { sameOriginRejected = true }

    const start = performance.now()
    const result = await runSandboxPython(empty, `
import openvsp as vsp
import numpy as np
import js
w = vsp.AddGeom('WING')
ss = vsp.AddSubSurf(w, vsp.SS_CONTROL)
assert ss
surf = vsp.GetXSecSurf(w, 0)
vsp.ChangeXSecShape(surf, 0, vsp.XS_SIX_SERIES)
assert vsp.GetXSecShape(vsp.GetXSec(surf, 0)) == vsp.XS_SIX_SERIES
print('SUBSURF', ss, 'NUMPY', np.sum([1,2,3]))
# Real browser capability probes, rather than source-code filtering.
assert getattr(js, 'window', None) is None
assert getattr(js, 'document', None) is None
assert getattr(js, 'localStorage', None) is None
assert getattr(js, 'parent', None) is None
assert getattr(js, 'top', None) is None
print('WORKER_GLOBALS_ISOLATED')
try:
    await js.fetch('${origin}/api/projects')
    raise AssertionError('cross-origin API fetch escaped')
except Exception as e:
    assert 'escaped' not in str(e)
    print('API_FETCH_BLOCKED')
escape = await js.eval("(async () => { const w = new Worker(URL.createObjectURL(new Blob(['postMessage(42)'], {type:'text/javascript'}))); return await new Promise(resolve => { w.onmessage = () => { w.terminate(); resolve('escaped') }; w.onerror = () => { w.terminate(); resolve('blocked') }; setTimeout(() => { w.terminate(); resolve('timeout') }, 2000) }) })()")
assert escape == 'blocked', escape
print('NESTED_WORKER_BLOCKED')
names = [item.name for item in await js.indexedDB.databases()]
assert 'webvsp-live-secret' not in names
print('LIVE_STORAGE_ISOLATED')
vsp.Update()
len(vsp.FindGeoms())
`, { origin: sandboxOrigin, timeoutMs: 120_000 })
    const reopened = await api.inspectIsolatedDesign({ bytes: result.bytes, name: 'reopened' }, { offset: 0, limit: 20 })
    const blank = await api.captureBlankDesignBase()
    api.disposeIsolatedEngines()

    const controller = new AbortController()
    const pending = runSandboxPython(empty, 'while True:\n    pass\n', {
      origin: sandboxOrigin, signal: controller.signal, timeoutMs: 30_000,
    })
    await new Promise(resolve => setTimeout(resolve, 3000))
    check(document.querySelectorAll('iframe').length === 1, 'cancelled run did not mount an iframe')
    controller.abort()
    let abortName = ''
    try { await pending } catch (error) { abortName = error?.name ?? String(error) }
    check(abortName === 'AbortError', `expected AbortError, got ${abortName}`)
    check(document.querySelectorAll('iframe').length === 0, 'cancelled iframe was not removed')
    const recovered = await runSandboxPython(empty, 'print("RECOVERED")', {
      origin: sandboxOrigin, timeoutMs: 120_000,
    })
    check(recovered.python.stdout.includes('RECOVERED'), 'sandbox did not recover after cancellation')

    return {
      python: result.python, sha256: result.snapshotSha256, geometry_count: result.geometryCount,
      reopened_count: reopened.geometries?.length, blank_count: blank.geometry_count,
      same_origin_rejected: sameOriginRejected, cancelled: true, recovered: true,
      elapsed_ms: performance.now() - start,
    }
  }, { origin, sandboxOrigin: sandbox })
  assert.equal(evidence.geometry_count, 1)
  assert.equal(evidence.reopened_count, 1)
  assert.equal(evidence.blank_count, 0)
  assert.equal(evidence.same_origin_rejected, true)
  for (const marker of ['WORKER_GLOBALS_ISOLATED', 'API_FETCH_BLOCKED', 'NESTED_WORKER_BLOCKED', 'LIVE_STORAGE_ISOLATED']) {
    assert.ok(evidence.python.stdout.includes(marker), marker)
  }
  if (process.env.WEBVSP_EVIDENCE_PATH) await writeFile(process.env.WEBVSP_EVIDENCE_PATH, JSON.stringify(evidence, null, 2))
  console.log(JSON.stringify(evidence))
  await context.close()
} finally { await browser.close() }
