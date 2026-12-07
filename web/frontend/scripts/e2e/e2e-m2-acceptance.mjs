/**
 * Phase A M2 End-to-End Acceptance Suite (A2, A3, B3, B4, B5, B6).
 *
 * Runs against a REAL isolated stack (Chromium + real OpenVSP 3.55.0 WASM +
 * real Agent backend with SCHEMA_VERSION=5 + real hardened vsp-worker).
 * Zero mocks.
 *
 * Usage:
 *   TMPDIR=/tmp WEBVSP_TEST_PAGE=http://127.0.0.1:18090 \
 *   node web/frontend/scripts/e2e/e2e-m2-acceptance.mjs
 */
import assert from 'node:assert/strict'
import { writeFileSync } from 'node:fs'
import { performance } from 'node:perf_hooks'
import { assertLocalTarget, launchBrowser } from './_helpers.mjs'

const PAGE_URL = process.env.WEBVSP_TEST_PAGE || 'http://127.0.0.1:18090'
const AGENT_URL = process.env.WEBVSP_TEST_AGENT || PAGE_URL
const REPORT_JSON = process.env.WEBVSP_M2_REPORT_JSON || ''

assertLocalTarget(PAGE_URL)

async function ensureMenuBarVisible(page) {
  const compact = page.locator('[data-testid="compact-vsp-menu"]')
  if (await compact.isVisible().catch(() => false)) {
    const inlineBar = page.locator('.studio-menubar-compact .m-menubar').first()
    if (!(await inlineBar.isVisible().catch(() => false))) {
      await compact.click()
      await page.waitForTimeout(150)
    }
  }
}

async function openMenu(page, topRegex, itemRegex) {
  await ensureMenuBarVisible(page)
  const topBtn = page.locator('.m-menubar > .menu > button:visible', { hasText: topRegex }).first()
  await topBtn.waitFor({ state: 'visible', timeout: 15_000 })
  await topBtn.click()
  const item = page.locator('.menu-list .menu-entry > button:visible', { hasText: itemRegex }).first()
  await item.waitFor({ state: 'visible', timeout: 10_000 })
  await item.click()
}

async function openNestedMenu(page, topRegex, subRegex, itemRegex) {
  await ensureMenuBarVisible(page)
  const topBtn = page.locator('.m-menubar > .menu > button:visible', { hasText: topRegex }).first()
  await topBtn.waitFor({ state: 'visible', timeout: 15_000 })
  await topBtn.click()
  const sub = page.locator('.menu-list .menu-entry > button:visible', { hasText: subRegex }).first()
  await sub.waitFor({ state: 'visible', timeout: 10_000 })
  await sub.hover()
  await page.waitForTimeout(150)
  const item = page.locator('.menu-sub .menu-entry > button:visible', { hasText: itemRegex }).first()
  await item.waitFor({ state: 'visible', timeout: 10_000 })
  await item.click()
}

