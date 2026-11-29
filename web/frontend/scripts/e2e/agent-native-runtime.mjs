import assert from 'node:assert/strict'
import { writeFile } from 'node:fs/promises'
import { chromium } from 'playwright-core'

const origin = process.env.WEBVSP_EVAL_FRONTEND ?? 'http://127.0.0.1:5197'
assert.ok(['127.0.0.1', 'localhost'].includes(new URL(origin).hostname))
assert.ok(!['8090', '8765'].includes(new URL(origin).port), 'Use a disposable test origin')
const browser = await chromium.launch({ executablePath: process.env.WEBVSP_TEST_CHROMIUM, args: ['--no-sandbox'] })
try {
  const context = await browser.newContext()
  const page = await context.newPage()
  page.on('pageerror', e => console.error(e.message))
  await page.route('**/__native_runtime__', route => route.fulfill({ body: '<!doctype html>', contentType: 'text/html', headers: {
    'Cross-Origin-Opener-Policy': 'same-origin', 'Cross-Origin-Embedder-Policy': 'require-corp',
  } }))
  await page.goto(`${origin}/__native_runtime__`)
  const evidence = await page.evaluate(async () => {
    const api = await import('/src/agent/isolatedSweep.ts')
    const timed = async f => { const start = performance.now(); const result = await f(); return { result, ms: performance.now() - start } }
    const blank = await timed(() => api.captureBlankDesignBase())
    const built = await timed(() => api.buildIsolatedDesign({ bytes: blank.result.bytes, name: 'test' }, [
      { kind: 'add_geometry', ref: 'wing', type: 'WING', name: 'MainWing' },
      { kind: 'set_container_parameter', container_name: 'VSPAEROSettings', parameter: { name: 'Xcg', group: 'VSPAERO' }, value: 1.25 },
      { kind: 'set_container_parameter', container_name: 'VSPAEROSettings', parameter: { name: 'RefFlag', group: 'VSPAERO' }, value: 0 },
    ]))
    const snapshot = { bytes: built.result.bytes, name: 'test' }
    const query = { container_name: 'VSPAEROSettings', parameter_names: ['Xcg', 'RefFlag'], offset: 0, limit: 20 }
    const reopened = await timed(() => api.inspectIsolatedDesign(snapshot, query))
    const repeated = await timed(() => api.inspectIsolatedDesign(snapshot, query))
    const nextBlank = await timed(() => api.captureBlankDesignBase())
    api.disposeIsolatedEngines()
    return { blank_count: blank.result.geometry_count, next_blank_count: nextBlank.result.geometry_count,
      native: reopened.result, repeated: repeated.result, readback: built.result.readback,
      durations_ms: { cold_blank: blank.ms, warm_build: built.ms, reopen: reopened.ms, repeat: repeated.ms, reset_blank: nextBlank.ms } }
  })
  assert.equal(evidence.blank_count, 0)
  assert.equal(evidence.next_blank_count, 0, 'Warm engine retained previous geometry')
  assert.equal(evidence.native.parameters.find(p => p.name === 'Xcg').value, 1.25)
  assert.equal(evidence.native.parameters.find(p => p.name === 'RefFlag').value, 0)
  assert.deepEqual(evidence.native, evidence.repeated)
  if (process.env.WEBVSP_EVIDENCE_PATH) await writeFile(process.env.WEBVSP_EVIDENCE_PATH, JSON.stringify(evidence, null, 2))
  console.log(JSON.stringify(evidence))
  await context.close()
} finally { await browser.close() }
