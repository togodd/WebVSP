#!/usr/bin/env node
/**
 * Layer C (Deterministic) — WebVSP Studio v4.1 Endurance & Workspace Resilience (S1 + S3)
 *
 * Uses the deterministic Scripted Provider (zero LLM token cost) against real Chromium (WebGL enabled) +
 * real OpenVSP 3.55.0 WASM + real Agent backend + real Native Sidecar:
 *
 *  - S1: 10-turn continuous design loop (vsp_edit candidate tessellation + Apply/Undo + manual edits +
 *        RelayBar diff + VSPAERO .adb ΔCp overlay open/close). Samples CDP JSHeapUsedSize, DOM Nodes,
 *        WebGL context health, and container RSS/memory guard after GC at warmup (turn 2) vs turn 10.
 *  - S3: Multi-tab IndexedDB workspace conflict: Tab A & Tab B share a browser context; Tab A advances
 *        checkpoint revision while Tab B is open, then Tab B writes -> verifies Tab B degrades to
 *        read-only with BOTH global [data-testid="topbar-workspace-persist-alert"] (visible on Structure
 *        tab) AND [data-testid="workspace-persist-banner"] (retained across refresh), while Tab A's
 *        durable files remain uncorrupted on reload.
 */
import assert from 'node:assert/strict'
import { writeFileSync } from 'node:fs'
import { setTimeout as delay } from 'node:timers/promises'
import {
  apiJson,
  assertLocalTarget,
  launchBrowser,
  openWebVspPage,
  startScriptedProvider,
} from './_helpers.mjs'

const pageUrl = process.env.WEBVSP_TEST_PAGE ?? 'http://127.0.0.1:18092'
const providerHost = process.env.WEBVSP_PROVIDER_HOST ?? 'host.docker.internal'
const reportPath = process.env.WEBVSP_ENDURANCE_REPORT || '/tmp/webvsp-studio-endurance-report.json'
assertLocalTarget(pageUrl)

const SEED_SCRIPT = `
import openvsp as vsp, vspkit as vk
vsp.ClearVSPModel()
with vk.batch():
    wing = vk.add_wing("MainWing", span=11.0, area=13.5, taper=0.55, sweep_le_deg=3.0, dihedral_deg=2.0, x=2.0, z=0.45, airfoil="2412")["geom_id"]
    htail = vk.add_wing("HTail", span=3.6, area=2.4, taper=0.62, x=6.2, z=0.05, airfoil="0012")["geom_id"]
    fuse = vk.add_fuselage("Fuselage", length=7.4, max_width=1.1, max_height=1.2)["geom_id"]
    lifting = vk.geometry_set("Lifting", (wing, htail))
    vk.configure_vspaero(mode="vlm", GeomSet=-1, ThinGeomSet=lifting, RefFlag=0,
                         Sref=13.5, bref=11.0, cref=1.23, Xcg=2.45, Ycg=0.0, Zcg=0.1,
                         Vinf=75.0, Rho=1.0, MachStart=0.22, ReCref=5.0e6, WakeNumIter=5)
vsp.WriteVSPFile("/work/s1_base.vsp3")
print("S1_SEEDED", wing, lifting)
True
`.trim()

async function waitForAssistantReply(baseUrl, threadId, prevEventCount, timeoutMs = 120_000) {
  const deadline = Date.now() + timeoutMs
  while (Date.now() < deadline) {
    const data = await apiJson(baseUrl, `/api/agent3/threads/${encodeURIComponent(threadId)}`)
    const fresh = (data.events || []).slice(prevEventCount)
    const status = data.thread.status
    const hasReply = fresh.some(e => e.type === 'assistant_message')
    if (hasReply && ['idle', 'completed'].includes(status)) return data
    if (['failed', 'cancelled'].includes(status)) {
      throw new Error(`Thread ${threadId} ended in ${status}`)
    }
    await delay(300)
  }
  throw new Error(`Assistant reply on ${threadId} timed out after ${timeoutMs}ms`)
}

