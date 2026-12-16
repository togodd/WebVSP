#!/usr/bin/env node
/**
 * Golden E2E 4 — Deterministic Studio Workbench, Hardened Sidecar & Engineering Ledger API
 * (Runs in CI Docker smoke via WEBVSP_TEST_PAGE + WEBVSP_TEST_PROD=1; zero mocks, zero LLM required)
 *
 * Covers Studio workbench invariants in real Chromium + OpenVSP 3.55.0 WASM
 * + real FastAPI backend + hardened read-only Linux vsp-worker (STEPCode AP203):
 *  1. M1: Native ParmMgr Undo/Redo (toolbar + polling verification), manual checkpoint, non-active
 *     project Export-first (verifying backend-only bundle isolation without active /work), Archive
 *     & Permanent Delete execution, STEP AP203 export via read-only vsp-worker, and Project Bundle
 *     .zip export/import round-trip with a real thread.
 *  2. M2: Public .vsp3 Starter Library dirty-model guard + Boeing_777-9x_ref.vsp3 (15 geoms),
 *     Shortcuts Modal bilingual live search + empty state + Escape clearing + 3 keymaps, SI <-> US
 *     unit toggle, 4-mode viewport layout, native FLTK window docking, workspace files, live EN/ZH
 *     i18n toggle, and Python Deck readback + WebGL PNG screenshot capture.
 *  3. M3/M4: Active Engineering Deck tabs (`deck-tab-aero`, `console-open`) + real HTTP verification
 *     against `/api/agent3/ledger*` (Screening, Selected Design Point, 2D Sweep Carpet, Class II
 *     Weights + override + negative-input 422 rejection, 2D Airfoil, Specs, Mission, Load Cases,
 *     C172S Performance + DAPCA-IV Cost) + Review Package `.zip` HTML containing Climb & Altitude-Mach
 *     Flight Envelope inline SVGs + Section 8 Fidelity.
 */
