// Reproduce the inspect receipt that the backend rejects and name the failing field.
import { writeFileSync } from 'node:fs'
import { chromium } from 'playwright-core'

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
          const id = `probe-${++serial}`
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
  const captured = unwrap(await call('snapshot', {}))
  const W = (ref, name, parent) => [
    { kind: 'add_geometry', ref, type: 'WING', name, ...(parent ? { parent: { ref: parent } } : {}) },
    { kind: 'set_parameter', target: { ref }, section: { surface_index: 0, section_index: 1 }, parameter: { name: 'Span' }, value: 5 },
    { kind: 'set_parameter', target: { ref }, section: { surface_index: 0, section_index: 1 }, parameter: { name: 'Root_Chord' }, value: 2 },
    { kind: 'set_parameter', target: { ref }, section: { surface_index: 0, section_index: 1 }, parameter: { name: 'Tip_Chord' }, value: 1 },
  ]
  const ops = [
    { kind: 'add_geometry', ref: 'fus', type: 'FUSELAGE', name: 'Fuselage' },
    { kind: 'set_parameter', target: { ref: 'fus' }, parameter: { name: 'Length' }, value: 12 },
    ...[0, 4].map(section_index => ({ kind: 'set_section_shape', target: { ref: 'fus' }, section: { surface_index: 0, section_index }, shape: 2 })),
    ...[[1, 1.4, 1.4], [2, 2.0, 2.0], [3, 1.0, 1.0]].flatMap(([section_index, w, h]) => [
      { kind: 'set_parameter', target: { ref: 'fus' }, section: { surface_index: 0, section_index }, parameter: { name: 'Ellipse_Width', group: 'XSecCurve' }, value: w },
      { kind: 'set_parameter', target: { ref: 'fus' }, section: { surface_index: 0, section_index }, parameter: { name: 'Ellipse_Height', group: 'XSecCurve' }, value: h }]),
    ...W('wing', 'MainWing', 'fus'),
    ...W('ht', 'HTail', 'fus'),
    ...W('vt', 'VTail', 'fus'),
    { kind: 'set_parameter', target: { ref: 'ht' }, parameter: { name: 'X_Rel_Location' }, value: 9 },
    { kind: 'set_parameter', target: { ref: 'vt' }, parameter: { name: 'X_Rel_Rotation' }, value: 90 },
    { kind: 'set_parameter', target: { ref: 'vt' }, parameter: { name: 'X_Rel_Location' }, value: 9 },
    { kind: 'set_parameter', target: { ref: 'vt' }, parameter: { name: 'Z_Rel_Location' }, value: 1.2 },
  ]
  const built = unwrap(await call('candidate_create', { ...captured, label: 'probe', operations: ops }))
  if (built.ok === false) { console.log('build failed', JSON.stringify(built).slice(0, 600)); process.exit(1) }
  const ids = built.readback.filter(r => r.ref).map(r => r.geometry_id)
  console.log('geometries', ids.length, 'planform', JSON.stringify((built.planform ?? []).map(p => [p.name, p.shape, +p.span.toFixed(2)])))

  const batch = unwrap(await call('candidate_inspect', { ...built, query: { geometry_ids: ids } }))
  writeFileSync('/tmp/inspect-batch.json', JSON.stringify(batch, null, 1))
  console.log('batch ok:', batch.ok !== false, 'parts', (batch.parts ?? []).length)
  if (batch.parts) {
    for (const part of batch.parts) {
      console.log(' part', part.geometry?.name, 'bbox', JSON.stringify(part.bbox), 'missing', part.bbox_missing,
        'drivers', (part.drivers ?? []).length, 'surfaces', (part.surfaces ?? []).length)
    }
  }
  const single = unwrap(await call('candidate_inspect', { ...built, query: { geometry_id: ids[0], include: ['bbox'], offset: 0, limit: 50 } }))
  writeFileSync('/tmp/inspect-single.json', JSON.stringify(single, null, 1))
  console.log('single ok:', single.ok !== false, 'keys', Object.keys(single).join(','))
} finally { await browser.close() }
