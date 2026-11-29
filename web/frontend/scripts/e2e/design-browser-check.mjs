// Local only: WEBVSP_TEST_PAGE=http://127.0.0.1:5194 node scripts/e2e/design-browser-check.mjs
// Add WEBVSP_TEST_PROD=1 for the compiled app (routes only its test tab's WebSocket).
import assert from 'node:assert/strict'
import { writeFileSync } from 'node:fs'
import { chromium } from 'playwright-core'

const url = new URL('/__design_check__', process.env.WEBVSP_TEST_PAGE ?? 'http://127.0.0.1:5194')
assert.ok(['localhost', '127.0.0.1', '[::1]'].includes(url.hostname))
const browser = await chromium.launch({ executablePath: process.env.WEBVSP_TEST_CHROMIUM, args: ['--no-sandbox', '--enable-unsafe-swiftshader'] })
try {
  const page = await browser.newPage()
  const production = process.env.WEBVSP_TEST_PROD === '1'
  if (production) {
    const project = 'native-design-fixture'
    await page.addInitScript(projectId => localStorage.setItem('webvsp.agent.project', projectId), project)
    const binding = await new Promise((resolve, reject) => {
      const deadline = setTimeout(() => reject(new Error('Compiled app did not connect to test WebSocket')), 45_000)
      page.routeWebSocket('**/ws/host', socket => {
        let session, id = 0
        const pending = new Map()
        socket.onMessage(message => {
          const value = JSON.parse(String(message))
          if (value.type === 'hello') {
            session = value.session_id
            socket.send(JSON.stringify({ type: 'welcome' }))
            clearTimeout(deadline)
            resolve(async (api, args) => {
              const callId = `native-design-${++id}`
              return await new Promise((resolve, reject) => {
                const timer = setTimeout(() => { pending.delete(callId); reject(new Error(`Compiled bridge timed out: ${api}`)) }, 45_000)
                pending.set(callId, response => {
                  clearTimeout(timer)
                  if (response.ok) resolve(response.value)
                  else reject(new Error(response.error))
                })
                socket.send(JSON.stringify({ id: callId, api, args: { ...args, __target: {
                  project_id: project, session_id: session, run_id: 'run_1234567890abcdef',
                } } }))
              })
            })
          } else if (value.id && pending.has(value.id)) {
            const receive = pending.get(value.id)
            pending.delete(value.id)
            receive(value)
          }
        })
      }).then(() => page.goto(new URL('/', url).href)).catch(error => { clearTimeout(deadline); reject(error) })
    })
    await page.exposeFunction('fixtureBrowserCall', binding)
  } else {
    await page.route(url.href, route => route.fulfill({ body: '<!doctype html>', contentType: 'text/html', headers: {
      'Cross-Origin-Opener-Policy': 'same-origin', 'Cross-Origin-Embedder-Policy': 'require-corp',
    } }))
    await page.goto(url.href)
  }
  const result = await page.evaluate(async production => {
    // For production, exercise hashed bundles and the actual page WebSocket
    // dispatcher; don't dynamically import source or enable a dev-only hook.
    let browserCall, wasmRequest
    if (production) {
      browserCall = window.fixtureBrowserCall
      wasmRequest = window.__webvspEngine.request
    } else {
      const { runAgentDesign } = await import('/src/agent/designBridge.ts')
      const { runAgentAnalysis } = await import('/src/agent/analysisBridge.ts')
      const engine = await import('/src/api/wasmEngine.ts')
      wasmRequest = engine.wasmRequest
      const target = { session_id: engine.getEngineSessionId(), project_id: 'test', run_id: 'run_test' }
      browserCall = (api, args) => api.startsWith('engineering_design_') ?
        runAgentDesign(api, target, args) : runAgentAnalysis(api, target, args)
    }
    const design = (route, args) => browserCall('engineering_design_' + route, args)
    const reply = async (route, args = {}) => {
      const result = await design(route, args)
      if (result.ok === false) throw new Error(`${result.code}: ${result.message}`)
      return result
    }
    const base = await reply('snapshot')
    const wing = { ref: 'wing' }, fuselage = { ref: 'body' }
    const operations = [
      { kind: 'add_geometry', ref: 'body', type: 'FUSELAGE', name: 'Test Body' },
      { kind: 'set_parameter', target: fuselage, parameter: { name: 'Length', group: 'Design' }, value: 11 },
      { kind: 'add_geometry', ref: 'wing', type: 'WING', name: 'Test Wing', parent: fuselage },
      { kind: 'set_parameter', target: wing, parameter: { name: 'TotalSpan', group: 'WingGeom' }, value: 9 },
      ...[0, 1].map(section_index => ({ kind: 'set_airfoil', target: wing, section: { surface_index: 0, section_index }, naca4: '2412' })),
    ]
    const candidate = await reply('candidate_create', { ...base, operations })
    const stress37 = await reply('candidate_create', { ...base, operations: Array.from({ length: 37 }, (_, index) => ({
      kind: 'add_geometry', ref: `blank${index}`, type: 'BLANK', name: `Batch blank ${index}`,
    })) })
    const applyArgs = { ...candidate, base, identity: base.identity, base_revision: base.context.engineRevision }
    const afterBuild = await reply('snapshot')
    const preview = await reply('candidate_preview', candidate)
    const dialog = document.querySelector('dialog.agent-design-preview')
    const previewCanvas = dialog?.querySelector('canvas')
    const visiblePreview = !!(dialog?.open && previewCanvas && previewCanvas.width > 0 && previewCanvas.height > 0)
    dialog?.querySelector('button')?.click()
    const previewClosed = !document.querySelector('dialog.agent-design-preview')
    const afterPreview = await reply('snapshot')
    // A mutation of the live model must not affect the stored candidate, and must
    // fail promotion before doing any live write.
    const { id } = await wasmRequest('POST', '/geoms', { type: 'WING' })
    const stale = await design('candidate_apply', applyArgs)
    const liveAfterStale = await wasmRequest('GET', '/model')
    if (!production) {
      const testCall = window.__webvspEngine.testCall
      const [settings] = await testCall('liveApi', 'FindContainersWithName', 'Vs\x1f1;15:VSPAEROSettings')
      for (const [parameter, value] of Object.entries({ GeomSet: -1, ThinGeomSet: 0, WakeNumIter: 3, Sref: 10, bref: 8, cref: 1.25, MachStart: 0.15 })) {
        await testCall('liveParmSet', settings, `VSPAERO\x1f${parameter}`, value)
      }
    }
    const analysisBase = await reply('snapshot')
    const analysisCandidate = await reply('candidate_create', { ...analysisBase, operations: [
      { kind: 'set_airfoil', target: { geometry_id: id }, section: { surface_index: 0, section_index: 0 }, naca4: '2412' },
    ] })
    const inspect = await reply('candidate_inspect', { ...analysisCandidate, query: {
      geometry_id: id, parameter_query: 'TotalSpan', include_analysis_settings: true, offset: 0, limit: 5,
    } })
    const geometryTree = await reply('candidate_inspect', { ...analysisCandidate, query: { offset: 0, limit: 5 } })
    const sectionRead = await reply('candidate_inspect', { ...analysisCandidate, query: {
      geometry_id: id, section: { surface_index: 0, section_index: 1 }, parameter_query: 'Sweep', offset: 0, limit: 5,
    } })
    const firstPage = await reply('candidate_inspect', { ...analysisCandidate, query: { geometry_id: id, offset: 0, limit: 1 } })
    const secondPage = await reply('candidate_inspect', { ...analysisCandidate, query: { geometry_id: id, offset: firstPage.next_offset, limit: 1 } })
    const { solver_build } = await browserCall('engineering_analysis_build', {})
    const receipt = await reply('candidate_analyze', { ...analysisCandidate, solver_build, analysis_settings: {
      GeomSet: -1, ThinGeomSet: 0, WakeNumIter: 3, Sref: 10, bref: 8, cref: 1.25,
      MachStart: 0.145, ReCref: 3500000, Vinf: 50, Rho: 1.225,
    }, conditions: { alpha_start_deg: -2, alpha_end_deg: 4, alpha_points: 3 } })
    let job
    const deadline = performance.now() + 45_000
    while (performance.now() < deadline) {
      job = await browserCall('engineering_analysis_status', { job_ref: receipt.job_ref })
      if (job.status !== 'running') break
      await new Promise(resolve => setTimeout(resolve, 50))
    }
    if (job?.status !== 'succeeded') throw new Error(job?.error ?? 'Candidate analysis did not complete')
    const afterAnalysis = await reply('snapshot')
    const guardedArgs = { ...analysisCandidate, base: analysisBase, identity: analysisBase.identity,
      base_revision: analysisBase.context.engineRevision }
    // A wrong, but well-formed, captured base bypasses the page revision check and
    // must fail the engine's byte guard without editing anything.
    const staleDigest = await design('candidate_apply', { ...guardedArgs, base })
    const afterBadDigest = await reply('snapshot')
    const promotion = await design('candidate_apply', guardedArgs)
    const promotedModel = await wasmRequest('GET', '/model')
    return { baseCount: base.geometry_count, afterBuildHash: afterBuild.snapshot_sha256, baseHash: base.snapshot_sha256,
      candidateCount: candidate.geometry_count, candidateHash: candidate.snapshot_sha256, readback: candidate.readback,
      stress37Count: stress37.geometry_count, stress37Readback: stress37.readback.length, stress37Hash: stress37.snapshot_sha256,
      preview, visiblePreview, previewClosed, afterPreviewHash: afterPreview.snapshot_sha256, stale, liveAfterStaleCount: liveAfterStale.geoms.length,
      analysisCandidateHash: analysisCandidate.snapshot_sha256, analysis: job.result, inspect, geometryTree, sectionRead, firstPage, secondPage,
      analysisBaseHash: analysisBase.snapshot_sha256, afterAnalysisHash: afterAnalysis.snapshot_sha256,
      staleDigest, afterBadDigest: afterBadDigest.snapshot_sha256, promotion, promotedDirty: promotedModel.dirty }
  }, production)
  assert.equal(result.baseCount, 0)
  assert.equal(result.baseHash, result.afterBuildHash)
  assert.equal(result.candidateCount, 2)
  assert.equal(result.stress37Count, 37)
  assert.equal(result.stress37Readback, 37)
  assert.match(result.stress37Hash, /^[a-f0-9]{64}$/)
  assert.equal(result.preview.shown, true)
  assert.equal(result.preview.snapshot_sha256, result.candidateHash)
  assert.ok(result.preview.surface_count > 0 && result.preview.vertex_count > 0)
  assert.equal(result.visiblePreview, true)
  assert.equal(result.previewClosed, true)
  assert.equal(result.afterPreviewHash, result.baseHash)
  assert.deepEqual(result.readback.filter(item => item.naca4).map(item => item.naca4), ['2412', '2412'])
  assert.deepEqual(result.readback.filter(item => item.kind === 'set_parameter').map(item => item.parameters[0].actual), [11, 9])
  assert.equal(result.stale.code, 'STALE_BASE')
  assert.equal(result.liveAfterStaleCount, 1)
  assert.equal(result.analysis.snapshotSha256, result.analysisCandidateHash)
  assert.equal(result.inspect.snapshot_sha256, result.analysisCandidateHash)
  assert.ok(result.inspect.parameters.some(p => p.name === 'TotalSpan' && Number.isFinite(p.value)))
  assert.ok(result.inspect.analysis_settings.some(p => p.name === 'MachStart' && (production ? Number.isFinite(p.value) : p.value === 0.15)))
  if (process.env.WEBVSP_TEST_RECEIPTS) {
    writeFileSync(process.env.WEBVSP_TEST_RECEIPTS, JSON.stringify({ inspect: result.inspect, tree: result.geometryTree,
      section: result.sectionRead, firstPage: result.firstPage, secondPage: result.secondPage, preview: result.preview }))
  }
  assert.equal(result.geometryTree.geometries.length, 1)
  assert.ok(result.sectionRead.section_id && result.sectionRead.parameters.some(p => /sweep/i.test(p.name)))
  assert.equal(result.firstPage.next_offset, 1)
  assert.equal(result.secondPage.next_offset, 2)
  assert.equal(result.firstPage.total, result.secondPage.total)
  assert.equal(result.firstPage.snapshot_sha256, result.secondPage.snapshot_sha256)
  assert.notEqual(result.firstPage.parameters[0].id, result.secondPage.parameters[0].id)
  assert.deepEqual(result.analysis.cases.map(row => row.alpha_deg), [-2, 1, 4])
  assert.ok(result.analysis.cases.every(row => Math.abs(row.mach - 0.145) < 1e-7 && row.reynolds === 3500000))
  assert.equal(result.analysis.sweepInputs.Vinf, 50)
  assert.equal(result.analysis.sweepInputs.Rho, 1.225)
  assert.ok(result.analysis.cases.every(row => Number.isFinite(row.cmy) && Number.isFinite(row.log10_max_residual)))
  assert.equal(result.analysisBaseHash, result.afterAnalysisHash)
  console.log('PASS blank native base, isolated Wing/Fuselage, numeric and NACA2412 edits, exact candidate VSPAERO, and stale live base rejection')
  if (process.env.WEBVSP_EXPECT_NATIVE_APPLY === '1') {
    assert.equal(result.staleDigest.code, 'STALE_BASE')
    assert.equal(result.afterBadDigest, result.analysisBaseHash)
    assert.equal(result.promotion.geometry_count, 1, JSON.stringify(result.promotion))
    assert.equal(result.promotedDirty, true)
    console.log('PASS native byte-guard rejected changed base, then atomically applied candidate as an unsaved edit')
  } else if (result.promotion.ok !== false) {
    console.log('PASS atomically applied the candidate to the unchanged live base')
  } else {
    assert.equal(result.promotion.code, 'APPLY_UNAVAILABLE')
    console.log('PASS older native binary fails closed on apply; rebuild WASM to exercise successful promotion')
  }
} finally {
  await browser.close()
}
