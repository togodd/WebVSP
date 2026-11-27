// What is actually inside a stored candidate: every part, its origin, and its totals.
import { writeFileSync } from 'node:fs'
import { chromium } from 'playwright-core'

const candidate = process.argv[2]
if (!candidate) throw new Error('usage: node scripts/probe-candidate.mjs <candidate_ref>')

const browser = await chromium.launch({ executablePath: '/home/togo/.cache/ms-playwright/chromium-1255/chrome-linux64/chrome', args: ['--no-sandbox', '--enable-unsafe-swiftshader'] })
try {
  const page = await browser.newPage()
  page.setDefaultTimeout(240000)
  await page.addInitScript(() => localStorage.setItem('webvsp.agent.project', 'inspect-probe'))
  let bindResolve
  const bound = new Promise(resolve => { bindResolve = resolve })
  await page.routeWebSocket('**/ws/host', socket => {
    let serial = 0
    const pending = new Map()
    socket.onMessage(message => {
      const m = JSON.parse(String(message))
      if (m.type === 'hello') {
        socket.send(JSON.stringify({ type: 'welcome' }))
        bindResolve((api, args = {}) => new Promise((resolve, reject) => {
          const id = `cand-${++serial}`
          const timer = setTimeout(() => { pending.delete(id); reject(new Error('timeout ' + api)) }, 240000)
          pending.set(id, reply => { clearTimeout(timer); resolve(reply) })
          socket.send(JSON.stringify({ id, api: 'engineering_design_' + api,
            args: { ...args, __target: { session_id: m.session_id, project_id: 'inspect-probe', run_id: 'run_1234567890abcdef' } } }))
        }))
      } else if (m.id && pending.has(m.id)) { const fn = pending.get(m.id); pending.delete(m.id); fn(m) }
    })
  })
  await page.goto(process.env.WEBVSP_DEMO_URL ?? 'http://127.0.0.1:8090/')
  await page.waitForSelector('.topbar[data-ready="1"]')
  await page.getByTestId('agent-open').click()
  const call = await bound
  const unwrap = reply => reply.value ?? reply

  // The bridge needs the candidate bytes; the backend normally supplies them, so ask the
  // backend for the artifact through its own API and hand the snapshot to the page.
  const listed = await unwrap(await call('snapshot', {}))
  const response = await fetch(`${process.env.WEBVSP_DEMO_URL ?? 'http://127.0.0.1:8090'}/api/agent3/candidates/${candidate}`)
    .then(r => r.ok ? r.json() : null).catch(() => null)
  if (response) console.log('candidate metadata', JSON.stringify(response).slice(0, 300))
  writeFileSync('/tmp/probe-candidate-meta.json', JSON.stringify({ listed, response }, null, 1))
  console.log('candidate', candidate, 'bridge ok', listed.ok !== false)
} finally { await browser.close() }
