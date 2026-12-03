// Self-contained real native Agent workbench regression. All project state is disposable.
import assert from 'node:assert/strict'
import { readFile, writeFile } from 'node:fs/promises'
import { chromium } from 'playwright-core'

const origin = process.env.WEBVSP_TEST_PAGE ?? 'http://127.0.0.1:5197'
const url = new URL(origin)
assert.ok(['localhost', '127.0.0.1'].includes(url.hostname) && !['8090', '8765'].includes(url.port))
const browser = await chromium.launch({
  executablePath: process.env.WEBVSP_TEST_CHROMIUM,
  args: ['--no-sandbox', '--disable-dev-shm-usage', '--enable-unsafe-swiftshader'],
})
const waitForPage = async (page, predicate, timeout = 30000) => {
  const deadline = Date.now() + timeout
  while (Date.now() < deadline) {
    if (await page.evaluate(predicate)) return
    await new Promise(resolve => setTimeout(resolve, 100))
  }
  throw new Error(`Timed out waiting for browser state after ${timeout} ms`)
}
try {
  const page = await browser.newPage()
  const thread = { id: 'ui-thread', project_id: 'ui-test', title: 'Engineering UI', status: 'idle', last_seq: 0 }
  const turns = []
  const streamEvents = []
  await page.route(`${origin}/api/**`, async route => {
    const request = route.request()
    const path = new URL(request.url()).pathname
    const endpoint = '/api/agent3/threads/ui-thread'
    if (path === `${endpoint}/events`) {
      const after = Number(new URL(request.url()).searchParams.get('after'))
      const body = streamEvents.filter(event => event.seq > after)
        .map(event => `id: ${event.seq}\nevent: ${event.type}\ndata: ${JSON.stringify(event)}\n\n`).join('')
      return route.fulfill({ contentType: 'text/event-stream', body: body || ': ready\n\n' })
    }
    if (path === `${endpoint}/turns`) {
      const payload = request.postDataJSON()
      turns.push(payload)
      const message = { thread_id: thread.id, run_id: 'ui-run', seq: 1, type: 'user_message',
        payload, created_at: new Date().toISOString() }
      return route.fulfill({ status: 202, json: { run: { id: 'ui-run' }, status: 'idle', message } })
    }
    const json = {
      '/api/health': { status: 'ok' },
      '/api/projects': { id: 'ui-test' },
      '/api/projects/ui-test': { id: 'ui-test' },
      '/api/agent/model': { configured: true, model: 'deterministic-ui' },
      '/api/agent3/provider': { configured: true, model: 'deterministic-ui', models: [], persisted: false },
      '/api/agent3/usage': { calls: 0, prompt_tokens: 0, completion_tokens: 0 },
      '/api/agent3/verifier': { ready: false, items: [] },
      '/api/agent3/threads': [thread],
      [endpoint]: { thread, events: [] },
      [`${endpoint}/engineering-task`]: { task: null },
    }[path] ?? []
    return route.fulfill({ json })
  })
  const pageErrors = []
  const consoleErrors = []
  page.on('pageerror', error => { pageErrors.push(error.message); console.error(error) })
  page.on('console', message => {
    if (message.type() === 'error') consoleErrors.push(message.text())
  })
  await page.addInitScript(() => {
    localStorage.setItem('webvsp.agent.base', window.location.origin)
    const request = window.requestAnimationFrame.bind(window)
    let count = 0
    window.requestAnimationFrame = callback => request(time => {
      count++
      callback(time)
    })
    Object.defineProperty(window, '__webvspFrameCount', { get: () => count })
    const create = URL.createObjectURL.bind(URL)
    const revoke = URL.revokeObjectURL.bind(URL)
    const imageUrls = new Set()
    URL.createObjectURL = blob => {
      const url = create(blob)
      if (blob.type === 'image/png') imageUrls.add(url)
      return url
    }
    URL.revokeObjectURL = url => { imageUrls.delete(url); revoke(url) }
    window.__engineeringImageUrls = imageUrls
  })
  await page.goto(`${origin}/?python=1`)
  await page.waitForFunction(() => !!window.__webvspIsolated)
  const fixtureCache = process.env.WEBVSP_E2E_FIXTURE_CACHE
  let fixture = fixtureCache ? await readFile(fixtureCache, 'utf8').then(JSON.parse).catch(() => undefined) : undefined
  fixture ??= await page.evaluate(async () => {
    const api = window.__webvspIsolated
    const blank = await api.captureBlankDesignBase()
    const base = await api.runIsolatedPython({ bytes: blank.bytes, name: 'blank' }, `
w = vk.add_wing('Wing', 4, 2, taper=.62, sweep_le_deg=8, dihedral_deg=2, airfoil='2412')
vk.add_wing('Tail', 1.2, .3, x=1.5, airfoil='0012')
vk.set_mass_props(w['geom_id'], mass_kg=12, cg=(.2,0,0))
vk.configure_vspaero(mode='vlm', sref=2, bref=4, cref=.52, xcg=.2, vinf=25, mach=.0735, wakenumiter=16)
`, 'engineering-ui')
    const candidate = await api.runIsolatedPython({ bytes: base.bytes, name: 'candidate' },
      "p=vsp.FindParm(vsp.FindGeomsWithName('Wing')[0],'X_Rel_Location','XForm')\nvsp.SetParmValUpdate(p,0.5)",
      'engineering-ui')
    const options = { analysis: 'vspaero_sweep',
      conditions: { alpha_start_deg: 0, alpha_end_deg: 4, alpha_points: 3 },
      settings: { WakeNumIter: 16, RootWakeNodes: 16, GeomSet: -1, ThinGeomSet: 0 } }
    const baseline = await api.runIsolatedNativeAnalysis({ bytes: base.bytes, name: 'baseline' }, options)
    const analysis = await api.runIsolatedNativeAnalysis({ bytes: candidate.bytes, name: 'candidate' }, options)
    const views = await api.renderIsolatedViews({ bytes: candidate.bytes, name: 'candidate' }, { length_unit: 'm' })
    const encode = bytes => {
      let text = ''
      for (const byte of bytes) text += String.fromCharCode(byte)
      return btoa(text)
    }
    const hash = async bytes => Array.from(
      new Uint8Array(await crypto.subtle.digest('SHA-256', bytes)),
      byte => byte.toString(16).padStart(2, '0'),
    ).join('')
    const receipt = value => ({
      ...value,
      products: value.products.map((product, index) => ({
        artifact_ref: `product-${index}`, name: product.name,
      })),
    })
    api.disposeIsolatedEngines()
    return {
      base: encode(base.bytes), candidate: encode(candidate.bytes),
      views: encode(views.bytes), baseHash: await hash(base.bytes), candidateHash: await hash(candidate.bytes),
      candidateSummary: candidate.model_summary, candidateGeometries: candidate.geometries,
      baseline: receipt(baseline), analysis: receipt(analysis), products: analysis.products.map((product, index) => ({
        id: `product-${index}`, name: product.name, base64: encode(product.bytes),
      })),
    }
  })
  if (fixtureCache && !await readFile(fixtureCache, 'utf8').then(() => true).catch(() => false))
    await writeFile(fixtureCache, JSON.stringify(fixture))
  assert.notEqual(fixture.candidateHash, fixture.baseHash)
  assert.ok(fixture.products.some(product => product.name.endsWith('.adb')))
  assert.ok(fixture.products.some(product => product.name.endsWith('.adb.cases')))
  assert.ok(fixture.products.some(product => product.name.endsWith('.polar')))
  assert.ok(fixture.analysis.data.spanwise_loads.length > 0)

  const prefix = '/api/projects/ui-test/artifacts'
  const exports = [
    { name: 'shape.stl', body: 'solid shape\nendsolid shape\n' },
    { name: 'projection.svg', body: '<svg xmlns="http://www.w3.org/2000/svg" width="10" height="10"/>' },
    { name: 'rotor.bem', body: '...BEM Propeller...\nNum_Sections: 12\nNum_Blade: 3\nDiameter: 1.6\nNormal: 0,0,1\n' },
    { name: 'study.csv', body: 'twist,ld\n2,15.32\n' },
    { name: 'report.md', body: '# Study report\n' },
  ].map(({ name, body }, index) => ({ name, body, artifact_ref: `export-${index}` }))
  await page.route('**/api/projects/ui-test/artifacts**', async route => {
    const path = new URL(route.request().url()).pathname
    if (path === `${prefix}/candidate`) return route.fulfill({ json: {
      id: 'candidate', project_id: 'ui-test', type: 'design_candidate_vsp3',
      content_hash: fixture.candidateHash, metadata: { derived_from: 'base', label: 'Sweep 12° candidate' },
    } })
    if (path === `${prefix}/candidate/raw`) return route.fulfill({
      body: Buffer.from(fixture.candidate, 'base64'), contentType: 'application/octet-stream',
    })
    if (path === `${prefix}/base/raw`) return route.fulfill({
      body: Buffer.from(fixture.base, 'base64'), contentType: 'application/octet-stream',
    })
    if (path === prefix) return route.fulfill({ json: [] })
    if (path === `${prefix}/candidate-analysis/raw`) return route.fulfill({ json: fixture.analysis })
    if (path === `${prefix}/baseline-analysis/raw`) return route.fulfill({ json: fixture.baseline })
    if (path === `${prefix}/views/raw`) return route.fulfill({
      body: Buffer.from(fixture.views, 'base64'), contentType: 'image/png',
    })
    const exported = exports.find(item => path === `${prefix}/${item.artifact_ref}/raw`)
    if (exported) return route.fulfill({ body: exported.body, contentType: 'application/octet-stream' })
    const product = fixture.products.find(item => path === `${prefix}/${item.id}/raw`)
    if (product) return route.fulfill({
      body: Buffer.from(product.base64, 'base64'), contentType: 'application/octet-stream',
    })
    assert.fail(`Unexpected artifact request ${path}`)
  })

  await page.evaluate(async ({ base }) => {
    await window.__webvspFileIO.put('stage3-live.vsp3', base)
    await window.__webvspFileIO.openModel('/work/stage3-live.vsp3')
    const { useStore } = await import('/src/store.ts')
    await useStore.getState().loadTree()
    const wing = useStore.getState().tree.geoms.find(geometry => geometry.type === 'Wing')
    useStore.getState().select(wing.id)
  }, { base: fixture.base })
  await waitForPage(page, async () => {
    const { useStore } = await import('/src/store.ts')
    return useStore.getState().selectedId && useStore.getState().geomsById[useStore.getState().selectedId]?.type === 'Wing'
  })
  const selected = await page.evaluate(async () => {
    const { useStore } = await import('/src/store.ts')
    return useStore.getState().geomsById[useStore.getState().selectedId]
  })
  const context = await page.evaluate(async () =>
    (await import('/src/agent/workbench/browserContext.ts')).captureBrowserContext())
  assert.equal(context.file_name.split('/').at(-1), 'stage3-live.vsp3')
  const selection = context.selected_geometries.find(item => item.id === selected.id)
  assert.ok(Math.abs(selection.dimensions.TotalSpan - 4) < 1e-8)
  assert.ok(Math.abs(selection.dimensions.TotalArea - 2) < 1e-8)
  const hud = page.getByTestId('selection-hud')
  await hud.waitFor()
  assert.match(await hud.textContent(), /Wing/)
  assert.match(await hud.textContent(), /4\.00/)
  const fuselageId = await page.evaluate(async () => {
    const { useStore } = await import('/src/store.ts')
    const id = useStore.getState().tree.geoms.find(geometry => geometry.name === 'Tail').id
    useStore.getState().select(id)
    return id
  })
  await page.waitForFunction(() => document.querySelector('[data-testid="selection-hud"]')?.textContent?.includes('Tail'))
  const liveContextSync = await page.evaluate(async fuselageId => {
    const { useStore } = await import('/src/store.ts')
    const wing = useStore.getState().tree.geoms.find(geometry => geometry.type === 'Wing')
    useStore.getState().select(wing.id)
    return { fuselageId, wingId: wing.id }
  }, fuselageId)
  await page.waitForFunction(() => document.querySelector('[data-testid="selection-hud"]')?.textContent?.includes('Wing'))

  await page.getByTestId('selection-hud-ai').click()
  const input = page.getByTestId('agent-input')
  await input.waitFor({ timeout: 15000 })
  await page.waitForFunction(selectedName => document.querySelector('[data-testid="agent-input"]')?.value.includes(selectedName),
    selected.name)
  assert.equal(await page.locator('.wb-msg.user').count(), 0, 'AI launcher must only prefill')
  await page.getByTestId('live-context-strip').waitFor()
  assert.match(await page.getByTestId('live-context-strip').textContent(), new RegExp(selected.name))
  await page.screenshot({ path: '/tmp/webvsp-r5-viewport-hud.png', fullPage: false })
  const firstStarter = page.locator('.wb-starters button').first()
  await firstStarter.waitFor()
  assert.match(await firstStarter.textContent(), /Optimize selection|优化选中部件/)
  await input.fill('Compare')
  await page.getByRole('button', { name: /Mention selected part|提及当前部件/ }).click()
  assert.equal(await input.inputValue(), `Compare ${selected.name}`)
  assert.equal(turns.length, 0)
  // Ordinary messages still include selection without the explicit mention.
  await input.fill('Compare the current selection')
  const post = page.waitForResponse(response => response.url().endsWith('/ui-thread/turns'))
  await input.press('Enter')
  assert.equal((await post).status(), 202)
  assert.equal(turns.length, 1)
  assert.deepEqual(turns[0].ui_context, context)
  assert.equal(turns[0].text, 'Compare the current selection')

  const beforeModel = await page.evaluate(async () => {
    const before = await window.__webvspEngine.request('GET', '/model')
    const bytes = (await (await import('/src/api/wasmEngine.ts')).captureAgentDesignSnapshot()).bytes
    const digest = Array.from(new Uint8Array(await crypto.subtle.digest('SHA-256', bytes)),
      value => value.toString(16).padStart(2, '0')).join('')
    return { before, bytes: Array.from(bytes), digest }
  })
  await page.evaluate(async evidence => {
    const { default: React } = await import('/node_modules/.vite/deps/react.js')
    const { default: { createRoot } } = await import('/node_modules/.vite/deps/react-dom_client.js')
    const { TurnDeliverableCard } = await import('/src/agent/workbench/TurnDeliverableCard.tsx')
    const { InlineToolCall } = await import('/src/agent/workbench/InlineToolCall.tsx')
    const { CandidateApproval } = await import('/src/agent/workbench/CandidateApproval.tsx')
    const { collectTurnDeliverable } = await import('/src/agent/workbench/delivery.ts')
    const record = (seq, tool, data, ok = true) => ({
      kind: 'tool',
      call: { seq, type: 'tool_call', payload: { tool, call_id: `call-${seq}` }, run_id: 'ui', thread_id: 'ui', created_at: new Date().toISOString() },
      result: { seq: seq + 1, type: 'tool_result', payload: { tool, call_id: `call-${seq}`, ok, data }, run_id: 'ui', thread_id: 'ui', created_at: new Date().toISOString() },
    })
    const candidate = record(1, 'vsp_python', {
      candidate_ref: 'candidate', snapshot_sha256: evidence.candidateHash,
      model_summary: evidence.candidateSummary, geometries: evidence.candidateGeometries,
    })
    const baseline = record(3, 'vsp_analyze', { ...evidence.baseline, artifact_ref: 'baseline-analysis' })
    const analysis = record(5, 'vsp_analyze', { ...evidence.analysis, artifact_ref: 'candidate-analysis' })
    const views = record(7, 'vsp_render_views', {
      view_image: { artifact_ref: 'views', name: 'engineering-views.png' },
      products: [{ artifact_ref: 'views', name: 'engineering-views.png' }],
    })
    const attributes = evidence.exports.map(({ name, artifact_ref }) => ({ name, artifact_ref }))
    const product = ext => attributes.filter(item => item.name.endsWith(ext))
    const batch = record(9, 'vsp_analyze', { batch: [
      { analysis: 'wave_drag', digest: { native_fields: [{ name: 'WaveDrag', fields: { CDWave: .00055369, Mach: 1.6 } }] } },
      { analysis: 'blade_element', digest: { native_fields: [{ name: 'PropBEM', fields: { Num_Blade: 3, Diameter: 1.6 } }] }, products: product('.bem') },
      { analysis: 'export_cad', products: attributes.filter(item => !item.name.endsWith('.bem')) },
    ] })
    const trim = record(11, 'vsp_trim', { report: {
      converged: false, configuration: { required_cl: .4 }, best: { alpha_deg: 3, x: [3, -6], cl: .3, log10_max_residual: -.8 },
      flow_convergence: { max_log10_residual: -.8 }, failure: { message: 'Equilibrium tolerance not reached' },
      samples: [{ x: [2, -6], alpha_deg: 2, cl: .2 }, { x: [3, -6], alpha_deg: 3, cl: .3 }],
    } }, false)
    const saved = record(13, 'workspace_save_candidate', {
      path: 'delivered.vsp3', durable_sha256: evidence.candidateHash, candidate_ref: 'candidate',
    })
    const deliverable = collectTurnDeliverable([candidate, baseline, analysis, views, batch, trim, saved])
    const baseCase = evidence.baseline.data.cases.find(row => row.alpha_deg === 2)
    const candidateCase = evidence.analysis.data.cases.find(row => row.alpha_deg === 2)
    deliverable.comparison = [{
      key: 'CL @ α=2°', base: baseCase.cl, candidate: candidateCase.cl,
      delta: candidateCase.cl-baseCase.cl, comparable: true,
    }]
    deliverable.payload.metrics = {
      CL_at_alpha_2: { base: baseCase.cl, candidate: candidateCase.cl, delta: candidateCase.cl-baseCase.cl, comparable: true },
    }
    window.__engineeringRecords = { candidate, baseline, analysis, views, deliverable }
    const root = document.createElement('div')
    root.id = 'engineering-ui-check'
    document.body.append(root)
    createRoot(root).render(React.createElement('section', {},
      React.createElement(InlineToolCall, {
        record: { ...analysis, result: { ...analysis.result, payload: { ...analysis.result.payload,
          data: { analysis: 'vspaero_sweep', digest: evidence.analysis.digest } } } },
        ended: true, l: (_cn, en) => en, onOpen: () => {}, projectId: 'ui-test',
      }),
      React.createElement(TurnDeliverableCard, { deliverable, projectId: 'ui-test' }),
      React.createElement(CandidateApproval, { candidateRef: 'candidate', projectId: 'ui-test' }),
    ))
  }, { ...fixture, exports })

  const ui = page.locator('#engineering-ui-check')
  const delivery = ui.getByTestId('turn-deliverable')
  await delivery.waitFor()
  assert.equal(await ui.getByTestId('turn-deliverable').count(), 1)
  assert.equal(await ui.locator('.wb-design-summary').count(), 1, 'Only the turn card may render engineering summary')
  assert.match(await delivery.locator('.wb-convergence').textContent(), /Exploratory \(not standard\)|探索性（未达标准收敛）/)
  assert.match(await delivery.locator('.wb-convergence').getAttribute('title'), /log10\(MaxResidual\) = -0.8.*≤ -2/)
  assert.match(await delivery.textContent(), /Equilibrium tolerance not reached/)
  assert.match(await delivery.textContent(), /CDWave.*0\.00055369/)
  assert.match(await delivery.textContent(), /\/work\/delivered\.vsp3/)
  assert.equal(await delivery.getByTestId('delivery-export').count(), 6)
  for (const name of ['delivered.vsp3', ...exports.map(item => item.name)]) {
    const [download] = await Promise.all([
      page.waitForEvent('download'), delivery.getByTestId('delivery-export').filter({ hasText: name }).click(),
    ])
    assert.equal(download.suggestedFilename(), name)
    assert.equal(await download.failure(), null)
  }
  assert.match(await delivery.locator('.wb-deliverable-head').textContent(), /candidate\.vsp3|Engineering deliverable|工程交付/)
  assert.ok(await delivery.getByRole('row').count() >= 2)
  assert.equal(await delivery.getByTestId('delivery-actions').count(), 1)
  const kpiText = await delivery.getByTestId('delivery-kpis').textContent()
  const expectedMaxLd = Math.max(...fixture.analysis.data.cases.map(row => Number(row.ld)))
  assert.match(kpiText, /Max L\/D/)
  if (Number.isFinite(expectedMaxLd)) {
    assert.match(kpiText, new RegExp(expectedMaxLd.toFixed(2).replace('.', '\\.')))
  } else {
    assert.match(kpiText, /Max L\/D[^]*—/)
  }
  assert.doesNotMatch(kpiText, /NaN/)
  assert.match(kpiText, /M=0\.0735/)
  await delivery.getByAltText('Native top, side, front and isometric engineering views').waitFor({ timeout: 30000 })
  await delivery.locator('.wb-evidence-image').click()
  await page.getByRole('dialog', { name: 'Native engineering views' }).waitFor()
  await page.getByRole('dialog', { name: 'Native engineering views' }).getByRole('button', { name: 'Close' }).click()
  for (const label of ['CL–α', 'CD–CL', 'Cm–α', 'Cl(y)']) {
    await delivery.getByRole('tab', { name: label, exact: true }).click()
    assert.equal(await delivery.getByRole('tabpanel').getAttribute('aria-label'), label)
  }
  const polarBest = delivery.locator('.wb-polar-best-bar')
  await polarBest.waitFor()
  const polarText = await polarBest.textContent()
  assert.match(polarText, /Best L\/D|最佳 L\/D/)
  assert.doesNotMatch(polarText, /CL —|CDtot —|L\/D —/)
  const legend = await delivery.locator('.wb-receipt-plot figcaption span').allTextContents()
  assert.ok(legend.some(text => text.startsWith('Base')))
  assert.ok(legend.some(text => text.startsWith('Candidate')))
  assert.equal(legend.some(text => /Candidate · Candidate/.test(text)), false)
  assert.equal(new Set(legend).size, legend.length, 'Cl(y) legend contains duplicate series')
  const approval = ui.getByText('Before / after · native geometry and parameter changes')
  for (let i = 0; i < 2; i++) {
    await approval.click()
    await ui.getByAltText('Candidate engineering views', { exact: true }).waitFor()
    assert.equal(await page.evaluate(() => window.__engineeringImageUrls.size), 2)
    await approval.click()
    await page.waitForFunction(() => window.__engineeringImageUrls.size === 0)
  }

  const wingChip = delivery.locator('.wb-part-chip').filter({ hasText: selected.name }).first()
  await wingChip.click()
  await waitForPage(page, async () => {
    const { useCandidateView } = await import('/src/agent/candidateView.ts')
    const { useStore } = await import('/src/store.ts')
    return useCandidateView.getState().snapshot && useCandidateView.getState().highlightGeomId === useStore.getState().selectedId
  })
  const candidatePreview = await page.evaluate(async () => {
    const { useCandidateView } = await import('/src/agent/candidateView.ts')
    const state = useCandidateView.getState()
    return { digest: state.snapshot?.snapshot_sha256, geometries: state.geometryMeshes.map(item => item.name),
      label: state.label, revision: state.revision, keys: Object.keys(state),
      hasSnapshot: !!state.snapshot, highlightGeomId: state.highlightGeomId }
  })
  assert.equal(candidatePreview.digest, fixture.candidateHash, JSON.stringify(candidatePreview))
  assert.equal(candidatePreview.geometries.length, 2)
  assert.ok(candidatePreview.geometries.includes('Tail'))
  assert.ok(['candidate', 'overlay'].includes(await page.evaluate(async () =>
    (await import('/src/agent/candidateView.ts')).useCandidateView.getState().mode)))
  const afterPreview = await page.evaluate(() => window.__webvspEngine.request('GET', '/model'))
  assert.equal(afterPreview.rev, beforeModel.before.rev)
  assert.deepEqual(afterPreview.geoms, beforeModel.before.geoms)

  await page.evaluate(async () => (await import('/src/workspace/store.ts')).useWorkspaceFiles.getState().setOpen(true))
  await delivery.getByTestId('delivery-actions').getByRole('button', { name: /3D Cp \/ wake/ }).click()
  await waitForPage(page, async () => {
    const { useViewer } = await import('/src/viewer/store.ts')
    return useViewer.getState().open
  })
  const viewer = await page.evaluate(async () => {
    const { useViewer } = await import('/src/viewer/store.ts')
    const { bestLdCase } = await import('/src/viewer/adb.ts')
    const state = useViewer.getState()
    return { error: state.error, cases: state.cases.length, initialCase: state.initialCase,
      best: bestLdCase(state.cases, state.polar), hasAdb: !!state.adb, hasPolar: !!state.polar }
  })
  assert.equal(viewer.error, null)
  assert.ok(viewer.hasAdb && viewer.hasPolar && viewer.cases > 0)
  assert.equal(viewer.initialCase, viewer.best)
  assert.equal(await page.evaluate(async () => (await import('/src/workspace/store.ts')).useWorkspaceFiles.getState().open), false)
  await page.evaluate(async () => (await import('/src/viewer/store.ts')).useViewer.getState().close())
  await page.screenshot({ path: '/tmp/webvsp-r5-workbench.png', fullPage: false })
  await delivery.screenshot({ path: '/tmp/webvsp-stage3-deliverable.png' })

  page.once('dialog', dialog => dialog.accept())
  await delivery.getByTestId('delivery-apply').click()
  await waitForPage(page, async () => {
    const { useCandidateApply } = await import('/src/agent/candidateApply.ts')
    const { useCandidateView } = await import('/src/agent/candidateView.ts')
    return !!useCandidateApply.getState().undo && useCandidateView.getState().mode === 'current'
  })
  const applied = await page.evaluate(async () => {
    const { captureAgentDesignSnapshot } = await import('/src/api/wasmEngine.ts')
    const bytes = (await captureAgentDesignSnapshot()).bytes
    const digest = Array.from(new Uint8Array(await crypto.subtle.digest('SHA-256', bytes)),
      value => value.toString(16).padStart(2, '0')).join('')
    return { digest, model: await window.__webvspEngine.request('GET', '/model') }
  })
  assert.equal(applied.model.geoms.length, 2, JSON.stringify(applied.model))
  assert.notEqual(applied.digest, beforeModel.digest)
  page.once('dialog', dialog => dialog.accept())
  await delivery.getByTestId('delivery-undo').click()
  await waitForPage(page, async () => {
    const { useCandidateApply } = await import('/src/agent/candidateApply.ts')
    const { useCandidateView } = await import('/src/agent/candidateView.ts')
    return !useCandidateApply.getState().undo && useCandidateView.getState().mode === 'current'
  })
  const restored = await page.evaluate(async () => {
    const { captureAgentDesignSnapshot } = await import('/src/api/wasmEngine.ts')
    const bytes = (await captureAgentDesignSnapshot()).bytes
    return Array.from(new Uint8Array(await crypto.subtle.digest('SHA-256', bytes)),
      value => value.toString(16).padStart(2, '0')).join('')
  })
  assert.equal(restored, beforeModel.digest)
  const restoredModel = await page.evaluate(() => window.__webvspEngine.request('GET', '/model'))
  assert.equal(restoredModel.geoms.length, 2)

  page.once('dialog', dialog => dialog.accept())
  await delivery.getByTestId('delivery-apply').click()
  await waitForPage(page, async () => {
    const { useCandidateApply } = await import('/src/agent/candidateApply.ts')
    const { useCandidateView } = await import('/src/agent/candidateView.ts')
    return !!useCandidateApply.getState().undo && useCandidateView.getState().mode === 'current'
  })
  await waitForPage(page, async () => (await window.__webvspEngine.request('GET', '/model')).geoms.length === 2)
  const persisted = await page.evaluate(async () => {
    const { captureAgentDesignSnapshot } = await import('/src/api/wasmEngine.ts')
    const bytes = (await captureAgentDesignSnapshot()).bytes
    const digest = Array.from(new Uint8Array(await crypto.subtle.digest('SHA-256', bytes)),
      value => value.toString(16).padStart(2, '0')).join('')
    let text = ''
    for (const byte of bytes) text += String.fromCharCode(byte)
    await window.__webvspFileIO.put('stage3-applied.vsp3', btoa(text))
    const saved = Uint8Array.from(atob(await window.__webvspFileIO.read('/work/stage3-applied.vsp3')), char => char.charCodeAt(0))
    const savedDigest = Array.from(new Uint8Array(await crypto.subtle.digest('SHA-256', saved)),
      value => value.toString(16).padStart(2, '0')).join('')
    return { beforeReload: await window.__webvspFileIO.stat('/work/stage3-applied.vsp3'),
      model: await window.__webvspEngine.request('GET', '/model'), digest, savedDigest }
  })
  assert.ok(persisted.beforeReload?.size > 0)
  assert.equal(persisted.model.geoms.length, 2)
  assert.equal(persisted.savedDigest, persisted.digest)
  await page.reload()
  await page.waitForFunction(() => !!window.__webvspFileIO && document.querySelector('[data-ready="1"]'))
  const persistedAfter = await page.evaluate(async () => {
    const stat = await window.__webvspFileIO.stat('/work/stage3-applied.vsp3')
    const encoded = await window.__webvspFileIO.read('/work/stage3-applied.vsp3')
    const saved = Uint8Array.from(atob(encoded), char => char.charCodeAt(0))
    const savedDigest = Array.from(new Uint8Array(await crypto.subtle.digest('SHA-256', saved)),
      value => value.toString(16).padStart(2, '0')).join('')
    const reopened = await window.__webvspIsolated.runIsolatedPython(
      { bytes: saved, name: 'persisted-workspace' }, 'pass', 'workspace-reopen')
    window.__webvspIsolated.disposeIsolatedEngines()
    return { stat, savedDigest, geometryCount: reopened.geometry_count }
  })
  assert.ok(persistedAfter.stat?.size > 0)
  assert.equal(persistedAfter.savedDigest, persisted.digest, JSON.stringify({
    before: persisted, after: persistedAfter,
  }))
  assert.equal(persistedAfter.geometryCount, 2)

  const deliveredPath = '/work/agent-delivery/delivered.vsp3'
  await input.waitFor()
  await page.evaluate(async ({ candidate, deliveredPath }) => {
    const { engineMakeDir } = await import('/src/api/wasmEngine.ts')
    await engineMakeDir('/work/agent-delivery')
    await window.__webvspFileIO.put(deliveredPath, candidate)
  }, { candidate: fixture.candidate, deliveredPath })
  streamEvents.push({
    thread_id: thread.id, run_id: 'workspace-run', seq: 2, type: 'tool_result',
    created_at: new Date().toISOString(),
    payload: { tool: 'workspace_save_candidate', ok: true, data: {
      path: 'agent-delivery/delivered.vsp3', durable_sha256: fixture.candidateHash,
    } },
  })
  const savedCard = page.getByTestId('turn-deliverable').filter({ hasText: deliveredPath })
  await savedCard.waitFor()
  await waitForPage(page, async () => {
    const { useWorkspaceFiles } = await import('/src/workspace/store.ts')
    return useWorkspaceFiles.getState().files.some(file => file.path === '/work/agent-delivery')
  })
  assert.deepEqual(await page.evaluate(async () => {
    const { useWorkspaceFiles } = await import('/src/workspace/store.ts')
    const workspace = useWorkspaceFiles.getState()
    return { open: workspace.open, recentPaths: workspace.recentPaths,
      hasFolder: workspace.files.some(file => file.path === '/work/agent-delivery') }
  }), { open: false, recentPaths: [deliveredPath], hasFolder: true })

  const [savedDownload] = await Promise.all([
    page.waitForEvent('download'), savedCard.getByRole('button', { name: /Download file|下载文件/ }).click(),
  ])
  assert.equal(savedDownload.suggestedFilename(), 'delivered.vsp3')
  const savedBytes = await readFile(await savedDownload.path())
  assert.deepEqual(savedBytes, Buffer.from(fixture.candidate, 'base64'))
  const currentModel = await page.evaluate(() => window.__webvspEngine.request('GET', '/model'))
  const openModel = savedCard.getByRole('button', { name: /Open as live model|在实时模型中打开/ })
  const declined = page.waitForEvent('dialog')
  const click = openModel.click()
  const warning = await declined
  assert.match(warning.message(), /Unsaved changes|未保存/)
  await warning.dismiss()
  await click
  assert.deepEqual((await page.evaluate(() => window.__webvspEngine.request('GET', '/model'))).geoms, currentModel.geoms)
  page.once('dialog', dialog => dialog.accept())
  await openModel.click()
  await page.waitForFunction(() => window.__webvspEngine.request('GET', '/model')
    .then(model => model.geoms.length === 2 && model.fileName.endsWith('delivered.vsp3')))
  await savedCard.getByRole('button', { name: /Locate in Workspace|在工作区定位/ }).click()
  const deliveredRow = page.getByTestId('ws-row-delivered.vsp3')
  await deliveredRow.waitFor()
  assert.equal(await deliveredRow.getAttribute('data-path'), deliveredPath)
  assert.equal(await deliveredRow.getAttribute('data-recent'), 'true')

  await page.evaluate(async () => {
    const { default: React } = await import('/node_modules/.vite/deps/react.js')
    const { default: { createRoot } } = await import('/node_modules/.vite/deps/react-dom_client.js')
    const { QuestionCarousel } = await import('/src/agent/workbench/QuestionCarousel.tsx')
    const root = document.createElement('div')
    root.id = 'question-ui-check'
    document.body.append(root)
    window.__questionAnswers = []
    createRoot(root).render(React.createElement(QuestionCarousel, {
      questions: [{ question_id: 'mass', question: 'Design mass', unit: 'kg', required: true,
        multi_select: false, allow_custom: true,
        options: [{ id: 'small', label: '12', recommended: true }, { id: 'large', label: '20' }] }],
      answered: {}, l: (_cn, en) => en,
      onSubmit: answers => { window.__questionAnswers.push(answers) },
    }))
  })
  const question = page.locator('#question-ui-check')
  await question.getByText('Unit: kg').waitFor()
  assert.equal(await question.getByRole('radio', { checked: true }).count(), 0)
  await question.getByRole('button', { name: 'Use recommended values' }).click()
  assert.equal(await question.getByRole('radio', { checked: true }).inputValue(), 'small')
  assert.equal(await page.evaluate(() => window.__questionAnswers.length), 0)
  await question.getByTestId('wb-question-submit').click()
  assert.deepEqual(await page.evaluate(() => window.__questionAnswers[0][0].answer.selected), ['small'])
  assert.deepEqual(pageErrors, [], 'Browser page errors must stay empty')
  const fatalConsoleErrors = consoleErrors.filter(message =>
    !message.includes("ws://127.0.0.1:8765/ws/host") &&
    !message.includes('Failed to load resource: net::ERR_CONNECTION_REFUSED'))
  assert.deepEqual(fatalConsoleErrors, [], 'Unexpected browser console errors')
  const frameStart = await page.evaluate(() => window.__webvspFrameCount)
  await page.waitForTimeout(1200)
  const idleFrames = await page.evaluate(start => window.__webvspFrameCount - start, frameStart)
  assert.ok(idleFrames < 20, `Viewport kept rendering while idle: ${idleFrames} frames / 1.2s`)

  await page.screenshot({ path: '/tmp/webvsp-stage3-engineering-ui.png', fullPage: false })
  const evidence = {
    fixture: {
      base_sha256: fixture.baseHash, candidate_sha256: fixture.candidateHash,
      product_names: fixture.products.map(product => product.name),
    },
    single_deliverable_card: true,
    plot_tabs: 4,
    exploratory_badge: true,
    retained_trim_evidence: true,
    approval_image_urls_revoked: true,
    verified_downloads: ['delivered.vsp3', ...exports.map(item => item.name)],
    lightbox: true,
    candidate_focus: true,
    preview_no_live_mutation: true,
    browser_context: context,
    live_selection_sync: liveContextSync,
    viewer,
    apply_undo: true,
    workspace_reload: true,
    workspace_sse_refresh: true,
    workspace_delivery_open_locate_download: true,
    persisted_native_geometry_count: persistedAfter.geometryCount,
    recommended_question_explicit_submit: true,
    browser_page_errors: pageErrors,
    browser_console_errors: fatalConsoleErrors,
    optional_agent_backend_offline_events: consoleErrors.length - fatalConsoleErrors.length,
    idle_frames_1_2s: idleFrames,
    scope: 'Real native model, VSPAERO and four-view products with disposable artifact routes.',
  }
  await writeFile(process.env.WEBVSP_EVIDENCE_PATH ?? '/tmp/webvsp-stage3-engineering-ui.json',
    JSON.stringify(evidence, null, 2))
  console.log(JSON.stringify(evidence))
} finally {
  await browser.close()
}
