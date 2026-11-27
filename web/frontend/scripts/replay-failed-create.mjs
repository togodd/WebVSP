// Replay the failing operation list against the production build and show the raw receipt.
import { writeFileSync } from 'node:fs'
import { chromium } from 'playwright-core'

const OPS = [
  { kind: 'add_geometry', ref: 'wing', type: 'WING', name: 'MainWing' },
  { kind: 'set_parameter', target: { ref: 'wing' }, parameter: { name: 'TotalSpan' }, value: 2.5 },
  { kind: 'set_parameter', target: { ref: 'wing' }, parameter: { name: 'TotalArea' }, value: 1.6 },
  { kind: 'set_parameter', target: { ref: 'wing' }, parameter: { name: 'Root_Chord' }, value: 1.28 },
  { kind: 'set_parameter', target: { ref: 'wing' }, parameter: { name: 'Tip_Chord' }, value: 0 },
  { kind: 'set_parameter', target: { ref: 'wing' }, parameter: { name: 'Sweep' }, value: 44.32 },
  { kind: 'set_parameter', target: { ref: 'wing' }, parameter: { name: 'Dihedral' }, value: 0 },
  { kind: 'set_airfoil', target: { ref: 'wing' }, section: { surface_index: 0, section_index: 0 }, naca4: '0012' },
  { kind: 'set_airfoil', target: { ref: 'wing' }, section: { surface_index: 0, section_index: 1 }, naca4: '0012' },
  { kind: 'vspaero_auto_group' },
  { kind: 'vspaero_ref_wing', target: { ref: 'wing' } },
]

const browser = await chromium.launch({ executablePath: '/home/togo/.cache/ms-playwright/chromium-1255/chrome-linux64/chrome', args: ['--no-sandbox', '--enable-unsafe-swiftshader'] })
try {
  const page = await browser.newPage()
  page.setDefaultTimeout(180000)
  await page.addInitScript(() => localStorage.setItem('webvsp.agent.project', 'replay-project'))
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
          const id = `replay-${++serial}`
          const timer = setTimeout(() => { pending.delete(id); reject(new Error('timeout ' + api)) }, 180000)
          pending.set(id, reply => { clearTimeout(timer); resolve(reply) })
          socket.send(JSON.stringify({ id, api: 'engineering_design_' + api,
            args: { ...args, __target: { session_id: m.session_id, project_id: 'replay-project', run_id: 'run_1234567890abcdef' } } }))
        }))
      } else if (m.id && pending.has(m.id)) { const fn = pending.get(m.id); pending.delete(m.id); fn(m) }
    })
  })
  await page.goto(process.env.WEBVSP_TEST_PAGE ?? 'http://127.0.0.1:8090/')
  await page.waitForSelector('.topbar[data-ready="1"]')
  await page.getByTestId('agent-open').click()
  const call = await bound
  // The backend always hands the page a frozen base snapshot; mirror that exactly.
  const captured = await call('snapshot', {})
  const base = captured.value ?? captured
  console.log('snapshot ok:', base.ok !== false, 'bytes:', (base.snapshot_base64 ?? '').length)
  const built = await call('candidate_create', { ...base, label: 'replay', operations: OPS })
  const { snapshot_base64, ...rest } = built
  writeFileSync('/tmp/replay-receipt.json', JSON.stringify(built, null, 1))
  console.log(JSON.stringify({ ok: built.ok, code: built.code, message: String(built.message ?? '').slice(0, 400),
    readbackLength: (built.readback ?? []).length, operations: OPS.length }, null, 1))
  if (built.readback) console.log(JSON.stringify(built.readback.map(r => ({
    kind: r.kind, section: r.section_id, res: r.section_resolution,
    params: (r.parameters ?? []).map(p => [p.name, p.actual, p.recomputed]) })), null, 1))
} finally { await browser.close() }
