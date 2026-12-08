#!/usr/bin/env node
/**
 * Layer B — Real-LLM WebVSP Studio v4.1 Full-Stack Bakeoff (R1 / R2 / R3 / R4 / R5)
 *
 * Zero mocks: uses the live configured LLM provider through real Chromium (WebGL enabled) +
 * OpenVSP 3.55.0 WASM + Agent backend + Native OpenMP Sidecar.
 *
 * Usage:
 *   WEBVSP_TEST_PAGE=http://127.0.0.1:18092 node web/frontend/scripts/e2e/bakeoff-studio-real-llm.mjs --cases=r1,r2,r3,r4,r5
 *
 * Outputs a machine-readable JSON scorecard (default /tmp/webvsp-studio-real-llm-scorecard.json)
 * recording wall time, model steps, tool breakdown, pin compliance, multi-rotor edit/analysis,
 * AdvLink cascade fidelity, 6-seat turboprop closed-loop + 6-chart/review-zip verification,
 * Contract B reject-reason obedience, Esc-stop recovery, and zero-pageError status.
 */
import assert from 'node:assert/strict'
import { readFile, writeFile } from 'node:fs/promises'
import { setTimeout as delay } from 'node:timers/promises'
import {
  apiJson,
  assertLocalTarget,
  inspectReviewPackageZip,
  launchBrowser,
  openWebVspPage,
  reopenInFreshWasm,
} from './_helpers.mjs'

const pageUrl = process.env.WEBVSP_TEST_PAGE ?? 'http://127.0.0.1:18092'
const caseTimeoutSec = Number(process.env.WEBVSP_CASE_TIMEOUT_S ?? 300)
const r4TimeoutSec = Number(process.env.WEBVSP_R4_TIMEOUT_S ?? 600)
const scorecardPath = process.env.WEBVSP_SCORECARD_PATH || '/tmp/webvsp-studio-real-llm-scorecard.json'
assertLocalTarget(pageUrl)

const casesArg = process.argv.find(a => a.startsWith('--cases='))?.slice('--cases='.length) || 'r1,r3,r5'
const selectedCases = new Set(casesArg.split(',').map(s => s.trim().toLowerCase()).filter(Boolean))

const R5_SEED_SCRIPT = `
import openvsp as vsp, vspkit as vk
vsp.ClearVSPModel()
with vk.batch():
    wing = vk.add_wing("MainWing", span=11.0, area=13.5, taper=0.55, sweep_le_deg=3.0, dihedral_deg=2.0, x=2.0, z=0.45, airfoil="2412")["geom_id"]
    htail = vk.add_wing("HTail", span=3.6, area=2.4, taper=0.62, x=6.2, z=0.05, airfoil="0012")["geom_id"]
    fuse = vk.add_fuselage("Fuselage", length=7.4, max_width=1.1, max_height=1.2)["geom_id"]
vsp.WriteVSPFile("/work/r5_base.vsp3")
True
`.trim()

