// Deterministic checks for the three new behaviours, on real WASM.
import assert from 'node:assert/strict'
import { chromium } from 'playwright-core'

const browser = await chromium.launch({ executablePath: '/home/togo/.cache/ms-playwright/chromium-1255/chrome-linux64/chrome', args: ['--no-sandbox', '--enable-unsafe-swiftshader'] })
try {
  const page = await browser.newPage()
  page.setDefaultTimeout(240000)
  await page.addInitScript(() => localStorage.setItem('webvsp.agent.project', 'behaviour-probe'))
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
          const id = `beh-${++serial}`
          const timer = setTimeout(() => { pending.delete(id); reject(new Error('timeout ' + api)) }, 240000)
          pending.set(id, reply => { clearTimeout(timer); resolve(reply) })
          socket.send(JSON.stringify({ id, api: 'engineering_design_' + api,
            args: { ...args, __target: { session_id: m.session_id, project_id: 'behaviour-probe', run_id: 'run_1234567890abcdef' } } }))
        }))
      } else if (m.id && pending.has(m.id)) { const fn = pending.get(m.id); pending.delete(m.id); fn(m) }
    })
  })
  await page.goto(process.env.WEBVSP_DEMO_URL ?? 'http://127.0.0.1:8090/')
  await page.waitForSelector('.topbar[data-ready="1"]')
  await page.getByTestId('agent-open').click()
  const call = await bound
  const unwrap = reply => reply.value ?? reply
  const captured = unwrap(await call('snapshot', {}))

  // 1. A width write on a POINT station converts it instead of failing.
  const body = unwrap(await call('candidate_create', { ...captured, label: 'point-convert', operations: [
    { kind: 'add_geometry', ref: 'fus', type: 'FUSELAGE', name: 'Fuselage' },
    { kind: 'set_parameter', target: { ref: 'fus' }, parameter: { name: 'Length' }, value: 6 },
    { kind: 'set_parameter', target: { ref: 'fus' }, section: { surface_index: 0, section_index: 0 },
      parameter: { name: 'Ellipse_Width', group: 'XSecCurve' }, value: 0.4 },
  ] }))
  console.log('point station write ok:', body.ok !== false)
  assert.notEqual(body.ok, false, JSON.stringify(body).slice(0, 400))
  console.log('warnings:', (body.warnings ?? []).map(w => w.slice(0, 90)))

  // 2. A part far from everything is reported as floating, with the measured gap.
  const floating = unwrap(await call('candidate_create', { ...captured, label: 'floating', operations: [
    { kind: 'add_geometry', ref: 'fus', type: 'FUSELAGE', name: 'Fuselage' },
    { kind: 'set_parameter', target: { ref: 'fus' }, parameter: { name: 'Length' }, value: 6 },
    { kind: 'add_geometry', ref: 'wing', type: 'WING', name: 'MainWing' },
    { kind: 'set_parameter', target: { ref: 'wing' }, section: { surface_index: 0, section_index: 1 }, parameter: { name: 'Span' }, value: 2 },
    { kind: 'set_parameter', target: { ref: 'wing' }, section: { surface_index: 0, section_index: 1 }, parameter: { name: 'Root_Chord' }, value: 1 },
    { kind: 'set_parameter', target: { ref: 'wing' }, section: { surface_index: 0, section_index: 1 }, parameter: { name: 'Tip_Chord' }, value: 0.4 },
    { kind: 'set_parameter', target: { ref: 'wing' }, parameter: { name: 'X_Rel_Location' }, value: 20 },
    { kind: 'set_parameter', target: { ref: 'wing' }, parameter: { name: 'Z_Rel_Location' }, value: 6 },
  ] }))
  const detached = (floating.warnings ?? []).find(w => w.includes('touches no other part'))
  console.log('floating detected:', Boolean(detached), detached?.slice(0, 140))
  assert.ok(detached, 'a wing far from the fuselage must be reported')

  // 3. A tail is not graded as a delta.
  const tail = unwrap(await call('candidate_create', { ...captured, label: 'tail', operations: [
    { kind: 'add_geometry', ref: 'fus', type: 'FUSELAGE', name: 'Fuselage' },
    { kind: 'set_parameter', target: { ref: 'fus' }, parameter: { name: 'Length' }, value: 8 },
    { kind: 'add_geometry', ref: 'ht', type: 'WING', name: 'HTail' },
    { kind: 'set_parameter', target: { ref: 'ht' }, section: { surface_index: 0, section_index: 1 }, parameter: { name: 'Span' }, value: 1.5 },
    { kind: 'set_parameter', target: { ref: 'ht' }, section: { surface_index: 0, section_index: 1 }, parameter: { name: 'Root_Chord' }, value: 1.2 },
    { kind: 'set_parameter', target: { ref: 'ht' }, section: { surface_index: 0, section_index: 1 }, parameter: { name: 'Tip_Chord' }, value: 0.9 },
    { kind: 'set_parameter', target: { ref: 'ht' }, parameter: { name: 'X_Rel_Location' }, value: 6.6 },
  ] }))
  const deltaNoise = (tail.warnings ?? []).filter(w => /not a delta|SWEPT wing/.test(w))
  console.log('delta noise on a tail:', deltaNoise.length, deltaNoise.map(w => w.slice(0, 80)))
  assert.equal(deltaNoise.length, 0, 'a horizontal tail must not be graded as a delta')

  console.log('PASS point-station conversion, floating-part detection and tail grading')
} finally { await browser.close() }
