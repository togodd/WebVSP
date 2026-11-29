// Run against a local Vite dev server with the real OpenVSP and VSPAERO artifacts.
// WEBVSP_TEST_PAGE=http://localhost:5191 WEBVSP_TEST_CHROMIUM=... node scripts/e2e/isolated-sweep-browser-check.mjs
import assert from 'node:assert/strict'
import { readdirSync } from 'node:fs'
import { join } from 'node:path'
import { chromium } from 'playwright-core'

const url = new URL('/__isolated_sweep_check__', process.env.WEBVSP_TEST_PAGE ?? 'http://localhost:5191')
if (!['localhost', '127.0.0.1', '[::1]'].includes(url.hostname)) throw Error('Use a local development server')
const browser = await chromium.launch({ executablePath: process.env.WEBVSP_TEST_CHROMIUM })
try {
  const page = await browser.newPage()
  const errors = []
  page.on('pageerror', (error) => errors.push(error.message))
  await page.route(url.href, (route) => route.fulfill({
    body: '<!doctype html>',
    contentType: 'text/html',
    headers: { 'Cross-Origin-Opener-Policy': 'same-origin', 'Cross-Origin-Embedder-Policy': 'require-corp' },
  }))
  let adapterUrl = '/src/agent/isolatedSweep.ts'
  // Serve the built chunk through the disposable Playwright context while keeping
  // the dev server's existing WASM assets available. No second server is needed.
  const dist = process.env.WEBVSP_TEST_DIST
  if (dist) {
    const assets = join(dist, 'assets')
    const files = readdirSync(assets).filter((name) => /^isolatedSweep-.+\.js$/.test(name))
    assert.equal(files.length, 1, 'expected one production isolated sweep chunk')
    adapterUrl = `/assets/${files[0]}`
    await page.route(new URL(adapterUrl, url).href, (route) => route.fulfill({ path: join(assets, files[0]), contentType: 'text/javascript' }))
  }
  await page.goto(url.href)
  const result = await page.evaluate(async (adapterUrl) => {
    const { runIsolatedSweep } = await import(adapterUrl)
    const { default: createVsp } = await import('/wasm/vsp.js')
    const live = await createVsp({ print: () => {}, printErr: () => {} })
    const delay = () => new Promise((resolve) => setTimeout(resolve, 10))
    const readMessage = async (predicate) => {
      const deadline = performance.now() + 20_000
      while (performance.now() < deadline) {
        const message = JSON.parse(live.take()).out.find(predicate)
        if (message) return message
        await delay()
      }
      throw Error('Live engine did not respond')
    }
    await readMessage((message) => message.type === 'engine_ready')
    let id = 0
    const call = async (op, a = '', b = '', value = 0) => {
      const request = ++id
      live.call(request, op, a, b, value)
      const result = await readMessage((message) => message.t === 'result' && message.id === request)
      if (!result.ok) throw Error(`${op}: ${result.error}`)
      return result.value
    }
    live.FS.mkdir('/work')
    await call('addGeom', 'WING')
    const [settings] = await call('liveApi', 'FindContainersWithName', 'Vs\x1f1;15:VSPAEROSettings')
    for (const [parameter, value] of Object.entries({
      GeomSet: -1, ThinGeomSet: 0, WakeNumIter: 3, Sref: 10, bref: 8, cref: 1.25, MachStart: 0.15,
      Xcg: 0.123456789, Ycg: -0.0625, Zcg: 0.03125,
    })) {
      await call('liveParmSet', settings, `VSPAERO\x1f${parameter}`, value)
    }
    await call('writeFile', '/work/civil-wing.vsp3')
    live.FS.writeFile('/work/live-only.marker', new Uint8Array([15]))
    const modelState = async () => {
      // A delayed engine watch may publish a revision for the fixture writes.
      const { rev: _rev, ...model } = await call('model')
      return JSON.stringify(model)
    }
    const modelBefore = await modelState()
    const resultIdsBefore = JSON.stringify(await call('liveResultsIds'))
    const workspaceBefore = live.FS.readdir('/work').sort().join(',')
    const snapshot = { bytes: live.FS.readFile('/work/civil-wing.vsp3'), name: 'civil-wing.vsp3' }
    const expectedHash = await crypto.subtle.digest('SHA-256', snapshot.bytes).then((digest) =>
      Array.from(new Uint8Array(digest), (byte) => byte.toString(16).padStart(2, '0')).join(''))
    const conditions = { alpha_start_deg: -2, alpha_end_deg: 4, alpha_points: 3 }
    const inputCopy = new Uint8Array(snapshot.bytes)
    const run = runIsolatedSweep({ ...snapshot, bytes: inputCopy }, conditions)
    inputCopy.fill(0)
    const completed = await run
    if (completed.snapshotSha256 !== expectedHash || completed.modelName !== snapshot.name) throw Error('Frozen input binding failed')
    if (await modelState() !== modelBefore || JSON.stringify(await call('liveResultsIds')) !== resultIdsBefore ||
        live.FS.readdir('/work').sort().join(',') !== workspaceBefore || live.FS.readFile('/work/live-only.marker')[0] !== 15) {
      throw Error('Isolated analysis changed the live model, native results, or workspace')
    }
    const captureError = (promise) => promise.then(() => null, (error) => ({ name: error.name, message: error.message }))
    const controller = new AbortController()
    const cancelled = captureError(runIsolatedSweep(snapshot, conditions, { signal: controller.signal }))
    setTimeout(() => controller.abort(), 250)
    const abort = await cancelled
    const timeout = await captureError(runIsolatedSweep(snapshot, conditions, { timeoutMs: 1 }))
    const unreadable = await captureError(runIsolatedSweep({ ...snapshot, bytes: new Uint8Array([65]) }, conditions))
    window.checkSolverFailure = async () => captureError(runIsolatedSweep(snapshot, conditions))
    return { completed, abort, timeout, unreadable }
  }, adapterUrl)
  assert.equal(result.completed.solver.exitCode, 0)
  assert.match(result.completed.solver.version, /^\d+\.\d+/)
  assert.match(result.completed.solver.meshSha256, /^[0-9a-f]{64}$/)
  assert.deepEqual(result.completed.reference, { sref: 10, bref: 8, cref: 1.25, xcg: 0.123456789, ycg: -0.0625, zcg: 0.03125 })
  assert.deepEqual(result.completed.cases.map((row) => row.alpha_deg), [-2, 1, 4])
  assert.ok(result.completed.cases.every((row) => row.mach === 0.15 && row.wake_iteration === 3 &&
    [row.cl, row.cd, row.cmy, row.ld, row.log10_l2_residual, row.log10_max_residual].every(Number.isFinite)))
  assert.ok(result.completed.cases[0].cmy > result.completed.cases[2].cmy,
    'pitching moment should decrease with alpha about this forward reference center')
  assert.equal(result.abort?.name, 'AbortError')
  assert.match(result.timeout?.message, /timed out/)
  assert.match(result.unreadable?.message, /readFile/)

  // Fail the real child worker's module load. The adapter must reject even though
  // OpenVSP can create a wrapper result after a nonzero child process exit.
  await page.route('**/wasm/vspaero.js', (route) => route.abort())
  const solverFailure = await page.evaluate(() => window.checkSolverFailure())
  assert.match(solverFailure?.message, /VSPAERO exited 127/)
  assert.deepEqual(errors, [])
  console.log(`PASS VSPAERO ${result.completed.solver.version}, ${result.completed.cases.length} verified cases, live session unchanged`)
  console.log('PASS immutable input, cancellation, timeout, invalid input and solver exit failure')
} finally {
  await browser.close()
}
