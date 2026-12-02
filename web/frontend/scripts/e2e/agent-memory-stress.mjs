// Twenty native design+solve rounds in one page. The Python driver samples the
// whole Chromium process tree; this script only asserts native results are valid.
import assert from 'node:assert/strict'
import { chromium } from 'playwright-core'

const origin = new URL(process.env.WEBVSP_TEST_PAGE ?? 'http://127.0.0.1:5197').origin
const rounds = Number(process.env.WEBVSP_STRESS_ROUNDS ?? 20)
assert.ok(['127.0.0.1', 'localhost'].includes(new URL(origin).hostname))
assert.ok(Number.isInteger(rounds) && rounds > 0 && rounds <= 50)
const browser = await chromium.launch({
  executablePath: process.env.WEBVSP_TEST_CHROMIUM,
  args: ['--no-sandbox', '--disable-dev-shm-usage', '--enable-unsafe-swiftshader'],
})
try {
  const page = await browser.newPage()
  await page.goto(origin + '/?python=1&viewport=off')
  await page.waitForFunction(() => crossOriginIsolated && window.__webvspIsolated, null, { timeout: 90000 })
  for (let round = 1; round <= rounds; round += 1) {
    const started = Date.now()
    const result = await page.evaluate(async number => {
      const api = window.__webvspIsolated
      const blank = await api.captureBlankDesignBase()
      const built = await api.runIsolatedPython({ bytes: blank.bytes, name: `stress-${number}` }, `
w = vk.add_wing('Wing', 4, 2, taper=.6, sweep_le_deg=8, airfoil='2412')
vsp.SetSetName(3, 'Lifting surfaces')
vsp.SetSetFlag(w['geom_id'], 3, True)
vk.configure_vspaero(mode='vlm', ThinGeomSet=3, Sref=2, bref=4, cref=.52, RefFlag=0,
  MachStart=.1, ReCref=1e6, Vinf=25, Rho=1.225, Xcg=.2, WakeNumIter=8)
`, `stress-${number}`, { solver: false, max_solver_launches: 0, timeoutMs: 120000 })
      const sweep = await api.runIsolatedNativeAnalysis({ bytes: built.bytes, name: `stress-${number}` }, {
        analysis: 'vspaero_sweep',
        conditions: { alpha_start_deg: 2, alpha_end_deg: 2, alpha_points: 1 },
        settings: { WakeNumIter: 8, GeomSet: -1, ThinGeomSet: 3 },
      }, { timeoutMs: 240000 })
      const row = sweep.data.cases?.[0]
      if (!row || !Number.isFinite(row.cl) || !Number.isFinite(row.cd) || !Number.isFinite(row.log10_max_residual) || row.cd <= 0)
        throw new Error('Stress round produced an invalid native coefficient')
      return { cl: row.cl, cd: row.cd, residual: row.log10_max_residual, bytes: built.bytes.byteLength }
    }, round)
    assert.ok(Number.isFinite(result.cl) && result.cd > 0)
    console.log(`ROUND ${round} ${JSON.stringify({ ...result, elapsed_ms: Date.now() - started })}`)
  }
  await page.evaluate(() => window.__webvspIsolated.disposeIsolatedEngines())
} finally {
  await browser.close()
}