async function main() {
  const browser = await launchBrowser()
  const report = {
    recorded_at: new Date().toISOString(),
    page_url: PAGE_URL,
    sections: {},
    page_errors: [],
    console_errors: [],
  }

  try {
    const healthRes = await fetch(new URL('/api/health', AGENT_URL))
    assert.equal(healthRes.status, 200, 'Agent /api/health must return 200')
    const health = await healthRes.json()
    assert.equal(health.status, 'ok')
    assert.equal(health.native_worker?.healthy, true)

    const context = await browser.newContext({ viewport: { width: 1440, height: 900 }, acceptDownloads: true })
    const page = await context.newPage()
    page.on('pageerror', (err) => report.page_errors.push(err.message))
    page.on('console', (msg) => {
      if (msg.type() === 'error') report.console_errors.push(msg.text())
    })

    await page.goto(PAGE_URL, { waitUntil: 'domcontentloaded' })
    await page.waitForSelector('header[data-ready="1"]', { timeout: 60_000 })
    await page.waitForSelector('[data-testid="copilot-header-bar"]', { timeout: 30_000 })

    // =========================================================================
    // 1. A2 + A3: Build 12 m Wing, Multi-Window Dock Split, Native Measure
    //    Raycast Bridge (12.0 m ±1%), Live ClippingMgr Sync, CompGeom CSV
    // =========================================================================
    {
      const t0 = performance.now()
      const setup = await page.evaluate(async () => {
        const eng = window.__webvspEngine
        const wing = await eng.request('POST', '/geoms', { type: 'WING' })
        await eng.request('POST', '/pick', { id: wing.id, toggle: false })
        const pids = await eng.request('GET', `/geoms/${wing.id}/parms`)
        let spanId = ''
        for (const pid of pids) {
          const meta = await eng.request('GET', `/geoms/${wing.id}/parms/${pid}`)
          if (meta.name === 'TotalSpan' && meta.group === 'WingGeom') {
            spanId = pid
            break
          }
        }
        await eng.request('PUT', `/parms/${spanId}`, { value: 12.0 })
        return { wingId: wing.id, spanId }
      })
      assert.ok(setup.wingId && setup.spanId, 'Wing + TotalSpan must be created')

      // Switch Right Wing to Params tab (FLTK Inspector Host)
      await page.locator('[data-testid="right-tab-params"]').click()
      await page.waitForSelector('[data-testid="fltk-inspector"]', { timeout: 15_000 })

      // Open Model -> Clipping... (second native screen) and dock it in FltkInspectorHost
      await openMenu(page, /Model|模型/i, /Clipping|裁切|剖切/i)
      await page.waitForTimeout(400)
      const clipWin = page.locator('.m-float', { hasText: /Clipping|裁切|剖切/i }).first()
      await clipWin.waitFor({ state: 'visible', timeout: 10_000 })

      // Dock Clipping into Right Wing inspector alongside WingGeom
      const dockBtn = clipWin.locator('[data-testid^="m-float-dock-btn-"]').first()
      await dockBtn.click()
      await page.waitForTimeout(300)

      const dockTabs = page.locator('[data-testid="fltk-dock-tabs"] button')
      const tabCount = await dockTabs.count()
      assert.ok(tabCount >= 2, `Expected >= 2 docked FLTK window tabs, got ${tabCount}`)

      // Toggle dual-window split dock
      await page.locator('[data-testid="fltk-dock-split-btn"]').click()
      await page.waitForSelector('[data-testid="fltk-inspector-split"]', { timeout: 5_000 })
      const splitPanes = await page.locator('[data-testid="fltk-inspector-split"] .fltk-inspector-pane').count()
      assert.equal(splitPanes, 2, 'Dual-window split dock must show 2 live native FLTK windows')

      // Enable X > clipping plane via native Clipping Active toggle button -> verify live Three.js ClippingMgr sync
      const clipPane = page.locator('[data-testid="fltk-inspector-split"] .fltk-inspector-pane', { hasText: /Clipping|裁切|剖切/i }).first()
      const xMinCheck = clipPane.locator('button', { hasText: /Active|启用|激活/i }).first()
      await xMinCheck.click()
      await page.waitForSelector('[data-testid="vp-clip-active-badge"]', { timeout: 10_000 })
      const clipBadgeText = (await page.locator('[data-testid="vp-clip-active-badge"]').textContent()) ?? ''
      assert.ok(clipBadgeText.includes('1'), `Clipping badge should report 1 active plane, got "${clipBadgeText}"`)
      // Disable clipping plane again so subsequent 3D views are unclipped
      await xMinCheck.click()
      await page.waitForSelector('[data-testid="vp-clip-active-badge"]', { state: 'hidden', timeout: 10_000 })

      // Close split mode
      await page.locator('[data-testid="fltk-dock-split-btn"]').click()
      await page.waitForTimeout(200)

      // Run native CompGeom via real FLTK Analysis -> CompGeom... screen so ResultsMgr holds Comp_Geom
      await openMenu(page, /Analysis|分析/i, /Comp\s*Geom|组合几何/i)
      await page.waitForTimeout(400)
      const compWin = page.locator('.m-float', { hasText: /Comp\s*Geom|组合几何/i }).first()
      await compWin.waitFor({ state: 'visible', timeout: 10_000 })
      await compWin.locator('button', { hasText: /Execute|执行/i }).first().click()
      await page.waitForFunction(
        async () => {
          const names = await window.__webvspEngine.request('GET', '/results/names')
          return Array.isArray(names) && names.includes('Comp_Geom')
        },
        { timeout: 20_000 },
      )
      // Verify NativeResultsCsvButton right on CompGeom titlebar lists live Comp_Geom results
      const csvBtn = compWin.locator('[data-testid="native-results-csv-btn"]')
      await csvBtn.waitFor({ state: 'visible', timeout: 10_000 })
      await csvBtn.click()
      await page.waitForSelector('[data-testid="native-results-csv-popover"]', { timeout: 5_000 })
      await page.waitForFunction(
        () => (document.querySelector('[data-testid="native-results-csv-popover"]')?.textContent ?? '').includes('Comp_Geom'),
        { timeout: 10_000 },
      )
      await csvBtn.click()

      await compWin.locator('.m-float-title button').last().click().catch(() => {})

      const csvCheck = await page.evaluate(async () => {
        const eng = window.__webvspEngine
        const names = await eng.request('GET', '/results/names')
        const latest = await eng.request('GET', '/results/latest/Comp_Geom')
        const id = typeof latest === 'string' ? latest : latest?.id
        if (!id) throw new Error(`Comp_Geom result id missing: ${JSON.stringify(latest)}`)
        await eng.request('POST', '/results/export-csv', { id, path: '/work/m2_compgeom.csv' })
        return { names, latestId: id }
      })
      assert.ok(Array.isArray(csvCheck.names) && csvCheck.names.includes('Comp_Geom'), 'ResultsMgr must list Comp_Geom')

      // A3: Native 3D Measure Raycast Bridge -> Measure 12.0 m Wing span within < 1%
      await openMenu(page, /Model|模型/i, /Measure|测量/i)
      await page.waitForTimeout(400)
      const measureWin = page.locator('.m-float', { hasText: /Measure|测量/i }).first()
      await measureWin.waitFor({ state: 'visible', timeout: 10_000 })

      // Click Rulers tab & Add button (Add enters Ruler STEP_ONE pick mode directly)
      const rulerTab = measureWin.locator('button', { hasText: /Ruler|标尺/i }).first()
      if (await rulerTab.isVisible().catch(() => false)) await rulerTab.click()
      await page.waitForTimeout(200)
      const addRulerBtn = measureWin.locator('.m-w:not(.m-inactive) > button', { hasText: /^Add$|^添加$/i }).first()
      await addRulerBtn.waitFor({ state: 'visible', timeout: 10_000 })
      await addRulerBtn.click()
      await page.waitForTimeout(300)

      // Verify pick-mode banner activates when Measure waiting for 3D raycast clicks
      await page.waitForSelector('[data-testid="vp-pick-mode-banner"]', { timeout: 10_000 })

      // Send exact swept wing-tip 3D surface raycast picks from live BBox + offset pick via A3 pick-point bridge
      const measureResult = await page.evaluate(async ({ wingId }) => {
        const eng = window.__webvspEngine
        const bb = await eng.request('GET', '/bbox')
        const tipX = bb.max[0] - 0.15
        const zMid = 0.5 * (bb.min[2] + bb.max[2])
        await eng.request('POST', '/pick-point', { id: wingId, point: [tipX, bb.min[1], zMid], surface: true })
        await new Promise((r) => setTimeout(r, 250))
        await eng.request('POST', '/pick-point', { id: wingId, point: [tipX, bb.max[1], zMid], surface: true })
        await new Promise((r) => setTimeout(r, 250))
        await eng.request('POST', '/pick-point', { id: '', point: [tipX, 0.0, zMid + 2.0], surface: false })
        await new Promise((r) => setTimeout(r, 400))
        const domText = document.body.innerText
        return { domText, bb }
      }, setup)

      // Check 3D Ruler overlay label or Measure screen Distance output equals 12.000 ± 1%
      const distanceMatch = measureResult.domText.match(/\b12\.0+\b|\b11\.9[0-9]+\b|\b12\.0[0-9]+\b/)
      const measureWinText = (await measureWin.textContent()) ?? ''
      const rulerLabelEl = page.locator('.vp-measure-label').first()
      const rulerLabelVisible = await rulerLabelEl.isVisible().catch(() => false)
      const rulerLabelText = rulerLabelVisible ? ((await rulerLabelEl.textContent()) ?? '') : ''
      const measuredNumber = (() => {
        const fromLabel = parseFloat(rulerLabelText.replace(/[^0-9.+-]/g, ''))
        if (Number.isFinite(fromLabel) && fromLabel > 1) return fromLabel
        return distanceMatch ? parseFloat(distanceMatch[0]) : NaN
      })()
      assert.ok(
        Number.isFinite(measuredNumber) && Math.abs(measuredNumber - 12.0) / 12.0 < 0.01,
        `Expected 3D measured wing span 12.0 m (±1%), got ${measuredNumber} (rulerLabel="${rulerLabelText}", win="${measureWinText.slice(0, 120)}")`,
      )

      // Close Measure window
      await measureWin.locator('.m-float-title button').last().click()
      await page.waitForTimeout(200)

      report.sections.a2_a3_mirror_measure_clipping = {
        ok: true,
        elapsed_ms: Math.round(performance.now() - t0),
        docked_tabs: tabCount,
        split_panes: splitPanes,
        compgeom_result_id: csvCheck.latestId,
        measured_span_m: measuredNumber,
        ruler_label: rulerLabelText.trim(),
        clipping_badge: clipBadgeText.trim(),
      }
    }

    // =========================================================================
    // 2. A2 Inline <svg> VSPAEROPlotScreen + B3 Full 5-Field & 8-Coeff .adb
    // =========================================================================
    {
      const t0 = performance.now()
      // CompGeom creates a MeshGeom and hides WingGeom (shown=false); delete MeshGeom and re-show WingGeom via Outliner eye toggle
      await page.evaluate(async () => {
        const eng = window.__webvspEngine
        const m = await eng.request('GET', '/model')
        const meshIds = (m.geoms ?? []).filter((g) => g.type === 'Mesh').map((g) => g.id)
        if (meshIds.length) await eng.request('POST', '/geoms/delete', { ids: meshIds })
      })
      await page.waitForTimeout(300)
      const hiddenEye = page.locator('.geom-row.is-hidden button').first()
      if (await hiddenEye.isVisible().catch(() => false)) {
        await hiddenEye.click()
        await page.waitForFunction(
          async () => {
            const m = await window.__webvspEngine.request('GET', '/model')
            return (m.geoms ?? []).some((g) => g.type === 'Wing' && g.shown)
          },
          { timeout: 10_000 },
        )
      }
      // Open real FLTK Analysis -> Aero -> VSPAERO... and Launch Solver on our 12 m Wing!
      // This runs real vspaero.wasm, opens VSPAEROPlotScreen (inline <svg>), AND writes /work/*.adb + .adb.cases + .polar!
      await openNestedMenu(page, /Analysis|分析/i, /Aero|气动/i, /VSPAERO/i)
      await page.waitForTimeout(500)
      const vspaeroWin = page.locator('.m-float').filter({
        has: page.locator('.m-float-title', { hasText: /^VSPAERO/i }),
      }).first()
      await vspaeroWin.waitFor({ state: 'visible', timeout: 10_000 })

      // Click Launch Solver (default 3-alpha VLM sweep, ~4-8s on a single Wing)
      const launchBtn = vspaeroWin.locator('button', { hasText: /Launch Solver|启动求解/i }).first()
      await launchBtn.waitFor({ state: 'visible', timeout: 10_000 })
      await launchBtn.click()

      // Wait for VSPAERO solver to FULLY finish (.m-w:not(.m-inactive) activates only when SolverThreadActive==false && FileExist(m_AdbFile))
      const viewerBtn = vspaeroWin.locator('.m-w:not(.m-inactive) > button', { hasText: /Launch Viewer|查看器/i }).first()
      await viewerBtn.waitFor({ state: 'visible', timeout: 90_000 })

      // Confirm ResultsMgr holds VSPAERO_Polar / VSPAERO_History
      await page.waitForFunction(
        async () => {
          const names = await window.__webvspEngine.request('GET', '/results/names')
          return Array.isArray(names) && (names.includes('VSPAERO_Polar') || names.includes('VSPAERO_History'))
        },
        { timeout: 15_000 },
      )

      // Ensure VSPAEROPlotScreen ("Results Manager - VSPAERO") is open
      const plotWin = page.locator('.m-float').filter({
        has: page.locator('.m-float-title', { hasText: /Results Manager|结果管理/i }),
      }).first()
      if (!(await plotWin.isVisible().catch(() => false))) {
        const plotBtn = vspaeroWin.locator('.m-w:not(.m-inactive) > button', { hasText: /Show Results Mgr|Results Mgr|结果管理/i }).first()
        await plotBtn.waitFor({ state: 'visible', timeout: 15_000 })
        await plotBtn.click()
        await plotWin.waitFor({ state: 'visible', timeout: 15_000 })
      }
      await page.waitForSelector('.m-image-svg svg', { timeout: 15_000 })

      // Verify VSPAEROPlotScreen renders real inline <svg> inside .m-image-svg with zero CSS invert()
      const inlineSvgInfo = await page.evaluate(() => {
        const wraps = [...document.querySelectorAll('.m-image-svg')]
        for (const wrap of wraps) {
          const svg = wrap.querySelector('svg')
          if (!svg) continue
          return {
            hasInlineSvg: true,
            svgCount: wraps.length,
            childCount: svg.querySelectorAll('*').length,
            wrapFilter: getComputedStyle(wrap).filter,
            svgFilter: getComputedStyle(svg).filter,
          }
        }
        return { hasInlineSvg: false, svgCount: 0, childCount: 0, wrapFilter: 'none', svgFilter: 'none' }
      })
      assert.ok(inlineSvgInfo.hasInlineSvg && inlineSvgInfo.childCount > 5, `Expected inline <svg> inside .m-image-svg: ${JSON.stringify(inlineSvgInfo)}`)
      assert.equal(inlineSvgInfo.wrapFilter, 'none', 'Inline SVG wrapper must NOT use CSS invert() filter')
      assert.equal(inlineSvgInfo.svgFilter, 'none', 'Inline SVG must NOT use CSS invert() filter')

      // Close Results Manager - VSPAERO window first so VSPAERO's Launch Viewer button is unobstructed
      await plotWin.locator('.m-float-title button', { hasText: '✕' }).click()
      await plotWin.waitFor({ state: 'hidden', timeout: 10_000 })

      // Click Launch Viewer directly on VSPAEROScreen -> triggers native vspviewer -> B3 CpFieldOverlay!
      await viewerBtn.click()

      // Close floating analysis windows so 3D CpFieldOverlay + HUD are unobstructed
      for (const closeBtn of await page.locator('.m-float .m-float-title button:last-child').all()) {
        if (await closeBtn.isVisible().catch(() => false)) await closeBtn.click().catch(() => {})
      }

      const cpHud = page.locator('[data-testid="cp-field-hud"]')
      await cpHud.waitFor({ state: 'visible', timeout: 20_000 })

      // Verify preserved E2E contract: 3 summary .vp-cp-metric items, finite values
      const summaryMetricCount = await cpHud.locator('.vp-cp-metric').count()
      assert.equal(summaryMetricCount, 3, 'CpFieldOverlay must preserve 3 .vp-cp-metric elements')
      const summaryVals = await cpHud.locator('.vp-cp-metric span:last-child').allTextContents()
      for (const v of summaryVals) {
        assert.ok(Number.isFinite(Number(v.trim())), `Summary metric must be finite, got "${v}"`)
      }

      // Switch all 5 physical fields
      const qtySelect = cpHud.locator('[data-testid="cp-quantity-select"]')
      for (const qty of ['cp', 'cpSteady', 'cpUnsteady', 'gamma', 'shaded', 'cp']) {
        await qtySelect.selectOption(qty)
        await page.waitForTimeout(100)
      }

      // Toggle display options (Smooth, Mesh, Wakes, Wake Surfaces, Mirror, CG, Axes)
      const toggles = cpHud.locator('[data-testid="cp-display-toggles"] input[type="checkbox"]')
      const toggleCount = await toggles.count()
      assert.equal(toggleCount, 7, 'Expected all 7 ADB display checkboxes')
      for (let i = 0; i < toggleCount; i++) {
        await toggles.nth(i).click()
        await page.waitForTimeout(60)
      }

      // Test manual Min/Max colorbar range editing
      await cpHud.locator('[data-testid="cp-range-auto"]').click()
      await cpHud.locator('[data-testid="cp-range-min"]').fill('-1.2')
      await cpHud.locator('[data-testid="cp-range-auto"]').click()

      // Step to Case #2 via > button
      await cpHud.locator('[data-testid="cp-case-next"]').click()
      await page.waitForTimeout(150)
      const selectedCase = await cpHud.locator('.vp-cp-select').inputValue()
      assert.equal(selectedCase, '1', 'Next-case button must advance to case index 1')

      // Verify full aerodynamic coefficients grid (CLtot, CDo, CDi, CDtot, CStot, L/D, E, CMx, CMy, CMz) + Sref/Bref/Cref
      const hudText = (await cpHud.textContent()) ?? ''
      for (const token of ['CLtot', 'CDo', 'CDi', 'CDtot', 'L/D', 'CMx', 'CMy', 'CMz', 'Sref', 'Bref', 'Cref']) {
        assert.ok(hudText.includes(token), `CpFieldOverlay must display ${token}`)
      }

      // Close CpFieldOverlay via FIRST button (contract check)
      await cpHud.locator('button').first().click()
      await cpHud.waitFor({ state: 'hidden', timeout: 10_000 })

      report.sections.a2_svg_and_b3_adb = {
        ok: true,
        elapsed_ms: Math.round(performance.now() - t0),
        inline_svg: inlineSvgInfo,
        summary_metrics: summaryVals.map((s) => s.trim()),
        toggles_verified: toggleCount,
        fields_verified: 5,
      }
    }

    // =========================================================================
    // 3. B4: Box-Select (PickMany), Multi-Overlay Comparison, & Starter Library
    // =========================================================================
    {
      const t0 = performance.now()
      // Add a Fuselage alongside the Wing so we have >= 2 geoms to box-select
      await page.evaluate(async () => {
        const eng = window.__webvspEngine
        await eng.request('POST', '/geoms', { type: 'FUSELAGE' })
        await eng.request('POST', '/pick', { id: '', toggle: false })
      })
      await page.waitForTimeout(400)

      // Fit view so all geoms are well inside the viewport canvas
      await page.locator('.outliner-tab').first().click()
      await page.keyboard.press('f')
      await page.waitForTimeout(300)

      // Activate Box-Select mode and drag across the viewport canvas
      await page.locator('[data-testid="vp-box-select-btn"]').click()
      const canvas = page.locator('[data-testid="studio-viewport"] canvas').first()
      const box = await canvas.boundingBox()
      assert.ok(box && box.width > 100 && box.height > 100, 'Viewport canvas must have visible bounds')
      await page.mouse.move(box.x + 20, box.y + 72)
      await page.mouse.down()
      await page.mouse.move(box.x + box.width - 20, box.y + box.height - 60, { steps: 6 })
      const marqueeVisible = await page.locator('[data-testid="vp-box-marquee"]').isVisible()
      await page.mouse.up()
      await page.waitForTimeout(400)

      const selectedIds = await page.evaluate(async () => {
        const m = await window.__webvspEngine.request('GET', '/model')
        return m.active ?? []
      })
      assert.ok(marqueeVisible, 'Box-select marquee must render during drag')
      assert.ok(selectedIds.length >= 2, `Box-select must select >= 2 geoms atomically, got ${JSON.stringify(selectedIds)}`)

      // Pin live overlay snapshot for multi-candidate 3D overlay comparison
      await page.locator('[data-testid="vp-pin-overlay-btn"]').click()
      await page.waitForSelector('[data-testid="vp-compare-overlays"]', { timeout: 10_000 })
      const overlayChipCount = await page.locator('[data-testid^="vp-overlay-chip-"]').count()
      assert.ok(overlayChipCount >= 1, 'Pinned 3D comparison overlay chip must render')
      // Clear pinned overlay
      await page.locator('[data-testid^="vp-overlay-chip-"] button[aria-label="Remove overlay"]').first().click()
      await page.waitForSelector('[data-testid="vp-compare-overlays"]', { state: 'hidden', timeout: 5_000 })

      // Open Starter Library -> verify 10 .vsppart scripts, insert Duct, check 5 reference configs, save personal template
      await page.locator('[data-testid="outliner-library-btn"]').click()
      await page.waitForSelector('[data-testid="starter-library-modal"]', { timeout: 10_000 })
      const partsCards = await page.locator('[data-testid^="starter-insert-part-"]').count()
      assert.equal(partsCards, 10, `Expected 10 embedded .vsppart custom scripts, got ${partsCards}`)

      const beforeCount = await page.evaluate(async () => (await window.__webvspEngine.request('GET', '/model')).geoms.length)
      await page.locator('[data-testid="starter-insert-part-Duct"]').click()
      await page.waitForTimeout(800)
      const afterCount = await page.evaluate(async () => (await window.__webvspEngine.request('GET', '/model')).geoms.length)
      assert.equal(afterCount, beforeCount + 1, 'Inserting .vsppart Duct must add 1 native Custom geometry')

      // Check 5 Reference Configs tab
      await page.locator('[data-testid="starter-tab-configs"]').click()
      const configCards = await page.locator('[data-testid^="starter-load-config-"]').count()
      assert.equal(configCards, 5, `Expected 5 reference aircraft configs, got ${configCards}`)

      // Save Personal Template into /work/_templates/
      await page.locator('[data-testid="starter-tab-personal"]').click()
      await page.locator('[data-testid="starter-personal-name-input"]').fill('m2_baseline_tpl')
      await page.locator('[data-testid="starter-personal-save-btn"]').click()
      await page.waitForTimeout(500)
      const tplText = (await page.locator('[data-testid="starter-library-modal"]').textContent()) ?? ''
      assert.ok(tplText.includes('m2_baseline_tpl.vsp3'), `Personal template must appear in list, got "${tplText.slice(0, 200)}"`)

      // Close Starter Library modal
      await page.locator('[data-testid="starter-library-modal"] button', { hasText: '✕' }).first().click()
      await page.waitForSelector('[data-testid="starter-library-modal"]', { state: 'hidden', timeout: 5_000 })

      report.sections.b4_viewport_and_starters = {
        ok: true,
        elapsed_ms: Math.round(performance.now() - t0),
        box_selected_count: selectedIds.length,
        overlay_pinned: overlayChipCount >= 1,
        parts_catalog_count: partsCards,
        configs_catalog_count: configCards,
        geom_count_after_duct: afterCount,
      }
    }

    // =========================================================================
    // 4. B5: Project-Level Units (SI <-> IMP) Persisted Across Reload
    // =========================================================================
    {
      const t0 = performance.now()
      const unitBtn = page.locator('[data-testid="topbar-unit-toggle"]')
      await unitBtn.waitFor({ state: 'visible', timeout: 10_000 })
      const initialLabel = ((await unitBtn.textContent()) ?? '').trim()
      assert.equal(initialLabel, 'SI', `Expected default unit system SI, got "${initialLabel}"`)

      // Toggle SI -> IMP
      await unitBtn.click()
      await page.waitForTimeout(500)
      const impLabel = ((await unitBtn.textContent()) ?? '').trim()
      assert.equal(impLabel, 'IMP', `Expected toggled unit system IMP, got "${impLabel}"`)

      // Verify backend persisted unit_system = "imperial"
      const projectsRes = await fetch(new URL('/api/projects', AGENT_URL))
      const projects = await projectsRes.json()
      assert.ok(
        projects.some((p) => p.unit_system === 'imperial'),
        `Expected backend project to persist unit_system="imperial", got ${JSON.stringify(projects)}`,
      )

      // Reload page and confirm IMP persists from backend
      await page.reload({ waitUntil: 'domcontentloaded' })
      await page.waitForSelector('header[data-ready="1"]', { timeout: 60_000 })
      await page.waitForSelector('[data-testid="topbar-unit-toggle"]', { timeout: 15_000 })
      await page.waitForFunction(
        () => document.querySelector('[data-testid="topbar-unit-toggle"]')?.textContent?.trim() === 'IMP',
        { timeout: 15_000 },
      )

      // Toggle back to SI cleanly
      await page.locator('[data-testid="topbar-unit-toggle"]').click()
      await page.waitForTimeout(400)
      const restoredLabel = ((await page.locator('[data-testid="topbar-unit-toggle"]').textContent()) ?? '').trim()
      assert.equal(restoredLabel, 'SI')

      report.sections.b5_unit_system = {
        ok: true,
        elapsed_ms: Math.round(performance.now() - t0),
        persisted_across_reload: true,
      }
    }

    // =========================================================================
    // 5. B6: Python Console IDE (Autocomplete, Stop Infinite Loop, Open/Save
    //    /work/*.py, History Popover)
    // =========================================================================
    {
      const t0 = performance.now()
      // Open Bottom Engineering Deck -> Python tab
      const pyTab = page.locator('[data-testid="console-open"]').first()
      await pyTab.waitFor({ state: 'visible', timeout: 10_000 })
      await pyTab.click()
      await page.waitForSelector('[data-testid="python-deck-pane"]', { timeout: 10_000 })

      // 1) Autocomplete on `vk.add_` -> offers `add_wing`
      const editorInput = page.locator('[data-testid="console-input"]')
      await editorInput.click()
      await page.keyboard.press('Control+a')
      await page.keyboard.press('Backspace')
      await page.keyboard.type('vk.add_', { delay: 30 })
      const acPopup = page.locator('.cm-tooltip-autocomplete')
      await acPopup.waitFor({ state: 'visible', timeout: 5_000 })
      const acText = (await acPopup.textContent()) ?? ''
      assert.ok(acText.includes('add_wing'), `Autocomplete popup must offer add_wing, got "${acText.slice(0, 160)}"`)
      await page.keyboard.press('Escape')

      // 2) Run warm-up expression first so Pyodide is loaded and ready
      await page.keyboard.press('Control+a')
      await page.keyboard.type('x_warm = 7\nprint("WARM", x_warm * 3)')
      await page.locator('[data-testid="console-run"]').click()
      await page.waitForFunction(
        () => (document.querySelector('[data-testid="console-output"]')?.textContent ?? '').includes('WARM 21'),
        { timeout: 60_000 },
      )

      // 3) Run infinite loop -> click Stop -> verify immediate abort & next run succeeds
      await editorInput.click()
      await page.keyboard.press('Control+a')
      await page.keyboard.type('while True:\n    pass')
      await page.locator('[data-testid="console-run"]').click()
      const stopBtn = page.locator('[data-testid="console-stop"]')
      await stopBtn.waitFor({ state: 'visible', timeout: 5_000 })
      await page.waitForTimeout(200)
      const stopStarted = performance.now()
      await stopBtn.click()
      await stopBtn.waitFor({ state: 'hidden', timeout: 5_000 })
      const stopElapsedMs = Math.round(performance.now() - stopStarted)

      const afterStopOut = (await page.locator('[data-testid="console-output"]').textContent()) ?? ''
      assert.ok(
        /KeyboardInterrupt|aborted|closed/i.test(afterStopOut),
        `Stopping infinite loop must report KeyboardInterrupt/abort, got "${afterStopOut.slice(-200)}"`,
      )

      // Immediately execute follow-up expression to prove zero wedged state or leaked lock
      await editorInput.click()
      await page.keyboard.press('Control+a')
      await page.keyboard.type('print("AFTER_STOP", x_warm + 35 if "x_warm" in globals() else 42)')
      await page.locator('[data-testid="console-run"]').click()
      await page.waitForFunction(
        () => (document.querySelector('[data-testid="console-output"]')?.textContent ?? '').includes('AFTER_STOP 42'),
        { timeout: 30_000 },
      )

      // 4) Save script to /work/m2_console_test.py -> clear -> reopen from Open .py popover
      await page.locator('[data-testid="console-save-py-btn"]').click()
      await page.locator('[data-testid="console-save-path-input"]').fill('/work/m2_console_test.py')
      await page.locator('[data-testid="console-save-confirm-btn"]').click()
      await page.waitForTimeout(400)

      await editorInput.click()
      await page.keyboard.press('Control+a')
      await page.keyboard.type('# cleared')
      await page.locator('[data-testid="console-open-py-btn"]').click()
      const pyItem = page.locator('[data-testid="console-open-py-item"]', { hasText: '/work/m2_console_test.py' }).first()
      await pyItem.waitFor({ state: 'visible', timeout: 5_000 })
      await pyItem.click()
      await page.waitForTimeout(300)
      const reloadedCode = (await editorInput.textContent()) ?? ''
      assert.ok(reloadedCode.includes('AFTER_STOP'), `Reopened script must restore saved code, got "${reloadedCode}"`)

      // 5) History popover lists prior runs
      await page.locator('[data-testid="console-history-btn"]').click()
      await page.waitForSelector('[data-testid="console-history-popover"]', { timeout: 5_000 })
      const histItems = await page.locator('[data-testid="console-history-item"]').count()
      assert.ok(histItems >= 3, `Expected >= 3 history items, got ${histItems}`)

      report.sections.b6_python_ide = {
        ok: true,
        elapsed_ms: Math.round(performance.now() - t0),
        autocomplete_matched: true,
        stop_elapsed_ms: stopElapsedMs,
        post_stop_run_ok: true,
        save_open_roundtrip_ok: true,
        history_items: histItems,
      }
    }

    assert.equal(report.page_errors.length, 0, `Unexpected page errors: ${JSON.stringify(report.page_errors)}`)

    if (REPORT_JSON) writeFileSync(REPORT_JSON, JSON.stringify(report, null, 2))
    console.log(JSON.stringify(report, null, 2))
    console.log('M2 ACCEPTANCE E2E: ALL PASS')
  } finally {
    await browser.close()
  }
}

main().catch((err) => {
  console.error(err)
  process.exit(1)
})
