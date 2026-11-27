// Does the build now tell the user WHY a "delta" came out as a taper?
import { chromium } from 'playwright-core'

const bad = [
  { kind: 'add_geometry', ref: 'wing', type: 'WING', name: 'BadDelta' },
  { kind: 'set_parameter', target: { ref: 'wing' }, parameter: { name: 'TotalSpan' }, value: 2.5 },
  { kind: 'set_parameter', target: { ref: 'wing' }, parameter: { name: 'TotalArea' }, value: 1.6 },
  { kind: 'set_parameter', target: { ref: 'wing' }, parameter: { name: 'Root_Chord' }, value: 1.28 },
  { kind: 'set_parameter', target: { ref: 'wing' }, parameter: { name: 'Tip_Chord' }, value: 0 },
  { kind: 'set_parameter', target: { ref: 'wing' }, parameter: { name: 'Sweep' }, value: 44.32 },
]
const good = [
  { kind: 'add_geometry', ref: 'wing', type: 'WING', name: 'GoodDelta' },
  { kind: 'set_parameter', target: { ref: 'wing' }, section: { surface_index: 0, section_index: 1 }, parameter: { name: 'Span' }, value: 1.25 },
  { kind: 'set_parameter', target: { ref: 'wing' }, section: { surface_index: 0, section_index: 1 }, parameter: { name: 'Root_Chord' }, value: 1.28 },
  { kind: 'set_parameter', target: { ref: 'wing' }, section: { surface_index: 0, section_index: 1 }, parameter: { name: 'Tip_Chord' }, value: 0.026 },
  { kind: 'set_parameter', target: { ref: 'wing' }, section: { surface_index: 0, section_index: 1 }, parameter: { name: 'Sweep' }, value: 44.32 },
]

const browser = await chromium.launch({ executablePath: '/home/togo/.cache/ms-playwright/chromium-1255/chrome-linux64/chrome', args: ['--no-sandbox', '--enable-unsafe-swiftshader'] })
try {
  const page = await browser.newPage()
  page.setDefaultTimeout(180000)
  await page.addInitScript(() => localStorage.setItem('webvsp.agent.project', 'shape-project'))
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
          const id = `shape-${++serial}`
          const timer = setTimeout(() => { pending.delete(id); reject(new Error('timeout ' + api)) }, 180000)
          pending.set(id, reply => { clearTimeout(timer); resolve(reply) })
          socket.send(JSON.stringify({ id, api: 'engineering_design_' + api,
            args: { ...args, __target: { session_id: m.session_id, project_id: 'shape-project', run_id: 'run_1234567890abcdef' } } }))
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
  for (const [label, operations] of [['BAD (TotalSpan then chords, tip 0)', bad], ['GOOD (section Span, small tip)', good]]) {
    const reply = await call('candidate_create', { ...base, label, operations })
    const v = reply.value ?? reply
    console.log('\n==', label)
    console.log('planform:', JSON.stringify((v.planform ?? []).map(p => ({ span: +p.span.toFixed(3), root: +p.rootChord.toFixed(3), tip: +p.tipChord.toFixed(4), le: +p.leSweep.toFixed(2), te: +p.teSweep.toFixed(2), shape: p.shape }))))
    for (const w of (v.warnings ?? [])) console.log('warning:', w)
  }
} finally { await browser.close() }
