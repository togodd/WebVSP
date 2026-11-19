/**
 * Benchmark A/B/C through the real page engine.
 *
 *   WEBVSP_TEST_PAGE=http://127.0.0.1:5191/ \
 *   WEBVSP_AGENT_API=http://127.0.0.1:8765 \
 *   node scripts/benchmark.mjs
 *
 * Each benchmark: create project → analyze requirements (model) → plan → approve →
 * geometry → sweep → performance → diagnose → report → package. Every step is timed
 * and the model-call stats come from the backend, not from this script.
 */
import { chromium } from 'playwright-core'
import { writeFileSync } from 'node:fs'

const PAGE = process.env.WEBVSP_TEST_PAGE ?? 'http://127.0.0.1:5191/'
const API = process.env.WEBVSP_AGENT_API ?? 'http://127.0.0.1:8765'
const CHROME = process.env.WEBVSP_TEST_CHROMIUM ??
  '/home/togo/.cache/ms-playwright/chromium-1255/chrome-linux64/chrome'

const BENCHMARKS = [
  {
    id: 'A', name: '10 kg / 2 h / 50 km/h / 常规 / 电动',
    text: '设计一架 10 kg、巡航速度 50 km/h、续航 2 小时的电动固定翼无人机，常规布局，载荷 1 kg，最大翼展 3 米。',
    sweep: { mode: 'sweep', alpha_start: -2, alpha_end: 10, alpha_npts: 7, mach: 0.05, wake_iter: 12 },
  },
  {
    id: 'B', name: '25 kg / 5 h / 25 km/h / 飞翼',
    text: '25 kg，续航 5 小时，巡航 25 km/h，飞翼布局，电动。',
    sweep: { mode: 'sweep', alpha_start: -2, alpha_end: 10, alpha_npts: 7, mach: 0.05, wake_iter: 20 },
  },
]

const sleep = (ms) => new Promise((r) => setTimeout(r, ms))

async function api(path, body, method = 'POST') {
  const response = await fetch(API + path, {
    method,
    headers: { 'content-type': 'application/json' },
    body: body === undefined ? undefined : JSON.stringify(body),
  })
  const json = await response.json().catch(() => ({}))
  return { status: response.status, body: json }
}

async function waitTask(taskId, timeoutMs = 600_000) {
  const started = Date.now()
  while (Date.now() - started < timeoutMs) {
    const { body } = await api(`/api/tasks/${taskId}`, undefined, 'GET')
    if (['succeeded', 'failed', 'paused'].includes(body.task?.status)) {
      return { task: body.task, seconds: (Date.now() - started) / 1000 }
    }
    await sleep(1000)
  }
  return { task: { status: 'timeout' }, seconds: (Date.now() - started) / 1000 }
}

async function step(label, fn, results) {
  const started = Date.now()
  try {
    const value = await fn()
    results.push({ step: label, seconds: (Date.now() - started) / 1000, ok: true })
    return value
  } catch (error) {
    results.push({ step: label, seconds: (Date.now() - started) / 1000, ok: false, error: String(error) })
    return null
  }
}

