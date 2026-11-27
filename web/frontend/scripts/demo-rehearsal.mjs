/**
 * End-to-end demo rehearsal against the real deployment: send the prompt, approve
 * everything automatically, and report what the agent actually did.
 *
 *   node scripts/demo-rehearsal.mjs [promptFile] [outFile]
 */
import { readFileSync, writeFileSync } from 'node:fs'
import { chromium } from 'playwright-core'

const BASE = process.env.WEBVSP_DEMO_URL ?? 'http://127.0.0.1:8090'
const promptPath = process.argv[2] ?? '/tmp/demo-prompt.txt'
const outPath = process.argv[3] ?? '/tmp/demo-rehearsal.json'
const budgetMs = Number(process.env.WEBVSP_DEMO_BUDGET_MS ?? 3600000)
const prompt = readFileSync(promptPath, 'utf8').trim()

const browser = await chromium.launch({
  executablePath: '/home/togo/.cache/ms-playwright/chromium-1255/chrome-linux64/chrome',
  args: ['--no-sandbox', '--enable-unsafe-swiftshader'],
})
const page = await browser.newPage({ viewport: { width: 1600, height: 1000 }, locale: 'zh-CN' })
page.setDefaultTimeout(budgetMs)
const started = Date.now()
try {
  await page.goto(BASE)
  await page.waitForSelector('.topbar[data-ready="1"]')
  await page.getByTestId('agent-open').click()
  await page.locator('.wb-badge.ok').first().waitFor()
  await page.getByTestId('wb-new-thread').click().catch(() => {})
  await page.waitForTimeout(1200)
  await page.getByTestId('agent-input').fill(prompt)
  await page.getByTestId('agent-send').click()
  const tid = await page.getByTestId('wb-thread-select').inputValue()
  console.log('thread', tid)

  // A redeploy mid-run makes nginx answer with HTML; treat that as "still running".
  const thread = async id => {
    for (let attempt = 0; attempt < 5; attempt += 1) {
      try {
        const response = await fetch(`${BASE}/api/agent3/threads/${id}`)
        if (response.ok) return await response.json()
      } catch { /* retry */ }
      await new Promise(resolve => setTimeout(resolve, 3000))
    }
    return null
  }

  const deadline = Date.now() + budgetMs
  let approvals = 0
  let sawTool = false
  while (Date.now() < deadline) {
    // Approve anything waiting, including scope choices.
    for (const label of ['允许', '本项目', 'Approve']) {
      const button = page.locator(`[data-testid^="wb-approval"] button`, { hasText: label }).first()
      if (await button.count().catch(() => 0)) {
        await page.selectOption('[data-testid="wb-scope"]', 'project').catch(() => {})
        await button.click().catch(() => {})
        approvals += 1
        break
      }
    }
    // The question carousel renders radio inputs; answer the first option and submit.
    const choice = page.locator('.wb-choice-option input').first()
    if (await choice.count().catch(() => 0)) {
      await choice.check().catch(() => {})
      const submit = page.locator('[data-testid="wb-question-submit"]').first()
      if (await submit.count().catch(() => 0)) await submit.click().catch(() => {})
    }
    const d = await thread(tid)
    if (!d) continue
    if (d.events.some(e => e.type === 'tool_call')) sawTool = true
    if (sawTool && ['idle', 'failed', 'paused'].includes(d.thread.status)) break
    await page.waitForTimeout(4000)
  }

  const d = await thread(tid)
  if (!d) throw new Error('could not read the thread after the run')
  const results = d.events.filter(e => e.type === 'tool_result')
  const calls = d.events.filter(e => e.type === 'tool_call')
  const summary = {
    thread: tid,
    status: d.thread.status,
    minutes: +((Date.now() - started) / 60000).toFixed(1),
    approvals,
    calls: calls.length,
    failures: results.filter(e => !e.payload.ok).map(e => ({
      tool: e.payload.tool, error: String(e.payload.error).slice(0, 220) })),
    byTool: Object.entries(results.reduce((acc, e) => {
      const t = e.payload.tool
      acc[t] = acc[t] ?? { ok: 0, failed: 0 }
      acc[t][e.payload.ok ? 'ok' : 'failed'] += 1
      return acc
    }, {})),
    candidates: results.filter(e => e.payload.ok && ['design_candidate_create', 'design_component_edit'].includes(e.payload.tool))
      .map(e => ({ tool: e.payload.tool, ref: e.payload.data?.candidate_ref,
                   label: e.payload.data?.label, geometries: e.payload.data?.geometry_count,
                   planform: e.payload.data?.planform, warnings: e.payload.data?.warnings })),
    compares: results.filter(e => e.payload.ok && e.payload.tool === 'design_candidate_compare')
      .map(e => e.payload.data),
    saved: results.filter(e => e.payload.ok && String(e.payload.tool).includes('workspace'))
      .map(e => ({ tool: e.payload.tool, path: e.payload.data?.path })),
    answer: d.events.filter(e => e.type === 'assistant_message').map(e => e.payload.content).join('\n'),
  }
  writeFileSync(outPath, JSON.stringify(summary, null, 1))
  console.log(JSON.stringify({ status: summary.status, minutes: summary.minutes, calls: summary.calls,
    failures: summary.failures.length, byTool: summary.byTool,
    candidates: summary.candidates.length, compares: summary.compares.length,
    saved: summary.saved.map(s => s.path) }, null, 1))
  console.log('failures:\n' + summary.failures.slice(0, 25).map(f => `  ${f.tool}: ${f.error}`).join('\n'))
} finally {
  await browser.close()
}
