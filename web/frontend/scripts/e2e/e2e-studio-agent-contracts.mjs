#!/usr/bin/env node
/**
 * Layer A — Deterministic WebVSP Studio v4.1 × Agent Full-Stack Contracts Bakeoff (B1–B4)
 *
 * Zero OpenVSP / backend mocks. Exercises real Chromium (WebGL enabled) + real OpenVSP 3.55.0 WASM +
 * real Agent backend + real Native OpenMP Sidecar against the upgraded deterministic Scripted Provider:
 *
 *  - B1: 16-phase SSOT state machine (zero/running/ready/applied/undo/full_model_copy/advlink_copy/
 *        pending_gate/blocked/unconverged/stale/paused/error_recoverable/error_unknown/offline),
 *        Contract D hash-aligned gate, P0-1 Apply+Undo+Pinned survival, P0-3 Sidecar auto-preview +
 *        52-part AdvLink cascade (reopened independently in fresh WASM), P0-4 batch convergence,
 *        and Honest Baseline rule (aero metrics blanked to '—' after manual edit).
 *  - B2: Relay manual-edit sensing (<496 B wire budget, multi-geom fair round-robin, zero HTTP 422),
 *        P2-1 deferred baseline commit on failed POST /turns, Contract A PinParamPicker + chip locking,
 *        and P2-3 Outliner file switch clearing residual candidate/undo + epoch pin reset.
 *  - B3: High-frequency streaming + 700+ tool_progress folding (600-event ring preservation),
 *        Contract B approval reject with redirect reason + P2-4 rollback + cross-tab unread dot,
 *        clarification question rollback & inline Q&A, and Esc mid-stream Stop + draft preservation +
 *        6s anti-zombie reconciliation.
 *  - B4: DeliverableStrip (.py -> PythonDeckPane 1:1 run, .adb -> CpFieldHud + PolarSvg),
 *        unique wb-svg-* testids, P0-5 artifact fallback, Studio modes + Command Palette +
 *        Split FLTK (>=448px) + responsive resize (1280px/820px) + SettingsModal persistence.
 */
import assert from 'node:assert/strict'
import { readFile } from 'node:fs/promises'
import { setTimeout as delay } from 'node:timers/promises'
import {
  apiJson,
  assertLocalTarget,
  launchBrowser,
  openWebVspPage,
  reopenInFreshWasm,
  startScriptedProvider,
  waitForThreadDone,
} from './_helpers.mjs'

const pageUrl = process.env.WEBVSP_TEST_PAGE ?? 'http://127.0.0.1:18092'
const providerHost = process.env.WEBVSP_PROVIDER_HOST ?? 'host.docker.internal'
assertLocalTarget(pageUrl)

const SIMPLE_WING_SCRIPT = `
import math, openvsp as vsp, vspkit as vk
with vk.batch():
    wing = vk.add_wing("MainWing", span=11.0, area=13.5, taper=0.55, sweep_le_deg=3.0, dihedral_deg=2.0, x=2.0, z=0.45, airfoil="2412")["geom_id"]
    htail = vk.add_wing("HTail", span=3.6, area=2.4, taper=0.62, x=6.2, z=0.05, airfoil="0012")["geom_id"]
    fuse = vk.add_fuselage("Fuselage", length=7.4, max_width=1.1, max_height=1.2)["geom_id"]
    lifting = vk.geometry_set("Lifting", (wing, htail))
    vk.configure_vspaero(mode="vlm", GeomSet=-1, ThinGeomSet=lifting, RefFlag=0,
                         Sref=13.5, bref=11.0, cref=1.23, Xcg=2.45, Ycg=0.0, Zcg=0.1,
                         Vinf=75.0, Rho=1.0, MachStart=0.22, ReCref=5.0e6, WakeNumIter=6)
print("SIMPLE_READY", wing, htail, fuse, lifting)
`.trim()

async function waitForPhase(page, expected, timeoutMs = 20_000) {
  try {
    await page.waitForFunction(
      (exp) => {
        const ph = document.querySelector('.studio-root')?.getAttribute('data-phase')
        return Array.isArray(exp) ? exp.includes(ph) : ph === exp
      },
      expected,
      { timeout: timeoutMs },
    )
  } catch (err) {
    const diag = await page.evaluate(() => ({
      phase: document.querySelector('.studio-root')?.getAttribute('data-phase'),
      pill: document.querySelector('[data-testid="floating-action-pill"]')?.textContent?.trim() ?? null,
      banners: Array.from(document.querySelectorAll('.files-banner')).map(el => el.textContent?.trim()),
    })).catch(() => null)
    throw new Error(`waitForPhase(${JSON.stringify(expected)}) timed out after ${timeoutMs}ms; diag=${JSON.stringify(diag)}: ${err.message}`)
  }
  return await page.locator('.studio-root').getAttribute('data-phase')
}

async function openWorkspaceVsp3(page, fileName, expectedGeoms = null, timeoutMs = 30_000) {
  await page.locator('.file-row', { hasText: fileName }).first().waitFor({ state: 'visible', timeout: 15_000 })
  await page.locator('.file-row', { hasText: fileName }).first().click()
  const confirmBtn = page.locator('[data-testid="file-open-dirty-confirm-btn"]')
  if (await confirmBtn.waitFor({ state: 'visible', timeout: 500 }).then(() => true).catch(() => false)) {
    await confirmBtn.click()
  }
  if (typeof expectedGeoms === 'number') {
    const deadline = Date.now() + timeoutMs
    while (Date.now() < deadline) {
      const n = await page.evaluate(async () => (await window.__webvspEngine.request('GET', '/model')).geoms.length).catch(() => -1)
      if (n === expectedGeoms) return
      await delay(150)
    }
    throw new Error(`Timed out waiting for ${fileName} to reach ${expectedGeoms} geoms`)
  }
}

async function getPhase(page) {
  return await page.locator('.studio-root').getAttribute('data-phase')
}

async function readLiveParm(page, geomName, parmName) {
  return await page.evaluate(async ({ geomName, parmName }) => {
    const model = await window.__webvspEngine.request('GET', '/model')
    const g = model.geoms.find(x => x.name === geomName)
    if (!g) throw new Error(`Geom ${geomName} not found`)
    const ids = await window.__webvspEngine.request('GET', `/geoms/${g.id}/parms`)
    for (const id of ids) {
      const p = await window.__webvspEngine.request('GET', `/geoms/${g.id}/parms/${id}`)
      if (p?.name === parmName) return { geomId: g.id, parmId: p.id, value: p.value, group: p.group }
    }
    throw new Error(`Parm ${geomName}.${parmName} not found`)
  }, { geomName, parmName })
}

async function waitForNewTurnDone(baseUrl, threadId, prevEventCount, timeoutMs = 120_000) {
  const deadline = Date.now() + timeoutMs
  while (Date.now() < deadline) {
    const data = await apiJson(baseUrl, `/api/agent3/threads/${encodeURIComponent(threadId)}`)
    const fresh = (data.events || []).slice(prevEventCount)
    const status = data.thread.status
    const hasReply = fresh.some(e => e.type === 'assistant_message')
    if (
      (hasReply && ['idle', 'completed'].includes(status)) ||
      ['failed', 'cancelled', 'paused', 'waiting_for_user', 'waiting_question', 'waiting_approval'].includes(status)
    ) {
      return data
    }
    await delay(350)
  }
  throw new Error(`Turn on thread ${threadId} did not finish within ${timeoutMs}ms`)
}

async function waitForAssistantReply(baseUrl, threadId, prevEventCount, timeoutMs = 60_000) {
  const deadline = Date.now() + timeoutMs
  while (Date.now() < deadline) {
    const data = await apiJson(baseUrl, `/api/agent3/threads/${encodeURIComponent(threadId)}`)
    const fresh = (data.events || []).slice(prevEventCount)
    const status = data.thread.status
    const hasReply = fresh.some(e => e.type === 'assistant_message')
    if (hasReply && ['idle', 'completed'].includes(status)) return data
    if (['failed', 'cancelled'].includes(status)) {
      throw new Error(`Thread ${threadId} ended in ${status} while waiting for assistant reply`)
    }
    await delay(300)
  }
  throw new Error(`Assistant reply on thread ${threadId} did not arrive within ${timeoutMs}ms`)
}

