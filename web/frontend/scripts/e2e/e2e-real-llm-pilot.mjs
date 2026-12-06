#!/usr/bin/env node
/**
 * Golden E2E 4 — Real LLM End-to-End Non-Electric Conceptual Design Closed-Loop Pilot
 *
 * Uses the real configured LLM provider (zero mocks, zero pre-seeded models/ledger)
 * through the live Chromium WebVSP Workbench UI:
 *  - airfoil (NeuralFoil -> CST) -> vsp_python (vk.batch() 3D modeling) ->
 *    single-call parallel vsp_analyze batch -> linked buildup + dynamics + loads_weight ->
 *    export Review Package .zip -> verify SHA-256 manifest -> independently reopen .vsp3 in OpenVSP 3.55.0.
 */
import assert from 'node:assert/strict'
import { setTimeout as delay } from 'node:timers/promises'
import {
  apiJson, assertLocalTarget, inspectReviewPackageZip, launchBrowser,
  openWebVspPage, reopenInFreshWasm, waitForThreadDone,
} from './_helpers.mjs'

const pageUrl = process.env.WEBVSP_TEST_PAGE ?? 'http://127.0.0.1:8090'
const timeoutSec = Number(process.env.WEBVSP_REAL_LLM_TIMEOUT_S ?? 600)
assertLocalTarget(pageUrl)

const PROMPT = `请从零开始完成一架 6 座单发涡桨通用飞机（非电动 turboprop）的概念设计全闭环，并交付可复现的 .vsp3 模型与完整设计账本：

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

const t0 = performance.now()
const browser = await launchBrowser()
try {
  const baseUrl = new URL('/', pageUrl).toString()
  const modelInfo = await apiJson(baseUrl, '/api/agent/model')
  assert.equal(modelInfo.configured, true, 'Real LLM provider must be configured for e2e-real-llm-pilot.mjs')
  console.log(`[E2E-4] Active real LLM: ${modelInfo.model} @ ${modelInfo.base_url} (reasoning=${modelInfo.reasoning_effort})`)

  const context = await browser.newContext({ serviceWorkers: 'block', viewport: { width: 1440, height: 900 } })
  const { page } = await openWebVspPage(context, pageUrl, { openAgent: true })

  let activeThreadId = null
  await page.route('**/api/agent3/threads/*/turns', async route => {
    const m = route.request().url().match(/\/api\/agent3\/threads\/([^/]+)\/turns/)
    if (m && route.request().method() === 'POST') activeThreadId = decodeURIComponent(m[1])
    await route.continue()
  })

  const composer = page.locator('[data-testid="agent-drawer"] textarea').first()
  await composer.fill(PROMPT)
  await composer.press('Enter')
  for (let i = 0; i < 40 && !activeThreadId; i++) await delay(250)
  assert.ok(activeThreadId, 'Expected activeThreadId from turns POST')

  let threadData
  const answeredQuestions = new Set()
  while (true) {
    const remainingMs = Math.max(1000, timeoutSec * 1000 - (performance.now() - t0))
    threadData = await waitForThreadDone(baseUrl, activeThreadId, remainingMs, ev => {
      const elapsed = ((performance.now() - t0) / 1000).toFixed(1)
      if (ev.type === 'tool_call') {
        const name = ev.payload?.tool || ev.payload?.name
        const args = ev.payload?.args || ev.payload?.arguments || {}
        const info = name === 'vsp_analyze' ? `analyses=${JSON.stringify(args.analyses || args.analysis)}`
          : name === 'vsp_python' ? `label=${args.label}` : JSON.stringify(args).slice(0, 80)
        console.log(`[E2E-4 +${elapsed}s] TOOL ${name} (${info})`)
      } else if (ev.type === 'tool_result') {
        console.log(`[E2E-4 +${elapsed}s]   -> ${ev.payload?.tool} ok=${ev.payload?.ok} ${String(ev.payload?.summary || ev.payload?.error || '').slice(0, 100)}`)
      }
    })
    if (threadData.thread.status === 'waiting_question') {
      const qEv = [...(threadData.events || [])].reverse().find(e => e.type === 'question_requested' && !answeredQuestions.has(e.payload?.id))
      if (!qEv) break
      answeredQuestions.add(qEv.payload.id)
      const firstOpt = qEv.payload?.options?.[0]?.id
      console.log(`[E2E-4] Auto-answering ask_user (${qEv.payload.id}) with option=${firstOpt ?? 'custom'}`)
      await apiJson(baseUrl, `/api/agent3/questions/${encodeURIComponent(qEv.payload.id)}/answer`, {
        method: 'POST',
        body: JSON.stringify({ selected: firstOpt ? [firstOpt] : [], custom: '请直接采用推荐方案完成全部仿真与账本闭环。' }),
      })
      await delay(1000)
      continue
    }
    break
  }

  const wallSec = (performance.now() - t0) / 1000
  const projectId = threadData.thread.project_id
  const modelSteps = threadData.events.filter(e => e.type === 'model_step').length
  const toolCalls = threadData.events.filter(e => e.type === 'tool_call')
  const toolContractProbes = toolCalls.filter(t => t.payload?.tool === 'tool_contract' || (t.payload?.tool === 'vsp_inspect' && t.payload?.args?.action === 'contract')).length
  const pythonApiProbes = toolCalls.filter(t => t.payload?.tool === 'python_api' || (t.payload?.tool === 'vsp_inspect' && t.payload?.args?.action === 'python_api')).length
  const parallelBatches = toolCalls.filter(t => t.payload?.tool === 'vsp_analyze' && Array.isArray(t.payload?.args?.analyses) && t.payload.args.analyses.length > 1).length
  const ledger = await apiJson(baseUrl, `/api/agent3/ledger?project_id=${encodeURIComponent(projectId)}`)

  assert.ok(parallelBatches >= 1, 'Expected real LLM to use single-call parallel vsp_analyze batch')
  const zipRes = await fetch(new URL(`/api/agent3/projects/${encodeURIComponent(projectId)}/review-package`, baseUrl))
  assert.equal(zipRes.status, 200, `Review package HTTP ${zipRes.status}`)
  const pkg = inspectReviewPackageZip(Buffer.from(await zipRes.arrayBuffer()), '/tmp/webvsp-e2e4-review-package.zip')
  const reopened = await reopenInFreshWasm(context, pageUrl, pkg.vsp3_b64)
  assert.ok(reopened.geometry_count >= 3, `Expected >= 3 geometries in reopened .vsp3, got ${reopened.geometry_count}`)

  console.log(JSON.stringify({
    status: threadData.thread.status,
    wall_s: Number(wallSec.toFixed(1)),
    model_steps: modelSteps,
    tool_calls: toolCalls.length,
    tool_contract_probes: toolContractProbes,
    python_api_probes: pythonApiProbes,
    parallel_batches: parallelBatches,
    ledger_version: ledger.version,
    has_buildup: Boolean(ledger.buildup),
    dynamics_status: ledger.dynamics?.status ?? null,
    loads_status: ledger.loads_weight?.status ?? null,
    design_tree_nodes: (ledger.design_tree || []).length,
    review_zip_verified_files: pkg.verified_files,
    reopened_geometries: reopened.geometries.map(g => `${g.name}:${g.type}`),
  }, null, 2))
  console.log(`[E2E-4] ALL REAL-LLM PILOT CHECKS PASSED in ${wallSec.toFixed(1)}s`)
} finally {
  await browser.close()
}