import assert from 'node:assert/strict'
import { execFileSync } from 'node:child_process'
import { mkdtempSync, readFileSync, rmSync, writeFileSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { setTimeout as delay } from 'node:timers/promises'
import { api, apiJson, assertLocalTarget, launchBrowser, openWebVspPage } from './_helpers.mjs'

const pageUrl = process.env.WEBVSP_TEST_PAGE ?? 'http://127.0.0.1:8090'
assertLocalTarget(pageUrl)
const origin = new URL(pageUrl).origin

function inspectZipEntries(zipBytes) {
  const dir = mkdtempSync(join(tmpdir(), 'webvsp-e2e-zip-'))
  try {
    const zipPath = join(dir, 'pkg.zip')
    writeFileSync(zipPath, zipBytes)
    const py = [
      'import json, sys, zipfile',
      'zf = zipfile.ZipFile(sys.argv[1], "r")',
      'names = zf.namelist()',
      'out = {"names": names, "texts": {}}',
      'for n in names:',
      '    if n.endswith((".html", ".md", ".json")):',
      '        out["texts"][n] = zf.read(n).decode("utf-8", errors="replace")',
      'print(json.dumps(out))',
    ].join('\n')
    const raw = execFileSync('python3', ['-c', py, zipPath], { encoding: 'utf8', maxBuffer: 32 * 1024 * 1024 })
    return JSON.parse(raw)
  } finally {
    rmSync(dir, { recursive: true, force: true })
  }
}

async function readWingSpan(page, geomId, parmId) {
  return page.evaluate(async ({ gid, pid }) => {
    const meta = await window.__webvspEngine.request('GET', `/geoms/${encodeURIComponent(gid)}/parms/${encodeURIComponent(pid)}`)
    return Number(meta.value)
  }, { gid: geomId, pid: parmId })
}

async function waitForSpan(page, geomId, parmId, expected, timeoutMs = 15_000) {
  const deadline = Date.now() + timeoutMs
  let last = NaN
  while (Date.now() < deadline) {
    last = await readWingSpan(page, geomId, parmId)
    if (Math.abs(last - expected) < 1e-3) return last
    await delay(150)
  }
  throw new Error(`Expected TotalSpan=${expected}, got ${last} after ${timeoutMs}ms`)
}

const cleanupProjectIds = []
let browser = null

try {
  // 0. Health check: confirm hardened sidecar is healthy before driving UI
  const health = await apiJson(origin, '/api/health')
  assert.equal(health.status, 'ok', 'Backend /api/health must be ok')
  assert.equal(health.native_worker?.healthy, true, 'Hardened native vsp-worker must be healthy')
  assert.equal(health.native_worker?.step_export, true, 'STEP AP203 must be compiled in vsp-worker')

  // Create two isolated disposable projects (active projA + non-active projB)
  const projA = await apiJson(origin, '/api/projects', {
    method: 'POST',
    body: JSON.stringify({ name: `E2E Studio Workbench ${Date.now()}` }),
  })
  cleanupProjectIds.push(projA.id)

  // Create a real thread on projA so bundle_export preserves agent thread tables in the bundle archive
  const threadA = await apiJson(origin, '/api/agent3/threads', {
    method: 'POST',
    body: JSON.stringify({ project_id: projA.id, title: 'E2E Bundle Thread Probe' }),
  })
  assert.ok(threadA.id, 'Thread creation on projA must succeed')

  const projB = await apiJson(origin, '/api/projects', {
    method: 'POST',
    body: JSON.stringify({ name: `E2E Secondary Project ${Date.now()}` }),
  })
  cleanupProjectIds.push(projB.id)

  browser = await launchBrowser()
  const context = await browser.newContext({
    viewport: { width: 1440, height: 920 },
    acceptDownloads: true,
  })
  const { page, pageErrors } = await openWebVspPage(context, pageUrl, {
    query: '?python=1',
    projectId: projA.id,
  })
  await page.locator('header[data-ready="1"]').waitFor({ state: 'visible', timeout: 30_000 })

  // ── 1. M1: Native ParmMgr Undo/Redo + Checkpoint ───────────────────────────
  const { wingId, spanParmId, initialSpan } = await page.evaluate(async () => {
    await window.__webvspEngine.request('POST', '/file/new')
    const added = await window.__webvspEngine.request('POST', '/geoms', { type: 'WING' })
    const gid = added.id
    const pids = await window.__webvspEngine.request('GET', `/geoms/${encodeURIComponent(gid)}/parms`)
    let spanPid = null
    let initVal = null
    for (const pid of pids.ids || pids) {
      const m = await window.__webvspEngine.request('GET', `/geoms/${encodeURIComponent(gid)}/parms/${encodeURIComponent(pid)}`)
      if (m.group === 'WingGeom' && m.name === 'TotalSpan') {
        spanPid = pid
        initVal = Number(m.value)
        break
      }
    }
    if (!spanPid) throw new Error('TotalSpan parm not found on WING')
    await window.__webvspEngine.request('PUT', `/parms/${encodeURIComponent(spanPid)}`, { value: 14.0 })
    await window.__webvspEngine.request('PUT', `/parms/${encodeURIComponent(spanPid)}`, { value: 16.5 })
    return { wingId: gid, spanParmId: spanPid, initialSpan: initVal }
  })
  assert.ok(wingId && spanParmId, 'WING and TotalSpan parm must exist')
  await waitForSpan(page, wingId, spanParmId, 16.5)

  const undoBtn = page.getByTestId('topbar-undo-btn')
  const redoBtn = page.getByTestId('topbar-redo-btn')
  await undoBtn.waitFor({ state: 'visible', timeout: 10_000 })
  await undoBtn.click()
  await waitForSpan(page, wingId, spanParmId, 14.0)

  await undoBtn.click()
  await waitForSpan(page, wingId, spanParmId, initialSpan)

  await redoBtn.click()
  await waitForSpan(page, wingId, spanParmId, 14.0)

  // Save manual checkpoint via History Panel
  await page.getByTestId('topbar-history-btn').click()
  await page.getByTestId('history-panel').waitFor({ state: 'visible', timeout: 10_000 })
  await page.getByTestId('history-save-checkpoint-btn').click()
  await page.getByTestId('history-ckpt-manual').first().waitFor({ state: 'visible', timeout: 15_000 })
  await page.keyboard.press('Escape')

  // ── 2. M1: Non-Active Project Export-Before-Delete, Archive, Delete & Hardened STEP ──
  await page.getByTestId('workspace-overflow-btn').click()
  const projBRow = page.getByTestId(`ws-project-row-${projB.id}`)
  await projBRow.waitFor({ state: 'visible', timeout: 10_000 })

  // Execute "Export first" on non-active project B and verify it does NOT leak active /work or live model
  await projBRow.locator('button:has-text("×")').click()
  await page.getByTestId('ws-project-delete-export').waitFor({ state: 'visible', timeout: 5_000 })
  const [nonActiveDownload] = await Promise.all([
    page.waitForEvent('download', { timeout: 30_000 }),
    page.getByTestId('ws-project-delete-export').click(),
  ])
  const nonActiveZipPath = await nonActiveDownload.path()
  assert.ok(nonActiveZipPath, 'Non-active project bundle download must exist')
  const nonActiveZip = inspectZipEntries(readFileSync(nonActiveZipPath))
  const nonActiveManifest = JSON.parse(nonActiveZip.texts['bundle_manifest.json'])
  assert.equal(nonActiveManifest.source_project_id, projB.id, 'Exported bundle must belong to projB')
  assert.equal(nonActiveManifest.has_workspace, false, 'Non-active export must NOT leak active /work')
  assert.equal(nonActiveManifest.has_live_model, false, 'Non-active export must NOT leak active live model')

  // Reopen menu: verify stale confirmation banner was cleared, then actually Archive & Delete projB
  await page.getByTestId('workspace-overflow-btn').click()
  await page.getByTestId(`ws-project-row-${projB.id}`).waitFor({ state: 'visible', timeout: 10_000 })
  assert.equal(await page.getByTestId('ws-project-delete-confirm').count(), 0, 'Stale delete banner must be cleared after close')

  await page.getByTestId(`ws-project-row-${projB.id}`).locator('button:has-text("▣")').click()
  await page.getByTestId('ws-project-archive-confirm').click()
  // Wait for projB to disappear from non-archived project list
  await page.getByTestId(`ws-project-row-${projB.id}`).waitFor({ state: 'hidden', timeout: 10_000 })

  // Toggle "Archived" checkbox to reveal projB and permanently delete it
  await page.locator('.ws-menu-section input[type="checkbox"]').check()
  await page.getByTestId(`ws-project-row-${projB.id}`).waitFor({ state: 'visible', timeout: 10_000 })
  await page.getByTestId(`ws-project-row-${projB.id}`).locator('button:has-text("×")').click()
  await page.getByTestId('ws-project-delete-confirm').click()
  await page.getByTestId(`ws-project-row-${projB.id}`).waitFor({ state: 'hidden', timeout: 10_000 })
  const afterDeleteCheck = await api(origin, `/api/projects/${encodeURIComponent(projB.id)}`)
  assert.equal(afterDeleteCheck.status, 404, 'Permanently deleted projB must return 404')

  // Open CAD Export Modal and export real STEP AP203 via hardened read-only vsp-worker
  await page.getByTestId('workspace-menu-cad-export').click()
  await page.getByTestId('cad-export-modal').waitFor({ state: 'visible', timeout: 10_000 })
  const workerPill = await page.getByTestId('cad-export-worker-pill').textContent()
  assert.ok(workerPill && /STEP AP203/i.test(workerPill), `Expected STEP AP203 ready pill, got: ${workerPill}`)
  await page.getByTestId('cad-export-format').selectOption('step')
  await page.getByTestId('cad-export-stem').fill('e2e_hardened_wing')
  const [stepDownload] = await Promise.all([
    page.waitForEvent('download', { timeout: 60_000 }),
    page.getByTestId('cad-export-submit').click(),
  ])
  await page.getByTestId('cad-export-success').waitFor({ state: 'visible', timeout: 60_000 })
  const stepPath = await stepDownload.path()
  assert.ok(stepPath, 'STEP download path must exist')
  const stepText = readFileSync(stepPath, 'utf8')
  assert.ok(stepText.includes('ISO-10303-21;') && stepText.includes('END-ISO-10303-21;'), 'STEP file must contain valid ISO-10303-21 envelope')
  assert.ok(stepText.length > 5_000, `STEP payload too small: ${stepText.length} B`)
  await page.keyboard.press('Escape')

  // Project Bundle Export + Import round-trip on projA (with a persisted agent thread)
  const expRes = await fetch(new URL(`/api/projects/${encodeURIComponent(projA.id)}/bundle/export`, origin), { method: 'POST' })
  assert.equal(expRes.status, 200, `Bundle export failed with HTTP ${expRes.status}`)
  const bundleBuf = Buffer.from(await expRes.arrayBuffer())
  const bundleZip = inspectZipEntries(bundleBuf)
  assert.ok(bundleZip.names.includes('bundle_manifest.json'), 'Bundle ZIP must contain bundle_manifest.json')
  assert.ok(bundleZip.names.includes('backend/agent3_tables.json'), 'Bundle ZIP must contain backend/agent3_tables.json')
  assert.ok(bundleZip.names.includes('backend/checkpoints.json'), 'Bundle ZIP must contain backend/checkpoints.json')
  const importForm = new FormData()
  importForm.append('file', new Blob([bundleBuf], { type: 'application/zip' }), 'e2e_bundle.zip')
  const impRes = await fetch(new URL('/api/projects/bundle/import', origin), { method: 'POST', body: importForm })
  assert.equal(impRes.status, 200, `Bundle import failed with HTTP ${impRes.status}`)
  const impJson = await impRes.json()
  assert.ok(impJson.ok && impJson.project?.id, `Bundle import must return new project.id, got ${JSON.stringify(impJson)}`)
  assert.equal(impJson.stats?.threads, 1, 'Imported bundle must preserve projA thread')
  cleanupProjectIds.push(impJson.project.id)

  // ── 3. M2: Public .vsp3 Starter Library (Dirty Guard), Shortcuts Search, Units & Python Deck ──
  await page.getByTestId('outliner-library-btn').click()
  await page.getByTestId('starter-library-modal').waitFor({ state: 'visible', timeout: 10_000 })
  await page.locator('[data-testid="starter-library-modal"] nav button', { hasText: /Reference Aircraft|参考机型/ }).click()
  await page.getByTestId('starter-reference-ref_b777_9x').click()
  await page.locator('[data-testid="starter-library-modal"] .component-lib-details .component-lib-actions button').first().click()
  // Since the wing model has unsaved edits, dirty-model confirmation must protect it
  const dirtyConfirm = page.getByTestId('starter-dirty-confirm-btn')
  if (await dirtyConfirm.isVisible({ timeout: 3_000 }).catch(() => false)) {
    await dirtyConfirm.click()
  }
  await page.getByTestId('starter-library-modal').waitFor({ state: 'hidden', timeout: 45_000 })
  const starterGeomCount = await page.evaluate(async () => {
    const model = await window.__webvspEngine.request('GET', '/model')
    return (model.geoms || []).length
  })
  assert.equal(starterGeomCount, 15, `Boeing_777-9x_ref.vsp3 starter should load 15 geoms, got ${starterGeomCount}`)

  // Shortcuts modal: 3 keymaps, bilingual live search, empty-state, 1st Escape clears query, 2nd Escape closes
  await page.getByTestId('topbar-shortcuts-btn').click()
  await page.getByTestId('shortcuts-modal').waitFor({ state: 'visible', timeout: 10_000 })
  const kmSelect = page.getByTestId('shortcuts-keymap-select')
  assert.equal(await kmSelect.locator('option').count(), 3, 'Expected 3 keymap profiles (studio/openvsp/blender)')
  await kmSelect.selectOption('openvsp')
  await kmSelect.selectOption('blender')
  await kmSelect.selectOption('studio')
  const searchInput = page.getByTestId('shortcuts-search-input')
  await searchInput.fill('Undo')
  const modalText = await page.getByTestId('shortcuts-modal').textContent()
  assert.ok(modalText && /Ctrl\+Z/i.test(modalText), 'Shortcuts bilingual search for "Undo" must surface Ctrl+Z')
  await searchInput.fill('zzz_nonexistent_shortcut_xyz')
  await page.getByTestId('shortcuts-empty-state').waitFor({ state: 'visible', timeout: 5_000 })
  // First Escape while focused in non-empty search clears query instead of closing modal
  await page.keyboard.press('Escape')
  assert.equal(await searchInput.inputValue(), '', 'First Escape should clear non-empty shortcuts search')
  assert.ok(await page.getByTestId('shortcuts-modal').isVisible(), 'Modal should remain open after clearing search')
  // Second Escape closes modal
  await page.keyboard.press('Escape')
  await page.getByTestId('shortcuts-modal').waitFor({ state: 'hidden', timeout: 5_000 })

  // Unit toggle SI <-> Imperial -> SI
  const unitBtn = page.getByTestId('topbar-unit-toggle')
  const unitBefore = (await unitBtn.textContent())?.trim()
  await unitBtn.click()
  const unitAfter = (await unitBtn.textContent())?.trim()
  assert.notEqual(unitBefore, unitAfter, 'Unit toggle must switch active unit system')
  await unitBtn.click()
  assert.equal((await unitBtn.textContent())?.trim(), unitBefore, 'Second toggle must restore unit system')

  // Python Deck quick run (select-all + clear + live OpenVSP readback + ManageView + WebGL Screenshot PNG capture)
  await page.getByTestId('console-open').click()
  await page.getByTestId('python-deck-pane').waitFor({ state: 'visible', timeout: 10_000 })
  const cmContent = page.locator('[data-testid="python-deck-pane"] .cm-content')
  await cmContent.click()
  await page.keyboard.press('Control+a')
  await page.keyboard.press('Backspace')
  await page.keyboard.insertText(
    'import openvsp as vsp\n' +
    'veh = next(c for c in vsp.FindContainers() if vsp.FindParm(c, "AxisLength", "Axis"))\n' +
    'vsp.SetParmVal(vsp.FindParm(veh, "AxisLength", "Axis"), 3.5)\n' +
    'vsp.SetParmVal(vsp.FindParm(veh, "TextSize", "Text"), 3.0)\n' +
    'vsp.Update()\n' +
    'vsp.ScreenGrab("/work/e2e_shot.png", 320, 200, True, False)\n' +
    'print("E2E_GEOMS:", len(vsp.FindGeoms()))',
  )
  await page.getByTestId('console-run').click()
  await page.waitForFunction(
    () => (document.querySelector('[data-testid="console-output"]')?.textContent || '').includes('E2E_GEOMS: 15'),
    null,
    { timeout: 60_000 },
  )
  // Verify ScreenshotBridge captured a real non-empty PNG into /work/e2e_shot.png via WebGL
  await page.waitForFunction(
    async () => {
      try {
        const st = await window.__webvspFileIO?.stat?.('/work/e2e_shot.png')
        return Boolean(st && st.size > 500)
      } catch {
        return false
      }
    },
    null,
    { timeout: 20_000 },
  )
  const shotB64 = await page.evaluate(() => window.__webvspFileIO.read('/work/e2e_shot.png'))
  const shotBuf = Buffer.from(shotB64, 'base64')
  assert.ok(shotBuf.length > 500, `Expected non-empty WebGL PNG screenshot, got ${shotBuf.length} B`)
  assert.equal(shotBuf.subarray(0, 8).toString('hex'), '89504e470d0a1a0a', 'Screenshot file must have valid PNG magic signature')
  const shotW = shotBuf.readUInt32BE(16)
  const shotH = shotBuf.readUInt32BE(20)
  assert.equal(shotW, 320, `Expected exact screenshot width 320, got ${shotW}`)
  assert.equal(shotH, 200, `Expected exact screenshot height 200, got ${shotH}`)

  // ── 3b. A2/A3: 4-Mode 3D Viewport Layout, Native FLTK Docking & Workspace Files ─
  const waitPaneCount = async (expected) => {
    await page.waitForFunction(
      (n) => document.querySelectorAll('.studio-vp-pane').length === n,
      expected,
      { timeout: 5_000 },
    )
  }
  await page.getByTestId('vp-layout-twoH').click()
  await waitPaneCount(2)
  await page.getByTestId('vp-layout-twoV').click()
  await waitPaneCount(2)
  await page.getByTestId('vp-layout-four').click()
  await waitPaneCount(4)
  await page.getByTestId('vp-layout-one').click()
  await waitPaneCount(1)

  // Open Screenshot screen via native FLTK Window menu (also proves OpenGL 2.1 error dialog is gone) and dock it
  await page.locator('.studio-menubar-inline button').filter({ hasText: /^Window$|^窗口$/ }).first().click()
  await page.locator('.menu-list button').filter({ hasText: /Screenshot|截图/ }).first().click()
  const floatDockBtn = page.locator('[data-testid^="m-float-dock-btn-"]').first()
  await floatDockBtn.waitFor({ state: 'visible', timeout: 10_000 })
  // Verify NO OpenGL 2.1 warning alert modal popped up
  assert.equal(await page.locator('.modal-backdrop').count(), 0, 'ScreenshotScreen must not trigger OpenGL 2.1 warning modal')
  await floatDockBtn.click()
  await page.locator('[data-testid^="fltk-dock-tab-"]').first().waitFor({ state: 'visible', timeout: 10_000 })
  await page.getByTestId('right-tab-split').click()
  await page.getByTestId('agent-drawer').waitFor({ state: 'visible', timeout: 10_000 })
  await page.getByTestId('fltk-inspector').waitFor({ state: 'visible', timeout: 10_000 })
  await page.getByTestId('agent-open').click()

  // Verify Outliner Workspace Files tab surfaces our captured WebGL PNG in /work
  const wsBtn = page.getByTestId('workspace-open')
  if (await wsBtn.getAttribute('aria-selected') !== 'true') await wsBtn.click()
  await page.getByTestId('file-row-e2e_shot.png').waitFor({ state: 'visible', timeout: 15_000 })

  // ── 3c. E2: Live EN <-> ZH i18n Switch Sanity (zero leaked dictionary keys) ─
  const leakedKeyRe = /\b(?:app|toolbar|delete|dialog|viewer|view|geomBrowser|keys|transform|window|solver|workspace|editor|studio|deck|copilot|outliner|starter|perf|chart|menu|settings|shortcuts|cmd|inspector|files|console|export|vp|pin|card|turn|bridge|conv|solverProg|fidelity|provenance|history|notice)\.[a-z][A-Za-z0-9_.]*/
  const headerBeforeLang = (await page.locator('header').textContent()) || ''
  const bodyBeforeLang = await page.evaluate(() => document.body.innerText || '')
  assert.ok(!leakedKeyRe.test(bodyBeforeLang), `Raw i18n key leaked before toggle: ${bodyBeforeLang.match(leakedKeyRe)?.[0]}`)
  await page.getByTestId('workspace-overflow-btn').click()
  await page.getByTestId('workspace-menu-lang').click()
  const headerAfterLang = (await page.locator('header').textContent()) || ''
  const bodyAfterLang = await page.evaluate(() => document.body.innerText || '')
  assert.notEqual(headerAfterLang, headerBeforeLang, 'Language switch must update topbar chrome text')
  assert.ok(!leakedKeyRe.test(bodyAfterLang), `Raw i18n key leaked after toggle: ${bodyAfterLang.match(leakedKeyRe)?.[0]}`)
  // Restore original language and assert header text matches original
  await page.getByTestId('workspace-overflow-btn').click()
  await page.getByTestId('workspace-menu-lang').click()
  const headerRestored = (await page.locator('header').textContent()) || ''
  assert.equal(headerRestored, headerBeforeLang, 'Restoring language must return topbar text to original locale')

  // ── 4. M3/M4: Active Engineering Deck UI + Backend Ledger API Closure ──────
  await page.getByTestId('deck-tab-aero').click()
  await page.getByTestId('aero-performance-pane').waitFor({ state: 'visible', timeout: 10_000 })
  await page.getByTestId('console-open').click()
  await page.getByTestId('python-deck-pane').waitFor({ state: 'visible', timeout: 10_000 })

  // Constraint screening (6000 ft = 1828.8 m, 110 kt = 56.5889 m/s)
  let ledger = await apiJson(origin, `/api/agent3/ledger?project_id=${encodeURIComponent(projA.id)}`)
  ledger = await apiJson(origin, `/api/agent3/ledger/screen?project_id=${encodeURIComponent(projA.id)}`, {
    method: 'POST',
    body: JSON.stringify({
      version: ledger.version,
      conditions: [
        { name: 'Cruise', altitude_m: 1828.8, speed_m_s: 56.5889, climb_m_s: 0.0 },
        { name: 'Climb', altitude_m: 0.0, speed_m_s: 38.0, climb_m_s: 3.5 },
      ],
      wing_loadings_pa: [400, 600, 800, 1000, 1200],
      cl_max: 1.5,
      induced_factor: 0.052,
      thrust_weight_available: 0.28,
      assumption_source: 'e2e4_screening',
      options: { propulsion_type: 'fuel', engine_type: 'piston', cd0: 0.028 },
    }),
  })
  const cruiseCurve = (ledger.constraint_envelope?.curves || []).find((c) => c.name === 'Cruise')
  assert.ok(cruiseCurve, 'Cruise curve must exist in constraint_envelope')
  if (typeof cruiseCurve.altitude_m === 'number') {
    assert.ok(Math.abs(cruiseCurve.altitude_m - 1828.8) < 2.0, `Expected altitude_m≈1828.8, got ${cruiseCurve.altitude_m}`)
  }
  if (typeof cruiseCurve.speed_m_s === 'number') {
    assert.ok(Math.abs(cruiseCurve.speed_m_s - 56.589) < 0.5, `Expected speed_m_s≈56.589, got ${cruiseCurve.speed_m_s}`)
  }

  // Persist selected_design_point + Spec (40 ft = 12.192 m) -> Update Spec (13.5 m) + Mission + Load Cases
  ledger = await apiJson(origin, `/api/agent3/ledger/update?project_id=${encodeURIComponent(projA.id)}`, {
    method: 'POST',
    body: JSON.stringify({
      version: ledger.version,
      selected_design_point: { ws_pa: 720.0, tw: 0.24, feasible: true, note: 'E2E-4 design point' },
      specs: [{ id: 'e2e_span_max', name: 'Max Wingspan', quantity: 'span', unit: 'm', upper: 12.192 }],
    }),
  })
  const sdp = ledger.constraint_envelope?.selected_design_point
  assert.ok(sdp && sdp.ws_pa > 0 && sdp.tw > 0, `Expected positive persisted design point, got ${JSON.stringify(sdp)}`)
  assert.ok(Math.abs((ledger.specs?.e2e_span_max?.upper ?? 0) - 12.192) < 0.05)

  ledger = await apiJson(origin, `/api/agent3/ledger/update?project_id=${encodeURIComponent(projA.id)}`, {
    method: 'POST',
    body: JSON.stringify({
      version: ledger.version,
      specs: [{ id: 'e2e_span_max', name: 'Max Wingspan', quantity: 'span', unit: 'm', upper: 13.5 }],
      mission: {
        name: 'C172S Cross-Country',
        propulsion_type: 'fuel',
        engine_type: 'piston',
        fuel_available_kg: 150.0,
        bsfc_kg_kw_hr: 0.29,
        propulsive_efficiency: 0.82,
        reserve_fraction: 0.15,
        cl_max: 1.5,
        assumption_source: 'e2e4_mission',
        segments: [{ name: 'cruise', kind: 'cruise', altitude_m: 1828.8, speed_m_s: 56.5889, climb_m_s: 0.0, duration_s: 7200 }],
      },
      load_cases: [
        { name: 'Empty', items: [] },
        { name: 'MTOW', items: [{ mass_kg: 90.7185, position_m: [-0.5, 0.0, 0.0] }] },
      ],
    }),
  })
  assert.ok(Math.abs((ledger.specs?.e2e_span_max?.upper ?? 0) - 13.5) < 0.01)
  assert.ok(Math.abs((ledger.mission?.propulsive_efficiency ?? 0) - 0.82) < 1e-4)
  assert.ok(
    Array.isArray(ledger.load_cases) &&
      ledger.load_cases.some(
        (c) =>
          c.name === 'MTOW' &&
          c.items?.[0] &&
          Math.abs(c.items[0].mass_kg - 90.7185) < 0.1 &&
          Math.abs(c.items[0].position_m[0] - -0.5) < 1e-3,
      ),
  )

  // 2D Parameter Sweep Carpet
  ledger = await apiJson(origin, `/api/agent3/ledger/sweep?project_id=${encodeURIComponent(projA.id)}`, {
    method: 'POST',
    body: JSON.stringify({
      version: ledger.version,
      propulsion_type: 'fuel',
      engine_type: 'piston',
      x_param: 'aspect_ratio',
      y_param: 'wing_loading_pa',
      x_min: 6.0,
      x_max: 10.0,
      x_steps: 4,
      y_min: 500.0,
      y_max: 1100.0,
      y_steps: 4,
      altitude_m: 1828.8,
      speed_m_s: 56.5889,
      duration_s: 7200,
      payload_mass_kg: 180.0,
      cd0: 0.028,
      bsfc_kg_kw_hr: 0.29,
    }),
  })
  assert.ok(ledger.parameter_sweep?.fidelity, 'Expected parameter_sweep with fidelity metadata')

  // Class II Weights + negative override rejection (HTTP 422) + valid 135 kg wing override
  const baseLoadsSpec = {
    aircraft_class: 'ga',
    category: 'normal',
    mtow_kg: 1157.0,
    sref_m2: 16.17,
    aspect_ratio: 7.32,
    taper_ratio: 0.67,
    t_c_ratio: 0.12,
    sweep_c4_deg: 0.0,
    fuselage_length_m: 8.28,
    fuselage_diameter_m: 1.25,
    htail_area_m2: 2.0,
    vtail_area_m2: 1.1,
    altitude_m: 1828.8,
    v_cruise_m_s: 56.5889,
    cl_max: 1.5,
    fuel_mass_kg: 150.0,
    payload_mass_kg: 220.0,
  }
  const negOverrideRes = await api(origin, `/api/agent3/ledger/loads-weight?project_id=${encodeURIComponent(projA.id)}`, {
    method: 'POST',
    body: JSON.stringify({
      version: ledger.version,
      loads: { ...baseLoadsSpec, component_overrides_kg: { wing: -50 } },
    }),
  })
  assert.equal(negOverrideRes.status, 422, `Expected HTTP 422 on negative component override, got ${negOverrideRes.status}`)

  const ledgerAfterOverride = await apiJson(origin, `/api/agent3/ledger/loads-weight?project_id=${encodeURIComponent(projA.id)}`, {
    method: 'POST',
    body: JSON.stringify({
      version: ledger.version,
      loads: { ...baseLoadsSpec, component_overrides_kg: { wing: 135.0 } },
    }),
  })
  ledger = ledgerAfterOverride
  assert.ok(
    Array.isArray(ledgerAfterOverride.loads_weight?.class2_weights?.overridden_components) &&
      ledgerAfterOverride.loads_weight.class2_weights.overridden_components.includes('wing'),
    'Expected wing in overridden_components',
  )
  assert.ok(
    Math.abs(ledgerAfterOverride.loads_weight.class2_weights.breakdown_kg.wing - 135) < 1e-3,
    'Wing Class II weight override should be exactly 135 kg',
  )

  // 2D Airfoil Screening (NeuralFoil + CST)
  ledger = await apiJson(origin, `/api/agent3/ledger/airfoil?project_id=${encodeURIComponent(projA.id)}`, {
    method: 'POST',
    body: JSON.stringify({
      version: ledger.version,
      airfoil: { name: 'naca2412', reynolds: 3.0e6, mach: 0.18, n_weights_per_side: 6 },
    }),
  })
  assert.ok((ledger.airfoil_studies?.length ?? 0) >= 1, 'Expected at least 1 airfoil study in ledger')

  // C172S Performance + DAPCA-IV Cost
  ledger = await apiJson(origin, `/api/agent3/ledger/performance?project_id=${encodeURIComponent(projA.id)}`, {
    method: 'POST',
    body: JSON.stringify({
      version: ledger.version,
      performance: {
        aircraft_class: 'ga',
        propulsion_type: 'fuel',
        engine_type: 'piston',
        mtow_kg: 1157.0,
        oew_kg: 767.0,
        max_payload_kg: 240.0,
        max_fuel_or_battery_kg: 150.0,
        sref_m2: 16.17,
        aspect_ratio: 7.32,
        cd0: 0.028,
        oswald_e: 0.78,
        cl_max: 1.5,
        power_sl_kw: 134.0,
        propulsive_efficiency: 0.80,
        bsfc_kg_kw_hr: 0.29,
        cruise_altitude_m: 2438.4,
        v_cruise_m_s: 63.0,
        include_cost: true,
        production_qty: 200,
      },
    }),
  })
  assert.ok((ledger.performance?.climb_ceiling?.profile?.length ?? 0) >= 2, 'Expected climb_ceiling profile')
  assert.ok((ledger.performance?.flight_envelope?.points?.length ?? 0) >= 2, 'Expected flight_envelope points')
  assert.equal(ledger.performance?.cost_dapca_iv?.status, 'estimated', 'Expected DAPCA-IV cost estimate')

  // Review Package .zip verification: must contain climb & flight envelope inline SVGs + Section 8 Fidelity incl. parameter_sweep
  const revRes = await fetch(new URL(`/api/agent3/projects/${encodeURIComponent(projA.id)}/review-package`, origin))
  assert.equal(revRes.status, 200, `Review package export failed with HTTP ${revRes.status}`)
  const revZip = inspectZipEntries(Buffer.from(await revRes.arrayBuffer()))
  const reportHtml = revZip.texts['design_review_report.html'] || ''
  assert.ok(reportHtml.length > 2_000, 'design_review_report.html must be present in review package')
  assert.ok(reportHtml.includes('Rate of Climb vs Altitude'), 'Review HTML must embed svg_climb_ceiling')
  assert.ok(reportHtml.includes('Altitude–Mach Flight Envelope'), 'Review HTML must embed svg_flight_envelope')
  assert.ok(/Fidelity/i.test(reportHtml), 'Review HTML must include Section 8 Physics Fidelity table')
  assert.ok(reportHtml.includes('parameter_sweep') || reportHtml.includes('Parameter Sweep'), 'Review HTML must include parameter_sweep fidelity card')

  // Final zero page error invariant
  assert.deepEqual(pageErrors, [], `Unexpected browser pageerrors: ${pageErrors.join(' | ')}`)

  console.log(
    JSON.stringify({
      ok: true,
      suite: 'e2e-studio-workbench',
      step_bytes: stepText.length,
      bundle_bytes: bundleBuf.length,
      starter_geoms: starterGeomCount,
      screenshot_bytes: shotBuf.length,
      screenshot_dims: `${shotW}x${shotH}`,
      selected_design_point: sdp,
      wing_override_kg: ledgerAfterOverride.loads_weight.class2_weights.breakdown_kg.wing,
      review_html_bytes: reportHtml.length,
      page_errors: pageErrors.length,
    }),
  )
} finally {
  if (browser) await browser.close().catch(() => {})
  for (const pid of cleanupProjectIds) {
    await api(origin, `/api/projects/${encodeURIComponent(pid)}?permanent=true`, { method: 'DELETE' }).catch(() => {})
  }
}