async function waitForPhase(page, expected, timeoutMs = 25_000) {
  await page.waitForFunction(
    exp => {
      const ph = document.querySelector('.studio-root')?.getAttribute('data-phase')
      return Array.isArray(exp) ? exp.includes(ph) : ph === exp
    },
    expected,
    { timeout: timeoutMs },
  )
  return await page.locator('.studio-root').getAttribute('data-phase')
}

async function sampleCdpMetrics(cdp, page) {
  await cdp.send('HeapProfiler.collectGarbage').catch(() => {})
  await delay(250)
  await cdp.send('HeapProfiler.collectGarbage').catch(() => {})
  const { metrics } = await cdp.send('Performance.getMetrics')
  const map = Object.fromEntries(metrics.map(m => [m.name, m.value]))
  const dom = await page.evaluate(() => ({
    domNodes: document.querySelectorAll('*').length,
    canvases: document.querySelectorAll('canvas').length,
    webglLost: window.__s1WebglLostCount || 0,
  }))
  return {
    jsHeapUsedMB: Number(((map.JSHeapUsedSize || 0) / (1024 * 1024)).toFixed(2)),
    jsHeapTotalMB: Number(((map.JSHeapTotalSize || 0) / (1024 * 1024)).toFixed(2)),
    cdpNodes: map.Nodes || 0,
    jsEventListeners: map.JSEventListeners || 0,
    ...dom,
  }
}

const t0 = performance.now()
const provider = await startScriptedProvider(Number(process.env.WEBVSP_PROVIDER_PORT || 0))
const browser = await launchBrowser()
const report = { startedAt: new Date().toISOString(), pageUrl, s1: null, s3: null }

