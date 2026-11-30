import assert from 'node:assert/strict'
import { writeFile } from 'node:fs/promises'
import { chromium } from 'playwright-core'

const origin = process.env.WEBVSP_TEST_PAGE ?? 'http://127.0.0.1:5197'
assert.ok(['127.0.0.1', 'localhost'].includes(new URL(origin).hostname))
assert.ok(!['8090', '8765'].includes(new URL(origin).port), 'Use a disposable deployment')
const browser = await chromium.launch({ executablePath: process.env.WEBVSP_TEST_CHROMIUM, args: ['--no-sandbox'] })
try {
  const context = await browser.newContext()
  const page = await context.newPage()
  const deniedRequests = []
  page.on('request', request => {
    if (/sandbox-denied-probe/.test(request.url())) deniedRequests.push(request.url())
  })
  await page.goto(`${origin}/?python=1`)
  await page.waitForFunction(() => !!window.__webvspIsolated, { timeout: 30_000 })
  const evidence = await page.evaluate(async () => {
    const api = window.__webvspIsolated
    const timed = async callback => {
      const start = performance.now()
      const result = await callback()
      return { result, ms: performance.now() - start }
    }
    const blank = await api.captureBlankDesignBase()
    const snapshot = { bytes: blank.bytes, name: 'sandbox-test' }
    const first = await timed(() => api.runIsolatedPython(snapshot, `
import openvsp as vsp, numpy as np, scipy.optimize as opt, json
from live_api_table import FUNCTIONS
assert all(callable(getattr(vsp, name, None)) for name in FUNCTIONS)
wing = vsp.AddGeom('WING')
vsp.SetGeomName(wing, 'PythonWing')
root = float(opt.brentq(lambda x: x*x-2, 1, 2))
assert abs(root-np.sqrt(2)) < 1e-10
local_marker = 42
print(json.dumps({'api_inventory': len(FUNCTIONS), 'root': root, 'geometry': vsp.FindGeoms()}))
`, 'test-owner'))
    const kit = await timed(() => api.runIsolatedPython(snapshot, `
import vspkit as vk
wing = vk.add_wing('KitWing', span=3.0, area=1.5, airfoil='2412')
vk.add_control_surface(wing['geom_id'], 'Elevator', mode='pitch')
vk.configure_vspaero(Sref=1.5, bref=3, cref=0.5, Ycg=0)
`, 'test-owner'))
    const native = await api.inspectIsolatedDesign({ bytes: first.result.bytes, name: 'python' }, { offset: 0, limit: 20 })
    const security = await timed(() => api.runIsolatedPython(snapshot, `
import js, json
assert 'local_marker' not in globals()
checks = {}
for path in ['/api/sandbox-denied-probe', '/ws/host? sandbox-denied-probe']:
    try:
        await js.fetch(path)
    except Exception:
        checks[path] = 'denied'
    else:
        raise AssertionError('Network escape: ' + path)
for name in ['indexedDB', 'caches', 'BroadcastChannel', 'Worker', 'SharedWorker', 'WebSocket', 'EventSource']:
    assert js.eval(f"typeof globalThis[{json.dumps(name)}] === 'undefined'"), name
    checks[name] = 'denied'
assert js.eval("(() => { for (let p = self; p; p = Object.getPrototypeOf(p)) { for (const n of ['indexedDB','caches','BroadcastChannel']) { const d = Object.getOwnPropertyDescriptor(p,n); if (d && (d.get || d.value !== undefined || d.configurable)) return false } } return true })()")
assert js.eval("(() => { for (let p = navigator; p; p = Object.getPrototypeOf(p)) { for (const n of ['storage','locks','serviceWorker','storageBuckets']) { const d = Object.getOwnPropertyDescriptor(p,n); if (d && (d.get || d.value !== undefined || d.configurable)) return false } } return true })()")
checks['prototype_access'] = 'denied'
print(json.dumps(checks))
`, 'test-owner'))
    let failedUsage
    try { await api.runIsolatedPython(snapshot, 'raise ValueError("known script failure")', 'test-owner') }
    catch (error) { failedUsage = { count: error.solver_launches, cause: error.message.includes('known script failure') } }
    if (failedUsage?.count !== 0 || !failedUsage.cause) throw new Error('Failed Python lost its verified zero solver usage or exception')
    let timedOut = false
    try { await api.runIsolatedPython(snapshot, 'while True: pass', 'test-owner', { timeoutMs: 300 }) }
    catch (error) { timedOut = /deadline/.test(error.message) }
    const recovered = await api.runIsolatedPython(snapshot, "import openvsp as vsp; vsp.AddGeom('POD')", 'test-owner')
    const controller = new AbortController()
    const infinite = api.runIsolatedPython(snapshot, 'while True: pass', 'test-owner', { signal: controller.signal })
    setTimeout(() => controller.abort(), 300)
    let cancelled = false
    try { await infinite } catch (error) { cancelled = error.name === 'AbortError' }
    const afterCancel = await api.captureBlankDesignBase()
    // A real VSPAERO invocation in the heavy pool must not occupy the design
    // engine. The inspection resolves before the solver promise settles.
    let solverFinished = false
    const sweep = api.runIsolatedSweep({ bytes: first.result.bytes, name: 'wing' }, {
      alpha_start_deg: -2, alpha_end_deg: 4, alpha_points: 3,
    }, { settings: { WakeNumIter: 3, GeomSet: -1, ThinGeomSet: 0 } })
      .then(value => { solverFinished = true; return value })
    const concurrent = await api.inspectIsolatedDesign({ bytes: first.result.bytes, name: 'wing' }, { offset: 0, limit: 20 })
    const designBeforeSolver = !solverFinished
    const solved = await sweep
    let invalidRpcRejected = false
    try {
      await api.runIsolatedPython(snapshot, "import js; js.eval(\"postMessage({channel:'child', id:99, type:'open', kind:'program'})\")", 'test-owner')
    } catch (error) { invalidRpcRejected = /Invalid sync request/.test(error.message) }
    api.disposeIsolatedEngines()
    return { failed_usage: failedUsage, first_ms: first.ms, warm_ms: security.ms, kit_ms: kit.ms,
      kit_summary: kit.result.model_summary, native, first: JSON.parse(first.result.stdout),
      security: JSON.parse(security.result.stdout), timedOut, cancelled,
      recovered_count: recovered.geometry_count, reset_count: afterCancel.geometry_count,
      design_before_solver: designBeforeSolver, concurrent_count: concurrent.total,
      invalid_rpc_rejected: invalidRpcRejected, solver_cases: solved.cases.length, solver_exit: solved.solver.exitCode }
  })
  assert.equal(evidence.first.api_inventory, 780) // Compiled overloads audited separately; this counts public names.
  assert.equal(evidence.native.total, 1)
  assert.equal(evidence.native.geometries[0].name, 'PythonWing')
  assert.equal(evidence.kit_summary.wing.span, 3)
  assert.equal(evidence.kit_summary.wing.area, 1.5)
  assert.equal(evidence.kit_summary.control_surfaces.length, 1)
  assert.equal(evidence.recovered_count, 1)
  assert.equal(evidence.reset_count, 0)
  assert.equal(evidence.timedOut, true)
  assert.equal(evidence.cancelled, true)
  assert.equal(evidence.design_before_solver, true)
  assert.equal(evidence.solver_cases, 3)
  assert.equal(evidence.solver_exit, 0)
  assert.equal(evidence.invalid_rpc_rejected, true)
  assert.deepEqual(deniedRequests, [], 'Denied fetches reached the network')
  // Simulate an incorrectly configured static host. No script may execute when
  // the sandbox response has lost its CSP, even though the page is isolated.
  await context.route(/sandbox\.worker(?:-[\w-]+\.js|\.ts)/, async route => {
    const response = await route.fetch()
    const headers = response.headers()
    delete headers['content-security-policy']
    await route.fulfill({ response, headers })
  })
  evidence.missing_policy_rejected = await page.evaluate(async () => {
    const api = window.__webvspIsolated
    const blank = await api.captureBlankDesignBase()
    try { await api.runIsolatedPython({ bytes: blank.bytes, name: '' }, 'raise Exception("must not execute")', 'missing-policy') }
    catch (error) { api.disposeIsolatedEngines(); return /CSP is missing/.test(error.message) }
    api.disposeIsolatedEngines()
    return false
  })
  assert.equal(evidence.missing_policy_rejected, true)
  if (process.env.WEBVSP_EVIDENCE_PATH) await writeFile(process.env.WEBVSP_EVIDENCE_PATH, JSON.stringify(evidence, null, 2))
  console.log(JSON.stringify(evidence))
  await context.close()
} finally { await browser.close() }
