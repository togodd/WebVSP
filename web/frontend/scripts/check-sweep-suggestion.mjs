// The candidate that came out "swept": does the warning now say exactly how to fix it,
// and does following that number actually produce a delta?
import assert from 'node:assert/strict'
import { chromium } from 'playwright-core'

const browser = await chromium.launch({ executablePath: '/home/togo/.cache/ms-playwright/chromium-1255/chrome-linux64/chrome', args: ['--no-sandbox', '--enable-unsafe-swiftshader'] })
try {
  const page = await browser.newPage()
  page.setDefaultTimeout(180000)
  await page.addInitScript(() => localStorage.setItem('webvsp.agent.project', 'delta-fix-project'))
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
          const id = `fix-${++serial}`
          const timer = setTimeout(() => { pending.delete(id); reject(new Error('timeout ' + api)) }, 180000)
          pending.set(id, reply => { clearTimeout(timer); resolve(reply) })
          socket.send(JSON.stringify({ id, api: 'engineering_design_' + api,
            args: { ...args, __target: { session_id: m.session_id, project_id: 'delta-fix-project', run_id: 'run_1234567890abcdef' } } }))
        }))
      } else if (m.id && pending.has(m.id)) { const fn = pending.get(m.id); pending.delete(m.id); fn(m) }
    })
  })
  await page.goto('http://127.0.0.1:8090/')
  await page.waitForSelector('.topbar[data-ready="1"]')
  await page.getByTestId('agent-open').click()
  const call = await bound
  const unwrap = reply => reply.value ?? reply
  const captured = await call('snapshot', {})
  const base = unwrap(captured)

  // The user's actual numbers: root 1.52, tip 0.03, half-span 1.25, sweep 39.43.
  const built = unwrap(await call('candidate_create', { ...base, label: 'swept-as-asked', operations: [
    { kind: 'add_geometry', ref: 'wing', type: 'WING', name: 'MainWing' },
    { kind: 'set_parameter', target: { ref: 'wing' }, section: { surface_index: 0, section_index: 1 }, parameter: { name: 'Span' }, value: 1.25 },
    { kind: 'set_parameter', target: { ref: 'wing' }, section: { surface_index: 0, section_index: 1 }, parameter: { name: 'Root_Chord' }, value: 1.52 },
    { kind: 'set_parameter', target: { ref: 'wing' }, section: { surface_index: 0, section_index: 1 }, parameter: { name: 'Tip_Chord' }, value: 0.03 },
    { kind: 'set_parameter', target: { ref: 'wing' }, section: { surface_index: 0, section_index: 1 }, parameter: { name: 'Sweep' }, value: 39.43 },
  ] }))
  console.log('as asked:', JSON.stringify(built.planform?.[0]))
  const warning = (built.warnings ?? []).find(w => w.includes('SWEPT')) ?? ''
  console.log('warning:', warning)
  const suggested = Number((/set Sweep = ([\d.]+)/.exec(warning) ?? [])[1])
  assert.ok(Number.isFinite(suggested), 'the warning must name a sweep value')

  // Follow the tool's own number; the result must be a delta.
  const fixed = unwrap(await call('candidate_create', { ...built, label: 'straight-te', operations: [
    { kind: 'set_parameter', target: { name: 'MainWing' }, section: { surface_index: 0, section_index: 1 }, parameter: { name: 'Sweep' }, value: suggested },
  ] }))
  const shape = fixed.planform?.[0]
  console.log('after following the suggestion:', JSON.stringify(shape))
  assert.equal(shape.shape, 'delta', `expected delta, got ${JSON.stringify(shape)}`)
  assert.ok(Math.abs(shape.teSweep) <= 5, 'trailing edge must end up near-perpendicular')
  assert.equal((fixed.warnings ?? []).filter(w => w.includes('SWEPT')).length, 0)
  console.log('PASS the suggested sweep turns the taper into a delta')
} finally { await browser.close() }
