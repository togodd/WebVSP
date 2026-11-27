// Fine tuning must work: relative edits resolve against the current native value.
import assert from 'node:assert/strict'
import { chromium } from 'playwright-core'

const browser = await chromium.launch({ executablePath: '/home/togo/.cache/ms-playwright/chromium-1255/chrome-linux64/chrome', args: ['--no-sandbox', '--enable-unsafe-swiftshader'] })
try {
  const page = await browser.newPage()
  page.setDefaultTimeout(180000)
  await page.addInitScript(() => localStorage.setItem('webvsp.agent.project', 'tune-project'))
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
          const id = `tune-${++serial}`
          const timer = setTimeout(() => { pending.delete(id); reject(new Error('timeout ' + api)) }, 180000)
          pending.set(id, reply => { clearTimeout(timer); resolve(reply) })
          socket.send(JSON.stringify({ id, api: 'engineering_design_' + api,
            args: { ...args, __target: { session_id: m.session_id, project_id: 'tune-project', run_id: 'run_1234567890abcdef' } } }))
        }))
      } else if (m.id && pending.has(m.id)) { const fn = pending.get(m.id); pending.delete(m.id); fn(m) }
    })
  })
  await page.goto('http://127.0.0.1:8090/')
  await page.waitForSelector('.topbar[data-ready="1"]')
  await page.getByTestId('agent-open').click()
  const call = await bound
  const captured = await call('snapshot', {})
  const base = captured.value ?? captured
  const unwrap = reply => reply.value ?? reply
  const wing = [
    { kind: 'add_geometry', ref: 'wing', type: 'WING', name: 'TuneWing' },
    { kind: 'set_parameter', target: { ref: 'wing' }, section: { surface_index: 0, section_index: 1 }, parameter: { name: 'Span' }, value: 1.25 },
    { kind: 'set_parameter', target: { ref: 'wing' }, section: { surface_index: 0, section_index: 1 }, parameter: { name: 'Root_Chord' }, value: 1.28 },
    { kind: 'set_parameter', target: { ref: 'wing' }, section: { surface_index: 0, section_index: 1 }, parameter: { name: 'Tip_Chord' }, value: 0.026 },
    { kind: 'set_parameter', target: { ref: 'wing' }, section: { surface_index: 0, section_index: 1 }, parameter: { name: 'Sweep' }, value: 44.32 },
  ]
  const built = unwrap(await call('candidate_create', { ...base, label: 'tune-v1', operations: wing }))
  assert.notEqual(built.ok, false, JSON.stringify(built).slice(0, 300))
  const spanBefore = built.planform[0].span

  // Fine-tune by percentage on the span and by absolute units on the sweep.
  const tuned = unwrap(await call('candidate_create', { ...built, label: 'tune-v2', operations: [
    { kind: 'set_parameter', target: { name: 'TuneWing' }, section: { surface_index: 0, section_index: 1 }, parameter: { name: 'Span' }, delta_percent: 4 },
    { kind: 'set_parameter', target: { name: 'TuneWing' }, section: { surface_index: 0, section_index: 1 }, parameter: { name: 'Sweep' }, delta: -2 },
  ] }))
  assert.notEqual(tuned.ok, false, JSON.stringify(tuned).slice(0, 300))
  const spanAfter = tuned.planform[0].span
  const sweeps = tuned.readback.filter(r => (r.parameters ?? []).length).map(r => [r.parameters[0].name, +r.parameters[0].actual.toFixed(3)])
  console.log(JSON.stringify({ spanBefore: +spanBefore.toFixed(3), spanAfter: +spanAfter.toFixed(3),
    deltaPercent: +(((spanAfter - spanBefore) / spanBefore) * 100).toFixed(2), sweeps,
    shape: tuned.planform[0].shape, warnings: tuned.warnings ?? [] }, null, 1))
  assert.ok(spanAfter > spanBefore, 'a +4% span edit must grow the span')
  assert.ok(Math.abs((spanAfter / spanBefore - 1) * 100 - 4) < 1.5, 'the relative edit must follow the current value')
} finally { await browser.close() }
