import { chromium } from 'playwright-core'
import { readFileSync } from 'node:fs'

const API = 'http://127.0.0.1:8765'
const post = async (path, body) => {
  const r = await fetch(API + path, { method: 'POST', headers: { 'content-type': 'application/json' }, body: JSON.stringify(body) })
  return r.json()
}
const get = async (path) => (await fetch(API + path)).json()
const sleep = (ms) => new Promise((r) => setTimeout(r, ms))

const script = readFileSync('/home/togo/WebVSP/agent/skills/wing-sizing-check/scripts/check.py', 'utf-8')
const payload = { mtow_kg: 10, wing_area_m2: 1.4, span_m: 3.74, cruise_speed_kmh: 50 }

const browser = await chromium.launch({ executablePath: '/home/togo/.cache/ms-playwright/chromium-1255/chrome-linux64/chrome', args: ['--no-sandbox', '--enable-unsafe-swiftshader'] })
try {
  const project = await post('/api/projects', { name: 'skill-direct' })
  const page = await browser.newPage({ viewport: { width: 1400, height: 900 } })
  page.setDefaultTimeout(180000)
  await page.goto('http://127.0.0.1:5191/')
  await page.waitForFunction(() => document.querySelector('[data-ready="1"]'), { timeout: 120000 })
  for (let i = 0; i < 60; i++) { if ((await get('/api/health')).host) break; await sleep(1000) }
  console.log('host:', (await get('/api/health')).host)

  // The exact code shape skill.run generates: payload + source + printed JSON.
  const code = 'import json as __json\n' + `__source__ = ${JSON.stringify(script)}\n` +
    `__payload__ = __json.loads(${JSON.stringify(JSON.stringify(payload))})\n` +
    "__ns__ = {'__name__': 'skill.check'}\n" +
    "exec(compile(__source__, 'check.py', 'exec'), __ns__)\n" +
    "__result__ = __ns__['run'](__payload__) if 'run' in __ns__ else None\n" +
    "print(__json.dumps(__result__, ensure_ascii=False))"
  const response = await post(`/api/projects/${project.id}/python`, { code })
  const stdout = response?.result?.stdout ?? ''
  const parsed = stdout.trim() ? JSON.parse(stdout.trim().split('\n').pop()) : null
  console.log('direct pyodide:', JSON.stringify(parsed))
  console.log('matches local expectation:', parsed?.aspect_ratio === 9.991 && parsed?.stall_speed_mps === 9.762)

  // Now the full agent path, approving whenever an approval appears.
  for (const name of ['wing-sizing-check']) {
    await post('/api/agent3/skills/install', { project_id: project.id, path: `/home/togo/WebVSP/agent/skills/${name}` })
    await post('/api/agent3/skills/trial', { project_id: project.id, name })
    await post('/api/agent3/skills/enable', { project_id: project.id, name })
  }
  const thread = await post('/api/agent3/threads', { project_id: project.id })
  await post(`/api/agent3/threads/${thread.id}/turns`, {
    text: '用 wing-sizing-check 技能校核：起飞重量 10 kg、翼面积 1.4 m²、翼展 3.74 m、巡航 50 km/h。直接运行脚本给结果。',
  })
  const approved = new Set()
  for (let i = 0; i < 180; i++) {
    const snapshot = await get(`/api/agent3/threads/${thread.id}`)
    for (const event of snapshot.events) {
      if (event.type === 'approval_requested' && !approved.has(event.payload.approval_id)) {
        approved.add(event.payload.approval_id)
        console.log('approving', event.payload.tool, JSON.stringify(event.payload.args).slice(0, 100))
        await post(`/api/agent3/approvals/${event.payload.approval_id}`, { approved: true })
      }
    }
    if (['idle', 'failed'].includes(snapshot.thread.status)) break
    await sleep(1000)
  }
  const final = await get(`/api/agent3/threads/${thread.id}`)
  console.log('status:', final.thread.status)
  for (const e of final.events) {
    const t = e.type, p = e.payload
    if (t === 'tool_call') console.log('call', p.tool, JSON.stringify(p.args).slice(0, 110))
    if (t === 'tool_result') console.log('result', p.tool, String(p.summary), '| result:', JSON.stringify(p.data?.result ?? null).slice(0, 220))
    if (t === 'assistant_message') console.log('ANSWER:', p.content.slice(0, 300))
    if (t === 'error') console.log('ERROR', JSON.stringify(p).slice(0, 200))
  }
} finally {
  await browser.close()
}
