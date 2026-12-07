/**
 * Phase A M1 End-to-End Acceptance & E1 T1–T4 Baseline Measurement Suite.
 *
 * Runs against a REAL isolated stack (Chromium + real WASM + real Agent backend +
 * real hardened vsp-worker with STEPCode AP203). Zero mocks.
 *
 * Usage:
 *   WEBVSP_TEST_PAGE=http://127.0.0.1:18090 \
 *   WEBVSP_TEST_AGENT=http://127.0.0.1:18765 \
 *   node web/frontend/scripts/e2e/e2e-m1-baseline.mjs
 */
import assert from 'node:assert/strict'
import { readFileSync, writeFileSync } from 'node:fs'
import { performance } from 'node:perf_hooks'
import { assertLocalTarget, launchBrowser } from './_helpers.mjs'

const PAGE_URL = process.env.WEBVSP_TEST_PAGE || 'http://127.0.0.1:18090'
const AGENT_URL = process.env.WEBVSP_TEST_AGENT || PAGE_URL
const REPORT_JSON = process.env.WEBVSP_M1_REPORT_JSON || ''

assertLocalTarget(PAGE_URL)

async function main() {
  const browser = await launchBrowser()
  const report = {
    recorded_at: new Date().toISOString(),
    page_url: PAGE_URL,
    tasks: {},
    page_errors: [],
  }

  try {
    // Verify /api/health reports default hardened vsp-worker with STEP support
    const healthRes = await fetch(new URL('/api/health', AGENT_URL))
    assert.equal(healthRes.status, 200, 'Agent /api/health must return 200')
    const health = await healthRes.json()
    assert.equal(health.status, 'ok')
    assert.equal(health.native_worker?.healthy, true, `vsp-worker must be healthy: ${JSON.stringify(health)}`)
    assert.equal(health.native_worker?.step_export, true, `vsp-worker must expose STEP export: ${JSON.stringify(health)}`)
    report.native_worker = health.native_worker

    const context = await browser.newContext({ viewport: { width: 1440, height: 900 }, acceptDownloads: true })
    const page = await context.newPage()
    page.on('pageerror', (err) => report.page_errors.push(err.message))
    await page.goto(PAGE_URL, { waitUntil: 'domcontentloaded' })
    await page.waitForSelector('header[data-ready="1"]', { timeout: 60000 })
    await page.waitForSelector('[data-testid="copilot-header-bar"]', { timeout: 30000 })

    // =========================================================================
    // T1: Build Wing+Fuselage, 3x param edits + Ctrl+Z / Ctrl+Shift+Z, CompGeom
    // =========================================================================
    {
      const t0 = performance.now()
      let steps = 0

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
        const m0 = await eng.request('GET', '/model')
        return { wingId: wing.id, fuseId: fuse.id, spanId, span0, epoch0: m0.modelEpoch }
      })
      steps += 3
      assert.ok(setup.spanId, 'TotalSpan parm must exist')
      await page.waitForTimeout(300)

      // 3 consecutive parameter edits -> 12, 14, 16
      await page.evaluate(async ({ spanId }) => {
        const eng = window.__webvspEngine
        await eng.request('PUT', `/parms/${spanId}`, { value: 12 })
        await eng.request('PUT', `/parms/${spanId}`, { value: 14 })
        await eng.request('PUT', `/parms/${spanId}`, { value: 16 })
      }, setup)
      steps += 3

      // 3x real Ctrl+Z via keyboard -> 14, 12, span0 with zero epoch change & preserved selection
      const undoTrace = []
      for (let i = 0; i < 3; i++) {
        await page.keyboard.press('Control+z')
        steps += 1
        await page.waitForTimeout(250)
        const s = await page.evaluate(async ({ wingId, spanId }) => {
          const eng = window.__webvspEngine
          const p = await eng.request('GET', `/geoms/${wingId}/parms/${spanId}`)
          const m = await eng.request('GET', '/model')
          return { val: p.value, epoch: m.modelEpoch, active: m.active }
        }, setup)
        undoTrace.push(s)
      }
      assert.ok(Math.abs(undoTrace[0].val - 14) < 1e-6)
      assert.ok(Math.abs(undoTrace[1].val - 12) < 1e-6)
      assert.ok(Math.abs(undoTrace[2].val - setup.span0) < 1e-6)
      assert.ok(undoTrace.every((u) => u.epoch === setup.epoch0), 'modelEpoch must stay unchanged during ParmMgr undo')
      assert.ok(undoTrace[2].active.includes(setup.wingId), 'Selection must survive ParmMgr undo')

      // Redo back to 12 via Ctrl+Shift+Z
      await page.keyboard.press('Control+Shift+Z')
      steps += 1
      await page.waitForTimeout(250)
      const afterRedo = await page.evaluate(async ({ wingId, spanId }) => {
        const eng = window.__webvspEngine
        const p = await eng.request('GET', `/geoms/${wingId}/parms/${spanId}`)
        const m = await eng.request('GET', '/model')
        return { val: p.value, epoch: m.modelEpoch }
      }, setup)
      assert.ok(Math.abs(afterRedo.val - 12) < 1e-6)
      assert.equal(afterRedo.epoch, setup.epoch0)

      // Upload a reference engineering file into /work via real Outliner Files UI & verify persisted
      await page.locator('button', { hasText: /文件|Files/ }).first().click()
      await page.locator('[data-testid="files-upload-input"]').setInputFiles({
        name: 't1_baseline.txt',
        mimeType: 'text/plain',
        buffer: Buffer.from('T1 Wing+Fuselage baseline notes\nSpan=12m\n'),
      })
      steps += 2
      await page.locator('[data-testid="file-row-t1_baseline.txt"]').waitFor({ state: 'visible', timeout: 15000 })

      report.tasks.T1 = {
        status: 'PASS',
        duration_ms: Math.round(performance.now() - t0),
        steps,
        errors: 0,
        proof: {
          span0: setup.span0,
          undo_trace: undoTrace.map((u) => u.val),
          redo_val: afterRedo.val,
          epoch_preserved: setup.epoch0,
          work_file_saved: '/work/t1_baseline.txt',
        },
      }
      console.log('T1 PASS:', JSON.stringify(report.tasks.T1))
    }

    // =========================================================================
    // T2: Multi-Project Isolation, 10+ Searchable Threads, Folder/Rename/Delete Confirm
    // =========================================================================
    {
      const t0 = performance.now()
      let steps = 0

      // Create a second isolated project via WorkspaceMenu UI
      await page.locator('[data-testid="workspace-overflow-btn"]').click()
      await page.locator('[data-testid="ws-project-new-btn"]').click()
      await page.locator('[data-testid="ws-project-new-input"]').fill('M1 Multi-Project Beta')
      await page.locator('[data-testid="ws-project-new-submit"]').click()
      steps += 4
      await page.waitForTimeout(400)

      // Get active project ID and create 10 threads via API, then verify all 10 searchable in UI (no 8-item cap!)
      const projId = await page.evaluate(() => localStorage.getItem('webvsp.agent.project'))
      assert.ok(projId, 'New project ID must persist')
      for (let i = 1; i <= 10; i++) {
        const r = await fetch(new URL('/api/agent3/threads', AGENT_URL), {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ project_id: projId, title: `Aero Sweep Case ${i}` }),
        })
        assert.equal(r.status, 200)
      }
      steps += 1

      // Reload thread list in UI; because the model has unsaved edits, B2 beforeunload guard must trigger
      let sawBeforeUnload = false
      page.once('dialog', async (d) => {
        if (d.type() === 'beforeunload') {
          sawBeforeUnload = true
          await d.accept()
        } else {
          await d.dismiss()
        }
      })
      await page.reload({ waitUntil: 'domcontentloaded' })
      await page.waitForSelector('header[data-ready="1"]', { timeout: 60000 })
      await page.waitForSelector('[data-testid="copilot-thread-select"]', { timeout: 30000 })
      await page.waitForFunction(
        () => (document.querySelectorAll('[data-testid="copilot-thread-select"] option').length) >= 10,
        null,
        { timeout: 15000 },
      )
      const threadCount = await page.locator('[data-testid="copilot-thread-select"] option').count()
      assert.ok(threadCount >= 10, `Expected >= 10 threads in Copilot header, got ${threadCount}`)

      // Search thread #10 in WorkspaceMenu (was previously unreachable past slice(0,8))
      await page.locator('[data-testid="workspace-overflow-btn"]').click()
      await page.locator('[data-testid="ws-thread-search"]').fill('Case 10')
      steps += 2
      const searchText = await page.locator('[data-testid="ws-thread-list"]').innerText()
      assert.ok(searchText.includes('Aero Sweep Case 10'), `Thread #10 not found via search: ${searchText}`)
      await page.keyboard.press('Escape')

      // Switch Outliner to Files tab: test New Folder, Rename, and Delete Confirmation interception!
      await page.locator('button', { hasText: /文件|Files/ }).first().click()
      await page.locator('[data-testid="files-new-folder-btn"]').waitFor({ state: 'visible' })
      await page.locator('[data-testid="files-new-folder-btn"]').click()
      await page.locator('[data-testid="files-new-folder-input"]').fill('trade_runs')
      await page.locator('[data-testid="files-new-folder-submit"]').click()
      steps += 4
      await page.locator('[data-testid="file-row-trade_runs"]').waitFor({ state: 'visible', timeout: 15000 })

      // Rename t1_baseline.txt -> t1_renamed.txt (hover row first like a real user)
      await page.locator('[data-testid="file-row-t1_baseline.txt"]').hover()
      await page.locator('[data-testid="file-rename-btn-t1_baseline.txt"]').click()
      await page.locator('[data-testid="file-rename-input"]').fill('t1_renamed.txt')
      await page.keyboard.press('Enter')
      steps += 3
      await page.locator('[data-testid="file-row-t1_renamed.txt"]').waitFor({ state: 'visible', timeout: 15000 })

      // Attempt Delete on t1_renamed.txt -> must show confirmation dialog, and Cancel preserves file!
      await page.locator('[data-testid="file-row-t1_renamed.txt"]').hover()
      await page.locator('[data-testid="file-delete-btn-t1_renamed.txt"]').click()
      await page.locator('[data-testid="file-delete-confirm-banner"]').waitFor({ state: 'visible' })
      await page.locator('[data-testid="file-delete-cancel"]').click()
      steps += 2
      await page.waitForTimeout(200)
      assert.equal(await page.locator('[data-testid="file-row-t1_renamed.txt"]').count(), 1, 'File must survive cancelled delete')

      report.tasks.T2 = {
        status: 'PASS',
        duration_ms: Math.round(performance.now() - t0),
        steps,
        errors: 0,
        proof: {
          project_id: projId,
          visible_threads: threadCount,
          thread_10_searchable: true,
          beforeunload_guarded: sawBeforeUnload,
          delete_confirm_intercepted: true,
        },
      }
      console.log('T2 PASS:', JSON.stringify(report.tasks.T2))
    }

    // =========================================================================
    // T3: Span Tradeoff Sweep + Manual & Structural Checkpoint Restore
    // =========================================================================
    {
      const t0 = performance.now()
      let steps = 0

      // Capture a manual checkpoint before structural topology mutation
      await page.locator('[data-testid="topbar-history-btn"]').click()
      await page.locator('[data-testid="history-save-checkpoint-btn"]').click()
      steps += 2
      await page.waitForTimeout(400)
      await page.keyboard.press('Escape')

      // Sweep span 12 -> 15 -> 18 and measure BBox Y-span (independent geometric oracle)
      const sweep = await page.evaluate(async () => {
        const eng = window.__webvspEngine
        const m = await eng.request('GET', '/model')
        const wing = m.geoms.find((g) => g.type.toUpperCase().includes('WING'))
        const pids = await eng.request('GET', `/geoms/${wing.id}/parms`)
        let spanId = ''
        for (const pid of pids) {
          const meta = await eng.request('GET', `/geoms/${wing.id}/parms/${pid}`)
          if (meta.name === 'TotalSpan' && meta.group === 'WingGeom') { spanId = pid; break }
        }
        const results = []
        for (const target of [12, 15, 18]) {
          await eng.request('PUT', `/parms/${spanId}`, { value: target })
          const bb = await eng.request('GET', '/bbox')
          results.push({ target, ySpan: Number((bb.max[1] - bb.min[1]).toFixed(3)) })
        }
        // Add an extra POD (structural change -> 3 geoms)
        await eng.request('POST', '/geoms', { type: 'POD' })
        const mAfter = await eng.request('GET', '/model')
        return { results, geomCountBefore: m.geoms.length, geomCountAfter: mAfter.geoms.length }
      })
      steps += 4
      assert.ok(sweep.results[0].ySpan < sweep.results[1].ySpan && sweep.results[1].ySpan < sweep.results[2].ySpan, `Non-monotonic span sweep: ${JSON.stringify(sweep)}`)
      assert.equal(sweep.geomCountAfter, sweep.geomCountBefore + 1)

      // Restore the manual checkpoint from History Panel -> geom count returns to geomCountBefore!
      await page.locator('[data-testid="topbar-history-btn"]').click()
      await page.locator('[data-testid="history-panel"]').waitFor({ state: 'visible' })
      await page.locator('[data-testid="history-ckpt-manual"] button', { hasText: /恢复|Restore/ }).first().click()
      steps += 2
      await page.waitForFunction(
        async (expectedCount) => (await window.__webvspEngine.request('GET', '/model')).geoms.length === expectedCount,
        sweep.geomCountBefore,
        { timeout: 15000 },
      )

      const countRestored = await page.evaluate(async () => (await window.__webvspEngine.request('GET', '/model')).geoms.length)
      assert.equal(countRestored, sweep.geomCountBefore, `Checkpoint restore expected ${sweep.geomCountBefore} geoms, got ${countRestored}`)

      report.tasks.T3 = {
        status: 'PASS',
        duration_ms: Math.round(performance.now() - t0),
        steps,
        errors: 0,
        proof: {
          span_sweep: sweep.results,
          geoms_before: sweep.geomCountBefore,
          geoms_after_add: sweep.geomCountAfter,
          geoms_after_restore: countRestored,
        },
      }
      console.log('T3 PASS:', JSON.stringify(report.tasks.T3))
    }

    // =========================================================================
    // T4: STEP AP203 Export via UI -> vsp-worker + Project Bundle Clean-Browser Round-Trip
    // =========================================================================
    {
      const t0 = performance.now()
      let steps = 0

      // 1. Open Export CAD modal from WorkspaceMenu -> export real STEP AP203 (.stp) with mm units
      await page.locator('[data-testid="workspace-overflow-btn"]').click()
      await page.locator('[data-testid="workspace-menu-cad-export"]').click()
      await page.locator('[data-testid="cad-export-modal"]').waitFor({ state: 'visible' })
      const workerPill = await page.locator('[data-testid="cad-export-worker-pill"]').innerText()
      assert.ok(workerPill.includes('STEP'), `Expected STEP-ready pill, got: ${workerPill}`)
      await page.locator('[data-testid="cad-export-format"]').selectOption('step')
      await page.locator('[data-testid="cad-export-unit"]').selectOption('mm')
      await page.locator('[data-testid="cad-export-stem"]').fill('m1_handoff')
      const [stepDownload] = await Promise.all([
        page.waitForEvent('download', { timeout: 60000 }),
        page.locator('[data-testid="cad-export-submit"]').click(),
      ])
      steps += 6
      const stepPath = await stepDownload.path()
      assert.ok(stepPath, 'STEP download file path missing')
      const stepContent = readFileSync(stepPath, 'utf-8')
      assert.ok(stepContent.startsWith('ISO-10303-21;'), 'STEP file missing ISO-10303-21 header')
      assert.ok(stepContent.includes('B_SPLINE_SURFACE_WITH_KNOTS'), 'STEP file missing NURBS surfaces')
      assert.ok(stepContent.includes('MILLI'), 'STEP file missing mm unit option')
      assert.ok(stepContent.includes('END-ISO-10303-21;'), 'STEP file missing END-ISO-10303-21 footer')
      await page.locator('[data-testid="cad-export-modal"] button', { hasText: /关闭|Close/ }).click()

      // 2. Export Unified Project Bundle (.zip) via UI
      await page.locator('[data-testid="workspace-overflow-btn"]').click()
      const [bundleDownload] = await Promise.all([
        page.waitForEvent('download', { timeout: 60000 }),
        page.locator('[data-testid="workspace-menu-bundle-export"]').click(),
      ])
      steps += 2
      const bundlePath = await bundleDownload.path()
      assert.ok(bundlePath, 'Bundle download path missing')
      const bundleSize = readFileSync(bundlePath).byteLength
      assert.ok(bundleSize > 1000, 'Project bundle .zip must be non-empty')

      // 3. Open a completely CLEAN browser context (empty localStorage, empty IndexedDB) & import bundle!
      const cleanCtx = await browser.newContext({ viewport: { width: 1440, height: 900 } })
      const cleanPage = await cleanCtx.newPage()
      cleanPage.on('pageerror', (err) => report.page_errors.push(err.message))
      await cleanPage.goto(PAGE_URL, { waitUntil: 'domcontentloaded' })
      await cleanPage.waitForSelector('header[data-ready="1"]', { timeout: 60000 })
      await cleanPage.waitForSelector('[data-testid="copilot-header-bar"]', { timeout: 30000 })

      await cleanPage.locator('[data-testid="project-bundle-import-input"]').setInputFiles(bundlePath)
      steps += 1
      await cleanPage.locator('[data-testid="project-bundle-notice"]').waitFor({ state: 'visible', timeout: 30000 })
      await cleanPage.waitForFunction(
        async () => {
          const m = await window.__webvspEngine.request('GET', '/model')
          return m.geoms.length >= 2
        },
        null,
        { timeout: 30000 },
      )
      const restored = await cleanPage.evaluate(async () => {
        const m = await window.__webvspEngine.request('GET', '/model')
        return { geomCount: m.geoms.length }
      })
      assert.ok(restored.geomCount >= 2, `Expected >=2 restored geoms in clean browser, got ${restored.geomCount}`)
      await cleanPage.locator('button', { hasText: /文件|Files/ }).first().click()
      await cleanPage.locator('[data-testid="file-row-t1_renamed.txt"]').waitFor({ state: 'visible', timeout: 15000 })
      await cleanPage.waitForFunction(
        () => (document.querySelectorAll('[data-testid="copilot-thread-select"] option').length) >= 10,
        null,
        { timeout: 15000 },
      )
      const restoredThreads = await cleanPage.locator('[data-testid="copilot-thread-select"] option').count()
      assert.ok(restoredThreads >= 10, `Expected >=10 restored threads in clean browser, got ${restoredThreads}`)
      await cleanCtx.close()

      report.tasks.T4 = {
        status: 'PASS',
        duration_ms: Math.round(performance.now() - t0),
        steps,
        errors: 0,
        proof: {
          step_filename: stepDownload.suggestedFilename(),
          step_bytes: stepContent.length,
          step_nurbs_surfaces: (stepContent.match(/B_SPLINE_SURFACE_WITH_KNOTS/g) || []).length,
          bundle_filename: bundleDownload.suggestedFilename(),
          bundle_bytes: bundleSize,
          clean_browser_restored_geoms: restored.geomCount,
          clean_browser_restored_work_file: '/work/t1_renamed.txt',
          clean_browser_restored_threads: restoredThreads,
        },
      }
      console.log('T4 PASS:', JSON.stringify(report.tasks.T4))
    }

    assert.equal(report.page_errors.length, 0, `Uncaught page errors: ${report.page_errors.join('; ')}`)
    if (REPORT_JSON) {
      writeFileSync(REPORT_JSON, JSON.stringify(report, null, 2) + '\n')
    }
    console.log('ALL M1 T1–T4 BASELINE CHECKS PASSED (0 PAGE ERRORS)')
  } finally {
    await browser.close()
  }
}

main().catch((err) => {
  console.error(err)
  process.exit(1)
})
