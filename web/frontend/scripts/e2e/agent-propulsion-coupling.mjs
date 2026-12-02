// Prescribed actuator-disk on/off comparison through the real native solver.
import assert from 'node:assert/strict'
import { writeFile } from 'node:fs/promises'
import { chromium } from 'playwright-core'

const origin = process.env.WEBVSP_TEST_PAGE ?? 'http://127.0.0.1:5197'
const url = new URL(origin)
assert.ok(['localhost', '127.0.0.1'].includes(url.hostname) && !['8090', '8765'].includes(url.port))
const browser = await chromium.launch({ executablePath: process.env.WEBVSP_TEST_CHROMIUM, args: ['--no-sandbox', '--disable-dev-shm-usage'] })
try {
  const page = await browser.newPage()
  await page.goto(`${origin}/?python=1`)
  await page.waitForFunction(() => !!window.__webvspIsolated)
  const evidence = await page.evaluate(async () => {
    const api = window.__webvspIsolated, blank = await api.captureBlankDesignBase()
    const built = await api.runIsolatedPython({ bytes: blank.bytes, name: 'prop-coupling' }, `
vk.add_wing('Wing', 4, 2, taper=1, airfoil='0012')
vk.configure_vspaero(sref=2,bref=4,cref=.5,xcg=.125,vinf=25,mach=.0735)
vk.add_prop('Tractor disk', 1.2, x=-.7, y=.6, rpm=4200, ct=0, cp=0)
`, 'prop-coupling')
    const cases = []
    for (const [name, ct, cp] of [['off', 0, 0], ['on', .08, .04]]) {
      const model = await api.runIsolatedPython({ bytes: built.bytes, name },
        `vk.configure_actuator_disk(vsp.FindGeomsWithName('Tractor disk')[0],4200,${ct},${cp})`, 'prop-coupling')
      const result = await api.runIsolatedNativeAnalysis({ bytes: model.bytes, name }, {
        analysis: 'vspaero_sweep', conditions: { alpha_start_deg: 4, alpha_end_deg: 4, alpha_points: 1 },
        settings: { WakeNumIter: 40, GeomSet: -1, ThinGeomSet: 0 },
      })
      cases.push({ name, prescribed_ct: ct, prescribed_cp: cp, summary: model.model_summary,
        snapshot_sha256: result.snapshot_sha256, data: result.data,
        products: result.products.map(p => ({ name: p.name, bytes: p.bytes.length, sha256: p.sha256 })) })
    }
    api.disposeIsolatedEngines()
    return { cases, scope: 'Steady prescribed actuator disk; not a propeller performance map or flight validation.' }
  })
  for (const row of evidence.cases) {
    assert.equal(row.summary.actuator_disks.length, 1)
    assert.equal(row.summary.actuator_disks[0].RotorCT, row.prescribed_ct)
    assert.match(row.data.solver.setup, /NumberOfRotors\s*=\s*1/)
    assert.equal(row.data.cases.length, 1)
    const coefficients = row.data.cases[0]
    assert.ok(['cl', 'cd', 'cmy'].every(key => Number.isFinite(coefficients[key])))
    // VSPAERO's printed MaxResidual floors near 1e-1 on this thin panel case;
    // the wake L2 residual is the convergence measure that still decays.
    assert.ok(Number.isFinite(coefficients.log10_l2_residual) && coefficients.log10_l2_residual <= -1.8,
      `Unconverged ${row.name} case: L2 ${coefficients.log10_l2_residual}`)
  }
  const [off, on] = evidence.cases.map(row => row.data.cases[0])
  evidence.difference = Object.fromEntries(['cl', 'cd', 'cmy'].map(key => [key, on[key] - off[key]]))
  assert.ok(Object.values(evidence.difference).some(value => Math.abs(value) > 1e-5), 'Prescribed thrust produced no native aerodynamic difference')
  if (process.env.WEBVSP_EVIDENCE_PATH) await writeFile(process.env.WEBVSP_EVIDENCE_PATH, JSON.stringify(evidence, null, 2))
  console.log(JSON.stringify({ prescribed_disk_on_off: true, difference: evidence.difference }))
} finally { await browser.close() }