async function runOne(browser, bench) {
  const context = await browser.newContext({ viewport: { width: 1400, height: 900 }, locale: 'zh-CN' })
  const page = await context.newPage()
  page.setDefaultTimeout(240_000)
  await page.goto(PAGE)
  await page.evaluate(() => localStorage.removeItem('webvsp.agent.project'))
  await page.reload()
  await page.waitForFunction(() => document.querySelector('[data-ready="1"]'), { timeout: 180_000 })
  await page.getByTestId('agent-open').click()
  await page.waitForFunction(() => /已连接后端/.test(document.querySelector('[data-testid="agent-drawer"]')?.textContent ?? ''), { timeout: 30_000 })
  const projectId = await page.evaluate(() => localStorage.getItem('webvsp.agent.project'))
  const steps = []
  const failures = []

  const analyzed = await step('analyze (model)', async () => {
    const r = await api(`/api/projects/${projectId}/requirements/analyze`,
      { text: bench.text, apply: true, use_llm: true })
    if (r.status !== 200 || !r.body.applied) throw new Error(`analyze ${r.status}: ${JSON.stringify(r.body).slice(0, 200)}`)
    return r.body
  }, steps)
  if (!analyzed) { failures.push('requirements'); await context.close(); return { bench, projectId, steps, failures } }

  const plan = await step('plan', async () => {
    const r = await api(`/api/projects/${projectId}/agent/turn`, { text: bench.text })
    if (!r.body.plan) throw new Error(`no plan: ${JSON.stringify(r.body.route)}`)
    return r.body.plan
  }, steps)
  if (plan) {
    await step('approve plan + design run', async () => {
      const approved = await api(`/api/projects/${projectId}/agent/plan/approve`, { ledger_id: plan.ledger_id })
      if (approved.status !== 200) throw new Error(`approve ${approved.status}`)
      await waitTask(approved.body.task.id)
    }, steps)
  }

  const state = await api(`/api/projects/${projectId}`, undefined, 'GET')
  const approval = state.body.pending_approval
  if (approval) {
    await step('approve concept', async () => {
      const decision = await api(`/api/approvals/${approval.id}/decide`,
        { decision: 'approved', concept_id: approval.payload.concepts[0].id })
      if (decision.status !== 200) throw new Error(`decide ${decision.status}`)
    }, steps)
  } else {
    failures.push('no concept approval')
  }

  const geometry = await step('geometry', async () => {
    const r = await api(`/api/projects/${projectId}/geometry/build`)
    if (r.status !== 200) throw new Error(`geometry ${r.status}`)
    const done = await waitTask(r.body.id)
    if (done.task.status !== 'succeeded') throw new Error(`geometry ${done.task.status}: ${JSON.stringify(done.task.error).slice(0, 160)}`)
    return done.task
  }, steps)
  if (!geometry) failures.push('geometry')

  const sweep = await step('sweep', async () => {
    const r = await api(`/api/projects/${projectId}/analysis/run`, bench.sweep)
    if (r.status !== 200) throw new Error(`sweep ${r.status}`)
    const done = await waitTask(r.body.id, 900_000)
    if (done.task.status !== 'succeeded') throw new Error(`sweep ${done.task.status}: ${JSON.stringify(done.task.error).slice(0, 160)}`)
    return done.task
  }, steps)
  if (!sweep) failures.push('sweep')

  await step('performance', async () => {
    const r = await api(`/api/projects/${projectId}/performance/run`)
    if (r.status !== 200) throw new Error(`performance ${r.status}`)
    const done = await waitTask(r.body.id, 120_000)
    if (done.task.status !== 'succeeded') throw new Error(`performance ${done.task.status}: ${JSON.stringify(done.task.error).slice(0, 160)}`)
  }, steps)

  await step('diagnose (model)', async () => {
    const r = await api(`/api/projects/${projectId}/agent/diagnose`, { use_llm: true })
    if (r.status !== 200) throw new Error(`diagnose ${r.status}`)
  }, steps)

  await step('report (model)', async () => {
    const r = await api(`/api/projects/${projectId}/agent/report`, { use_llm: true, pdf: true })
    if (r.status !== 200) throw new Error(`report ${r.status}`)
  }, steps)

  await step('package', async () => {
    const r = await api(`/api/projects/${projectId}/agent/design-package`)
    if (r.status !== 200) throw new Error(`package ${r.status}`)
  }, steps)

  const calls = await api(`/api/projects/${projectId}/agent/model-calls`, undefined, 'GET')
  const finalState = await api(`/api/projects/${projectId}`, undefined, 'GET')
  const constraints = finalState.body.constraints_summary
  if (constraints?.blocking?.length) failures.push(`blocking: ${constraints.blocking.map((b) => b.name).join(',')}`)
  if (finalState.body.performance?.warnings?.length) failures.push(`performance warnings: ${finalState.body.performance.warnings.join('; ')}`)

  await context.close()
  return {
    bench,
    projectId,
    steps,
    failures,
    model: calls.body,
    result: {
      sizing: finalState.body.sizing,
      performance: finalState.body.performance,
      constraints: constraints && {
        items: constraints.items.map((item) => `${item.source}:${item.name}:${item.status}`),
        ready: constraints.ready_to_freeze,
      },
    },
  }
}

const browser = await chromium.launch({
  executablePath: CHROME,
  args: ['--no-sandbox', '--enable-unsafe-swiftshader'],
})
const report = []
try {
  for (const bench of BENCHMARKS) {
    console.log(`\n=== Benchmark ${bench.id}: ${bench.name} ===`)
    const result = await runOne(browser, bench)
    report.push(result)
    for (const item of result.steps) {
      console.log(`  ${item.ok ? 'ok  ' : 'FAIL'} ${item.step.padEnd(26)} ${item.seconds.toFixed(1)}s${item.error ? '  ' + item.error.slice(0, 120) : ''}`)
    }
    const model = result.model ?? {}
    console.log(`  model calls: ${model.count ?? 0} · prompt ${model.prompt_tokens ?? 0} · completion ${model.completion_tokens ?? 0} · $${model.cost_usd ?? 0} · errors ${model.errors ?? 0}`)
    if (result.failures.length) console.log(`  failures: ${result.failures.join(' | ')}`)
  }
} finally {
  await browser.close()
}

writeFileSync('/tmp/benchmark-report.json', JSON.stringify(report, null, 2))
console.log('\nwrote /tmp/benchmark-report.json')