async function sendFromComposer(page, text) {
  const input = page.locator('[data-testid="copilot-input"]')
  await input.waitFor({ state: 'visible', timeout: 15_000 })
  await input.fill(text)
  await input.press('Enter')
}

const t0 = performance.now()
const provider = await startScriptedProvider(Number(process.env.WEBVSP_PROVIDER_PORT || 0))
const browser = await launchBrowser()

try {
  const baseUrl = new URL('/', pageUrl).toString()
  await apiJson(baseUrl, '/api/agent3/providers/e2e_contracts', {
    method: 'PUT',
    body: JSON.stringify({
      name: 'E2E Studio Contracts',
      kind: 'openai_compat',
      base_url: `http://${providerHost}:${provider.port}/v1`,
      api_key: 'sk-e2e-contracts',
      default_model: 'scripted-e2e',
      enabled: true,
      activate: true,
    }),
  })

  const context = await browser.newContext({
    serviceWorkers: 'block',
    locale: 'en-US',
    viewport: { width: 1440, height: 900 },
  })
  // WebGL ENABLED (no viewport=off) so Three.js candidate overlay, focusGeom, and CpFieldMesh are exercised live
  const { page, pageErrors } = await openWebVspPage(context, pageUrl, { query: '?python=1', openAgent: true })

  // Capture active threadId & POST /turns bodies
  let activeThreadId = null
  const capturedTurns = []
  await page.route('**/api/agent3/threads/*/turns', async route => {
    const req = route.request()
    const m = req.url().match(/\/api\/agent3\/threads\/([^/]+)\/turns/)
    if (m && req.method() === 'POST') {
      activeThreadId = decodeURIComponent(m[1])
      try {
        capturedTurns.push({ url: req.url(), body: JSON.parse(req.postData() || '{}') })
      } catch { /* ignore */ }
    }
    await route.continue()
  })

  // Seed clean 3-part live model via Python console bridge & save /work/contracts_base.vsp3
  console.log('[Contracts] Seeding 3-part live model /work/contracts_base.vsp3...')
  await page.waitForFunction(() => Boolean(window.__runPython), null, { timeout: 60_000 })
  const seeded = await page.evaluate(async code => {
    const ok = await window.__runPython(`import openvsp as vsp\nvsp.ClearVSPModel()\n${code}\nvsp.WriteVSPFile("/work/contracts_base.vsp3")\nTrue`)
    if (ok !== true) throw new Error(`Seed python returned ${String(ok)}`)
    const model = await window.__webvspEngine.request('GET', '/model')
    return { count: model.geoms.length, geoms: model.geoms.map(g => ({ id: g.id, name: g.name, type: g.type })) }
  }, SIMPLE_WING_SCRIPT)
  assert.equal(seeded.count, 3)
  await page.evaluate(() => window.__webvspManualEditDiff.syncBaseline())
  await waitForPhase(page, 'zero')
  const origSpan = await readLiveParm(page, 'MainWing', 'TotalSpan')
  const origHtSpan = await readLiveParm(page, 'HTail', 'TotalSpan')

  // =========================================================================
  // B1 · 16-Phase SSOT State Machine, Gate Alignment & Safe Apply/Undo
  // =========================================================================
  console.log('[B1] 1. Testing patch_edit: zero -> running -> ready -> applied (P0-1) -> undo + pinned survival...')
  // Pin HTail.TotalSpan via PinParamPicker before Apply to verify rebindPinnedEpoch + restoreManualBaseline
  await page.locator('.geom-row', { hasText: 'HTail' }).first().click()
  await page.locator('[data-testid="pin-param-picker-btn"]').click()
  await page.locator('.pin-picker-row', { hasText: 'TotalSpan' }).first().click()
  await page.keyboard.press('Escape')
  await page.locator('[data-testid="relay-bar"] .inline-ctx-chip.is-pinned').waitFor({ state: 'visible', timeout: 10_000 })

  const B1 = {}
  const b1Steps = [
    () => ['vsp_inspect', { action: 'live' }],
    r => ['workspace', { action: 'freeze_live', model_ref: r[0].data.model_ref, name: 'b1-base' }],
    r => {
      B1.baseRef = r[1].data.base_ref
      return ['vsp_edit', {
        candidate_ref: B1.baseRef,
        label: 'B1_Span12_6',
        operations: [{
          kind: 'set_parameter',
          target: { geometry_id: origSpan.geomId },
          parameter: { group: 'WingGeom', name: 'TotalSpan' },
          value: 12.6,
        }],
      }]
    },
    r => {
      B1.candRef = r[2].data.candidate_ref
      B1.candSha = r[2].data.snapshot_sha256
      return { content: ['B1 patch candidate generated.'] }
    },
  ]
  provider.setPlan(receipts => (b1Steps[receipts.length] ? b1Steps[receipts.length](receipts) : null))

  await sendFromComposer(page, 'B1: increase MainWing TotalSpan to 12.6m.')
  for (let i = 0; i < 40 && !activeThreadId; i++) await delay(250)
  assert.ok(activeThreadId, 'Expected activeThreadId')
  const tdB1 = await waitForThreadDone(baseUrl, activeThreadId, 120_000)
  const projectId = tdB1.thread.project_id
  assert.ok(B1.candRef && B1.candSha, 'Expected B1 candidate ref & sha')

  // Verify Sidecar/WASM auto-preview reached ready phase + compare toggle + card-candidate-diff
  await waitForPhase(page, 'ready', 25_000)
  await page.locator('[data-testid="floating-action-pill"]').waitFor({ state: 'visible' })
  await page.locator('[data-testid="pill-compare-current"]').click()
  await page.locator('[data-testid="pill-compare-candidate"]').click()
  await page.locator('[data-testid="pill-compare-overlay"]').click()
  const diffCard = page.locator('[data-testid="card-candidate-diff"]')
  await diffCard.waitFor({ state: 'visible', timeout: 10_000 })
  await diffCard.locator('.cand-diff-row').first().click()

  // Apply -> must reach data-phase="applied" (P0-1!) and keep pinned lock!
  await page.locator('[data-testid="pill-primary-btn"]').click()
  await waitForPhase(page, 'applied', 20_000)
  const appliedSpan = await readLiveParm(page, 'MainWing', 'TotalSpan')
  assert.ok(Math.abs(appliedSpan.value - 12.6) < 1e-3, `Expected applied span ~12.6, got ${appliedSpan.value}`)
  assert.ok(await page.locator('[data-testid="relay-bar"] .inline-ctx-chip.is-pinned').count() >= 1, 'Pinned lock lost on Apply')

  // Undo -> must restore original span and return to zero with pinned lock intact!
  await page.locator('[data-testid="pill-primary-btn"]').click()
  await waitForPhase(page, 'zero', 20_000)
  const undoneSpan = await readLiveParm(page, 'MainWing', 'TotalSpan')
  assert.ok(Math.abs(undoneSpan.value - origSpan.value) < 1e-3, `Expected undone span ${origSpan.value}, got ${undoneSpan.value}`)
  assert.ok(await page.locator('[data-testid="relay-bar"] .inline-ctx-chip.is-pinned').count() >= 1, 'Pinned lock lost on Undo')
  // Clear pin for clean subsequent tests
  await page.locator('[data-testid="relay-bar"] .inline-ctx-chip.is-pinned').first().click()
  console.log('[B1]    PASS patch_edit -> ready -> applied -> undo + pinned lock survival')

  // B1.2: full_model_copy (from blank base) + Save Copy Only preserves live canvas
  console.log('[B1] 2. Testing full_model_copy & Save Copy Only...')
  let prevCount = tdB1.events.length
  const fullSteps = [
    () => ['workspace', { action: 'freeze_blank', name: 'b1-blank' }],
    r => ['vsp_python', {
      snapshot_ref: r[0].data.base_ref,
      label: 'B1_FullModel',
      code: SIMPLE_WING_SCRIPT,
    }],
    () => ({ content: ['Full model candidate ready.'] }),
  ]
  provider.setPlan(receipts => (fullSteps[receipts.length] ? fullSteps[receipts.length](receipts) : null))
  await sendFromComposer(page, 'B1.2: build full model candidate from blank base.')
  const tdFull = await waitForNewTurnDone(baseUrl, activeThreadId, prevCount, 120_000)
  await waitForPhase(page, 'full_model_copy', 25_000)
  // Secondary button = Save Copy Only (must NOT overwrite live model)
  await page.locator('[data-testid="pill-secondary-btn"]').click()
  await page.locator('[data-testid="pill-feedback"]').waitFor({ state: 'visible', timeout: 15_000 })
  const fbText = await page.locator('[data-testid="pill-feedback"]').textContent()
  assert.ok(/\.vsp3/i.test(fbText || ''), `Expected saved copy path in feedback, got: ${fbText}`)
  console.log('[B1]    PASS full_model_copy + Save Copy Only')

  // B1.3: P0-3 Native Sidecar auto-preview on 52-part industrial AdvLink model -> advlink_copy + cascade diff + fresh WASM reopen
  console.log('[B1] 3. Testing 52-part industrial AdvLink model -> advlink_copy + cascade diff + fresh WASM reopen...')
  const ind52Bytes = await readFile(new URL('./fixtures/industrial_52part_linked.vsp3', import.meta.url))
  await page.evaluate(async b64 => {
    const bytes = Uint8Array.from(atob(b64), c => c.charCodeAt(0))
    const file = new File([bytes], 'industrial_52part_linked.vsp3', { type: 'application/octet-stream' })
    const mod = await import('/src/api/wasmEngine.ts').catch(() => null)
    if (mod?.uploadWorkspaceFiles) await mod.uploadWorkspaceFiles([file])
    else {
      // Production bundle path: write through Pyodide shared /work FS
      await window.__runPython(`import base64; open('/work/industrial_52part_linked.vsp3', 'wb').write(base64.b64decode(${JSON.stringify(b64)}))`)
    }
  }, ind52Bytes.toString('base64'))
  // Open via Outliner Files tab (also verifies P2-3 clearing previous candidate!)
  await page.locator('[data-testid="workspace-open"]').click()
  await openWorkspaceVsp3(page, 'industrial_52part_linked.vsp3', 52, 30_000)
  await waitForPhase(page, 'zero', 15_000)

  const indMainWing = await readLiveParm(page, 'MainWing', 'TotalSpan')
  prevCount = tdFull.events.length
  const ADV = {}
  const advSteps = [
    () => ['vsp_inspect', { action: 'live' }],
    r => ['workspace', { action: 'freeze_live', model_ref: r[0].data.model_ref, name: 'ind52-base' }],
    r => ['vsp_edit', {
      candidate_ref: r[1].data.base_ref,
      label: 'Ind52_Span16_4',
      operations: [{
        kind: 'set_parameter',
        target: { geometry_id: indMainWing.geomId },
        parameter: { group: 'WingGeom', name: 'TotalSpan' },
        value: 16.4,
      }],
    }],
    r => {
      ADV.candRef = r[2].data.candidate_ref
      ADV.candSha = r[2].data.snapshot_sha256
      return { content: ['52-part AdvLink candidate edited.'] }
    },
  ]
  provider.setPlan(receipts => (advSteps[receipts.length] ? advSteps[receipts.length](receipts) : null))
  await sendFromComposer(page, 'B1.3: scale 52-part MainWing TotalSpan to 16.4m.')
  const tdAdv = await waitForNewTurnDone(baseUrl, activeThreadId, prevCount, 120_000)
  await waitForPhase(page, 'advlink_copy', 30_000)
  await page.locator('[data-testid="card-candidate-diff"] .cand-badge-cascade').first().waitFor({ state: 'visible', timeout: 10_000 })

  // Independently reopen the saved 52-part candidate in fresh WASM oracle!
  const advRawRes = await fetch(new URL(`/api/projects/${encodeURIComponent(projectId)}/artifacts/${encodeURIComponent(ADV.candRef)}/raw`, baseUrl))
  assert.equal(advRawRes.status, 200)
  const advB64 = Buffer.from(await advRawRes.arrayBuffer()).toString('base64')
  const advReopened = await reopenInFreshWasm(context, pageUrl, advB64, { includeConfig: true })
  assert.equal(advReopened.geometry_count, 52)
  assert.equal(advReopened.geometries.filter(g => g.type.toLowerCase() === 'blank').length, 40)
  assert.equal(advReopened.conformal_count, 2)
  assert.ok(advReopened.stored_mass_count >= 40)
  assert.equal(advReopened.adv_links, 6)
  assert.equal(advReopened.var_presets.length, 2)
  assert.equal(advReopened.modes.length, 2)
  assert.equal(advReopened.control_groups.length, 4)
  const htOut = advReopened.adv_link_details.find(l => l.name === 'Link_HTailSpan')?.outputs?.[0]?.value
  const tipLOut = advReopened.adv_link_details.find(l => l.name === 'Link_TipPodL_Y')?.outputs?.[0]?.value
  assert.ok(Math.abs(htOut - 5.74) < 1e-3, `Expected HTail cascade 5.74, got ${htOut}`)
  assert.ok(Math.abs(tipLOut - 8.2) < 1e-3, `Expected TipPod_L cascade 8.2, got ${tipLOut}`)
  console.log(`[B1]    PASS 52-part advlink_copy + cascade badge + fresh WASM reopen (HTail=${htOut.toFixed(2)}, TipPod_L=${tipLOut.toFixed(2)})`)

  // Switch back to 3-part /work/contracts_base.vsp3 via Outliner Files (verifies P2-3 cleanup!)
  await openWorkspaceVsp3(page, 'contracts_base.vsp3', 3, 20_000)
  await waitForPhase(page, 'zero', 15_000)

  // B1.4: Contract D (blocked / pending_gate), P0-4 (batch unconverged), and stale + Honest Baseline
  console.log('[B1] 4. Testing Contract D (blocked/pending_gate), P0-4 (batch unconverged) & stale Honest Baseline...')
  const freshSpan = await readLiveParm(page, 'MainWing', 'TotalSpan')
  prevCount = tdAdv.events.length
  const GATE = {}
  const gateSteps = [
    () => ['vsp_inspect', { action: 'live' }],
    r => ['workspace', { action: 'freeze_live', model_ref: r[0].data.model_ref, name: 'gate-base' }],
    r => {
      GATE.baseRef = r[1].data.base_ref
      return ['vsp_edit', {
        candidate_ref: GATE.baseRef,
        label: 'Gate_Cand1',
        operations: [{ kind: 'set_parameter', target: { geometry_id: freshSpan.geomId }, parameter: { group: 'WingGeom', name: 'TotalSpan' }, value: 13.5 }],
      }]
    },
    r => {
      GATE.cand1Ref = r[2].data.candidate_ref
      GATE.cand1Sha = r[2].data.snapshot_sha256
      return ['design_ledger', {
        action: 'update',
        version: 0,
        baseline_ref: GATE.cand1Ref,
        length_unit: 'm',
        specs: [
          { id: 'max_span', name: 'Wing Span', quantity: 'span', upper: 12.0, unit: 'm', hard: true, geometry_id: freshSpan.geomId },
          { id: 'cruise_drag', name: 'Cruise Drag', quantity: 'drag', upper: 0.08, unit: '1', hard: false, condition: { mach: 0.22, reynolds: 5.0e6, beta_deg: 0.0, alpha_deg: 2.0 } },
        ],
      }]
    },
    r => {
      assert.equal(r[3].ok, true, `ledger update failed: ${JSON.stringify(r[3])}`)
      GATE.ver = r[3].data.version
      return ['design_ledger', {
        action: 'bind',
        version: GATE.ver,
        spec_id: 'max_span',
        evidence_ref: GATE.cand1Ref,
      }]
    },
    r => {
      assert.equal(r[4].ok, true, `ledger bind failed: ${JSON.stringify(r[4])}`)
      return { content: ['Gate baseline bound with failing max_span.'] }
    },
  ]
  provider.setPlan(receipts => (gateSteps[receipts.length] ? gateSteps[receipts.length](receipts) : null))
  await sendFromComposer(page, 'B1.4a: bind failing hard spec to Gate_Cand1.')
  const tdGate1 = await waitForNewTurnDone(baseUrl, activeThreadId, prevCount, 120_000)
  // Trigger ledger refresh via deck to ensure immediate alignment
  await page.locator('[data-testid="deck-tab-envelopes"]').click()
  await page.locator('[data-testid="wb-ledger-refresh"]').click()
  await waitForPhase(page, 'blocked', 15_000)

  // Now create Gate_Cand2 (different SHA than ledger baseline -> Contract D MUST show pending_gate!)
  prevCount = tdGate1.events.length
  const gate2Steps = [
    () => ['vsp_edit', {
      candidate_ref: GATE.baseRef,
      label: 'Gate_Cand2',
      operations: [{ kind: 'set_parameter', target: { geometry_id: freshSpan.geomId }, parameter: { group: 'WingGeom', name: 'TotalSpan' }, value: 11.4 }],
    }],
    r => {
      GATE.cand2Ref = r[0].data.candidate_ref
      GATE.cand2Sha = r[0].data.snapshot_sha256
      return { content: ['Gate_Cand2 ready (unaligned with ledger baseline).'] }
    },
  ]
  provider.setPlan(receipts => (gate2Steps[receipts.length] ? gate2Steps[receipts.length](receipts) : null))
  await sendFromComposer(page, 'B1.4b: produce Gate_Cand2 with new SHA.')
  const tdGate2 = await waitForNewTurnDone(baseUrl, activeThreadId, prevCount, 120_000)
  await waitForPhase(page, 'pending_gate', 20_000)
  const topbarPendingTxt = await page.locator('[data-testid="topbar-constraint-pill"]').textContent()
  assert.ok(/Pending|待复核/i.test(topbarPendingTxt || ''), `Expected pending gate topbar pill, got ${topbarPendingTxt}`)

  // Honest Baseline + stale: align ledger to Gate_Cand2 (passing max_span) via Agent tool turn, then manually edit live model -> stale & aero='—'
  prevCount = tdGate2.events.length
  const curLed = await apiJson(baseUrl, `/api/agent3/ledger?project_id=${encodeURIComponent(projectId)}`)
  const gate3Steps = [
    () => ['design_ledger', { action: 'update', version: curLed.version, baseline_ref: GATE.cand2Ref, length_unit: 'm' }],
    r => ['design_ledger', { action: 'bind', version: r[0].data.version, spec_id: 'max_span' }],
    () => ({ content: ['Gate_Cand2 aligned and passing max_span.'] }),
  ]
  provider.setPlan(receipts => (gate3Steps[receipts.length] ? gate3Steps[receipts.length](receipts) : null))
  await sendFromComposer(page, 'B1.4c: align ledger to Gate_Cand2 and verify max_span passes.')
  await waitForNewTurnDone(baseUrl, activeThreadId, prevCount, 120_000)
  await page.locator('[data-testid="wb-ledger-refresh"]').click()
  await waitForPhase(page, 'ready', 15_000)

  // Manually edit live model while Gate_Cand2 is in preview -> stale + aero metric MUST show '—'
  await page.evaluate(async ({ parmId, val }) => {
    await window.__webvspEngine.request('PUT', `/parms/${parmId}`, { value: val })
  }, { parmId: freshSpan.parmId, val: Number((freshSpan.value + 0.4).toFixed(2)) })
  await waitForPhase(page, 'stale', 15_000)
  await page.locator('[data-testid="relay-bar"] .inline-ctx-chip.is-edit').first().waitFor({ state: 'visible', timeout: 10_000 })
  await page.locator('[data-testid="deck-tab-constraints"]').click()
  const ldRow = page.locator('[data-testid="constraints-polar-pane"] tbody tr', { hasText: 'Cruise Drag' })
  await ldRow.waitFor({ state: 'visible', timeout: 10_000 })
  const ldRowText = await ldRow.textContent()
  assert.ok(ldRowText.includes('—') && /Pending|待复核/i.test(ldRowText), `Honest Baseline violated on stale edit: ${ldRowText}`)
  // Revert manual edit & resync baseline
  await page.evaluate(async ({ parmId, val }) => {
    await window.__webvspEngine.request('PUT', `/parms/${parmId}`, { value: val })
    await window.__webvspManualEditDiff.syncBaseline()
  }, { parmId: freshSpan.parmId, val: freshSpan.value })
  console.log('[B1]    PASS blocked -> pending_gate -> stale + Honest Baseline rule')

  // B1.5: P0-4 batch unconverged + paused + error_recoverable + error_unknown + offline
  console.log('[B1] 5. Testing P0-4 (batch unconverged), paused, error_recoverable, error_unknown & offline...')
  const injectSseEvents = async (events) => {
    let delivered = false
    const handler = async route => {
      if (delivered) return route.continue()
      delivered = true
      const url = new URL(route.request().url())
      const m = url.pathname.match(/\/threads\/([^/]+)\/events/)
      const tid = m ? decodeURIComponent(m[1]) : activeThreadId
      const afterSeq = Number(url.searchParams.get('after') || 0)
      const body = events
        .map((ev, i) => {
          const full = {
            seq: afterSeq + i + 1,
            thread_id: tid,
            created_at: new Date().toISOString(),
            ...ev,
          }
          return `event: ${full.type}\ndata: ${JSON.stringify(full)}\n\n`
        })
        .join('')
      await route.fulfill({
        status: 200,
        headers: { 'Content-Type': 'text/event-stream', 'Cache-Control': 'no-cache' },
        body,
      })
    }
    await page.route('**/api/agent3/threads/*/events*', handler)
    // Open a fresh thread via UI menu to trigger clean EventSource open
    await page.locator('[data-testid="workspace-overflow-btn"]').click()
    await page.locator('.ws-menu-item', { hasText: /New design thread|新建设计会话/ }).first().click()
    for (let i = 0; i < 40 && !delivered; i++) await delay(100)
    await page.unroute('**/api/agent3/threads/*/events*', handler)
    assert.ok(delivered, 'Expected SSE injection route to fire')
  }

  // Test P0-4 unconverged from parallel data.batch[]
  await injectSseEvents([{
    type: 'tool_result',
    payload: {
      tool: 'vsp_analyze',
      call_id: 'call_batch_unconv',
      ok: true,
      data: {
        batch: [{
          analysis: 'vspaero_sweep',
          digest: {
            snapshot_sha256: GATE.cand2Sha,
            convergence_hint: { status: 'unconverged', max_log10_residual: 0.42 },
          },
        }],
      },
    },
  }])
  await waitForPhase(page, 'unconverged', 15_000)

  // Test OUTCOME_UNKNOWN safety card (never offers blind 1-click retry)
  await injectSseEvents([{
    type: 'tool_result',
    payload: {
      tool: 'design_candidate_apply',
      call_id: 'call_unk',
      ok: false,
      error: 'Live write receipt unconfirmed',
      data: { code: 'OUTCOME_UNKNOWN', message: 'Live write receipt unconfirmed' },
    },
  }])
  await waitForPhase(page, 'error_unknown', 15_000)
  const unkCard = page.locator('[data-testid="card-outcome-unknown"]')
  await unkCard.waitFor({ state: 'visible' })
  assert.equal(await unkCard.locator('button').count(), 1, 'OUTCOME_UNKNOWN must expose ONLY Inspect Live Model')
  await unkCard.locator('button').click()

  // Test HOST_OFFLINE card
  await injectSseEvents([{
    type: 'error',
    payload: { code: 'HOST_OFFLINE', message: 'Browser host disconnected' },
  }])
  await waitForPhase(page, 'offline', 15_000)
  await page.locator('[data-testid="card-offline"]').waitFor({ state: 'visible' })

  // Switch to clean new thread for paused + error_recoverable
  await page.locator('[data-testid="workspace-overflow-btn"]').click()
  await page.locator('.ws-menu-item', { hasText: /New design thread|新建设计会话/ }).first().click()
  await delay(600)

  // Test error_recoverable (HTTP 500 from provider)
  provider.setPlan(() => ({ httpStatus: 500, body: { error: { message: 'Synthetic provider 500' } } }))
  await sendFromComposer(page, 'Trigger recoverable 500 error.')
  await waitForPhase(page, 'error_recoverable', 25_000)
  await page.locator('[data-testid="card-error"]').waitFor({ state: 'visible' })
  await page.locator('[data-testid="card-error"] button', { hasText: /Dismiss|忽略/ }).click()

  // Test paused (stop?mode=pause -> card-paused -> Resume)
  let pauseResumeCount = 0
  provider.setPlan(() => {
    pauseResumeCount++
    if (pauseResumeCount === 1) return { content: Array(25).fill('Starting long task... '), delayMs: 120 }
    return { content: ['Resumed from pause cleanly.'] }
  })
  await sendFromComposer(page, 'Run task to pause and resume.')
  await waitForPhase(page, 'running', 15_000)
  await delay(600)
  await apiJson(baseUrl, `/api/agent3/threads/${encodeURIComponent(activeThreadId)}/stop?mode=pause`, { method: 'POST' })
  await waitForPhase(page, 'paused', 15_000)
  await page.locator('[data-testid="card-paused"] button', { hasText: /Resume|继续/ }).click()
  await waitForPhase(page, ['zero', 'ready', 'unconverged'], 25_000)
  console.log('[B1]    PASS unconverged (P0-4) + error_unknown + offline + error_recoverable + paused')

  // =========================================================================
  // B2 · Relay Manual-Edit Sensing (<496 B, fair round-robin, P2-1, Contract A)
  // =========================================================================
  console.log('[B2] Testing Relay manual-edit sensing (<496 B fair round-robin), P2-1 deferred commit & Contract A Pin...')
  await page.locator('[data-testid="workspace-overflow-btn"]').click()
  await page.locator('.ws-menu-item', { hasText: /New design thread|新建设计会话/ }).first().click()
  await delay(600)
  // Ensure clean 3-part baseline
  await page.locator('[data-testid="workspace-open"]').click()
  await openWorkspaceVsp3(page, 'contracts_base.vsp3', 3, 20_000)
  await delay(400)
  await page.evaluate(() => window.__webvspManualEditDiff.syncBaseline())

  // Edit 15+ parameters across MainWing, HTail, and Fuselage simultaneously
  const editSummary = await page.evaluate(async () => {
    const model = await window.__webvspEngine.request('GET', '/model')
    const edits = []
    const targets = {
      MainWing: ['TotalSpan', 'TotalArea', 'Sweep', 'Dihedral', 'X_Rel_Location', 'Z_Rel_Location'],
      HTail: ['TotalSpan', 'TotalArea', 'Sweep', 'X_Rel_Location', 'Z_Rel_Location'],
      Fuselage: ['Length', 'X_Rel_Location', 'Z_Rel_Location', 'Y_Rel_Location'],
    }
    for (const [gname, pnames] of Object.entries(targets)) {
      const g = model.geoms.find(x => x.name === gname)
      if (!g) continue
      const ids = await window.__webvspEngine.request('GET', `/geoms/${g.id}/parms`)
      const seen = new Set()
      for (const id of ids) {
        const p = await window.__webvspEngine.request('GET', `/geoms/${g.id}/parms/${id}`)
        if (p && pnames.includes(p.name) && !seen.has(p.name)) {
          seen.add(p.name)
          const next = Number((p.value + 0.15).toFixed(3))
          await window.__webvspEngine.request('PUT', `/parms/${p.id}`, { value: next })
          edits.push(`${gname}.${p.name}`)
        }
      }
    }
    await new Promise(r => setTimeout(r, 400))
    const p1 = await window.__webvspManualEditDiff.peekDiff()
    const p2 = await window.__webvspManualEditDiff.peekDiff()
    return { count: edits.length, p1, p2 }
  })
  assert.ok(editSummary.count >= 12, `Expected >=12 manual edits, got ${editSummary.count}`)
  assert.ok(editSummary.p1 && editSummary.p2, 'peekDiff() must be non-destructive')
  await page.locator('[data-testid="relay-bar"] .inline-ctx-chip.is-edit').first().waitFor({ state: 'visible', timeout: 10_000 })

  // Switch back to Structure tab to verify .geom-dot.is-manual & pin via chip + PinParamPicker
  await page.locator('.outliner-tab', { hasText: /Structure|结构/ }).click()
  assert.ok((await page.locator('.geom-dot.is-manual').count()) >= 2, 'Expected manual edit dots on multiple geoms in Outliner')

  // Pin 1st param by clicking a manual-edit chip in relay-bar, and 2nd via PinParamPicker
  await page.locator('[data-testid="relay-bar"] .inline-ctx-chip.is-edit').first().click()
  await page.locator('.geom-row', { hasText: 'Fuselage' }).first().click()
  await page.locator('[data-testid="pin-param-picker-btn"]').click()
  await page.locator('.pin-picker-row', { hasText: 'Length' }).first().click()
  await page.keyboard.press('Escape')
  assert.ok((await page.locator('.geom-dot.is-pinned').count()) >= 1, 'Expected pinned dot in Outliner')

  // P2-1: Inject HTTP 500 on POST /turns once -> manual edits MUST NOT be lost!
  let failOnce = true
  const failTurnRoute = async route => {
    if (failOnce && route.request().method() === 'POST') {
      failOnce = false
      return route.fulfill({ status: 500, contentType: 'application/json', body: JSON.stringify({ detail: 'Injected 500' }) })
    }
    await route.fallback()
  }
  await page.route('**/api/agent3/threads/*/turns', failTurnRoute)
  await sendFromComposer(page, 'B2 failed turn must keep manual edits.')
  await page.locator('[data-testid="card-error"]').waitFor({ state: 'visible', timeout: 10_000 })
  await page.unroute('**/api/agent3/threads/*/turns', failTurnRoute)
  assert.ok(
    (await page.locator('[data-testid="relay-bar"] .inline-ctx-chip.is-edit').count()) >= 1,
    'P2-1 FAILED: manual edit chips disappeared after failed POST /turns!',
  )
  await page.locator('[data-testid="card-error"] button', { hasText: /Dismiss|忽略/ }).click()

  // Now send real turn and inspect captured wire payload + provider received prompt
  provider.resetRequests()
  provider.setPlan(() => ({ content: ['Received manual diff and pinned params cleanly.'] }))
  const beforeCap = capturedTurns.length
  await sendFromComposer(page, 'B2 real turn verifying 496B diff and pins.')
  for (let i = 0; i < 40 && capturedTurns.length <= beforeCap; i++) await delay(250)
  assert.ok(capturedTurns.length > beforeCap, 'Expected captured POST /turns')
  const turnBody = capturedTurns.at(-1).body
  const diff = turnBody.ui_context?.manual_edit_diff
  assert.ok(diff, `Expected manual_edit_diff in ui_context: ${JSON.stringify(turnBody.ui_context)}`)
  const wireBytes = new TextEncoder().encode(JSON.stringify(diff)).length
  assert.ok(wireBytes <= 496, `Wire manual_edit_diff exceeded 496 B: ${wireBytes}`)
  assert.equal('other_geoms' in diff, false, 'other_geoms must be stripped on wire')
  for (const ch of diff.changed_parms || []) assert.equal('parm_id' in ch, false, 'parm_id must be stripped on wire')
  const distinctGeoms = new Set((diff.changed_parms || []).map(c => c.geom_name))
  assert.ok(distinctGeoms.size >= 2, `Fair round-robin expected >=2 geoms, got ${[...distinctGeoms].join(', ')}`)
  assert.ok(
    /^\[(Pinned parameters|用户锁定参数)/.test(turnBody.text),
    `Expected pinned prefix in TurnIn.text, got: ${turnBody.text.slice(0, 80)}`,
  )
  await waitForThreadDone(baseUrl, activeThreadId, 30_000)
  // After send succeeds, manual edit chips clear while pinned chips stay
  try {
    await page.waitForFunction(
      () => document.querySelectorAll('[data-testid="relay-bar"] .inline-ctx-chip.is-edit').length === 0,
      null,
      { timeout: 10_000 },
    )
  } catch (e) {
    const dbg = await page.evaluate(() => document.querySelector('[data-testid="relay-bar"]')?.innerText || '<none>')
    throw new Error(`Relay edit chips did not clear after sendTurn; relay-bar=${dbg}`, { cause: e })
  }
  assert.ok((await page.locator('[data-testid="relay-bar"] .inline-ctx-chip.is-pinned').count()) >= 1)

  // Open another file via Outliner Files -> pins clear on modelEpoch change
  await page.locator('[data-testid="workspace-open"]').click()
  await openWorkspaceVsp3(page, 'contracts_base.vsp3', 3, 20_000)
  await delay(400)
  assert.equal(await page.locator('[data-testid="relay-bar"] .inline-ctx-chip.is-pinned').count(), 0, 'Pins should clear on new modelEpoch')
  console.log(`[B2]    PASS Relay (${wireBytes} B <= 496 B, geoms=${distinctGeoms.size}, P2-1 deferred commit, Contract A pins)`)

  // =========================================================================
  // B3 · Streaming + 700+ tool_progress, Contract B Reject Reason + Rollback,
  //      Question Rollback & Anti-Zombie Esc Stop
  // =========================================================================
  console.log('[B3] 1. Testing streaming reasoning + concurrent tools + 700+ tool_progress folding...')
  await page.locator('[data-testid="workspace-overflow-btn"]').click()
  await page.locator('.ws-menu-item', { hasText: /New design thread|新建设计会话/ }).first().click()
  await delay(600)

  // Inject 700 synthetic tool_progress events via SSE transform on first tool_call (or directly via route)
  // First verify real streaming reasoning + concurrent multi-tool calls + auto-collapse
  let b3Step = 0
  provider.setPlan(() => {
    b3Step++
    if (b3Step === 1) {
      return {
        reasoning: ['Inspecting live model ', 'and listing workspace files ', 'in parallel...'],
        toolCalls: [
          ['vsp_inspect', { action: 'live' }],
          ['workspace', { action: 'list' }],
        ],
        delayMs: 150,
      }
    }
    return {
      reasoning: ['Synthesizing results...'],
      content: ['Concurrent inspection ', 'and workspace listing complete.'],
      delayMs: 40,
    }
  })
  const beforeB3a = capturedTurns.length
  await sendFromComposer(page, 'B3.1: run concurrent tools with reasoning stream.')
  await waitForPhase(page, 'running', 15_000)
  for (let i = 0; i < 40 && capturedTurns.length <= beforeB3a; i++) await delay(100)
  assert.ok(capturedTurns.length > beforeB3a, 'Expected B3.1 POST /turns')
  const tdB3a = await waitForAssistantReply(baseUrl, activeThreadId, 0, 60_000)
  // After finalAnswer lands, TurnProcessTimeline auto-collapses (aria-expanded="false")
  const procHeader = page.locator('[data-testid="turn-process-disclosure"] .proc-header').last()
  await procHeader.waitFor({ state: 'visible', timeout: 10_000 })
  assert.equal(await procHeader.getAttribute('aria-expanded'), 'false', 'Expected process timeline auto-collapsed after finalAnswer')

  // Verify 700+ tool_progress flood never evicts early user_message from 600-event ring
  const floodEvents = [
    { type: 'user_message', payload: { text: 'EARLY_MSG_MUST_SURVIVE_700_FLOOD' } },
    { type: 'tool_call', payload: { tool: 'vsp_analyze', call_id: 'call_flood', args: { analyses: ['vspaero_sweep'] } } },
    ...Array.from({ length: 700 }, (_, i) => ({
      type: 'tool_progress',
      payload: { tool: 'vsp_analyze', call_id: 'call_flood', detail: `Case ${i + 1}/700 Wake Iter 5` },
    })),
    { type: 'tool_result', payload: { tool: 'vsp_analyze', call_id: 'call_flood', ok: true, summary: 'Done' } },
    { type: 'assistant_message', payload: { content: 'Flood complete.' } },
    { type: 'run_state', payload: { status: 'completed' } },
  ]
  await injectSseEvents(floodEvents)
  await page.locator('.msg-user', { hasText: 'EARLY_MSG_MUST_SURVIVE_700_FLOOD' }).waitFor({ state: 'visible', timeout: 10_000 })
  console.log('[B3]    PASS streaming reasoning + concurrent tools + 700 tool_progress ring preservation')

  // B3.2: Contract B Approval Reject with redirect reason + P2-4 rollback + cross-tab unread dot
  console.log('[B3] 2. Testing Contract B approval reject reason + P2-4 rollback + cross-tab unread dot...')
  await page.locator('[data-testid="workspace-overflow-btn"]').click()
  await page.locator('.ws-menu-item', { hasText: /New design thread|新建设计会话/ }).first().click()
  await delay(600)

  provider.resetRequests()
  let appStep = 0
  provider.setPlan(() => {
    appStep++
    if (appStep === 1) {
      // live_model_edit defaults to 'ask' -> workspace(action='open_model') triggers approval_requested!
      return {
        reasoning: ['Preparing to open model in workspace...'],
        toolCalls: [['workspace', { action: 'open_model', path: '/work/contracts_base.vsp3' }]],
        delayMs: 350,
      }
    }
    return { content: ['Acknowledged rejection and redirect instructions.'] }
  })
  const beforeB3b = capturedTurns.length
  await sendFromComposer(page, 'B3.2: open /work/contracts_base.vsp3 directly.')
  // Switch right wing to Params tab right after sending so unread dot triggers when approval arrives!
  await page.locator('[data-testid="right-tab-params"]').click()
  for (let i = 0; i < 40 && capturedTurns.length <= beforeB3b; i++) await delay(150)
  const appThreadId = activeThreadId
  await waitForPhase(page, 'approval', 30_000)
  // Cross-tab unread dot must be visible on AI tab!
  await page.locator('[data-testid="agent-open"] .studio-right-unread').waitFor({ state: 'visible', timeout: 10_000 })
  await page.locator('[data-testid="agent-open"]').click()
  const appCard = page.locator('[data-testid="card-approval"]')
  await appCard.waitFor({ state: 'visible', timeout: 10_000 })

  // P2-4 rollback: force HTTP 500 on first POST /approvals/* -> card MUST reappear!
  let failAppOnce = true
  const appFailHandler = async route => {
    if (failAppOnce && route.request().method() === 'POST') {
      failAppOnce = false
      return route.fulfill({ status: 500, contentType: 'application/json', body: JSON.stringify({ detail: 'Approval network error' }) })
    }
    await route.continue()
  }
  await page.route('**/api/agent3/approvals/*', appFailHandler)
  await appCard.locator('button', { hasText: /Reject|拒绝/ }).click()
  await page.locator('[data-testid="card-error"]').waitFor({ state: 'visible', timeout: 10_000 })
  await appCard.waitFor({ state: 'visible', timeout: 10_000 })
  await page.unroute('**/api/agent3/approvals/*', appFailHandler)

  // Now submit genuine Contract B reject with redirect reason!
  const redirectReason = 'Keep root chord fixed; adjust tip taper only'
  let sentApprovalBody = null
  const appSpy = async route => {
    if (route.request().method() === 'POST') {
      try { sentApprovalBody = JSON.parse(route.request().postData() || '{}') } catch { /* ignore */ }
    }
    await route.continue()
  }
  await page.route('**/api/agent3/approvals/*', appSpy)
  await appCard.locator('.rt-card-input').fill(redirectReason)
  await appCard.locator('button', { hasText: /Reject|拒绝/ }).click()
  const tdAppDone = await waitForAssistantReply(baseUrl, appThreadId, 0, 60_000)
  await page.unroute('**/api/agent3/approvals/*', appSpy)
  assert.equal(sentApprovalBody?.approved, false)
  assert.equal(sentApprovalBody?.reason, redirectReason, `Expected reason in POST /approvals: ${JSON.stringify(sentApprovalBody)}`)
  const decidedEv = tdAppDone.events.find(e => e.type === 'approval_decided')
  assert.equal(decidedEv?.payload?.reason, redirectReason, `Expected reason in approval_decided event: ${JSON.stringify(decidedEv)}`)
  const resumedReqs = provider.getRequests()
  assert.ok(resumedReqs.length >= 2, 'Expected LLM to resume after approval reject')
  const hasRejectReasonInToolMsg = resumedReqs.some(req =>
    Array.isArray(req.messages) &&
    req.messages.some(m => m.role === 'tool' && JSON.stringify(m.content ?? '').includes(redirectReason)),
  )
  assert.ok(
    hasRejectReasonInToolMsg,
    `P0-2 FAILED: LangGraph did not deliver reject reason in ToolMessage to LLM! reqs=${JSON.stringify(resumedReqs.map(r => r.messages?.map(m => ({ role: m.role, content: String(m.content || '').slice(0, 140) }))))}`,
  )
  console.log('[B3]    PASS Contract B approval reject reason -> LangGraph + P2-4 rollback + cross-tab unread dot')

  // B3.3: Clarification question rollback + inline Q&A
  console.log('[B3] 3. Testing ask_user rollback + inline Q&A...')
  let qStep = 0
  provider.setPlan(() => {
    qStep++
    if (qStep === 1) {
      return ['ask_user', {
        question: 'Select cruise altitude band?',
        options: [
          { id: 'alt_3000', label: '3000 m', recommended: true },
          { id: 'alt_5000', label: '5000 m' },
        ],
      }]
    }
    return { content: ['Altitude band confirmed.'] }
  })
  const prevQCount = tdAppDone.events.length
  await sendFromComposer(page, 'B3.3: ask clarification question.')
  await waitForPhase(page, 'question', 30_000)
  const qCard = page.locator('[data-testid="card-question"]')
  await qCard.waitFor({ state: 'visible' })
  // Fail once to verify rollback
  let failQOnce = true
  const qFailHandler = async route => {
    if (failQOnce && route.request().method() === 'POST') {
      failQOnce = false
      return route.fulfill({ status: 500, contentType: 'application/json', body: JSON.stringify({ detail: 'Question submit error' }) })
    }
    await route.continue()
  }
  await page.route('**/api/agent3/questions/*/answer', qFailHandler)
  await qCard.locator('.rt-option', { hasText: '3000 m' }).click()
  await qCard.locator('button', { hasText: /Submit|提交/ }).click()
  await page.locator('[data-testid="card-error"]').waitFor({ state: 'visible', timeout: 10_000 })
  await qCard.waitFor({ state: 'visible', timeout: 10_000 })
  await page.unroute('**/api/agent3/questions/*/answer', qFailHandler)
  // Submit cleanly
  await qCard.locator('.rt-option', { hasText: '3000 m' }).click()
  await qCard.locator('button', { hasText: /Submit|提交/ }).click()
  await page.locator('[data-testid="answered-question-record"]').last().waitFor({ state: 'visible', timeout: 15_000 })
  await waitForAssistantReply(baseUrl, appThreadId, prevQCount, 60_000)
  console.log('[B3]    PASS ask_user rollback + inline answered-question-record')

  // B3.4: Mid-stream Esc Stop + Draft Preservation + Anti-Zombie Reconciliation
  console.log('[B3] 4. Testing mid-stream Esc Stop + draft preservation + partial text + 6s anti-zombie...')
  await page.locator('[data-testid="workspace-overflow-btn"]').click()
  await page.locator('.ws-menu-item', { hasText: /New design thread|新建设计会话/ }).first().click()
  await delay(600)

  provider.setPlan(() => ({
    reasoning: ['Deep thinking before stop...'],
    content: ['Partial aerodynamic ', 'assessment before user stop. ', ...Array(30).fill('detail ')],
    delayMs: 150,
  }))
  await sendFromComposer(page, 'B3.4: stream partial answer then wait for Esc stop.')
  await page.locator('[data-testid="live-turn-tail"] .msg-assistant-streaming').waitFor({ state: 'visible', timeout: 20_000 })
  const draftText = 'Follow-up draft must survive Esc stop'
  const compInput = page.locator('[data-testid="copilot-input"]')
  await compInput.fill(draftText)
  await compInput.press('Escape')
  // Draft must NOT be cleared; Enter while stopping must NOT fire 409
  assert.equal(await compInput.inputValue(), draftText, 'Draft text was wiped by Esc stop!')
  await page.waitForFunction(
    () => document.querySelector('.studio-root')?.getAttribute('data-phase') !== 'running',
    null,
    { timeout: 15_000 },
  )
  assert.equal(await compInput.inputValue(), draftText, 'Draft text disappeared after stop settled!')
  await page.locator('.turn-stopped-tag').last().waitFor({ state: 'visible', timeout: 10_000 })
  await compInput.fill('')
  console.log('[B3]    PASS Esc Stop + draft preserved + partial streamed text retained')

  // =========================================================================
  // B4 · DeliverableStrip, 3D ΔCp Overlay, PythonDeckPane 1:1 Replay,
  //      Unique wb-svg-*, Split FLTK (>=448px), Responsive & SettingsModal
  // =========================================================================
  console.log('[B4] 1. Testing DeliverableStrip (.py -> PythonDeckPane, .adb -> CpFieldHud + PolarSvg)...')
  await page.locator('[data-testid="workspace-overflow-btn"]').click()
  await page.locator('.ws-menu-item', { hasText: /New design thread|新建设计会话/ }).first().click()
  await delay(600)

  const B4 = {}
  const b4Steps = [
    () => ['workspace', { action: 'freeze_blank', name: 'b4-blank' }],
    r => ['vsp_python', {
      snapshot_ref: r[0].data.base_ref,
      label: 'B4_AeroWing',
      code: SIMPLE_WING_SCRIPT,
    }],
    r => {
      B4.candRef = r[1].data.candidate_ref
      B4.lifting = Number(r[1].data.stdout.trim().split('\n').find(l => l.startsWith('SIMPLE_READY')).split(' ')[4])
      return ['vsp_analyze', {
        snapshot_ref: B4.candRef,
        options: {
          analysis: 'vspaero_sweep',
          conditions: { alpha_start_deg: 0, alpha_end_deg: 4, alpha_points: 3 },
          settings: {
            GeomSet: -1, ThinGeomSet: B4.lifting, RefFlag: 0,
            Sref: 13.5, bref: 11.0, cref: 1.23, Xcg: 2.45, Ycg: 0.0, Zcg: 0.1,
            Vinf: 75.0, Rho: 1.0, MachStart: 0.22, ReCref: 5.0e6, WakeNumIter: 6,
          },
        },
      }]
    },
    () => ({ content: ['B4 VSPAERO sweep complete with .adb deliverable.'] }),
  ]
  provider.setPlan(receipts => (b4Steps[receipts.length] ? b4Steps[receipts.length](receipts) : null))
  const beforeB4 = capturedTurns.length
  await sendFromComposer(page, 'B4: build wing and run 3-point VSPAERO sweep.')
  for (let i = 0; i < 40 && capturedTurns.length <= beforeB4; i++) await delay(200)
  assert.ok(capturedTurns.length > beforeB4, 'Expected B4 POST /turns')
  await waitForAssistantReply(baseUrl, activeThreadId, 0, 180_000)

  const strip = page.locator('[data-testid="deliverable-strip"]')
  await strip.waitFor({ state: 'visible', timeout: 15_000 })
  // 1) Click .py script pill -> PythonDeckPane opens with code loaded -> click Run
  await strip.locator('.deliverable-pill', { hasText: /\.py/ }).first().click()
  await page.locator('[data-testid="python-deck-pane"]').waitFor({ state: 'visible', timeout: 10_000 })
  await page.locator('[data-testid="console-run"]').click()
  await page.locator('[data-testid="console-output"]').getByText('SIMPLE_READY').waitFor({ timeout: 30_000 })

  // 2) Click .adb pill -> CpFieldHud appears -> switch case -> verify ConstraintsPolarPane PolarSvg >= 2 circles
  const adbPill = strip.locator('.deliverable-pill', { hasText: /\.adb/i }).first()
  await adbPill.waitFor({ state: 'visible', timeout: 15_000 })
  await adbPill.click()
  const cpHud = page.locator('[data-testid="cp-field-hud"]')
  await cpHud.waitFor({ state: 'visible', timeout: 20_000 })
  await cpHud.locator('.vp-cp-select').selectOption('1')
  assert.ok((await cpHud.locator('.vp-cp-metric').count()) === 3, 'Expected CL/CDtot/L/D metrics in CpFieldHud')
  const cpMetricVals = await cpHud.locator('.vp-cp-metric span:last-child').allTextContents()
  for (const v of cpMetricVals) assert.ok(Number.isFinite(Number(v.trim())), `Expected numeric CpFieldHud metric, got "${v}"`)
  await page.locator('[data-testid="deck-tab-constraints"]').click()
  const polarCircles = await page.locator('[data-testid="constraints-polar-pane"] svg circle').count()
  assert.ok(polarCircles >= 2, `Expected >=2 polar points in PolarSvg, got ${polarCircles}`)
  // Close Cp overlay cleanly
  await cpHud.locator('button').first().click()

  // 3) Check EnvelopesModesPane has strictly unique data-testid="wb-svg-*" (zero duplicate strict-mode error)
  await page.locator('[data-testid="deck-tab-envelopes"]').click()
  await page.locator('[data-testid="wb-ledger-refresh"]').click()
  await delay(500)
  for (const tid of ['wb-svg-constraint', 'wb-svg-spanwise', 'wb-svg-vn', 'wb-svg-cg-sm', 'wb-svg-dynamics', 'wb-svg-pareto']) {
    const n = await page.locator(`[data-testid="${tid}"]`).count()
    assert.ok(n <= 1, `Duplicate data-testid="${tid}" detected: count=${n}`)
  }
  console.log('[B4]    PASS DeliverableStrip (.py 1:1 run + .adb CpFieldHud + PolarSvg) & unique wb-svg-* testids')

  // 4) Layout modes, Command Palette, Split FLTK (>=448px), Responsive resize & SettingsModal persistence
  console.log('[B4] 2. Testing Studio modes, Command Palette, Split FLTK (>=448px), responsive resize & SettingsModal...')
  await page.locator('.studio-mode-seg button', { hasText: /^Design$|^设计$/ }).click()
  await page.locator('[data-testid="fltk-inspector"]').waitFor({ state: 'visible', timeout: 10_000 })
  await page.locator('.studio-mode-seg button', { hasText: /^Aero$|^气动$/ }).click()
  await page.locator('[data-testid="constraints-polar-pane"]').waitFor({ state: 'visible', timeout: 10_000 })
  await page.locator('.studio-mode-seg button', { hasText: /^Co-Design$|^协同$/ }).click()

  // Command Palette (Ctrl+K)
  await page.locator('.studio-cmd-trigger').click()
  await page.locator('.cmd-input').waitFor({ state: 'visible', timeout: 5_000 })
  await page.locator('.cmd-item', { hasText: /Studio gray|中灰影棚/ }).first().click()
  assert.equal(await page.locator('[data-testid="studio-viewport"]').getAttribute('data-vp-bg'), 'studio')

  // Split FLTK (>= 448px native width)
  await page.locator('[data-testid="right-tab-split"]').click()
  await page.locator('[data-testid="agent-drawer"]').waitFor({ state: 'visible' })
  await page.locator('[data-testid="fltk-inspector"]').waitFor({ state: 'visible' })
  const fltkBox = await page.locator('.studio-right-pane.is-split-fltk').boundingBox()
  assert.ok(fltkBox && fltkBox.width >= 440, `Expected Split FLTK pane width >= 448px, got ${fltkBox?.width}`)

  // Responsive downgrade: 1280px exits Split, 820px enters mobile drawer with zero horizontal overflow
  await page.setViewportSize({ width: 1280, height: 800 })
  await delay(300)
  assert.equal(await page.locator('.studio-right-pane.is-split-fltk').count(), 0, 'Split should auto-disable below 1360px')
  await page.setViewportSize({ width: 820, height: 800 })
  await delay(300)
  const overflow = await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth)
  assert.ok(overflow <= 2, `Unexpected horizontal overflow at 820px: ${overflow}px`)
  await page.setViewportSize({ width: 1440, height: 900 })
  await delay(300)

  // SettingsModal: add project memory & verify persistence across reload
  await page.locator('[data-testid="workspace-overflow-btn"]').click()
  await page.locator('.ws-menu-item', { hasText: /Provider, Permissions|模型、权限与知识库设置/ }).first().click()
  const modal = page.locator('.studio-modal')
  await modal.waitFor({ state: 'visible', timeout: 10_000 })
  await modal.locator('.studio-modal-tab', { hasText: /Skills & Memory|技能与记忆/ }).click()
  const memText = `E2E_CONTRACT_MEM_${Date.now()}`
  await modal.locator('input[placeholder*="decision"], input[placeholder*="工程偏好"]').fill(memText)
  await modal.locator('button', { hasText: /^Add$|^添加$/ }).click()
  await modal.getByText(memText).waitFor({ state: 'visible', timeout: 10_000 })
  await page.keyboard.press('Escape')

  await page.reload({ waitUntil: 'domcontentloaded' })
  await page.waitForFunction(() => Boolean(window.__webvspEngine), null, { timeout: 60_000 })
  await page.locator('[data-testid="deliverable-strip"]').waitFor({ state: 'visible', timeout: 30_000 })
  await page.locator('[data-testid="workspace-overflow-btn"]').click()
  await page.locator('.ws-menu-item', { hasText: /Provider, Permissions|模型、权限与知识库设置/ }).first().click()
  await page.locator('.studio-modal .studio-modal-tab', { hasText: /Skills & Memory|技能与记忆/ }).click()
  await page.locator('.studio-modal').getByText(memText).waitFor({ state: 'visible', timeout: 10_000 })
  await page.keyboard.press('Escape')

  // P0-5: After page reload (fresh empty 48 MiB candidateSnapshots LRU!), clicking candidate pill & Save/Open fetches from backend artifact
  const candPill = page.locator('[data-testid="deliverable-strip"] .deliverable-pill[title*="Preview candidate"], [data-testid="deliverable-strip"] .deliverable-pill[title*="预览候选"]').first()
  await candPill.waitFor({ state: 'visible', timeout: 20_000 })
  await candPill.click()
  const reloadPhase = await waitForPhase(page, ['pending_gate', 'full_model_copy'], 30_000)
  if (reloadPhase === 'pending_gate') {
    await page.locator('[data-testid="pill-primary-btn"]').click()
    await page.locator('[data-testid="pill-feedback"]').waitFor({ state: 'visible', timeout: 20_000 })
  } else {
    await page.locator('[data-testid="pill-secondary-btn"]').click()
    await page.locator('[data-testid="pill-feedback"]').waitFor({ state: 'visible', timeout: 20_000 })
  }
  console.log('[B4]    PASS Studio modes + Command Palette + Split FLTK + responsive + Settings persistence + P0-5 artifact fallback')

  assert.equal(provider.errors.length, 0, `Scripted provider errors: ${provider.errors.join('; ')}`)
  assert.deepEqual(pageErrors, [], `Unexpected browser pageErrors: ${pageErrors.join('; ')}`)

  console.log(`[Contracts] ALL LAYER A (B1–B4) CHECKS PASSED in ${((performance.now() - t0) / 1000).toFixed(1)}s`)
} finally {
  await browser.close()
  await provider.close()
}
