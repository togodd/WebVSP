// Where does a 90°-rotated winglet actually land? Measure the native tessellation, don't guess.
import { chromium } from 'playwright-core'

const browser = await chromium.launch({ executablePath: '/home/togo/.cache/ms-playwright/chromium-1255/chrome-linux64/chrome', args: ['--no-sandbox', '--enable-unsafe-swiftshader'] })
try {
  const page = await browser.newPage()
  page.setDefaultTimeout(180000)
  await page.route('http://127.0.0.1:5194/__measure__', route => route.fulfill({ body: '<!doctype html>', contentType: 'text/html', headers: {
    'Cross-Origin-Opener-Policy': 'same-origin', 'Cross-Origin-Embedder-Policy': 'require-corp' } }))
  await page.goto('http://127.0.0.1:5194/__measure__')
  const result = await page.evaluate(async () => {
    const { runAgentDesign } = await import('/src/agent/designBridge.ts')
    const engine = await import('/src/api/wasmEngine.ts')
    const target = { session_id: engine.getEngineSessionId(), project_id: 'measure', run_id: 'run_measure' }
    const design = (api, args) => runAgentDesign('engineering_design_' + api, target, args)
    const bbox = (buf) => {
      const view = new DataView(buf)
      let o = 4
      const surfaces = view.getUint32(o, 4 === 4, true); o += 4
      const min = [Infinity, Infinity, Infinity], max = [-Infinity, -Infinity, -Infinity]
      for (let s = 0; s < surfaces; s++) {
        const nu = view.getUint32(o, true); o += 4
        const nw = view.getUint32(o, true); o += 4
        const nidx = view.getUint32(o, true); o += 4
        const nv = nw === 0 ? nu : nu * nw
        for (let v = 0; v < nv; v++) for (let k = 0; k < 3; k++) {
          const value = view.getFloat32(o + (v * 3 + k) * 4, true)
          if (value < min[k]) min[k] = value
          if (value > max[k]) max[k] = value
        }
        o += nv * 24 + nidx * 4
      }
      return { min: min.map(v => +v.toFixed(3)), max: max.map(v => +v.toFixed(3)) }
    }
    const base = await design('snapshot', {})
    const out = []
    for (const [fy, fz] of [[1.25, 0], [1.075, 0], [1.075, 0.175], [1.25, 0.175]]) {
      const ops = [
        { kind: 'add_geometry', ref: 'wing', type: 'WING', name: 'MainWing' },
        { kind: 'set_parameter', target: { ref: 'wing' }, parameter: { name: 'TotalSpan', group: 'WingGeom' }, value: 2.5 },
        { kind: 'add_geometry', ref: 'fin', type: 'WING', name: 'Fin' },
        { kind: 'set_parameter', target: { ref: 'fin' }, parameter: { name: 'Span' }, section: { surface_index: 0, section_index: 1 }, value: 0.35 },
        { kind: 'set_parameter', target: { ref: 'fin' }, parameter: { name: 'Root_Chord' }, section: { surface_index: 0, section_index: 1 }, value: 0.30 },
        { kind: 'set_parameter', target: { ref: 'fin' }, parameter: { name: 'Tip_Chord' }, section: { surface_index: 0, section_index: 1 }, value: 0.12 },
        { kind: 'set_parameter', target: { ref: 'fin' }, parameter: { name: 'X_Rel_Rotation' }, value: 90 },
        { kind: 'set_parameter', target: { ref: 'fin' }, parameter: { name: 'Y_Rel_Location' }, value: fy },
        { kind: 'set_parameter', target: { ref: 'fin' }, parameter: { name: 'Z_Rel_Location' }, value: fz },
        { kind: 'set_parameter', target: { ref: 'fin' }, parameter: { name: 'Sym_Planar_Flag' }, group: 'Sym', value: 0 },
      ]
      const built = await design('candidate_create', { ...base, operations: ops })
      if (built.ok === false) { out.push({ fy, fz, error: String(built.message).slice(0, 120) }); continue }
      const view = await import('/src/agent/candidateView.ts')
      const shown = view.useCandidateView.getState()
      const order = built.readback.filter(r => r.ref).map(r => r.name)
      const boxes = (shown.meshes ?? []).map(buf => bbox(buf))
      out.push({ fy, fz, order, boxes })
    }
    return out
  })
  console.log(JSON.stringify(result, null, 1))
} finally { await browser.close() }