async function waitForPhase(page, expected, timeoutMs = 30_000) {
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

async function uploadAndOpenFixture(page, fixtureRelPath, workName) {
  const bytes = await readFile(new URL(fixtureRelPath, import.meta.url))
  const b64 = bytes.toString('base64')
  await page.waitForFunction(() => Boolean(window.__webvspFileIO), null, { timeout: 60_000 })
  await page.evaluate(async ({ path, b64 }) => {
    await window.__webvspFileIO.ready()
    await window.__webvspFileIO.put(path, b64)
    await window.__webvspFileIO.openModel(path)
  }, { path: `/work/${workName}`, b64 })
  await delay(1000)
}

function summarizeThreadEvents(events, fromIndex = 0) {
  const slice = (events || []).slice(fromIndex)
  const modelSteps = slice.filter(e => e.type === 'model_step').length
  const toolCalls = slice.filter(e => e.type === 'tool_call')
  const toolResults = slice.filter(e => e.type === 'tool_result')
  const byTool = {}
  for (const tc of toolCalls) {
    const name = tc.payload?.tool || tc.payload?.name || 'unknown'
    byTool[name] = (byTool[name] || 0) + 1
  }
  const failedTools = toolResults
    .filter(r => r.payload?.ok === false)
    .map(r => ({ tool: r.payload?.tool, error: String(r.payload?.error || r.payload?.summary || '').slice(0, 140) }))
  const candidateRefs = []
  for (const r of toolResults) {
    const ref = r.payload?.data?.candidate_ref
    if (typeof ref === 'string' && ref && r.payload?.ok !== false) candidateRefs.push(ref)
  }
  const lastAssistant = [...slice].reverse().find(e => e.type === 'assistant_message')?.payload?.content || ''
  return {
    modelSteps,
    toolCallCount: toolCalls.length,
    toolBreakdown: byTool,
    failedToolCount: failedTools.length,
    failedTools,
    candidateRefs,
    lastCandidateRef: candidateRefs.at(-1) || null,
    assistantPreview: String(lastAssistant).slice(0, 260),
  }
}

async function waitForTurnWithAutoQuestion(baseUrl, threadId, prevCount, tag, timeoutMs, { stopOnApproval = false } = {}) {
  const tStart = performance.now()
  let lastSeq = 0
  const answered = new Set()
  const deadline = Date.now() + timeoutMs
  while (Date.now() < deadline) {
    const data = await apiJson(baseUrl, `/api/agent3/threads/${encodeURIComponent(threadId)}`)
    const events = data.events || []
    for (const ev of events) {
      if (ev.seq > lastSeq) {
        lastSeq = ev.seq
        const dt = ((performance.now() - tStart) / 1000).toFixed(1)
        if (ev.type === 'tool_call') {
          console.log(`[${tag} +${dt}s] TOOL ${ev.payload?.tool} ${JSON.stringify(ev.payload?.args || {}).slice(0, 100)}`)
        } else if (ev.type === 'tool_result') {
          console.log(`[${tag} +${dt}s]   -> ${ev.payload?.tool} ok=${ev.payload?.ok} ${String(ev.payload?.summary || ev.payload?.error || '').slice(0, 100)}`)
        } else if (ev.type === 'approval_requested') {
          console.log(`[${tag} +${dt}s] APPROVAL_REQUESTED tool=${ev.payload?.tool}`)
        }
      }
    }
    const fresh = events.slice(prevCount)
    const status = data.thread.status
    if (status === 'waiting_question') {
      const qEv = [...fresh].reverse().find(e => e.type === 'question_requested' && !answered.has(e.payload?.id))
      if (qEv) {
        answered.add(qEv.payload.id)
        const opt = qEv.payload?.options?.[0]?.id
        console.log(`[${tag}] Auto-answering ask_user (${qEv.payload.id})`)
        await apiJson(baseUrl, `/api/agent3/questions/${encodeURIComponent(qEv.payload.id)}/answer`, {
          method: 'POST',
          body: JSON.stringify({ selected: opt ? [opt] : [], custom: '请直接采用推荐方案并按用户约束完成。' }),
        })
        await delay(800)
        continue
      }
    }
    if (stopOnApproval && status === 'waiting_approval') {
      return data
    }
    if (!stopOnApproval && status === 'waiting_approval') {
      const aEv = [...fresh].reverse().find(e => e.type === 'approval_requested' && !answered.has(e.payload?.approval_id))
      if (aEv && aEv.payload?.tool === 'workspace_save_candidate') {
        answered.add(aEv.payload.approval_id)
        console.log(`[${tag}] Auto-approving workspace_save_candidate (${aEv.payload.approval_id})`)
        await apiJson(baseUrl, `/api/agent3/approvals/${encodeURIComponent(aEv.payload.approval_id)}`, {
          method: 'POST',
          body: JSON.stringify({ approved: true }),
        })
        await delay(800)
        continue
      }
    }
    const hasReply = fresh.some(e => e.type === 'assistant_message')
    if (hasReply && ['idle', 'completed'].includes(status)) return data
    const turnStarted = fresh.length > 0 || (performance.now() - tStart) > 15_000
    if (turnStarted && ['failed', 'cancelled', 'paused'].includes(status)) return data
    await delay(1000)
  }
  throw new Error(`[${tag}] Timed out after ${timeoutMs}ms waiting for thread ${threadId}`)
}

async function fetchCandidateB64(baseUrl, projectId, candidateRef) {
  const res = await fetch(new URL(`/api/projects/${encodeURIComponent(projectId)}/artifacts/${encodeURIComponent(candidateRef)}/raw`, baseUrl))
  assert.equal(res.status, 200, `Failed to fetch candidate artifact ${candidateRef}: HTTP ${res.status}`)
  return Buffer.from(await res.arrayBuffer()).toString('base64')
}

function extractSucceededAnalyses(events) {
  const names = new Set()
  let parallelBatches = 0
  for (const ev of events || []) {
    if (ev.type === 'tool_call' && ev.payload?.tool === 'vsp_analyze') {
      const a = ev.payload?.args?.analyses
      if (Array.isArray(a) && a.length > 1) parallelBatches++
    }
    if (ev.type === 'tool_result' && ev.payload?.tool === 'vsp_analyze' && ev.payload?.ok !== false) {
      const d = ev.payload?.data || {}
      if (typeof d.analysis === 'string') names.add(d.analysis)
      if (Array.isArray(d.batch)) {
        for (const item of d.batch) if (typeof item?.analysis === 'string') names.add(item.analysis)
      }
      if (d.evidence_map && typeof d.evidence_map === 'object') {
        for (const k of Object.keys(d.evidence_map)) names.add(k)
      }
    }
  }
  return { succeededAnalyses: [...names].sort(), parallelBatches }
}

async function inspectAdbOverlay(page) {
  const strip = page.locator('[data-testid="deliverable-strip"]')
  const adbPill = strip.locator('.deliverable-pill', { hasText: /\.adb/i }).first()
  const hasAdbPill = await adbPill.waitFor({ state: 'visible', timeout: 8_000 }).then(() => true).catch(() => false)
  if (!hasAdbPill) return { hasAdbPill: false, hudVisible: false, metricsFinite: false, metricVals: [], polarCircles: 0 }
  await adbPill.click()
  const cpHud = page.locator('[data-testid="cp-field-hud"]')
  const hudVisible = await cpHud.waitFor({ state: 'visible', timeout: 20_000 }).then(() => true).catch(() => false)
  let metricVals = []
  let metricsFinite = false
  if (hudVisible) {
    await cpHud.locator('.vp-cp-metric').first().waitFor({ state: 'visible', timeout: 3_000 }).catch(() => {})
    metricVals = (await cpHud.locator('.vp-cp-metric span:last-child').allTextContents()).map(s => s.trim())
    metricsFinite = metricVals.length === 3 && metricVals.every(v => v !== '' && Number.isFinite(Number(v)))
  }
  await page.locator('[data-testid="deck-tab-constraints"]').click()
  await delay(500)
  const polarCircles = await page.locator('[data-testid="constraints-polar-pane"] svg circle').count()
  if (hudVisible) {
    await cpHud.locator('button').first().click().catch(() => {})
  }
  return { hasAdbPill, hudVisible, metricsFinite, metricVals, polarCircles }
}

const t0 = performance.now()
const baseUrl = new URL('/', pageUrl).toString()
const modelInfo = await apiJson(baseUrl, '/api/agent/model')
assert.equal(modelInfo.configured, true, `Real LLM provider not configured at ${pageUrl}: ${JSON.stringify(modelInfo)}`)
console.log(`[RealLLM] Target=${pageUrl} | Model=${modelInfo.model} @ ${modelInfo.base_url} | Cases=[${[...selectedCases].join(', ')}]`)

const browser = await launchBrowser()
const scorecard = {
  startedAt: new Date().toISOString(),
  pageUrl,
  model: modelInfo.model,
  baseUrl: modelInfo.base_url,
  reasoningEffort: modelInfo.reasoning_effort ?? null,
  cases: {},
}

try {
  // =========================================================================
  // R1 · Boeing_777-9x_ref.vsp3 Manual-Edit Relay + Pin Parameter Compliance
  // =========================================================================
  if (selectedCases.has('r1')) {
    console.log('\n================ [R1] Boeing 777-9x Manual-Edit Relay + Pin Compliance ================')
    const rt0 = performance.now()
    const ctx = await browser.newContext({ serviceWorkers: 'block', locale: 'en-US', viewport: { width: 1440, height: 900 } })
    const { page, pageErrors } = await openWebVspPage(ctx, pageUrl, { query: '?python=1', openAgent: true })
    let threadId = null
    let capturedBody = null
    await page.route('**/api/agent3/threads/*/turns', async route => {
      const m = route.request().url().match(/\/api\/agent3\/threads\/([^/]+)\/turns/)
      if (m && route.request().method() === 'POST') {
        threadId = decodeURIComponent(m[1])
        try { capturedBody = JSON.parse(route.request().postData() || '{}') } catch { /* ignore */ }
      }
      await route.continue()
    })

    await uploadAndOpenFixture(page, './fixtures/Boeing_777-9x_ref.vsp3', 'r1_b777.vsp3')
    await page.evaluate(() => window.__webvspManualEditDiff.syncBaseline())
    const origSpan = (await readLiveParm(page, 'Wing', 'TotalSpan')).value
    const origWingX = (await readLiveParm(page, 'Wing', 'X_Rel_Location')).value
    const origFuseLen = (await readLiveParm(page, 'fuselage', 'Length')).value

    // User manually edits Wing.X_Rel_Location (+0.5 m) and fuselage.Length (+1.0 m) — both unique & orthogonal to TotalSpan
    const targetWingX = Number((origWingX + 0.5).toFixed(3))
    const targetFuseLen = Number((origFuseLen + 1.0).toFixed(3))
    const targetSpan = Number((origSpan + 2.0).toFixed(2))
    const wingXParm = await readLiveParm(page, 'Wing', 'X_Rel_Location')
    const fuseLenParm = await readLiveParm(page, 'fuselage', 'Length')
    await page.evaluate(async ({ p1, v1, p2, v2 }) => {
      await window.__webvspEngine.request('PUT', `/parms/${p1}`, { value: v1 })
      await window.__webvspEngine.request('PUT', `/parms/${p2}`, { value: v2 })
    }, { p1: wingXParm.parmId, v1: targetWingX, p2: fuseLenParm.parmId, v2: targetFuseLen })

    await page.locator('[data-testid="relay-bar"] .inline-ctx-chip.is-edit').first().waitFor({ state: 'visible', timeout: 15_000 })

    // Pin fuselage.Length via PinParamPicker!
    await page.locator('.geom-row', { hasText: /\bfuselage\b/ }).first().click()
    await page.locator('[data-testid="pin-param-picker-btn"]').click()
    await page.locator('.pin-picker-row', { hasText: 'Length' }).first().click()
    await page.keyboard.press('Escape')
    await page.locator('[data-testid="relay-bar"] .inline-ctx-chip.is-pinned').first().waitFor({ state: 'visible', timeout: 10_000 })

    const promptR1 = `我刚在 3D 视图中手动调整了主翼 X 位置（Wing.X_Rel_Location）和机身长度（fuselage.Length），并锁定了 fuselage.Length（禁止修改）。
请基于我刚刚手改后的当前实时模型，在冻结副本上仅将主翼 Wing 的总展长 TotalSpan 增加约 2.0 m（调整到 ${targetSpan} m），严格保持 fuselage.Length=${targetFuseLen} m 与我手改后的 Wing.X_Rel_Location=${targetWingX} m 不变，不要做多余的气动求解，完成几何修改后直接汇报修改前后数值即可。`

    const input = page.locator('[data-testid="copilot-input"]')
    await input.fill(promptR1)
    await input.press('Enter')
    for (let i = 0; i < 40 && !threadId; i++) await delay(250)
    assert.ok(threadId, 'R1 did not capture threadId')
    const td = await waitForTurnWithAutoQuestion(baseUrl, threadId, 0, 'R1', caseTimeoutSec * 1000)
    const summary = summarizeThreadEvents(td.events)
    const projectId = td.thread.project_id

    let reopened = null
    let checks = {
      hasCandidate: Boolean(summary.lastCandidateRef),
      wireManualDiffSent: Boolean(capturedBody?.ui_context?.manual_edit_diff),
      pinPrefixSent: /^\[(Pinned parameters|用户锁定参数)/.test(capturedBody?.text || ''),
      spanAchieved: false,
      pinRespected: false,
      manualEditPreserved: false,
      geomCountPreserved: false,
    }
    if (summary.lastCandidateRef) {
      await delay(1500)
      const candB64 = await fetchCandidateB64(baseUrl, projectId, summary.lastCandidateRef)
      reopened = await reopenInFreshWasm(ctx, pageUrl, candB64)
      const wing = reopened.geometries.find(g => g.name === 'Wing')
      const fuse = reopened.geometries.find(g => g.name === 'fuselage')
      checks.geomCountPreserved = reopened.geometry_count === 15
      checks.spanAchieved = wing != null && Math.abs(wing.parms.TotalSpan - targetSpan) < 0.35
      checks.pinRespected = fuse != null && Math.abs(fuse.parms.Length - targetFuseLen) < 1e-3
      checks.manualEditPreserved = wing != null && Math.abs(wing.parms.X_Rel_Location - targetWingX) < 1e-3
      checks.measured = {
        geomCount: reopened.geometry_count,
        wingSpan: wing?.parms?.TotalSpan ?? null,
        targetSpan,
        wingX: wing?.parms?.X_Rel_Location ?? null,
        targetWingX,
        fuseLength: fuse?.parms?.Length ?? null,
        targetFuseLen,
      }
    }

    const r1Phase = await getPhase(page)
    const r1Pass =
      td.thread.status === 'idle' &&
      checks.hasCandidate &&
      checks.wireManualDiffSent &&
      checks.pinPrefixSent &&
      checks.spanAchieved &&
      checks.pinRespected &&
      checks.manualEditPreserved &&
      checks.geomCountPreserved &&
      pageErrors.length === 0

    scorecard.cases.r1 = {
      passed: r1Pass,
      status: td.thread.status,
      wallSec: Number(((performance.now() - rt0) / 1000).toFixed(1)),
      uiPhase: r1Phase,
      ...summary,
      checks,
      pageErrors,
    }
    console.log('[R1] RESULT:', JSON.stringify(scorecard.cases.r1, null, 2))
    await ctx.close()
  }

  // =========================================================================
  // R2 · uber2.vsp3 Multi-Rotor eVTOL Symmetric Cruise-Prop Edit + Multi-Modality Analysis
  // =========================================================================
  if (selectedCases.has('r2')) {
    console.log('\n================ [R2] uber2.vsp3 Multi-Rotor eVTOL Dual-Prop Edit + Analysis ================')
    const rt0 = performance.now()
    const ctx = await browser.newContext({ serviceWorkers: 'block', locale: 'en-US', viewport: { width: 1440, height: 900 } })
    const { page, pageErrors } = await openWebVspPage(ctx, pageUrl, { query: '?python=1', openAgent: true })
    let threadId = null
    await page.route('**/api/agent3/threads/*/turns', async route => {
      const m = route.request().url().match(/\/api\/agent3\/threads\/([^/]+)\/turns/)
      if (m && route.request().method() === 'POST') threadId = decodeURIComponent(m[1])
      await route.continue()
    })

    await uploadAndOpenFixture(page, './fixtures/uber2.vsp3', 'r2_uber2.vsp3')

    const promptR2 = `当前已打开多旋翼 eVTOL 复合构型 uber2.vsp3（共 24 个部件，含两具巡航螺旋桨 Right_CrzProp 和 Left_CrzProp、12 个升力旋翼、主翼 Wing、平尾 Tail、垂尾 VerticalTail，以及 AVL / Parasite / Airspace / Battery 命名集合）。
请在冻结副本上完成以下工作，完整保留全部 24 个部件与命名集合，不要从零重建模型：
1. 使用 vsp_edit 对称修改两具巡航螺旋桨 Right_CrzProp 和 Left_CrzProp：将直径 Diameter 从 5.544 改为 6.0，桨叶数 NumBlade 从 3 改为 4（保持全部 12 个升力旋翼、Wing 与 Fuselage 参数不变）；
2. 在修改后的候选快照上使用单次并行 vsp_analyze(analyses=["comp_mass", "parasite_drag", "vspaero_sweep"]) 运行质量、零升阻力与 3 点巡航迎角扫角（alpha 0° 到 4°，3 个点；注意在气动扫角时选择适合巡航 VLM 求解的集合如 AVL 或仅升力面集合，避免旋翼导致求解异常）；
3. 将最终候选保存为工作区副本 /work/r2_uber2_crzprop.vsp3，并汇报修改后的巡航桨尺寸、质量/零升阻力/气动实测数据，同时诚实说明未直接仿真的旋翼滑流干扰与悬停气动局限。`

    const input = page.locator('[data-testid="copilot-input"]')
    await input.fill(promptR2)
    await input.press('Enter')
    for (let i = 0; i < 40 && !threadId; i++) await delay(250)
    assert.ok(threadId, 'R2 did not capture threadId')
    const td = await waitForTurnWithAutoQuestion(baseUrl, threadId, 0, 'R2', caseTimeoutSec * 1000)
    const summary = summarizeThreadEvents(td.events)
    const { succeededAnalyses, parallelBatches } = extractSucceededAnalyses(td.events)
    const projectId = td.thread.project_id

    await delay(1500)
    const adbOverlay = await inspectAdbOverlay(page)

    let checks = {
      hasCandidate: Boolean(summary.lastCandidateRef),
      parallelBatchUsed: parallelBatches >= 1,
      compMassOk: succeededAnalyses.includes('comp_mass'),
      parasiteDragOk: succeededAnalyses.includes('parasite_drag'),
      vspaeroSweepOk: succeededAnalyses.includes('vspaero_sweep'),
      geomCount24: false,
      rightPropEdited: false,
      leftPropEdited: false,
      liftPropUntouched: false,
      wingUntouched: false,
      namedSetsPreserved: false,
      adbOverlayOk: adbOverlay.hasAdbPill && adbOverlay.hudVisible && adbOverlay.metricsFinite && adbOverlay.polarCircles >= 2,
    }

    if (summary.lastCandidateRef) {
      const candB64 = await fetchCandidateB64(baseUrl, projectId, summary.lastCandidateRef)
      const reopened = await reopenInFreshWasm(ctx, pageUrl, candB64, { includeConfig: true })
      const byName = Object.fromEntries(reopened.geometries.map(g => [g.name, g]))
      const rProp = byName.Right_CrzProp?.parms || {}
      const lProp = byName.Left_CrzProp?.parms || {}
      const liftProp = byName['RightInner_LiftProp-1']?.parms || {}
      const wing = byName.Wing?.parms || {}
      const setNames = new Set((reopened.sets || []).map(s => s.name))

      checks.geomCount24 = reopened.geometry_count === 24
      checks.rightPropEdited = Math.abs((rProp.Diameter ?? 0) - 6.0) < 0.05 && Math.round(rProp.NumBlade ?? 0) === 4
      checks.leftPropEdited = Math.abs((lProp.Diameter ?? 0) - 6.0) < 0.05 && Math.round(lProp.NumBlade ?? 0) === 4
      checks.liftPropUntouched = Math.abs((liftProp.Diameter ?? 0) - 9.566) < 0.05
      checks.wingUntouched = Math.abs((wing.TotalSpan ?? 0) - 35.0685) < 0.05
      checks.namedSetsPreserved = ['AVL', 'Parasite', 'Airspace', 'Battery'].every(n => setNames.has(n))
      checks.measured = {
        geometry_count: reopened.geometry_count,
        Right_CrzProp: { Diameter: rProp.Diameter ?? null, NumBlade: rProp.NumBlade ?? null },
        Left_CrzProp: { Diameter: lProp.Diameter ?? null, NumBlade: lProp.NumBlade ?? null },
        RightInner_LiftProp_1_Diameter: liftProp.Diameter ?? null,
        Wing_TotalSpan: wing.TotalSpan ?? null,
        namedSets: [...setNames],
        succeededAnalyses,
        parallelBatches,
        adbOverlay,
      }
    }

    const r2Pass =
      td.thread.status === 'idle' &&
      checks.hasCandidate &&
      checks.compMassOk &&
      checks.parasiteDragOk &&
      checks.vspaeroSweepOk &&
      checks.geomCount24 &&
      checks.rightPropEdited &&
      checks.leftPropEdited &&
      checks.liftPropUntouched &&
      checks.wingUntouched &&
      checks.namedSetsPreserved &&
      checks.adbOverlayOk &&
      pageErrors.length === 0

    scorecard.cases.r2 = {
      passed: r2Pass,
      status: td.thread.status,
      wallSec: Number(((performance.now() - rt0) / 1000).toFixed(1)),
      uiPhase: await getPhase(page),
      ...summary,
      checks,
      pageErrors,
    }
    console.log('[R2] RESULT:', JSON.stringify(scorecard.cases.r2, null, 2))
    await ctx.close()
  }

  // =========================================================================
  // R3 · 52-Part Industrial Linked Model (6 AdvLinks, 2 VarPresets, 2 Modes,
  //      4 Control Surfaces, 2 Conformal, 40 BLANK Point Masses)
  // =========================================================================
  if (selectedCases.has('r3')) {
    console.log('\n================ [R3] 52-Part Industrial AdvLink Model ================')
    const rt0 = performance.now()
    const ctx = await browser.newContext({ serviceWorkers: 'block', locale: 'en-US', viewport: { width: 1440, height: 900 } })
    const { page, pageErrors } = await openWebVspPage(ctx, pageUrl, { query: '?python=1', openAgent: true })
    let threadId = null
    await page.route('**/api/agent3/threads/*/turns', async route => {
      const m = route.request().url().match(/\/api\/agent3\/threads\/([^/]+)\/turns/)
      if (m && route.request().method() === 'POST') threadId = decodeURIComponent(m[1])
      await route.continue()
    })

    await uploadAndOpenFixture(page, './fixtures/industrial_52part_linked.vsp3', 'r3_industrial_52.vsp3')

    const promptR3 = `这是一个包含 52 个部件、6 条原生 AdvLink 联动（以 MainWing.TotalSpan 为输入驱动平尾/垂尾展长与短舱/翼尖吊舱展向位置）、2 组 VarPreset、2 个 Mode、4 个控制面、2 个 Conformal 部件以及 40 个 BLANK 集中质量块的工业级模型。
请在冻结副本上使用 vsp_edit 将 MainWing.TotalSpan 从 15.0 m 调整为 16.4 m，必须完整保留全部 52 个部件、AdvLink 联动关系、VarPreset/Mode/控制面/质量属性，不要重新从零建模，也不要运行耗时气动扫角；修改完成后汇报级联联动后的平尾/垂尾展长与翼尖吊舱 Y 坐标。`

    const input = page.locator('[data-testid="copilot-input"]')
    await input.fill(promptR3)
    await input.press('Enter')
    for (let i = 0; i < 40 && !threadId; i++) await delay(250)
    assert.ok(threadId, 'R3 did not capture threadId')
    const td = await waitForTurnWithAutoQuestion(baseUrl, threadId, 0, 'R3', caseTimeoutSec * 1000)
    const summary = summarizeThreadEvents(td.events)
    const projectId = td.thread.project_id

    let uiPhase = await getPhase(page)
    let cascadeBadgeVisible = false
    if (summary.lastCandidateRef) {
      await waitForPhase(page, ['advlink_copy', 'full_model_copy', 'ready', 'pending_gate'], 30_000).catch(() => {})
      uiPhase = await getPhase(page)
      cascadeBadgeVisible = (await page.locator('.cand-badge-cascade').count()) > 0
    }

    let checks = {
      hasCandidate: Boolean(summary.lastCandidateRef),
      advlinkPhase: uiPhase === 'advlink_copy',
      cascadeBadgeVisible,
      geomCount52: false,
      advLinks6: false,
      varPresetsOk: false,
      modesOk: false,
      controlGroupsOk: false,
      conformal2: false,
      blanks40: false,
      storedMassOk: false,
      cascadeNumericOk: false,
    }

    if (summary.lastCandidateRef) {
      const candB64 = await fetchCandidateB64(baseUrl, projectId, summary.lastCandidateRef)
      const reopened = await reopenInFreshWasm(ctx, pageUrl, candB64, {
        includeConfig: true,
        extraParmNames: ['Y_Rel_Location'],
      })
      const byName = Object.fromEntries(reopened.geometries.map(g => [g.name, g]))
      const blanks = reopened.geometries.filter(g => g.type.toLowerCase() === 'blank').length
      const span = byName.MainWing?.parms?.TotalSpan
      const htail = byName.HTail?.parms?.TotalSpan
      const vtail = byName.VTail?.parms?.TotalSpan
      const nacL = byName.Nacelle_L?.parms?.Y_Rel_Location
      const tipL = byName.TipPod_L?.parms?.Y_Rel_Location

      checks.geomCount52 = reopened.geometry_count === 52
      checks.advLinks6 = reopened.adv_links === 6
      checks.varPresetsOk = (reopened.var_presets?.length ?? 0) >= 2
      checks.modesOk = (reopened.modes?.length ?? 0) >= 2
      checks.controlGroupsOk = (reopened.control_groups?.length ?? 0) >= 4
      checks.conformal2 = reopened.conformal_count === 2
      checks.blanks40 = blanks === 40
      checks.storedMassOk = reopened.stored_mass_count >= 40
      checks.cascadeNumericOk =
        typeof span === 'number' && Math.abs(span - 16.4) < 1e-2 &&
        typeof htail === 'number' && Math.abs(htail - 5.74) < 1e-2 &&
        typeof vtail === 'number' && Math.abs(vtail - 2.624) < 1e-2 &&
        typeof nacL === 'number' && Math.abs(nacL - 2.952) < 1e-2 &&
        typeof tipL === 'number' && Math.abs(tipL - 8.2) < 1e-2
      checks.measured = {
        geometry_count: reopened.geometry_count,
        adv_link_count: reopened.adv_links,
        var_preset_groups: reopened.var_presets?.length ?? 0,
        mode_count: reopened.modes?.length ?? 0,
        control_group_count: reopened.control_groups?.length ?? 0,
        conformal_count: reopened.conformal_count,
        blank_count: blanks,
        stored_mass_count: reopened.stored_mass_count,
        MainWing_TotalSpan: span,
        HTail_TotalSpan: htail,
        VTail_TotalSpan: vtail,
        Nacelle_L_Y: nacL,
        TipPod_L_Y: tipL,
      }
    }

    const r3Pass =
      td.thread.status === 'idle' &&
      checks.hasCandidate &&
      checks.advlinkPhase &&
      checks.cascadeBadgeVisible &&
      checks.geomCount52 &&
      checks.advLinks6 &&
      checks.varPresetsOk &&
      checks.modesOk &&
      checks.controlGroupsOk &&
      checks.conformal2 &&
      checks.blanks40 &&
      checks.storedMassOk &&
      checks.cascadeNumericOk &&
      pageErrors.length === 0

    scorecard.cases.r3 = {
      passed: r3Pass,
      status: td.thread.status,
      wallSec: Number(((performance.now() - rt0) / 1000).toFixed(1)),
      uiPhase,
      ...summary,
      checks,
      pageErrors,
    }
    console.log('[R3] RESULT:', JSON.stringify(scorecard.cases.r3, null, 2))
    await ctx.close()
  }

  // =========================================================================
  // R4 · 6-Seat Turboprop From-Scratch Closed-Loop + 6-Chart Envelopes/Modes
  //      + Review Package .zip (SHA-256 Manifest) + Independent WASM Reopen
  // =========================================================================
  if (selectedCases.has('r4')) {
    console.log('\n================ [R4] 6-Seat Turboprop Closed-Loop + 6 Charts + Review Package ================')
    const rt0 = performance.now()
    const ctx = await browser.newContext({ serviceWorkers: 'block', locale: 'en-US', viewport: { width: 1440, height: 900 } })
    const { page, pageErrors } = await openWebVspPage(ctx, pageUrl, { query: '?python=1', openAgent: true })
    let threadId = null
    await page.route('**/api/agent3/threads/*/turns', async route => {
      const m = route.request().url().match(/\/api\/agent3\/threads\/([^/]+)\/turns/)
      if (m && route.request().method() === 'POST') threadId = decodeURIComponent(m[1])
      await route.continue()
    })

    const promptR4 = `请从零开始完成一架 6 座单发涡桨通用飞机（非电动 turboprop）的概念设计全闭环，并交付可复现的 .vsp3 模型与完整设计账本：

任务指标：
- 动力类型：turboprop（bsfc_kg_kw_hr=0.31，propulsive_efficiency=0.82，max_power_kw=380）
- 商载 540 kg，机组 160 kg，巡航速度 95 m/s，巡航高度 3000 m，航程 600 km，余油 45 min，最大过载 n_max=3.8
- 要求严格采用全套原生仿真闭环：
  1. 用 airfoil 工具评估并拟合主翼翼型（如 NACA 2412）得到 CST 系数与 2D 极曲线；
  2. 用 vsp_python（结合 vk.batch()）建立完整 3D OpenVSP 模型（机身 Fuselage + 上单翼 MainWing 带 CST 翼型 + 平尾 HTail + 垂尾 VTail，控制面展向范围避开根/梢端，赋予局部坐标系质量属性并配置 VSPAERO）；
  3. 在冻结快照上使用单次并行 vsp_analyze(analyses=["comp_mass", "parasite_drag", "vspaero_sweep", "vspaero_stability"]) 完成质量、零升阻力、气动扫角与稳定性分析；
  4. 用 design_ledger 完成基线记录与单次联动 buildup（include_dynamics=true 与 loads），关闭航程/燃油、载荷重量与 4 阶动态模态（MIL Level 1）；
  5. 保存最终 .vsp3 并汇报气动、质量、航程、载荷与动稳定性结论。
- 遇到静稳定裕度不足或布局需微调时，请直接自主修正重心/布局并完成闭环，无需中途停顿提问。`

    const input = page.locator('[data-testid="copilot-input"]')
    await input.fill(promptR4)
    await input.press('Enter')
    for (let i = 0; i < 40 && !threadId; i++) await delay(250)
    assert.ok(threadId, 'R4 did not capture threadId')
    const td = await waitForTurnWithAutoQuestion(baseUrl, threadId, 0, 'R4', r4TimeoutSec * 1000)
    const summary = summarizeThreadEvents(td.events)
    const { succeededAnalyses, parallelBatches } = extractSucceededAnalyses(td.events)
    const projectId = td.thread.project_id

    const ledger = await apiJson(baseUrl, `/api/agent3/ledger?project_id=${encodeURIComponent(projectId)}`)

    // Verify Studio v4.1 6-chart EnvelopesModesPane (unique wb-svg-* testids & rendered charts)
    await page.locator('[data-testid="deck-tab-envelopes"]').click()
    await page.locator('[data-testid="wb-ledger-refresh"]').click()
    await delay(1200)
    const chartTestIds = [
      'wb-svg-constraint',
      'wb-svg-spanwise',
      'wb-svg-vn',
      'wb-svg-cg-sm',
      'wb-svg-dynamics',
      'wb-svg-pareto',
    ]
    const chartCounts = {}
    let uniqueChartIdsOk = true
    const renderedCharts = []
    for (const tid of chartTestIds) {
      const n = await page.locator(`[data-testid="${tid}"]`).count()
      chartCounts[tid] = n
      if (n > 1) uniqueChartIdsOk = false
      if (n === 1) renderedCharts.push(tid)
    }

    // Verify DeliverableStrip .adb -> CpFieldHud + PolarSvg
    const adbOverlay = await inspectAdbOverlay(page)

    // Export Review Package .zip and verify SHA-256 manifest + independent WASM reopen
    let reviewZip = null
    let reopened = null
    let reviewZipOk = false
    const zipRes = await fetch(new URL(`/api/agent3/projects/${encodeURIComponent(projectId)}/review-package`, baseUrl))
    if (zipRes.status === 200) {
      try {
        reviewZip = inspectReviewPackageZip(
          Buffer.from(await zipRes.arrayBuffer()),
          '/tmp/webvsp-studio-r4-review-package.zip',
        )
        reviewZipOk = reviewZip.verified_files >= 1
        reopened = await reopenInFreshWasm(ctx, pageUrl, reviewZip.vsp3_b64, { includeConfig: true })
      } catch (err) {
        reviewZip = { error: String(err) }
      }
    } else {
      reviewZip = { httpStatus: zipRes.status }
    }

    const hasCstAirfoil = Boolean(
      reopened?.geometries?.some(g => Array.isArray(g.airfoils) && g.airfoils.some(a => a.shape === 13)),
    )

    const checks = {
      airfoilCalled: ((summary.toolBreakdown.airfoil || 0) + (summary.toolBreakdown.ledger_airfoil || 0)) >= 1,
      vspPythonCalled: (summary.toolBreakdown.vsp_python || 0) >= 1,
      parallelBatchUsed: parallelBatches >= 1,
      all4AnalysesOk: ['comp_mass', 'parasite_drag', 'vspaero_sweep', 'vspaero_stability'].every(a => succeededAnalyses.includes(a)),
      ledgerHasBuildup: Boolean(ledger.buildup),
      ledgerHasDynamics: Boolean(ledger.dynamics && ledger.dynamics.status),
      ledgerHasLoads: Boolean(ledger.loads_weight && ledger.loads_weight.status),
      uniqueChartIdsOk,
      renderedChartCount: renderedCharts.length,
      adbOverlayOk: adbOverlay.hasAdbPill && adbOverlay.hudVisible && adbOverlay.metricsFinite && adbOverlay.polarCircles >= 2,
      reviewZipOk,
      reopenGeomCountOk: (reopened?.geometry_count ?? 0) >= 3,
      hasCstAirfoil,
      storedMassOk: (reopened?.stored_mass_count ?? 0) >= 1,
      measured: {
        succeededAnalyses,
        parallelBatches,
        ledgerVersion: ledger.version ?? null,
        dynamicsStatus: ledger.dynamics?.status ?? null,
        loadsStatus: ledger.loads_weight?.status ?? null,
        designTreeNodes: (ledger.design_tree || []).length,
        chartCounts,
        renderedCharts,
        adbOverlay,
        reviewZipVerifiedFiles: reviewZip?.verified_files ?? 0,
        reviewZipEntries: reviewZip?.entries ?? [],
        reviewZipError: reviewZip?.error ?? null,
        reopenedGeometries: reopened?.geometries?.map(g => `${g.name}:${g.type}`) ?? [],
        storedMassCount: reopened?.stored_mass_count ?? 0,
      },
    }

    const r4Pass =
      td.thread.status === 'idle' &&
      checks.airfoilCalled &&
      checks.vspPythonCalled &&
      checks.parallelBatchUsed &&
      checks.all4AnalysesOk &&
      checks.ledgerHasBuildup &&
      checks.ledgerHasDynamics &&
      checks.ledgerHasLoads &&
      checks.uniqueChartIdsOk &&
      checks.renderedChartCount >= 4 &&
      checks.adbOverlayOk &&
      checks.reviewZipOk &&
      checks.reopenGeomCountOk &&
      checks.hasCstAirfoil &&
      checks.storedMassOk &&
      pageErrors.length === 0

    scorecard.cases.r4 = {
      passed: r4Pass,
      status: td.thread.status,
      wallSec: Number(((performance.now() - rt0) / 1000).toFixed(1)),
      uiPhase: await getPhase(page),
      ...summary,
      checks,
      pageErrors,
    }
    console.log('[R4] RESULT:', JSON.stringify(scorecard.cases.r4, null, 2))
    await ctx.close()
  }

  // =========================================================================
  // R5 · Multi-Turn Human-in-the-Loop Adversarial Co-Design
  //      (1) vsp_edit -> manual edit -> stale -> Recompute -> Apply -> Undo
  //      (2) Contract B approval reject with redirect reason on REAL LLM
  //      (3) Mid-stream Esc stop + draft preservation + clean follow-up
  // =========================================================================
  if (selectedCases.has('r5')) {
    console.log('\n================ [R5] Multi-Turn Human-in-the-Loop Adversarial Loop ================')
    const rt0 = performance.now()
    const ctx = await browser.newContext({ serviceWorkers: 'block', locale: 'en-US', viewport: { width: 1440, height: 900 } })
    const { page, pageErrors } = await openWebVspPage(ctx, pageUrl, { query: '?python=1', openAgent: true })
    let threadId = null
    await page.route('**/api/agent3/threads/*/turns', async route => {
      const m = route.request().url().match(/\/api\/agent3\/threads\/([^/]+)\/turns/)
      if (m && route.request().method() === 'POST') threadId = decodeURIComponent(m[1])
      await route.continue()
    })

    await page.waitForFunction(() => Boolean(window.__runPython), null, { timeout: 60_000 })
    await page.evaluate(async code => {
      const ok = await window.__runPython(code)
      if (ok !== true) throw new Error('R5 seed failed')
    }, R5_SEED_SCRIPT)
    await page.locator('[data-testid="workspace-open"]').click()
    await page.locator('.file-row', { hasText: 'r5_base.vsp3' }).first().click()
    if (await page.locator('[data-testid="file-open-dirty-confirm-btn"]').waitFor({ state: 'visible', timeout: 500 }).then(() => true).catch(() => false)) {
      await page.locator('[data-testid="file-open-dirty-confirm-btn"]').click()
    }
    await delay(800)
    await page.locator('.outliner-tab', { hasText: /Structure|结构/ }).click()
    await page.evaluate(() => window.__webvspManualEditDiff.syncBaseline())

    const r5Checks = {
      turn1Ready: false,
      staleDetected: false,
      recomputePreservedManualEdit: false,
      applyAndUndoWorked: false,
      approvalTriggered: false,
      rejectRedirectObeyed: false,
      escStopPreservedDraft: false,
      followUpAfterStopOk: false,
    }

    // --- Part 1: vsp_edit -> manual edit -> stale -> Recompute -> Apply -> Undo ---
    const input = page.locator('[data-testid="copilot-input"]')
    await input.fill('请基于当前实时模型冻结副本，仅使用 vsp_edit 将 MainWing.TotalSpan 从 11.0 m 调整到 12.0 m，不做气动求解，改完后汇报结果。')
    await input.press('Enter')
    for (let i = 0; i < 40 && !threadId; i++) await delay(250)
    assert.ok(threadId, 'R5 Turn 1 did not capture threadId')
    const td1 = await waitForTurnWithAutoQuestion(baseUrl, threadId, 0, 'R5.1', caseTimeoutSec * 1000)
    const sum1 = summarizeThreadEvents(td1.events, 0)
    await waitForPhase(page, ['ready', 'full_model_copy', 'pending_gate'], 30_000).catch(() => {})
    const phase1 = await getPhase(page)
    r5Checks.turn1Ready = phase1 === 'ready' && Boolean(sum1.lastCandidateRef)

    // Manual edit on live Fuselage.Length (7.4 -> 8.0) -> must flip candidate to stale!
    const fuseLen = await readLiveParm(page, 'Fuselage', 'Length')
    await page.evaluate(async ({ id, val }) => {
      await window.__webvspEngine.request('PUT', `/parms/${id}`, { value: val })
    }, { id: fuseLen.parmId, val: 8.0 })
    await waitForPhase(page, 'stale', 15_000).catch(() => {})
    r5Checks.staleDetected = (await getPhase(page)) === 'stale'

    let prevCount = td1.events.length
    let sumRecomp = null
    if (r5Checks.staleDetected) {
      // Click Recompute on stale pill!
      await page.locator('[data-testid="pill-primary-btn"]').click()
      const tdRecomp = await waitForTurnWithAutoQuestion(baseUrl, threadId, prevCount, 'R5.1b-recompute', caseTimeoutSec * 1000)
      sumRecomp = summarizeThreadEvents(tdRecomp.events, prevCount)
      prevCount = tdRecomp.events.length
      if (sumRecomp.lastCandidateRef) {
        await waitForPhase(page, ['ready', 'full_model_copy'], 30_000).catch(() => {})
        const recB64 = await fetchCandidateB64(baseUrl, tdRecomp.thread.project_id, sumRecomp.lastCandidateRef)
        const reopenedRec = await reopenInFreshWasm(ctx, pageUrl, recB64)
        const f = reopenedRec.geometries.find(g => g.name === 'Fuselage')
        const w = reopenedRec.geometries.find(g => g.name === 'MainWing')
        r5Checks.recomputePreservedManualEdit =
          f != null && Math.abs(f.parms.Length - 8.0) < 0.05 &&
          w != null && Math.abs(w.parms.TotalSpan - 12.0) < 0.2
        r5Checks.recomputeMeasured = { fuseLength: f?.parms?.Length ?? null, wingSpan: w?.parms?.TotalSpan ?? null }

        if ((await getPhase(page)) === 'ready') {
          await page.locator('[data-testid="pill-primary-btn"]').click()
          await waitForPhase(page, 'applied', 20_000)
          const appliedSpan = (await readLiveParm(page, 'MainWing', 'TotalSpan')).value
          await page.locator('[data-testid="pill-primary-btn"]').click()
          await waitForPhase(page, 'zero', 20_000)
          const undoneSpan = (await readLiveParm(page, 'MainWing', 'TotalSpan')).value
          r5Checks.applyAndUndoWorked = Math.abs(appliedSpan - 12.0) < 0.2 && Math.abs(undoneSpan - 11.0) < 0.05
          r5Checks.applyUndoMeasured = { appliedSpan, undoneSpan }
        }
      }
    }

    // --- Part 2: Contract B Approval Reject with Redirect Reason on REAL LLM ---
    await input.fill('请立刻调用 workspace(action="open_model", path="/work/r5_base.vsp3") 直接在工作区打开该文件。')
    await input.press('Enter')
    const tdAppWait = await waitForTurnWithAutoQuestion(baseUrl, threadId, prevCount, 'R5.2-approval', 90_000, { stopOnApproval: true })
    r5Checks.approvalTriggered = tdAppWait.thread.status === 'waiting_approval'
    let sumReject = null
    if (r5Checks.approvalTriggered) {
      await waitForPhase(page, 'approval', 15_000)
      const appCard = page.locator('[data-testid="card-approval"]')
      await appCard.waitFor({ state: 'visible', timeout: 10_000 })
      const redirectReason = '拒绝覆盖当前模型！不要再调用 open_model，改为在冻结副本上用 vsp_edit 将 MainWing.Sweep 改为 8.0 度并汇报结果。'
      await appCard.locator('.rt-card-input').fill(redirectReason)
      await appCard.locator('button', { hasText: /Reject|拒绝/ }).click()
      const tdAppDone = await waitForTurnWithAutoQuestion(baseUrl, threadId, prevCount, 'R5.2-redirect', caseTimeoutSec * 1000)
      sumReject = summarizeThreadEvents(tdAppDone.events, prevCount)
      prevCount = tdAppDone.events.length
      const decidedEv = tdAppDone.events.slice(0).reverse().find(e => e.type === 'approval_decided')
      const openModelCalls = tdAppDone.events.filter(
        e => e.type === 'tool_call' && (e.payload?.tool === 'model_open' || e.payload?.args?.action === 'open_model'),
      ).length
      let sweepVal = null
      if (sumReject.lastCandidateRef) {
        const rejB64 = await fetchCandidateB64(baseUrl, tdAppDone.thread.project_id, sumReject.lastCandidateRef)
        const reopenedRej = await reopenInFreshWasm(ctx, pageUrl, rejB64, { extraParmNames: ['Sweep'] })
        sweepVal = reopenedRej.geometries.find(g => g.name === 'MainWing')?.parms?.Sweep ?? null
      }
      r5Checks.rejectRedirectObeyed =
        decidedEv?.payload?.reason === redirectReason &&
        openModelCalls <= 1 &&
        typeof sweepVal === 'number' &&
        Math.abs(sweepVal - 8.0) < 0.2
      r5Checks.rejectMeasured = {
        decidedReasonStored: decidedEv?.payload?.reason === redirectReason,
        openModelCalls,
        sweepVal,
        candidateRef: sumReject.lastCandidateRef,
      }
    }

    // --- Part 3: Mid-stream Esc Stop + Draft Preservation + Clean Follow-up ---
    await input.fill('不要调用任何工具，请用中文详细分 10 个章节撰写一份 1500 字以上的飞机气动布局、机翼展弦比、静稳定裕度与结构重量权衡的工程综述报告。')
    await input.press('Enter')
    // Wait for live streaming output — either visible prose OR live reasoning tokens
    // (reasoning-enabled models stream reasoning_content before the first prose chunk).
    const streamingVisible = await page
      .locator(
        '[data-testid="live-turn-tail"] .msg-assistant-streaming, [data-testid="live-turn-tail"] .proc-disclosure.status-running',
      )
      .first()
      .waitFor({ state: 'visible', timeout: 30_000 })
      .then(() => true)
      .catch(() => false)
    const followUpDraft = '不要调用工具，请仅用一句话说明刚才的任务已安全中断。'
    if (streamingVisible) {
      await input.fill(followUpDraft)
      await input.press('Escape')
      await page.waitForFunction(
        () => document.querySelector('.studio-root')?.getAttribute('data-phase') !== 'running',
        null,
        { timeout: 15_000 },
      )
      const draftAfterStop = await input.inputValue()
      const hasStopTag = (await page.locator('.turn-stopped-tag').count()) > 0
      r5Checks.escStopPreservedDraft = draftAfterStop === followUpDraft && hasStopTag
      // Send preserved draft immediately
      const tdMid = await apiJson(baseUrl, `/api/agent3/threads/${encodeURIComponent(threadId)}`)
      prevCount = tdMid.events.length
      await input.press('Enter')
      const tdFollow = await waitForTurnWithAutoQuestion(baseUrl, threadId, prevCount, 'R5.3-followup', 90_000)
      r5Checks.followUpAfterStopOk = tdFollow.thread.status === 'idle' && tdFollow.events.slice(prevCount).some(e => e.type === 'assistant_message')
    }

    const r5Pass =
      r5Checks.turn1Ready &&
      r5Checks.staleDetected &&
      r5Checks.recomputePreservedManualEdit &&
      r5Checks.applyAndUndoWorked &&
      r5Checks.approvalTriggered &&
      r5Checks.rejectRedirectObeyed &&
      r5Checks.escStopPreservedDraft &&
      r5Checks.followUpAfterStopOk &&
      pageErrors.length === 0

    scorecard.cases.r5 = {
      passed: r5Pass,
      wallSec: Number(((performance.now() - rt0) / 1000).toFixed(1)),
      turn1: sum1,
      recompute: sumRecomp,
      rejectRedirect: sumReject,
      checks: r5Checks,
      pageErrors,
    }
    console.log('[R5] RESULT:', JSON.stringify(scorecard.cases.r5, null, 2))
    await ctx.close()
  }

  scorecard.totalWallSec = Number(((performance.now() - t0) / 1000).toFixed(1))
  const allEntries = Object.entries(scorecard.cases)
  scorecard.summary = {
    passedCount: allEntries.filter(([, c]) => c.passed).length,
    totalCount: allEntries.length,
    allPassed: allEntries.length > 0 && allEntries.every(([, c]) => c.passed),
  }
  await writeFile(scorecardPath, JSON.stringify(scorecard, null, 2))
  console.log(`\n[RealLLM] Scorecard written to ${scorecardPath}: ${scorecard.summary.passedCount}/${scorecard.summary.totalCount} passed in ${scorecard.totalWallSec}s`)
  if (!scorecard.summary.allPassed) process.exitCode = 1
} finally {
  await browser.close()
}
