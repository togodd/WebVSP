// End-to-end: a SHORT prompt, no parameter recipes — the system must get the shape right.
import assert from 'node:assert/strict'
import { chromium } from '/home/togo/WebVSP/web/frontend/node_modules/playwright-core/index.mjs'

const PROMPT = '设计一架三角翼无尾无人机：起飞质量 40 kg、翼展 2.5 m、翼面积 1.6 m²、巡航 40 m/s、海平面 ISA。不要尾翼。完成后保存到 tailless_delta/ 并给出主要气动结果。'

const browser = await chromium.launch({ executablePath: '/home/togo/.cache/ms-playwright/chromium-1255/chrome-linux64/chrome', args: ['--no-sandbox', '--enable-unsafe-swiftshader'] })
const page = await browser.newPage({ viewport: { width: 1500, height: 950 }, locale: 'zh-CN' })
page.setDefaultTimeout(900000)
try {
  await page.goto('http://127.0.0.1:8090/')
  await page.waitForSelector('.topbar[data-ready="1"]')
  await page.getByTestId('agent-open').click()
  await page.locator('.wb-badge.ok').first().waitFor()
  await page.getByTestId('wb-new-thread').click().catch(() => {})
  await page.waitForTimeout(900)
  await page.getByTestId('agent-input').fill(PROMPT)
  await page.getByTestId('agent-send').click()
  const tid = await page.getByTestId('wb-thread-select').inputValue()
  const deadline = Date.now() + 840000
  let sawTool = false
  while (Date.now() < deadline) {
    const d = await (await fetch(`http://127.0.0.1:8090/api/agent3/threads/${tid}`)).json()
    if (d.events.some(e => e.type === 'tool_call')) sawTool = true
    const allow = page.locator('[data-testid^="wb-approval"] button', { hasText: '允许' }).first()
    if (await allow.count().catch(() => 0)) {
      await page.selectOption('[data-testid="wb-scope"]', 'project').catch(() => {})
      await allow.click().catch(() => {})
    }
    const question = page.locator('[data-testid="wb-question-option"]').first()
    if (await question.count().catch(() => 0)) await question.click().catch(() => {})
    if (sawTool && ['idle', 'failed', 'paused'].includes(d.thread.status)) break
    await page.waitForTimeout(3000)
  }
  const d = await (await fetch(`http://127.0.0.1:8090/api/agent3/threads/${tid}`)).json()
  const results = d.events.filter(e => e.type === 'tool_result')
  const builds = results.filter(e => ['design_candidate_create', 'design_component_edit'].includes(e.payload.tool) && e.payload.ok)
  const shapes = builds.flatMap(e => (e.payload.data?.planform ?? []).map(p => ({ name: p.name, shape: p.shape, te: p.teSweep, le: p.leSweep })))
  const lastShape = shapes.at(-1)
  const geometryCounts = builds.map(e => e.payload.data?.geometry_count).filter(v => typeof v === 'number')
  console.log(JSON.stringify({
    status: d.thread.status,
    failures: results.filter(e => !e.payload.ok).map(e => [e.payload.tool, String(e.payload.error).slice(0, 120)]),
    builds: builds.length,
    shapes,
    geometryCounts,
    answer: d.events.filter(e => e.type === 'assistant_message').map(e => e.payload.content).join('\n').slice(-600),
  }, null, 1))
  assert.ok(builds.length >= 1, 'the agent must build a candidate')
  assert.equal(lastShape?.shape, 'delta', `final planform must be a delta: ${JSON.stringify(lastShape)}`)
  assert.ok(Math.abs(lastShape.te) <= 5, 'trailing edge must be near-perpendicular')
  assert.equal(Math.min(...geometryCounts), 2, 'exactly fuselage + one mirrored wing, no tails')
} finally { await browser.close() }
