// Uses existing deployed WASM bytes in fresh ephemeral browser pages (set
// WEBVSP_TEST_DEPLOYED_ORIGIN to use a disposable deployment). No app backend,
// WebSockets, editor state or real browser profile. All model operations are file-isolated.
import assert from 'node:assert/strict'
import { createHash } from 'node:crypto'
import { mkdir, readFile, writeFile } from 'node:fs/promises'
import { join } from 'node:path'
import { chromium } from 'playwright-core'
import { nativeOracle } from './agent-complex-native-oracle.mjs'

const out = process.argv[2]
assert.ok(out && process.env.WEBVSP_TEST_CHROMIUM, 'Specify a NEW output directory and WEBVSP_TEST_CHROMIUM')
const origin = process.env.WEBVSP_TEST_DEPLOYED_ORIGIN ?? 'http://127.0.0.1:8090'
const cases = [
  { id: 'b777', path: 'web/frontend/scripts/e2e/fixtures/Boeing_777-9x_ref.vsp3', sha: '38b6c94ce2e854ea4e13b73470df3f2b0c1c35826b1449be9d83ad9829caa8f8', count: 15, variants: ['baseline', 'span8'], solver: true },
  { id: 'ecrm', path: 'web/frontend/scripts/e2e/fixtures/uber2.vsp3', sha: '2a8c3895a87b4ad3c60001b9ddbea0a4755cc19787c4e3c229286b607e6086eb', count: 24, variants: ['z04', 'z08', 'z06'] },
]
const base = new URL('../../../..', import.meta.url)
const digest = bytes => createHash('sha256').update(bytes).digest('hex')
const initial = await Promise.all(cases.map(async spec => {
  const bytes = await readFile(new URL(spec.path, base))
  assert.equal(digest(bytes), spec.sha, spec.id)
  return bytes
}))
await mkdir(out, { mode: 0o700 })
const browser = await chromium.launch({ executablePath: process.env.WEBVSP_TEST_CHROMIUM,
  args: ['--no-sandbox', '--disable-background-networking', '--no-proxy-server'] })
const context = await browser.newContext({ locale: 'en-US', serviceWorkers: 'block' })
const probe = '/__agent3_audit_native_oracle__'
await context.route('**/*', route => {
  const request = route.request(), url = new URL(request.url())
  if (url.origin !== origin || request.method() !== 'GET') return route.abort()
  if (url.pathname === probe) return route.fulfill({ body: '<!doctype html><title>Fixture oracle (no application state)</title>',
    contentType: 'text/html', headers: { 'Cross-Origin-Opener-Policy': 'same-origin', 'Cross-Origin-Embedder-Policy': 'require-corp' } })
  return /^(?:\/wasm\/[a-z0-9_.-]+|\/program\.worker\.js)$/i.test(url.pathname) ? route.continue() : route.abort()
})
await context.routeWebSocket(/.*/, socket => socket.close())
async function runOracle(args) {
  const page = await context.newPage()
  try {
    await page.goto(origin + probe)
    assert.ok(await page.evaluate(() => crossOriginIsolated))
    return await page.evaluate(nativeOracle, args)
  } finally { await page.close() }
}
try {
  for (const [index, spec] of cases.entries()) {
    const data = initial[index].toString('base64')
    console.log(`${spec.id}: source inspection`)
    let current
    try { current = await runOracle({ data }) }
    catch (error) {
      process.exitCode = 2
      await writeFile(join(out, `${spec.id}.json`), JSON.stringify({ error: String(error) }, null, 2) + '\n', { mode: 0o600 })
      continue
    }
    assert.equal(current.snapshot.parts.length, spec.count)
    assert.equal(current.source_sha256, spec.sha)
    const output = { original_sha256: spec.sha, current: current.snapshot, variants: {} }
    for (const variant of spec.variants) {
      console.log(`${spec.id}: ${variant} build and reopen`)
      const row = {}
      output.variants[variant] = row
      try {
        const built = await runOracle({ data, variant })
        const bytes = Buffer.from(built.data, 'base64')
        assert.equal(digest(bytes), built.sha256)
        await writeFile(join(out, `${spec.id}-${variant}.vsp3`), bytes, { flag: 'wx', mode: 0o600 })
        const reopened = await runOracle({ data: built.data })
        assert.equal(reopened.source_sha256, built.sha256)
        assert.deepEqual(reopened.snapshot.parts.map(({ path, type }) => [path, type]),
          current.snapshot.parts.map(({ path, type }) => [path, type]))
        row.reopened = reopened.snapshot
        row.variant_sha256 = built.sha256
        if (spec.solver && process.env.WEBVSP_AUDIT_GEOMETRY_ONLY !== '1') {
          console.log(`${spec.id}: ${variant} VSPAERO preflight`)
          row.solver = await runOracle({ data: built.data, solve: true })
        }
      } catch (error) {
        row.error = String(error)
        process.exitCode = 2
      }
      console.log(`${spec.id}/${variant}: ${row.error ?? 'reopened successfully'}`)
      await writeFile(join(out, `${spec.id}.json`), JSON.stringify(output, null, 2) + '\n', { mode: 0o600 })
    }
  }
} finally { await browser.close() }
