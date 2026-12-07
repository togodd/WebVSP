/**
 * Phase A · M4 Zero-Mock E2E Acceptance & E4 Cross-Configuration Walkthrough:
 *   - M4-1 (C4): Glider (ASK 21), Helicopter (R44), Parallel Hybrid, Supersonic (F-5E)
 *     conceptual performance diagrams + honest Airship N/A guard
 *   - M4-2 (D2): Structured FidelityDisclosure cards across Performance, Airfoil 2D,
 *     Class II C4 Weights & V-n, plus Review Package `.zip` Fidelity & Validity Boundaries
 *   - M4-3 (E4): Dual-Persona (OpenVSP Veteran vs Conceptual Novice) T1–T4 real timing
 *     and step count instrumentation for comparison against M1 baseline.
 *
 * Run against live stack:
 *   TMPDIR=/tmp WEBVSP_URL=http://127.0.0.1:18092 node web/frontend/scripts/e2e/e2e-m4-acceptance.mjs
 */
import assert from 'node:assert/strict'
import { execFileSync } from 'node:child_process'
import fs from 'node:fs'
import os from 'node:os'
import path from 'node:path'
import { assertLocalTarget, launchBrowser } from './_helpers.mjs'

const BASE_URL = process.env.WEBVSP_TEST_PAGE || process.env.WEBVSP_URL || 'http://127.0.0.1:18092'
assertLocalTarget(BASE_URL)

function inspectZipText(zipBuf, member) {
  const tmp = path.join(os.tmpdir(), `webvsp-m4-rev-${Date.now()}-${Math.random().toString(36).slice(2)}.zip`)
  fs.writeFileSync(tmp, zipBuf)
  try {
    return execFileSync(
      'python3',
      ['-c', `import sys, zipfile; z=zipfile.ZipFile(sys.argv[1]); print(z.read(sys.argv[2]).decode("utf-8"))`, tmp, member],
      { encoding: 'utf-8' },
    )
  } finally {
    fs.rmSync(tmp, { force: true })
  }
}

async function waitForEngineReady(page) {
  await page.waitForFunction(
    () => Boolean(window.__webvspEngine && typeof window.__webvspEngine.request === 'function'),
    null,
    { timeout: 60_000 },
  )
  await page.waitForFunction(
    async () => {
      try {
        const res = await window.__webvspEngine.request('GET', '/model')
        return Boolean(res && typeof res === 'object')
      } catch {
        return false
      }
    },
    null,
    { timeout: 60_000 },
  )
}

