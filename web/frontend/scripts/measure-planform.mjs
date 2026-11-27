// Does the candidate know it drew a swept wing instead of a delta? Measure, don't assume.
import { chromium } from 'playwright-core'
const browser = await chromium.launch({ executablePath: '/home/togo/.cache/ms-playwright/chromium-1255/chrome-linux64/chrome', args: ['--no-sandbox', '--enable-unsafe-swiftshader'] })
try {
  const page = await browser.newPage()
  page.setDefaultTimeout(120000)
  await page.route('http://127.0.0.1:5194/__planform__', route => route.fulfill({ body: '<!doctype html>', contentType: 'text/html', headers: {
    'Cross-Origin-Opener-Policy': 'same-origin', 'Cross-Origin-Embedder-Policy': 'require-corp' } }))
  await page.goto('http://127.0.0.1:5194/__planform__')
  const result = await page.evaluate(async () => {
    const { runAgentDesign } = await import('/src/agent/designBridge.ts')
    const engine = await import('/src/api/wasmEngine.ts')
    const target = { session_id: engine.getEngineSessionId(), project_id: 'planform', run_id: 'run_planform' }
    const design = (api, args) => runAgentDesign('engineering_design_' + api, target, args)
    const base = await design('snapshot', {})
    const wing = (name, span, root, tip, sweep, sweepLoc) => [
      { kind: 'add_geometry', ref: 'w', type: 'WING', name },
      { kind: 'set_parameter', target: { ref: 'w' }, section: { surface_index: 0, section_index: 1 }, parameter: { name: 'Span' }, value: span },
      { kind: 'set_parameter', target: { ref: 'w' }, section: { surface_index: 0, section_index: 1 }, parameter: { name: 'Root_Chord' }, value: root },
      { kind: 'set_parameter', target: { ref: 'w' }, section: { surface_index: 0, section_index: 1 }, parameter: { name: 'Tip_Chord' }, value: tip },
      { kind: 'set_parameter', target: { ref: 'w' }, section: { surface_index: 0, section_index: 1 }, parameter: { name: 'Sweep_Location' }, value: sweepLoc },
      { kind: 'set_parameter', target: { ref: 'w' }, section: { surface_index: 0, section_index: 1 }, parameter: { name: 'Sweep' }, value: sweep },
    ]
    const swept = await design('candidate_create', { ...base, operations: wing('SweptAsAsked', 1.25, 1.207547, 0.072453, 55, 0) })
    const delta = await design('candidate_create', { ...base, operations: wing('StraightTE', 1.25, 1.28, 0.001, 44.3, 0) })
    return { swept: { ok: swept.ok, planform: swept.planform, warnings: swept.warnings },
             delta: { ok: delta.ok, planform: delta.planform, warnings: delta.warnings } }
  })
  console.log(JSON.stringify(result, null, 1))
} finally { await browser.close() }
