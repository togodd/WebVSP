/**
 * Phase A M3 End-to-End Acceptance Suite (C1–C3 + Standard Performance + E2 + E3).
 *
 * Runs against a REAL isolated 3-service stack (Chromium + real OpenVSP 3.55.0 WASM +
 * real FastAPI Agent backend + real hardened Native Sidecar + local OpenAI-compatible
 * scripted provider for E3 token telemetry). Zero mocks.
 *
 * Usage:
 *   TMPDIR=/tmp WEBVSP_TEST_PAGE=http://127.0.0.1:18090 \
 *   node web/frontend/scripts/e2e/e2e-m3-acceptance.mjs
 */
import assert from 'node:assert/strict'
import { execFileSync } from 'node:child_process'
import { writeFileSync } from 'node:fs'
import { setTimeout as delay } from 'node:timers/promises'
import {
  apiJson,
  assertLocalTarget,
  launchBrowser,
  startScriptedProvider,
  waitForThreadDone,
} from './_helpers.mjs'

const PAGE_URL = process.env.WEBVSP_TEST_PAGE || 'http://127.0.0.1:18090'
const AGENT_URL = process.env.WEBVSP_TEST_AGENT || PAGE_URL
const PROVIDER_HOST = process.env.WEBVSP_PROVIDER_HOST || 'host.docker.internal'
const REPORT_JSON = process.env.WEBVSP_M3_REPORT_JSON || ''

assertLocalTarget(PAGE_URL)