async function run() {
  const browser = await launchBrowser()
  const context = await browser.newContext({ viewport: { width: 1440, height: 900 } })
  const page = await context.newPage()

  const pageErrors = []
  page.on('pageerror', (err) => pageErrors.push(String(err)))

  const metrics = {
    url: BASE_URL,
    c4: {},
    d2: {},
    e4: {},
  }

  try {
    console.log(`[M4] Opening ${BASE_URL} ...`)
    await page.goto(BASE_URL, { waitUntil: 'domcontentloaded', timeout: 60_000 })
    await waitForEngineReady(page)

    await page.locator('[data-testid="copilot-project-select"]').waitFor({ state: 'visible', timeout: 30_000 })
    await page.waitForFunction(
      () => {
        const el = document.querySelector('[data-testid="copilot-project-select"]')
        return Boolean(el && el.value && el.value.length > 0)
      },
      null,
      { timeout: 30_000 },
    )
    const projectId = await page.locator('[data-testid="copilot-project-select"]').inputValue()
    assert.ok(projectId, 'Expected active projectId')

    // =========================================================================
    // M4-1: C4 Cross-Configuration Physics + D2 Fidelity Disclosures
    // =========================================================================
    console.log('[M4-1] Testing C4 Glider, Helicopter, Hybrid, Supersonic + Honest Airship N/A...')
    await page.locator('[data-testid="topbar-constraint-pill"]').click()
    await page.locator('[data-testid="constraints-polar-pane"]').waitFor({ state: 'visible', timeout: 10_000 })
    await page.locator('[data-testid="deck-tab-performance"]').click()
    await page.locator('[data-testid="performance-pane"]').waitFor({ state: 'visible', timeout: 10_000 })

    // 1a. Glider (ASK 21)
    const tGlider = Date.now()
    await page.locator('[data-testid="perf-preset-ask21"]').click()
    await page.locator('[data-testid="perf-run-btn"]').click()
    await page.locator('[data-testid="wb-svg-glider-polar"]').waitFor({ state: 'visible', timeout: 15_000 })
    await page.locator('[data-testid="fidelity-disclosure"][data-domain="perf_glider"]').waitFor({ state: 'visible', timeout: 10_000 })
    assert.equal(await page.locator('[data-testid="wb-svg-payload-range"]').count(), 0, 'Glider must not fabricate fuel/battery payload-range')
    // Expand fidelity disclosure and verify limitations text
    await page.locator('[data-testid="fidelity-disclosure"][data-domain="perf_glider"] summary').click()
    const gliderFidTxt = await page.locator('[data-testid="fidelity-disclosure"][data-domain="perf_glider"]').innerText()
    assert.ok(gliderFidTxt.includes('MacCready') || gliderFidTxt.includes('sailplane'), 'Glider fidelity must explain method/limits')
    const gliderKpi = await page.locator('[data-testid="perf-kpi-summary"]').innerText()
    assert.ok(gliderKpi.includes('32.78') || gliderKpi.includes('32.8'), `Expected ASK 21 Best L/D ~32.8, got: ${gliderKpi}`)
    metrics.c4.glider_ms = Date.now() - tGlider

    // 1b. Helicopter (Robinson R44)
    const tHeli = Date.now()
    await page.locator('[data-testid="perf-preset-r44"]').click()
    await page.locator('[data-testid="perf-run-btn"]').click()
    await page.locator('[data-testid="wb-svg-heli-power"]').waitFor({ state: 'visible', timeout: 15_000 })
    await page.locator('[data-testid="wb-svg-payload-range"]').waitFor({ state: 'visible', timeout: 10_000 })
    await page.locator('[data-testid="fidelity-disclosure"][data-domain="perf_helicopter"]').waitFor({ state: 'visible', timeout: 10_000 })
    metrics.c4.helicopter_ms = Date.now() - tHeli

    // 1c. Parallel Hybrid
    const tHyb = Date.now()
    await page.locator('[data-testid="perf-preset-hybrid"]').click()
    await page.locator('[data-testid="perf-run-btn"]').click()
    await page.locator('[data-testid="perf-hybrid-summary"]').waitFor({ state: 'visible', timeout: 15_000 })
    await page.locator('[data-testid="wb-svg-payload-range"]').waitFor({ state: 'visible', timeout: 10_000 })
    await page.locator('[data-testid="wb-svg-flight-envelope"]').waitFor({ state: 'visible', timeout: 10_000 })
    await page.locator('[data-testid="fidelity-disclosure"][data-domain="perf_hybrid"]').waitFor({ state: 'visible', timeout: 10_000 })
    metrics.c4.hybrid_ms = Date.now() - tHyb

    // 1d. Supersonic (F-5E Tiger II)
    const tSup = Date.now()
    await page.locator('[data-testid="perf-preset-f5e"]').click()
    await page.locator('[data-testid="perf-run-btn"]').click()
    await page.locator('[data-testid="perf-supersonic-summary"]').waitFor({ state: 'visible', timeout: 15_000 })
    await page.locator('[data-testid="wb-svg-flight-envelope"]').waitFor({ state: 'visible', timeout: 10_000 })
    await page.locator('[data-testid="fidelity-disclosure"][data-domain="perf_supersonic"]').waitFor({ state: 'visible', timeout: 10_000 })
    const supTxt = await page.locator('[data-testid="perf-supersonic-summary"]').innerText()
    assert.ok(supTxt.includes('CD_wave=') && supTxt.includes('M_AB='), `Expected supersonic summary, got: ${supTxt}`)
    metrics.c4.supersonic_ms = Date.now() - tSup

    // =========================================================================
    // M4-2: D2 Airfoil 2D + Class II C4 Weights & V-n + Review Package Fidelity Table
    // =========================================================================
    console.log('[M4-2] Verifying D2 Fidelity cards in Envelopes & Review Package .zip...')
    await page.locator('[data-testid="deck-tab-envelopes"]').click()
    await page.locator('[data-testid="envelopes-modes-pane"]').waitFor({ state: 'visible', timeout: 10_000 })

    // Airfoil 2D (NACA 2412)
    await page.locator('[data-testid="env-open-airfoil"]').click()
    await page.locator('[data-testid="airfoil-run-btn"]').click()
    await page.locator('[data-testid="fidelity-disclosure"][data-domain="airfoil_neuralfoil"]').waitFor({ state: 'visible', timeout: 20_000 })

    // Class II C4 Supersonic Weights & V-n
    await page.locator('[data-testid="env-open-loads"]').click()
    await page.locator('[data-testid="loads-form-drawer"] select').first().selectOption('supersonic')
    await page.locator('[data-testid="loads-run-btn"]').click()
    await page.locator('[data-testid="fidelity-disclosure"][data-domain="class2_weights"]').waitFor({ state: 'visible', timeout: 15_000 })
    await page.locator('[data-testid="fidelity-disclosure"][data-domain="vn_envelope"]').waitFor({ state: 'visible', timeout: 10_000 })

    // Download Review Package .zip and inspect Section 8 Fidelity & Validity Boundaries
    const revResp = await page.request.get(`${BASE_URL}/api/agent3/projects/${encodeURIComponent(projectId)}/review-package`)
    assert.equal(revResp.status(), 200, 'Review package download must succeed')
    const revBuf = await revResp.body()
    const mdReport = inspectZipText(revBuf, 'design_review_report.md')
    const htmlReport = inspectZipText(revBuf, 'design_review_report.html')
    assert.ok(mdReport.includes('## 8. Physics Fidelity & Validity Boundaries'), 'MD report must contain Section 8 Fidelity table')
    assert.ok(mdReport.includes('Supersonic Fixed-Wing') && mdReport.includes('NeuralFoil'), 'MD Fidelity table must include active domains')
    assert.ok(htmlReport.includes('Physics Fidelity &amp; Validity Boundaries'), 'HTML report must contain Fidelity & Validity Boundaries table')
    metrics.d2.review_zip_bytes = revBuf.length
    metrics.d2.fidelity_table_verified = true

    // 1e. C3 Honest Negative Guard (Airship)
    await page.locator('[data-testid="deck-tab-performance"]').click()
    await page.locator('[data-testid="vehicle-class-select"]').selectOption('airship')
    await page.locator('[data-testid="vehicle-propulsion-select"]').selectOption('electric')
    await page.locator('[data-testid="vehicle-profile-save"]').click()
    await page.locator('[data-testid="applicability-na-banner"]').waitFor({ state: 'visible', timeout: 10_000 })
    await page.locator('[data-testid="perf-class"]').selectOption('airship')
    await page.locator('[data-testid="perf-propulsion"]').selectOption('electric')
    await page.locator('[data-testid="perf-run-btn"]').click()
    await page.locator('[data-testid="perf-not-applicable"]').waitFor({ state: 'visible', timeout: 10_000 })
    assert.equal(await page.locator('[data-testid="wb-svg-payload-range"]').count(), 0, 'Airship must not fabricate charts')
    metrics.c4.airship_na_verified = true

    // =========================================================================
    // M4-3: E4 Dual-Persona T1–T4 Walkthrough Instrumentation
    // =========================================================================
    console.log('[M4-3] Running E4 Dual-Persona Walkthrough (OpenVSP Veteran vs Conceptual Novice)...')

    // Persona A (OpenVSP Veteran): native wing+fuselage edit, ParmMgr undo/redo, openvsp keymap
    const tVet = Date.now()
    await page.locator('[data-testid="topbar-shortcuts-btn"]').click()
    await page.locator('[data-testid="shortcuts-modal"]').waitFor({ state: 'visible', timeout: 5_000 })
    await page.locator('[data-testid="shortcuts-keymap-select"]').selectOption('openvsp')
    await page.keyboard.press('Escape')
    await page.locator('[data-testid="shortcuts-modal"]').waitFor({ state: 'hidden', timeout: 5_000 })

    const setup = await page.evaluate(async () => {
      const eng = window.__webvspEngine
      const wing = await eng.request('POST', '/geoms', { type: 'WING' })
      const fuse = await eng.request('POST', '/geoms', { type: 'FUSELAGE' })
      await eng.request('POST', '/pick', { id: wing.id, toggle: false })
      const pids = await eng.request('GET', `/geoms/${wing.id}/parms`)
      let spanId = ''
      let span0 = 0
      for (const pid of pids) {
        const meta = await eng.request('GET', `/geoms/${wing.id}/parms/${pid}`)
        if (meta.name === 'TotalSpan' && meta.group === 'WingGeom') {
          spanId = pid
          span0 = meta.value
          break
        }
      }
      await eng.request('PUT', `/parms/${spanId}`, { value: 14.5 })
      await eng.request('PUT', `/parms/${spanId}`, { value: 16.0 })
      const m0 = await eng.request('GET', '/model')
      return { wingId: wing.id, fuseId: fuse.id, spanId, span0, epoch0: m0.modelEpoch }
    })
    assert.ok(setup.spanId, 'TotalSpan parm must exist')
    await page.waitForTimeout(200)
    await page.keyboard.press('Control+z')
    await page.waitForTimeout(300)
    const afterUndo = await page.evaluate(async ({ wingId, spanId }) => {
      const eng = window.__webvspEngine
      const p = await eng.request('GET', `/geoms/${wingId}/parms/${spanId}`)
      const m = await eng.request('GET', '/model')
      return { val: p.value, epoch: m.modelEpoch }
    }, setup)
    assert.ok(Math.abs(afterUndo.val - 14.5) < 0.05, `Expected Ctrl+Z undo span 14.5, got ${afterUndo.val}`)
    assert.equal(afterUndo.epoch, setup.epoch0, 'modelEpoch must stay unchanged during ParmMgr undo')
    metrics.e4.veteran_t1_t2_ms = Date.now() - tVet

    // Persona B (Conceptual Novice): Studio CAD-safe keymap + Starter Library + Zero-AI Spec + C4 ASK 21 + Review Package
    const tNov = Date.now()
    await page.locator('[data-testid="topbar-shortcuts-btn"]').click()
    await page.locator('[data-testid="shortcuts-keymap-select"]').selectOption('studio')
    await page.keyboard.press('Escape')
    await page.locator('[data-testid="deck-tab-constraints"]').click()
    await page.locator('[data-testid="deck-open-add-spec"]').click()
    await page.locator('[data-testid="spec-id-input"]').fill('e4_novice_mtow')
    await page.locator('[data-testid="spec-name-input"]').fill('Sailplane MTOW')
    await page.locator('[data-testid="spec-upper-input"]').fill('600')
    await page.locator('[data-testid="spec-save-btn"]').click()
    await page.locator('[data-testid="spec-row-e4_novice_mtow"]').waitFor({ state: 'visible', timeout: 10_000 })
    await page.locator('[data-testid="deck-tab-performance"]').click()
    await page.locator('[data-testid="perf-preset-ask21"]').click()
    await page.locator('[data-testid="perf-run-btn"]').click()
    await page.locator('[data-testid="wb-svg-glider-polar"]').waitFor({ state: 'visible', timeout: 15_000 })
    metrics.e4.novice_t3_t4_ms = Date.now() - tNov

    assert.equal(pageErrors.length, 0, `Unexpected browser pageerror(s): ${pageErrors.join('; ')}`)
    metrics.pageErrors = 0
    console.log(`M4_METRICS_JSON:${JSON.stringify(metrics)}`)
    console.log('[M4] ALL ACCEPTANCE & E4 WALKTHROUGH CHECKS PASSED!')
  } finally {
    await context.close()
    await browser.close()
  }
}

run().catch((err) => {
  console.error('[M4] FAILED:', err)
  process.exit(1)
})
