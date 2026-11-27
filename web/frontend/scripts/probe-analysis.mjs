// Does a clean whole-aircraft build actually solve? Build, analyse, print the cases.
import { chromium } from 'playwright-core'

const browser = await chromium.launch({ executablePath: '/home/togo/.cache/ms-playwright/chromium-1255/chrome-linux64/chrome', args: ['--no-sandbox', '--enable-unsafe-swiftshader'] })
try {
  const page = await browser.newPage()
  page.setDefaultTimeout(300000)
  await page.addInitScript(() => localStorage.setItem('webvsp.agent.project', 'analysis-probe'))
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
          const id = `an-${++serial}`
          const timer = setTimeout(() => { pending.delete(id); reject(new Error('timeout ' + api)) }, 300000)
          pending.set(id, reply => { clearTimeout(timer); resolve(reply) })
          socket.send(JSON.stringify({ id, api: 'engineering_design_' + api,
            args: { ...args, __target: { session_id: m.session_id, project_id: 'analysis-probe', run_id: 'run_1234567890abcdef' } } }))
        }))
      } else if (m.id && pending.has(m.id)) { const fn = pending.get(m.id); pending.delete(m.id); fn(m) }
    })
  })
  await page.goto(process.env.WEBVSP_DEMO_URL ?? 'http://127.0.0.1:8090/')
  await page.waitForSelector('.topbar[data-ready="1"]')
  await page.getByTestId('agent-open').click()
  const call = await bound
  const unwrap = reply => reply.value ?? reply

  const wing = (ref, name, span, root, tip) => [
    { kind: 'add_geometry', ref, type: 'WING', name },
    { kind: 'set_parameter', target: { ref }, section: { surface_index: 0, section_index: 1 }, parameter: { name: 'Span' }, value: span },
    { kind: 'set_parameter', target: { ref }, section: { surface_index: 0, section_index: 1 }, parameter: { name: 'Root_Chord' }, value: root },
    { kind: 'set_parameter', target: { ref }, section: { surface_index: 0, section_index: 1 }, parameter: { name: 'Tip_Chord' }, value: tip },
  ]
  const captured = unwrap(await call('snapshot', {}))
  const built = unwrap(await call('candidate_create', { ...captured, label: 'analysis-probe', operations: [
    { kind: 'add_geometry', ref: 'fus', type: 'FUSELAGE', name: 'Fuselage' },
    { kind: 'set_parameter', target: { ref: 'fus' }, parameter: { name: 'Length' }, value: 10 },
    ...[0, 4].map(section_index => ({ kind: 'set_section_shape', target: { ref: 'fus' }, section: { surface_index: 0, section_index }, shape: 2 })),
    ...[[1, 1.2, 1.3], [2, 1.6, 1.7], [3, 0.8, 0.9]].flatMap(([section_index, w, h]) => [
      { kind: 'set_parameter', target: { ref: 'fus' }, section: { surface_index: 0, section_index }, parameter: { name: 'Ellipse_Width', group: 'XSecCurve' }, value: w },
      { kind: 'set_parameter', target: { ref: 'fus' }, section: { surface_index: 0, section_index }, parameter: { name: 'Ellipse_Height', group: 'XSecCurve' }, value: h }]),
    ...wing('wing', 'MainWing', 10, 2.4, 1.1),
    ...wing('ht', 'HTail', 3.2, 1.9, 1.0),
    ...wing('vt', 'VTail', 0.8, 2.2, 0.4),
    { kind: 'set_parameter', target: { ref: 'wing' }, parameter: { name: 'X_Rel_Location' }, value: 3 },
    { kind: 'set_parameter', target: { ref: 'ht' }, parameter: { name: 'X_Rel_Location' }, value: 8.4 },
    { kind: 'set_parameter', target: { ref: 'vt' }, parameter: { name: 'X_Rel_Rotation' }, value: 90 },
    { kind: 'set_parameter', target: { ref: 'vt' }, parameter: { name: 'X_Rel_Location' }, value: 8.4 },
    { kind: 'set_parameter', target: { ref: 'vt' }, parameter: { name: 'Z_Rel_Location' }, value: 0.9 },
  ] }))
  if (built.ok === false) { console.log('build failed', JSON.stringify(built).slice(0, 400)); process.exit(1) }
  console.log('planform', JSON.stringify((built.planform ?? []).map(p => [p.name, p.shape, +p.span.toFixed(2)])), 'warnings', (built.warnings ?? []).length)

  const started = unwrap(await call('candidate_analyze', { ...built, model_name: 'analysis-probe',
    conditions: { alpha_start_deg: -2, alpha_end_deg: 8, alpha_points: 6 } }))
  console.log('analysis job', started.job_ref ?? started)
  const deadline = Date.now() + 900000
  let last = null
  while (Date.now() < deadline) {
    await new Promise(resolve => setTimeout(resolve, 8000))
    const status = unwrap(await call('agent_analysis_status', { job_ref: started.job_ref }))
    last = status
    if (['succeeded', 'failed', 'cancelled'].includes(status.status)) break
  }
  console.log('final', JSON.stringify(last).slice(0, 400))
} finally { await browser.close() }