async function main() {
  const provider = await startScriptedProvider()
  const browser = await launchBrowser()
  const report = {
    recorded_at: new Date().toISOString(),
    page_url: PAGE_URL,
    sections: {},
    page_errors: [],
    console_errors: [],
  }

  try {
    // 0. Health check
    const health = await apiJson(AGENT_URL, '/api/health')
    assert.equal(health.status, 'ok')
    if (process.env.WEBVSP_ALLOW_NO_SIDECAR !== '1') {
      assert.equal(health.native_worker?.healthy, true)
    }

    // Configure scripted provider so E3 turn tests work deterministically
    await apiJson(AGENT_URL, '/api/agent3/providers/custom', {
      method: 'PUT',
      body: JSON.stringify({
        name: 'Scripted M3',
        kind: 'openai_compat',
        base_url: `http://${PROVIDER_HOST}:${provider.port}/v1`,
        default_model: 'scripted-e2e',
        api_key: 'test-key',
        enabled: true,
        activate: true,
      }),
    })

    const context = await browser.newContext({ viewport: { width: 1440, height: 900 }, acceptDownloads: true })
    const page = await context.newPage()
    page.on('pageerror', (err) => report.page_errors.push(err.message))
    page.on('console', (msg) => {
      if (msg.type() === 'error') report.console_errors.push(msg.text())
    })

    const capturedTurns = []
    await page.route('**/api/agent3/threads/*/turns', async (route) => {
      if (route.request().method() === 'POST') {
        try {
          capturedTurns.push({
            url: route.request().url(),
            body: JSON.parse(route.request().postData() || '{}'),
          })
        } catch {
          /* ignore */
        }
      }
      await route.fallback()
    })

    await page.goto(PAGE_URL, { waitUntil: 'domcontentloaded' })
    await page.waitForSelector('header[data-ready="1"]', { timeout: 60_000 })
    await page.waitForSelector('[data-testid="copilot-header-bar"]', { timeout: 30_000 })

    // Get active projectId
    const projectId = await page.locator('[data-testid="copilot-project-select"]').inputValue()
    assert.ok(projectId, 'Expected active projectId')

    // =========================================================================
    // 1. C1–C3 + Standard Performance Outputs (100% Zero AI!)
    // =========================================================================
    console.log('[M3-1] Testing C1–C3 Non-AI Engineering Deck + Applicability Guard + Standard Performance...')

    // Open Bottom Engineering Deck via topbar constraint pill
    await page.locator('[data-testid="topbar-constraint-pill"]').click()
    await page.locator('[data-testid="constraints-polar-pane"]').waitFor({ state: 'visible', timeout: 10_000 })
    await page.locator('[data-testid="closure-checklist-bar"]').waitFor({ state: 'visible', timeout: 10_000 })

    // 1a. Add Requirement Spec with ProvenanceBadge (verified_prior)
    await page.locator('[data-testid="deck-open-add-spec"]').click()
    await page.locator('[data-testid="spec-id-input"]').fill('req_mtow_m3')
    await page.locator('[data-testid="spec-name-input"]').fill('MTOW Limit')
    await page.locator('[data-testid="spec-qty-select"]').selectOption('mass')
    await page.locator('[data-testid="spec-upper-input"]').fill('1200')
    await page.locator('[data-testid="spec-source-select"]').selectOption('verified_prior')
    await page.locator('[data-testid="spec-save-btn"]').click()
    await page.locator('[data-testid="spec-row-req_mtow_m3"]').waitFor({ state: 'visible', timeout: 10_000 })
    const provAttr = await page.locator('[data-testid="spec-row-req_mtow_m3"] [data-provenance]').getAttribute('data-provenance')
    assert.equal(provAttr, 'verified_prior', 'Spec row must display persisted verified_prior ProvenanceBadge')

    // 1b. Save Mission Profile without AI
    await page.locator('[data-testid="deck-open-mission-editor"]').click()
    await page.locator('[data-testid="mission-name-input"]').fill('Cessna 172S Cross-Country')
    await page.locator('[data-testid="mission-save-btn"]').click()
    await page.locator('[data-testid="mission-editor-drawer"]').waitFor({ state: 'hidden', timeout: 10_000 })

    // 1c. Import External CSV curve without AI
    await page.locator('[data-testid="deck-open-csv-import"]').click()
    await page.locator('[data-testid="csv-import-submit"]').click()
    await page.locator('[data-testid="external-curves-card"]').waitFor({ state: 'visible', timeout: 10_000 })

    // 1d. C3 Honest Applicability Guard: switch vehicle scope to Airship / Electric -> Not Applicable
    await page.locator('[data-testid="vehicle-class-select"]').selectOption('airship')
    await page.locator('[data-testid="vehicle-propulsion-select"]').selectOption('electric')
    await page.locator('[data-testid="vehicle-profile-save"]').click()
    await page.locator('[data-testid="applicability-na-banner"]').waitFor({ state: 'visible', timeout: 10_000 })
    const perfChipNa = await page.locator('[data-testid="closure-item-performance"]').getAttribute('data-status')
    assert.equal(perfChipNa, 'not_applicable', 'DAG checklist must mark performance not_applicable for airship')

    // Switch to Performance tab & compute on Airship -> must honestly show Not Applicable (zero fabricated numbers!)
    await page.locator('[data-testid="deck-tab-performance"]').click()
    await page.locator('[data-testid="performance-pane"]').waitFor({ state: 'visible', timeout: 10_000 })
    await page.locator('[data-testid="perf-run-btn"]').click()
    await page.locator('[data-testid="perf-not-applicable"]').waitFor({ state: 'visible', timeout: 10_000 })
    assert.equal(await page.locator('[data-testid="wb-svg-payload-range"]').count(), 0, 'Must NOT render payload-range for airship')

    // 1e. Switch back to GA / Fuel (Cessna 172S class) + DAPCA-IV Cost -> compute full standard performance outputs
    await page.locator('[data-testid="vehicle-class-select"]').selectOption('ga')
    await page.locator('[data-testid="vehicle-propulsion-select"]').selectOption('fuel')
    await page.locator('[data-testid="vehicle-profile-save"]').click()
    await page.locator('[data-testid="applicability-na-banner"]').waitFor({ state: 'hidden', timeout: 10_000 })
    await page.locator('[data-testid="perf-class"]').selectOption('ga')
    await page.locator('[data-testid="perf-propulsion"]').selectOption('fuel')
    await page.locator('[data-testid="perf-engine"]').selectOption('piston')
    await page.locator('[data-testid="perf-include-cost"]').check()
    await page.locator('[data-testid="perf-run-btn"]').click()

    await page.locator('[data-testid="perf-kpi-summary"]').waitFor({ state: 'visible', timeout: 15_000 })
    await page.locator('[data-testid="wb-svg-payload-range"]').waitFor({ state: 'visible', timeout: 10_000 })
    await page.locator('[data-testid="wb-svg-climb"]').waitFor({ state: 'visible', timeout: 10_000 })
    await page.locator('[data-testid="wb-svg-flight-envelope"]').waitFor({ state: 'visible', timeout: 10_000 })
    await page.locator('[data-testid="perf-cost-card"]').waitFor({ state: 'visible', timeout: 10_000 })
    assert.equal(
      await page.locator('[data-testid="wb-svg-payload-range"] circle').count(),
      4,
      'Payload-Range diagram must plot all 4 canonical points A-D',
    )
    const perfChipOk = await page.locator('[data-testid="closure-item-performance"]').getAttribute('data-status')
    assert.equal(perfChipOk, 'verified', 'DAG checklist must mark performance verified')

    // Verify SVG & CSV downloads from PerformancePane
    const [svgDl] = await Promise.all([
      page.waitForEvent('download', { timeout: 10_000 }),
      page.locator('[data-testid="export-pr-svg"]').click(),
    ])
    assert.equal(svgDl.suggestedFilename(), 'payload-range.svg')
    const [csvDl] = await Promise.all([
      page.waitForEvent('download', { timeout: 10_000 }),
      page.locator('[data-testid="export-pr-csv"]').click(),
    ])
    assert.equal(csvDl.suggestedFilename(), 'payload-range.csv')

    // 1f. Verify Envelopes & Modes non-AI forms: Airfoil 2D, Class II Weights/V-n, and Pareto Tradeoff
    await page.locator('[data-testid="deck-tab-envelopes"]').click()
    await page.locator('[data-testid="envelopes-modes-pane"]').waitFor({ state: 'visible', timeout: 10_000 })

    await page.locator('[data-testid="env-open-airfoil"]').click()
    await page.locator('[data-testid="airfoil-run-btn"]').click()
    await page.locator('[data-testid="wb-svg-airfoil"]').waitFor({ state: 'visible', timeout: 30_000 })

    await page.locator('[data-testid="env-open-loads"]').click()
    await page.locator('[data-testid="loads-run-btn"]').click()
    await page.locator('[data-testid="class2-weights-card"]').waitFor({ state: 'visible', timeout: 20_000 })
    await page.locator('[data-testid="wb-svg-vn"]').waitFor({ state: 'visible', timeout: 10_000 })

    await page.locator('[data-testid="env-open-tradeoff"]').click()
    await page.locator('[data-testid="tradeoff-run-btn"]').click()
    await page.locator('[data-testid="wb-svg-pareto"]').waitFor({ state: 'visible', timeout: 30_000 })

    // 1g. Verify Review Package .zip includes Section 7.5 Conceptual Performance & Payload-Range SVG!
    const pkgRes = await fetch(`${AGENT_URL}/api/agent3/projects/${encodeURIComponent(projectId)}/review-package`)
    assert.equal(pkgRes.status, 200, 'Review package download must succeed')
    const pkgBuf = Buffer.from(await pkgRes.arrayBuffer())
    const tmpZip = `/tmp/m3_review_pkg_${Date.now()}.zip`
    writeFileSync(tmpZip, pkgBuf)
    const mdText = execFileSync('python3', [
      '-c',
      `import zipfile, sys; z = zipfile.ZipFile(sys.argv[1]); print(z.read("design_review_report.md").decode("utf-8"))`,
      tmpZip,
    ]).toString('utf-8')
    const htmlText = execFileSync('python3', [
      '-c',
      `import zipfile, sys; z = zipfile.ZipFile(sys.argv[1]); print(z.read("design_review_report.html").decode("utf-8"))`,
      tmpZip,
    ]).toString('utf-8')
    execFileSync('rm', ['-f', tmpZip])
    assert.ok(mdText.includes('7.5') && mdText.includes('Payload'), 'Review report MD must include Section 7.5 Performance')
    assert.ok(/Payload[–-]Range/.test(htmlText) && htmlText.includes('<svg'), 'Review report HTML must include embedded Payload-Range SVG')

    report.sections.c1_c3_performance = {
      passed: true,
      zero_ai_actions: ['spec_crud', 'mission_edit', 'external_csv', 'glider_na_guard', 'ga_performance', 'airfoil_2d', 'class2_vn', 'pareto_tradeoff', 'review_package_7_5'],
    }
    console.log('[M3-1] PASS C1–C3 Non-AI Engineering Deck + Performance + Review Package 7.5')

    // Collapse bottom deck so viewport & copilot have full breathing room
    await page.locator('[data-testid="topbar-constraint-pill"]').click()

    // =========================================================================
    // 2. E2: Interaction Consistency (Shortcuts, Keymap Schemes, Click Fix,
    //        Local Preferences Offline, Composer Offline + Draft Preservation)
    // =========================================================================
    console.log('[M3-2] Testing E2 Shortcuts, Keymap Conflict Fix, Local Preferences & Offline UX...')

    // 2a. Open ShortcutsModal via `?` key & switch keymap schemes
    await page.locator('body').click({ position: { x: 500, y: 200 } })
    await page.keyboard.press('?')
    await page.locator('[data-testid="shortcuts-modal"]').waitFor({ state: 'visible', timeout: 5_000 })
    const initialKeymap = await page.locator('[data-testid="shortcuts-keymap-select"]').inputValue()
    assert.equal(initialKeymap, 'studio', 'Default keymap scheme must be CAD-safe studio')
    await page.locator('[data-testid="shortcuts-keymap-select"]').selectOption('openvsp')
    await page.locator('[data-testid="shortcuts-keymap-select"]').selectOption('studio')
    await page.keyboard.press('Escape')
    await page.locator('[data-testid="shortcuts-modal"]').waitFor({ state: 'hidden', timeout: 5_000 })

    // 2b. Verify in 'studio' keymap plain 'r' does NOT enter Blender modal rotate HUD
    await page.evaluate(async () => {
      await window.__webvspEngine.request('POST', '/geoms', { type: 'WING' })
    })
    await delay(400)
    await page.keyboard.press('r')
    await delay(150)
    assert.equal(await page.locator('.transform-hud').count(), 0, 'Plain R must NOT hijack OpenVSP COR in studio keymap')

    // 2c. Open SettingsModal -> verify Local Preferences tab & set token pricing ($2.5 / $10.0)
    await page.locator('[data-testid="workspace-overflow-btn"]').click()
    await page.locator('[data-testid="workspace-menu-settings"]').click()
    await page.locator('[data-testid="settings-modal"]').waitFor({ state: 'visible', timeout: 5_000 })
    await page.locator('[data-testid="settings-local-panel"]').waitFor({ state: 'visible', timeout: 5_000 })
    await page.locator('[data-testid="settings-price-in"]').fill('2.5')
    await page.locator('[data-testid="settings-price-out"]').fill('10')
    await page.keyboard.press('Escape')
    await page.locator('[data-testid="settings-modal"]').waitFor({ state: 'hidden', timeout: 5_000 })

    // 2d. Simulate offline backend on Composer: type draft + press Enter -> draft MUST be preserved!
    // Block health temporarily & trigger failed reconnect, OR test offline state via route interception on a fresh reload:
    const offlinePage = await context.newPage()
    await offlinePage.route('**/api/**', (route) => route.abort('connectionrefused'))
    await offlinePage.goto(PAGE_URL, { waitUntil: 'domcontentloaded' })
    await offlinePage.waitForSelector('header[data-ready="1"]', { timeout: 60_000 })
    await offlinePage.locator('[data-testid="composer-offline-banner"]').waitFor({ state: 'visible', timeout: 15_000 })
    assert.equal(await offlinePage.locator('[data-testid="copilot-send-btn"]').isDisabled(), true, 'Send button must be disabled offline')
    const draftMsg = 'Preserve this offline aerodynamic draft text!'
    await offlinePage.locator('[data-testid="copilot-input"]').fill(draftMsg)
    await offlinePage.locator('[data-testid="copilot-input"]').press('Enter')
    await delay(200)
    assert.equal(
      await offlinePage.locator('[data-testid="copilot-input"]').inputValue(),
      draftMsg,
      'Offline Enter must NEVER wipe the user draft',
    )
    // Open SettingsModal offline -> Local Preferences MUST work, Models tab shows offline banner + Reconnect
    await offlinePage.locator('[data-testid="workspace-overflow-btn"]').click()
    await offlinePage.locator('[data-testid="workspace-menu-settings"]').click()
    await offlinePage.locator('[data-testid="settings-local-panel"]').waitFor({ state: 'visible', timeout: 5_000 })
    await offlinePage.locator('[data-testid="settings-keymap-select"]').selectOption('openvsp')
    assert.equal(await offlinePage.locator('[data-testid="settings-keymap-select"]').inputValue(), 'openvsp')
    await offlinePage.locator('[data-testid="settings-tab-provider"]').click()
    await offlinePage.locator('[data-testid="settings-backend-offline"]').waitFor({ state: 'visible', timeout: 5_000 })
    await offlinePage.close()

    // Restore studio keymap on main page (localStorage shared across pages in context)
    await page.locator('[data-testid="topbar-shortcuts-btn"]').click()
    await page.locator('[data-testid="shortcuts-keymap-select"]').selectOption('studio')
    await page.keyboard.press('Escape')

    report.sections.e2_hci = { passed: true }
    console.log('[M3-2] PASS E2 Shortcuts, Keymap Conflict Fix, Offline Local Preferences & Draft Preservation')

    // =========================================================================
    // 3. E3: Dynamic Full-Parameter PinParamPicker (Multi-Section XSec_1/XSec_2
    //        Disambiguation) + Structured ui_context.pinned_parms + Live Token
    //        Telemetry & Context Window Gauge
    // =========================================================================
    console.log('[M3-3] Testing E3 Dynamic Multi-Section PinParamPicker + Live Token Telemetry...')

    // Insert a 2nd wing section via the real native FLTK WingGeom editor (Sect -> Insert) so XSec_1 & XSec_2 both exist!
    await page.locator('.geom-row', { hasText: /Wing/i }).first().dblclick()
    await page.locator('[data-testid="right-tab-params"]').click()
    const sectTab = page.locator('button', { hasText: /^Sect$/ }).first()
    await sectTab.waitFor({ state: 'visible', timeout: 10_000 })
    await sectTab.click()
    const insertBtn = page.locator('button', { hasText: /^Insert$/ }).first()
    await insertBtn.waitFor({ state: 'visible', timeout: 10_000 })
    await insertBtn.click()
    await delay(500)

    // Switch back to AI Copilot tab & create a fresh thread so token telemetry starts at 0 deterministically
    await page.locator('[data-testid="agent-open"]').click()
    await page.locator('[data-testid="copilot-thread-new-btn"]').click()
    await delay(400)
    await page.locator('[data-testid="pin-param-picker-btn"]').waitFor({ state: 'visible', timeout: 10_000 })
    await page.locator('[data-testid="pin-param-picker-btn"]').click()
    await page.locator('[data-testid="pin-param-picker-popover"]').waitFor({ state: 'visible', timeout: 10_000 })
    // Wait until dynamic discovery populates rows (not loading)
    await page.waitForFunction(
      () => document.querySelectorAll('.pin-picker-row').length > 25,
      null,
      { timeout: 15_000 },
    )
    const discoveredTotal = await page.locator('.pin-picker-row').count()
    assert.ok(discoveredTotal > 25, `Expected dynamic full-parameter discovery (>25 rows), got ${discoveredTotal}`)

    // Search "Sweep" -> MUST find BOTH XSec_1.Sweep and XSec_2.Sweep!
    await page.locator('[data-testid="pin-param-search"]').fill('Sweep')
    await delay(200)
    const xsec1Sweep = page.locator('.pin-picker-row[data-parm-group="XSec_1"][data-parm-name="Sweep"]').first()
    const xsec2Sweep = page.locator('.pin-picker-row[data-parm-group="XSec_2"][data-parm-name="Sweep"]').first()
    await xsec1Sweep.waitFor({ state: 'visible', timeout: 5_000 })
    await xsec2Sweep.waitFor({ state: 'visible', timeout: 5_000 })

    // Lock BOTH independently!
    await xsec1Sweep.click()
    await xsec2Sweep.click()
    await page.keyboard.press('Escape')

    // Verify InlineContextStrip displays BOTH distinct group-qualified chips
    const pinnedChips = page.locator('[data-testid="relay-bar"] .inline-ctx-chip.is-pinned')
    assert.equal(await pinnedChips.count(), 2, 'Locking XSec_1.Sweep & XSec_2.Sweep must create 2 distinct pinned chips')
    const chipTexts = await pinnedChips.allInnerTexts()
    assert.ok(chipTexts.some((t) => t.includes('XSec_1.Sweep')), `Expected XSec_1.Sweep chip, got ${JSON.stringify(chipTexts)}`)
    assert.ok(chipTexts.some((t) => t.includes('XSec_2.Sweep')), `Expected XSec_2.Sweep chip, got ${JSON.stringify(chipTexts)}`)

    // Send one turn against scripted provider emitting real OpenAI usage tokens
    provider.setPlan(() => ({
      content: ['Acknowledged XSec_1.Sweep and XSec_2.Sweep locks cleanly.'],
      usage: {
        prompt_tokens: 4400,
        completion_tokens: 600,
        total_tokens: 5000,
        prompt_tokens_details: { cached_tokens: 1100 },
      },
    }))

    const beforeTurns = capturedTurns.length
    await page.locator('[data-testid="copilot-input"]').fill('Confirm my multi-section pinned Sweep locks.')
    await page.locator('[data-testid="copilot-send-btn"]').click()

    for (let i = 0; i < 40 && capturedTurns.length <= beforeTurns; i++) await delay(250)
    assert.ok(capturedTurns.length > beforeTurns, 'Expected captured POST /turns')
    const sentBody = capturedTurns.at(-1).body
    const wirePins = sentBody.ui_context?.pinned_parms ?? []
    assert.equal(wirePins.length, 2, `Expected 2 structured pinned_parms in ui_context, got ${JSON.stringify(wirePins)}`)
    assert.ok(wirePins.some((p) => p.group === 'XSec_1' && p.parm === 'Sweep'))
    assert.ok(wirePins.some((p) => p.group === 'XSec_2' && p.parm === 'Sweep'))

    const threadId = await page.locator('[data-testid="copilot-thread-select"]').inputValue()
    await waitForThreadDone(AGENT_URL, threadId, 30_000)

    // Verify live token telemetry strip updated with 5.0k tok, 4% context occupancy, and USD cost!
    await page.waitForFunction(
      () => {
        const el = document.querySelector('[data-testid="copilot-token-total"]')
        return Boolean(el && /5\.0k|5000/.test(el.textContent || ''))
      },
      null,
      { timeout: 15_000 },
    )
    const ctxPct = await page.locator('[data-testid="copilot-ctx-pct"]').innerText()
    assert.equal(ctxPct.trim(), '4%', `Expected 4% context occupancy (4400 / 110000), got ${ctxPct}`)
    const estCost = await page.locator('[data-testid="copilot-est-cost"]').innerText()
    assert.equal(estCost.trim(), '$0.02', `Expected estimated cost $0.02 ($0.0170 rounded to 2dp), got ${estCost}`)

    // Expand telemetry breakdown drawer
    await page.locator('[data-testid="copilot-token-toggle"]').click()
    await page.locator('[data-testid="copilot-token-breakdown"]').waitFor({ state: 'visible', timeout: 5_000 })
    const breakdownText = await page.locator('[data-testid="copilot-token-breakdown"]').innerText()
    assert.ok(breakdownText.includes('4,400') && breakdownText.includes('600') && breakdownText.includes('25%'), `Unexpected breakdown: ${breakdownText}`)

    report.sections.e3_telemetry_pinpicker = {
      passed: true,
      discovered_parms: discoveredTotal,
      wire_pins: wirePins.map((p) => `${p.group}.${p.parm}`),
      ctx_pct: ctxPct.trim(),
      est_cost: estCost.trim(),
    }
    console.log(`[M3-3] PASS E3 Dynamic PinParamPicker (${discoveredTotal} parms, XSec_1 & XSec_2 distinct) + Live Token Telemetry (${ctxPct.trim()}, ${estCost.trim()})`)

    assert.equal(report.page_errors.length, 0, `Unexpected page errors: ${report.page_errors.join(' | ')}`)
    if (REPORT_JSON) writeFileSync(REPORT_JSON, JSON.stringify(report, null, 2))
    console.log('\nALL PHASE A M3 ACCEPTANCE CHECKS PASSED (ZERO MOCKS)!')
  } finally {
    await browser.close().catch(() => {})
    await provider.close().catch(() => {})
  }
}

main().catch((err) => {
  console.error('\nM3 ACCEPTANCE FAILED:', err)
  process.exit(1)
})
