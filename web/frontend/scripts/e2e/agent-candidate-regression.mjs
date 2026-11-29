// Exercise the production worker, OpenVSP and VSPAERO offline in a disposable browser.
// Build first, then run: node scripts/e2e/agent-candidate-regression.mjs [dist-directory]
import assert from 'node:assert/strict'
import { createReadStream, readdirSync, statSync } from 'node:fs'
import { createServer } from 'node:http'
import { resolve, sep } from 'node:path'
import { chromium } from 'playwright-core'

const dist = resolve(process.argv[2] ?? 'dist')
const chunks = readdirSync(resolve(dist, 'assets')).filter(name => /^isolatedSweep-.+\.js$/.test(name))
assert.equal(chunks.length, 1, 'expected one production isolated worker chunk')
const server = createServer((request, response) => {
  response.setHeader('Cross-Origin-Opener-Policy', 'same-origin')
  response.setHeader('Cross-Origin-Embedder-Policy', 'require-corp')
  const pathname = new URL(request.url, 'http://localhost').pathname
  if (pathname === '/') {
    response.setHeader('Content-Type', 'text/html')
    return response.end('<!doctype html><title>Agent isolated-worker regression</title>')
  }
  if (pathname === '/favicon.ico') return response.writeHead(204).end()
  const file = resolve(dist, `.${pathname}`)
  if (!file.startsWith(dist + sep) || !statSync(file, { throwIfNoEntry: false })?.isFile()) {
    return response.writeHead(404).end()
  }
  response.setHeader('Content-Type', file.endsWith('.wasm') ? 'application/wasm' : 'text/javascript')
  createReadStream(file).pipe(response)
})
await new Promise(resolve => server.listen(0, '127.0.0.1', resolve))
let browser
try {
  browser = await chromium.launch({ executablePath: process.env.WEBVSP_TEST_CHROMIUM })
  const page = await browser.newPage()
  const errors = []
  page.on('pageerror', error => errors.push(error.message))
  await page.goto(`http://127.0.0.1:${server.address().port}/`)
  const result = await page.evaluate(async adapterUrl => {
    const { captureBlankDesignBase, buildIsolatedDesign, runIsolatedSweep } = await import(adapterUrl)
    const base = await captureBlankDesignBase({ timeoutMs: 20000 })
    const snapshot = { bytes: base.bytes, name: 'blank' }
    const value = (name, value) => ({ kind: 'set_parameter', target: { ref: 'wing' }, parameter: { name }, value })
    const operations = [{ kind: 'add_geometry', ref: 'wing', type: 'WING', name: 'Civil wing fixture' },
      value('Span', 2), value('Root_Chord', .7), value('Tip_Chord', .7), value('Sweep', 0), value('Dihedral', 0), value('Twist', 0)]
    const baseline = await buildIsolatedDesign(snapshot, operations, { timeoutMs: 24000 })
    const translated = await buildIsolatedDesign(snapshot, [...operations, value('Y_Rel_Location', 10)], { timeoutMs: 24000 })
    const run = await runIsolatedSweep({ bytes: baseline.bytes, name: 'baseline' },
      { alpha_start_deg: -2, alpha_end_deg: 4, alpha_points: 3 }, { timeoutMs: 45000, settings: { WakeNumIter: 3 } })
    return { baseline: baseline.planform?.[0], translated: translated.planform?.[0],
      digest: baseline.snapshotSha256, solverDigest: run.snapshotSha256, exit: run.solver.exitCode,
      cases: run.cases.map(row => [row.alpha_deg, row.cl, row.cd]) }
  }, `/assets/${chunks[0]}`)
  assert.equal(result.baseline?.shape, 'rectangular')
  assert.equal(result.translated?.shape, 'rectangular')
  for (const key of ['span', 'rootChord', 'tipChord', 'leSweep', 'teSweep']) {
    assert.ok(Number.isFinite(result.baseline[key]) && Math.abs(result.baseline[key] - result.translated[key]) < 1e-5, key)
  }
  assert.equal(result.exit, 0)
  assert.equal(result.digest, result.solverDigest)
  assert.deepEqual(result.cases.map(row => row[0]), [-2, 1, 4])
  assert.ok(result.cases.every(row => row.every(Number.isFinite)))
  assert.deepEqual(errors, [])
  console.log('PASS production WASM: native rectangular wing, translation-invariant measurements, three snapshot-bound solver cases')
} finally {
  await browser?.close()
  await new Promise(resolve => server.close(resolve))
}
