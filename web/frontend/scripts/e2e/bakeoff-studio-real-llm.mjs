#!/usr/bin/env node
/**
 * Layer B — Real-LLM WebVSP Studio v4.1 Full-Stack Bakeoff (R1 / R2 / R3 / R5)
 *
 * Zero mocks: uses the live configured LLM provider through real Chromium (WebGL enabled) +
 * OpenVSP 3.55.0 WASM + Agent backend + Native OpenMP Sidecar.
 *
 * Usage:
 *   WEBVSP_TEST_PAGE=http://127.0.0.1:18092 node web/frontend/scripts/e2e/bakeoff-studio-real-llm.mjs --cases=r1,r3,r5
 *
 * Outputs a machine-readable JSON scorecard (default /tmp/webvsp-studio-real-llm-scorecard.json)
 * recording wall time, model steps, tool breakdown, pin compliance, AdvLink cascade fidelity,
 * Contract B reject-reason obedience, Esc-stop recovery, and zero-pageError status.
 */
import assert from 'node:assert/strict'
import { readFile, writeFile } from 'node:fs/promises'
import { setTimeout as delay } from 'node:timers/promises'
import {
  apiJson,
  assertLocalTarget,
  launchBrowser,
  openWebVspPage,
  reopenInFreshWasm,
} from './_helpers.mjs'

const pageUrl = process.env.WEBVSP_TEST_PAGE ?? 'http://127.0.0.1:18092'
const caseTimeoutSec = Number(process.env.WEBVSP_CASE_TIMEOUT_S ?? 300)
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
    const hasReply = fresh.some(e => e.type === 'assistant_message')
    if (hasReply && ['idle', 'completed'].includes(status)) return data
    if (['failed', 'cancelled'].includes(status)) return data
    await delay(1000)
  }
  throw new Error(`[${tag}] Timed out after ${timeoutMs}ms waiting for thread ${threadId}`)
}

async function fetchCandidateB64(baseUrl, projectId, candidateRef) {
  const res = await fetch(new URL(`/api/projects/${encodeURIComponent(projectId)}/artifacts/${encodeURIComponent(candidateRef)}/raw`, baseUrl))
  assert.equal(res.status, 200, `Failed to fetch candidate artifact ${candidateRef}: HTTP ${res.status}`)
  return Buffer.from(await res.arrayBuffer()).toString('base64')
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
    const streamingVisible = await page.locator('[data-testid="live-turn-tail"] .msg-assistant-streaming')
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