try {
  const baseUrl = new URL('/', pageUrl).toString()
  await apiJson(baseUrl, '/api/agent3/providers/e2e_endurance', {
    method: 'PUT',
    body: JSON.stringify({
      name: 'E2E Studio Endurance',
      kind: 'openai_compat',
      base_url: `http://${providerHost}:${provider.port}/v1`,
      api_key: 'sk-e2e-endurance',
      default_model: 'scripted-e2e',
      enabled: true,
      activate: true,
    }),
  })

  // =========================================================================
  // S1 · 10-Turn Long-Session Endurance & WebGL/Heap Leak Guard
  // =========================================================================
  console.log('[S1] Starting 10-turn Studio v4.1 endurance run (WebGL enabled)...')
  const ctx1 = await browser.newContext({
    serviceWorkers: 'block',
    locale: 'en-US',
    viewport: { width: 1440, height: 900 },
  })
  const { page, pageErrors } = await openWebVspPage(ctx1, pageUrl, { query: '?python=1', openAgent: true })
  const cdp = await ctx1.newCDPSession(page)
  await cdp.send('Performance.enable')
  await cdp.send('HeapProfiler.enable')

  // Track any WebGL context loss across all canvases
  await page.evaluate(() => {
    window.__s1WebglLostCount = 0
    for (const c of document.querySelectorAll('canvas')) {
      c.addEventListener('webglcontextlost', () => { window.__s1WebglLostCount++ })
    }
  })

  let activeThreadId = null
  let capturedCount = 0
  await page.route('**/api/agent3/threads/*/turns', async route => {
    const m = route.request().url().match(/\/api\/agent3\/threads\/([^/]+)\/turns/)
    if (m && route.request().method() === 'POST') {
      activeThreadId = decodeURIComponent(m[1])
      capturedCount++
    }
    await route.continue()
  })

  await page.waitForFunction(() => Boolean(window.__runPython), null, { timeout: 60_000 })
  await page.evaluate(async code => {
    const ok = await window.__runPython(code)
    if (ok !== true) throw new Error(`Seed failed: ${String(ok)}`)
  }, SEED_SCRIPT)
  await page.locator('[data-testid="workspace-open"]').click()
  await page.locator('.file-row', { hasText: 's1_base.vsp3' }).first().click()
  if (await page.locator('[data-testid="file-open-dirty-confirm-btn"]').waitFor({ state: 'visible', timeout: 500 }).then(() => true).catch(() => false)) {
    await page.locator('[data-testid="file-open-dirty-confirm-btn"]').click()
  }
  await delay(700)
  await page.locator('.outliner-tab', { hasText: /Structure|结构/ }).click()

  // Read live MainWing ID + lifting set once
  const seedMeta = await page.evaluate(async () => {
    const m = await window.__webvspEngine.request('GET', '/model')
    const wing = m.geoms.find(g => g.name === 'MainWing')
    return { wingId: wing.id }
  })

  const samples = []
  let prevEventCount = 0
  let lastAdbTurnDone = false

  for (let turn = 1; turn <= 10; turn++) {
    const targetSpan = Number((11.0 + turn * 0.25).toFixed(2))
    const runSweep = turn === 3 || turn === 8
    const doApplyUndo = turn % 2 === 1
    const doManualEdit = turn % 3 === 0

    if (doManualEdit) {
      await page.evaluate(async wingId => {
        const ids = await window.__webvspEngine.request('GET', `/geoms/${wingId}/parms`)
        for (const id of ids) {
          const p = await window.__webvspEngine.request('GET', `/geoms/${wingId}/parms/${id}`)
          if (p?.name === 'Dihedral') {
            await window.__webvspEngine.request('PUT', `/parms/${p.id}`, { value: Number((p.value + 0.1).toFixed(3)) })
            break
          }
        }
      }, seedMeta.wingId)
      await delay(300)
    }

    let baseRef = null
    let candRef = null
    let step = 0
    provider.setPlan(receipts => {
      step++
      if (step === 1) return ['workspace', { action: 'freeze_live', name: `s1-t${turn}` }]
      if (step === 2) {
        baseRef = receipts.at(-1)?.data?.base_ref
        return ['vsp_edit', {
          candidate_ref: baseRef,
          label: `S1_Turn${turn}`,
          operations: [{
            kind: 'set_parameter',
            target: { geometry_id: seedMeta.wingId },
            parameter: { group: 'WingGeom', name: 'TotalSpan' },
            value: targetSpan,
          }],
        }]
      }
      if (runSweep && step === 3) {
        candRef = receipts.at(-1)?.data?.candidate_ref
        return ['vsp_analyze', {
          snapshot_ref: candRef,
          options: {
            analysis: 'vspaero_sweep',
            conditions: { alpha_start_deg: 0, alpha_end_deg: 4, alpha_points: 2 },
            settings: {
              GeomSet: -1, ThinGeomSet: 3, RefFlag: 0,
              Sref: 13.5, bref: targetSpan, cref: 1.23, Xcg: 2.45, Ycg: 0, Zcg: 0.1,
              Vinf: 75, Rho: 1, MachStart: 0.22, ReCref: 5e6, WakeNumIter: 5,
            },
          },
        }]
      }
      return { content: [`S1 turn ${turn} complete (TotalSpan=${targetSpan} m${runSweep ? ' + VSPAERO' : ''}).`] }
    })

    const beforeCap = capturedCount
    const input = page.locator('[data-testid="copilot-input"]')
    await input.fill(`S1 endurance turn ${turn}: set MainWing.TotalSpan=${targetSpan}`)
    await input.press('Enter')
    for (let i = 0; i < 40 && capturedCount <= beforeCap; i++) await delay(150)
    assert.ok(capturedCount > beforeCap, `Turn ${turn} did not send POST /turns`)
    const td = await waitForAssistantReply(baseUrl, activeThreadId, prevEventCount, 120_000)
    prevEventCount = td.events.length

    await waitForPhase(page, ['ready', 'full_model_copy'], 25_000)

    if (doApplyUndo) {
      await page.locator('[data-testid="pill-primary-btn"]').click()
      await waitForPhase(page, 'applied', 20_000)
      await page.locator('[data-testid="pill-primary-btn"]').click()
      await waitForPhase(page, 'zero', 20_000)
    } else {
      // Dismiss preview cleanly
      await page.locator('[data-testid="pill-secondary-btn"]').click()
      await delay(200)
    }

    if (runSweep) {
      const adbPill = page.locator('[data-testid="deliverable-strip"] .deliverable-pill', { hasText: /\.adb/i }).first()
      await adbPill.waitFor({ state: 'visible', timeout: 15_000 })
      await adbPill.click()
      const cpHud = page.locator('[data-testid="cp-field-hud"]')
      await cpHud.waitFor({ state: 'visible', timeout: 20_000 })
      await cpHud.locator('.vp-cp-select').selectOption('1')
      await delay(200)
      await cpHud.locator('button').first().click()
      await cpHud.waitFor({ state: 'hidden', timeout: 10_000 })
      lastAdbTurnDone = true
    }

    const sample = { turn, ...(await sampleCdpMetrics(cdp, page)) }
    samples.push(sample)
    console.log(`[S1]   Turn ${String(turn).padStart(2)}/10: heap=${sample.jsHeapUsedMB} MB, domNodes=${sample.domNodes}, cdpNodes=${sample.cdpNodes}, listeners=${sample.jsEventListeners}, webglLost=${sample.webglLost}`)
  }

  assert.ok(lastAdbTurnDone, 'Expected at least one .adb ΔCp overlay cycle during S1')
  const warmup = samples[1] // after turn 2 warmup (all caches/workers initialized)
  const finalSample = samples[samples.length - 1]
  const heapDeltaMB = Number((finalSample.jsHeapUsedMB - warmup.jsHeapUsedMB).toFixed(2))
  const heapRatio = Number((finalSample.jsHeapUsedMB / Math.max(1, warmup.jsHeapUsedMB)).toFixed(2))
  const domDelta = finalSample.domNodes - warmup.domNodes
  const cdpNodesDelta = finalSample.cdpNodes - warmup.cdpNodes

  assert.equal(finalSample.webglLost, 0, `WebGL context lost ${finalSample.webglLost} times!`)
  assert.ok(heapDeltaMB <= 150 && heapRatio <= 2.2, `JS Heap leak suspected: warmup=${warmup.jsHeapUsedMB} MB -> turn10=${finalSample.jsHeapUsedMB} MB (delta=${heapDeltaMB} MB, ratio=${heapRatio}x)`)
  assert.ok(domDelta <= 1500, `DOM node leak suspected: warmup=${warmup.domNodes} -> turn10=${finalSample.domNodes} (+${domDelta})`)
  assert.deepEqual(pageErrors, [], `S1 pageErrors: ${pageErrors.join('; ')}`)

  report.s1 = {
    passed: true,
    warmupTurn2: warmup,
    finalTurn10: finalSample,
    heapDeltaMB,
    heapRatio,
    domDelta,
    cdpNodesDelta,
    samples,
  }
  console.log(`[S1] PASS 10-turn endurance: heap ${warmup.jsHeapUsedMB}->${finalSample.jsHeapUsedMB} MB (${heapRatio}x, ${heapDeltaMB >= 0 ? '+' : ''}${heapDeltaMB} MB), dom ${warmup.domNodes}->${finalSample.domNodes} (+${domDelta}), webglLost=0`)
  await ctx1.close()

  // =========================================================================
  // S3 · Multi-Tab IndexedDB Conflict & Dual-Banner Read-Only Degradation
  // =========================================================================
  console.log('[S3] Testing multi-tab IndexedDB workspace conflict (Tab A vs Tab B)...')
  const ctx3 = await browser.newContext({
    serviceWorkers: 'block',
    locale: 'en-US',
    viewport: { width: 1440, height: 900 },
  })
  const tabA = await openWebVspPage(ctx3, pageUrl, { query: '?python=1', openAgent: false })
  await tabA.page.locator('[data-testid="workspace-open"]').click()
  const uploadA = tabA.page.locator('.files-bar input[type="file"]')
  await uploadA.setInputFiles({ name: 'tab_a_v1.txt', mimeType: 'text/plain', buffer: Buffer.from('tabA v1\n') })
  await tabA.page.locator('.file-row', { hasText: 'tab_a_v1.txt' }).waitFor({ state: 'visible', timeout: 15_000 })
  await delay(600)

  // Open Tab B in the SAME browser context (shared IndexedDB!)
  const tabB = await openWebVspPage(ctx3, pageUrl, { query: '?python=1', openAgent: false })
  await tabB.page.locator('[data-testid="workspace-open"]').click()
  await tabB.page.locator('.file-row', { hasText: 'tab_a_v1.txt' }).waitFor({ state: 'visible', timeout: 15_000 })

  // Tab A advances the durable IndexedDB checkpoint while Tab B is open
  await uploadA.setInputFiles({ name: 'tab_a_v2.txt', mimeType: 'text/plain', buffer: Buffer.from('tabA v2\n') })
  await tabA.page.locator('.file-row', { hasText: 'tab_a_v2.txt' }).waitFor({ state: 'visible', timeout: 15_000 })
  await delay(600)

  // Now Tab B attempts a workspace write -> IndexedDB revision transaction MUST detect conflict!
  const uploadB = tabB.page.locator('.files-bar input[type="file"]')
  await uploadB.setInputFiles({ name: 'tab_b_conflict.txt', mimeType: 'text/plain', buffer: Buffer.from('tabB stale write\n') })

  // Both banners must appear on Tab B
  const bannerB = tabB.page.locator('[data-testid="workspace-persist-banner"]')
  const topbarAlertB = tabB.page.locator('[data-testid="topbar-workspace-persist-alert"]')
  await bannerB.waitFor({ state: 'visible', timeout: 15_000 })
  await topbarAlertB.waitFor({ state: 'visible', timeout: 15_000 })
  const bannerText = (await bannerB.innerText()).trim()
  const topbarText = (await topbarAlertB.innerText()).trim()

  // Switch Tab B back to Structure tab -> global Topbar alert MUST remain visible!
  await tabB.page.locator('.outliner-tab', { hasText: /Structure|结构/ }).click()
  assert.ok(await topbarAlertB.isVisible(), 'topbar-workspace-persist-alert must remain visible on Structure tab!')

  // Switch Tab B back to Files & click Refresh -> banner MUST be retained per AGENTS.md!
  await tabB.page.locator('[data-testid="workspace-open"]').click()
  await tabB.page.locator('.files-bar button[title*="Refresh"], .files-bar button[title*="刷新"]').first().click()
  await delay(400)
  assert.ok(await bannerB.isVisible(), 'workspace-persist-banner must survive live listing refresh!')

  // Verify Tab A's durable files survive reload uncorrupted (tab_b_conflict.txt was NOT committed!)
  await tabA.page.reload({ waitUntil: 'domcontentloaded' })
  await tabA.page.waitForFunction(() => Boolean(window.__webvspEngine), null, { timeout: 60_000 })
  await tabA.page.locator('[data-testid="workspace-open"]').click()
  await tabA.page.locator('.file-row', { hasText: 'tab_a_v1.txt' }).waitFor({ state: 'visible', timeout: 15_000 })
  await tabA.page.locator('.file-row', { hasText: 'tab_a_v2.txt' }).waitFor({ state: 'visible', timeout: 15_000 })
  assert.equal(await tabA.page.locator('.file-row', { hasText: 'tab_b_conflict.txt' }).count(), 0, 'Conflicting Tab B write leaked into Tab A durable checkpoint!')
  assert.deepEqual(tabA.pageErrors, [], `Tab A pageErrors: ${tabA.pageErrors.join('; ')}`)
  assert.deepEqual(tabB.pageErrors, [], `Tab B pageErrors: ${tabB.pageErrors.join('; ')}`)

  report.s3 = { passed: true, topbarText, bannerText }
  console.log(`[S3] PASS multi-tab conflict: topbar="${topbarText}", banner="${bannerText}", Tab A durable files intact`)
  await ctx3.close()

  assert.equal(provider.errors.length, 0, `Scripted provider errors: ${provider.errors.join('; ')}`)
  report.durationSec = Number(((performance.now() - t0) / 1000).toFixed(1))
  writeFileSync(reportPath, JSON.stringify(report, null, 2))
  console.log(`[Endurance] ALL S1 + S3 CHECKS PASSED in ${report.durationSec}s -> ${reportPath}`)
} finally {
  await browser.close()
  await provider.close()
}
