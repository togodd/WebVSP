// Provider-free reproduction of concurrent native inspection and analysis.
import assert from 'node:assert/strict'
import { writeFile } from 'node:fs/promises'
import { chromium } from 'playwright-core'
import { conventionalFixture } from './agent-platform-fixtures.mjs'

const origin = new URL(process.env.WEBVSP_TEST_PAGE ?? 'http://127.0.0.1:5194').origin
assert.ok(['127.0.0.1', 'localhost'].includes(new URL(origin).hostname))
const output = process.argv[2]
assert.ok(output)
const limit = Number(process.env.WEBVSP_EXPECT_ISOLATED_WORKERS ?? 1)
const browser = await chromium.launch({
  executablePath: process.env.WEBVSP_TEST_CHROMIUM,
  args: ['--no-sandbox', '--disable-dev-shm-usage', '--disable-gpu', '--no-proxy-server'],
})
try {
  const context = await browser.newContext({ serviceWorkers: 'block' })
  await context.addInitScript(() => {
    let active = 0, peak = 0
    const BrowserWorker = window.Worker
    window.Worker = class extends BrowserWorker {
      constructor(url, options) {
        super(url, options)
        if (options?.name !== 'WebVSP isolated engine') return
        peak = Math.max(peak, ++active)
        let terminated = false
        this.terminate = () => {
          if (!terminated) active--
          terminated = true
          return super.terminate()
        }
      }
    }
    window.__evalWorkerCounts = () => ({ active, peak })
  })
  await context.route('**/api/**', route => route.abort())
  await context.routeWebSocket('**/ws/host', ws => ws.close())
  const page = await context.newPage()
  await page.goto(origin + '/?python=1&viewport=off')
  await page.waitForFunction(() => crossOriginIsolated && window.__webvspIsolated?.runIsolatedNativeAnalysis, null, { timeout: 45000 })
  const report = await page.evaluate(async code => {
    const api = window.__webvspIsolated
    const base = await api.captureBlankDesignBase()
    const built = await api.runIsolatedPython({ bytes: base.bytes, name: 'memory-fixture' }, code,
      'memory-eval', { solver: false, max_solver_launches: 0 })
    const snapshot = { bytes: built.bytes, name: 'memory-fixture' }
    const checks = []
    for (let index = 0; index < 3; index++) {
      const [inspection, sweep] = await Promise.all([
        api.inspectIsolatedDesign(snapshot, { offset: 0, limit: 20 }),
        api.runIsolatedNativeAnalysis(snapshot, {
          analysis: 'vspaero_sweep',
          conditions: { alpha_start_deg: 0, alpha_end_deg: 4, alpha_points: 3 },
        }),
      ])
      checks.push({
        snapshot_matches: inspection.snapshot_sha256 === built.snapshotSha256 && sweep.snapshot_sha256 === built.snapshotSha256,
        geometry_count: inspection.total,
        solver_launches: sweep.solver_launches,
        residuals: sweep.data.cases.map(row => row.log10_max_residual),
      })
    }
    api.disposeIsolatedEngines()
    return { ...window.__evalWorkerCounts(), checks }
  }, conventionalFixture({ fin: true, wakeIterations: 16 }))
  await writeFile(output, JSON.stringify(report, null, 2)+'\n')
  assert.equal(report.peak, limit)
  assert.equal(report.active, 0)
  for (const row of report.checks) {
    assert.equal(row.snapshot_matches, true)
    assert.equal(row.geometry_count, 4)
    assert.equal(row.solver_launches, 1)
    assert.equal(row.residuals.length, 3)
    assert.ok(row.residuals.every(Number.isFinite))
  }
  console.log(`PASS native memory reproduction, ${report.peak} concurrent engines and ${report.active} after disposal`)
} finally {
  await browser.close()
}
