// Starts a disposable Agent backend unless WEBVSP_TEST_PAGE supplies a same-origin deployment.
// WEBVSP_PHASE1_GEOMETRY_ONLY=1 uses the checked-in multi-section fixture without a solver run.
import assert from 'node:assert/strict'
import { spawn } from 'node:child_process'
import { once } from 'node:events'
import { createServer } from 'node:http'
import { mkdtemp, readFile, rm, writeFile } from 'node:fs/promises'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { fileURLToPath } from 'node:url'
import { setTimeout as delay } from 'node:timers/promises'
import { chromium } from 'playwright-core'
import { createServer as vite } from 'vite'
import { nativeReopen } from './agent-concept-native-reopen.mjs'

const fixture = process.env.WEBVSP_PHASE1_FIXTURE ?? fileURLToPath(new URL('./fixtures/uber2.vsp3', import.meta.url))
const root = fileURLToPath(new URL('../../../../', import.meta.url))
const start = performance.now()
const home = await mkdtemp(join(tmpdir(), 'webvsp-phase1-'))
const requests = []
const errors = []
let patchTarget, patchValue, refs, verifiedComparison, mode = 'read', backend, server, browser, page
let backendLog = ''
const provider = createServer(async (req, res) => {
  try {
    let body = ''
    for await (const chunk of req) body += chunk
    const input = JSON.parse(body)
    const user = input.messages.findLastIndex(message => message.role === 'user' &&
      typeof message.content === 'string' && !message.content.includes('<runtime_data>'))
    const tools = input.messages.slice(user + 1).filter(message => message.role === 'tool')
    const read = tools.map(message => JSON.parse(message.content))
    const command = plan(read)
    requests.push({ mode, name: command?.[0] ?? 'answer',
      context: input.messages.findLast(message => String(message.content).includes('<live_ui_context>'))?.content })
    const id = `phase1-${requests.length}`
    const response = command ? { role: 'assistant', tool_calls: [
      { id, index: 0, type: 'function', function: { name: command[0], arguments: JSON.stringify(command[1]) } },
    ] } : { role: 'assistant', content: 'The native inspection and requested operations have returned receipts.' }
    const reason = command ? 'tool_calls' : 'stop'
    const common = { id, model: 'phase1-fixture', created: Math.floor(Date.now() / 1000) }
    if (input.stream) {
      res.writeHead(200, { 'Content-Type': 'text/event-stream' })
      for (const [delta, finish_reason] of [[response, null], [{}, reason]]) {
        res.write(`data: ${JSON.stringify({ ...common, object: 'chat.completion.chunk', choices: [{ index: 0, delta, finish_reason }] })}\n\n`)
      }
      res.end('data: [DONE]\n\n')
    } else {
      res.writeHead(200, { 'Content-Type': 'application/json' })
      res.end(JSON.stringify({ ...common, object: 'chat.completion', choices: [
        { index: 0, message: response, finish_reason: reason },
      ] }))
    }
  } catch (error) {
    errors.push(String(error))
    res.writeHead(400).end()
  }
})
const geometry = id => ({ geometry_id: id })
const candidateEdit = base => ['vsp_edit', { candidate_ref: base, label: 'Wing incidence patch',
  operations: [{ kind: 'set_parameter', target: geometry(patchTarget.id),
    parameter: { parameter_ref: patchTarget.parm }, value: patchValue }] }]
function sweep(snapshot_ref, settings = {}, conditions) {
  return ['vsp_analyze', { snapshot_ref, options: { analysis: 'vspaero_sweep', ...(conditions ? { conditions } : {}), settings } }]
}
const compare = (a, b, target = {}, candA = refs.base, candB = refs.changed) => ['vsp_compare', { action: 'candidates',
  candidate_a: candA, candidate_b: candB, evidence_a: a, evidence_b: b, ...target }]
function plan(receipts) {
  if (receipts.some(receipt => !receipt.ok)) return
  const count = receipts.length
  if (mode === 'read') {
    return count === 0 ? ['vsp_inspect', { action: 'live' }]
      : count === 1 ? ['vsp_inspect', { action: 'geometry', model_ref: receipts[0].data.model_ref,
        geometry_id: patchTarget.id, parameter_names: ['X_Rel_Rotation'] }] : undefined
  }
  if (mode === 'viewer' && !count) return ['vsp_inspect', { action: 'live' }]
  if (mode === 'full') {
    if (count === 0) return ['workspace', { action: 'freeze_blank', name: 'Replacement fixture' }]
    if (count === 1) return ['vsp_python', { snapshot_ref: receipts[0].data.base_ref, label: 'Replacement fixture',
      code: "import vspkit as vk\nvk.add_wing('Replacement wing', 4, 2.1)" }]
    return
  }
  if (mode === 'edit' || mode === 'mergebase') {
    if (!count) return ['vsp_inspect', { action: 'live' }]
    if (count === 1) return ['workspace', { action: 'freeze_live', model_ref: receipts[0].data.model_ref }]
    if (mode === 'edit' && count === 2) return candidateEdit(receipts[1].data.base_ref)
    return
  }
  const settings = process.env.WEBVSP_PHASE1_SETTINGS ? JSON.parse(process.env.WEBVSP_PHASE1_SETTINGS) : {
    GeomSet: -1, ThinGeomSet: 3, RefFlag: 0, Sref: 100, bref: 50, cref: 5, Xcg: 0, MachStart: .1,
    WakeNumIter: 24, NumWakeNodes: 8,
  }
  const conditions = process.env.WEBVSP_PHASE1_ALPHA ? JSON.parse(process.env.WEBVSP_PHASE1_ALPHA) : undefined
  if (mode === 'solve') {
    if (count === 0) return sweep(refs.base, settings, conditions)
    if (count === 1) return sweep(refs.changed, settings, conditions)
    if (count === 2) return compare(...receipts.map(receipt => receipt.data.evidence.artifact_ref))
    return
  }
  if (mode === 'refusals') {
    if (count === 0) return sweep(refs.changed, { ...settings, Xcg: (settings.Xcg ?? 0) + 0.25 }, conditions)
    if (count === 1) return compare(refs.evidence[0], receipts[0].data.evidence.artifact_ref)
    if (count === 2) return compare(...refs.evidence, { required_cl: 10 })
    if (count === 3) return compare(...[...refs.evidence].reverse())
  }
  if (mode === 'fltk_import') {
    if (count === 0) return ['vsp_analyze', { snapshot_ref: refs.fltkBase, polar_path: '/work/fltk-baseline.polar' }]
    if (count === 1) return compare(receipts[0].data.evidence.artifact_ref, refs.evidence[1], {}, refs.fltkBase, refs.changed)
    if (count === 2) return compare(receipts[0].data.evidence.artifact_ref, refs.xcgEvidence, {}, refs.fltkBase, refs.changed)
    if (count === 3) return compare(receipts[0].data.evidence.artifact_ref, refs.evidence[1], { required_cl: 10 }, refs.fltkBase, refs.changed)
    return
  }
  if (mode === 'disconnect' && !count) return sweep(refs.changed, { ...settings, WakeNumIter: 64, Xcg: 1 },
    { alpha_start_deg: -4, alpha_end_deg: 12, alpha_points: 41 })
}
async function http(base, path) {
  const response = await fetch(new URL(path, base))
  assert.ok(response.ok, `${path}: HTTP ${response.status}`)
  return response.json()
}
try {
  provider.listen(Number(process.env.WEBVSP_PHASE1_PROVIDER_PORT || 0), '0.0.0.0')
  await once(provider, 'listening')
  let base = process.env.WEBVSP_TEST_PAGE
  if (!base) {
    const cwd = join(root, 'agent/backend')
    backend = spawn(join(cwd, '.venv/bin/python'), ['-m', 'uvicorn', 'app.api.main:create_app', '--factory',
      '--host', '127.0.0.1', '--port', '0', '--no-access-log'], { cwd, stdio: ['ignore', 'ignore', 'pipe'], env: {
      ...process.env, WEBVSP_AGENT_HOME: home, WEBVSP_AGENT_LLM_BASE_URL: `http://127.0.0.1:${provider.address().port}/v1`,
      WEBVSP_AGENT_LLM_MODEL: 'phase1-fixture', WEBVSP_AGENT_LLM_API_KEY: 'phase1-test',
      WEBVSP_AGENT_FIXED_PROVIDER: '1', WEBVSP_AGENT_REASONING_EFFORT: 'none', WEBVSP_DISABLE_AUTO_MEMORY: '1',
      NO_PROXY: '127.0.0.1,localhost', no_proxy: '127.0.0.1,localhost',
    } })
    backend.stderr.setEncoding('utf8').on('data', data => { backendLog = (backendLog + data).slice(-12000) })
    const deadline = Date.now() + 15000
    while (!backendLog.includes('Uvicorn running on') && backend.exitCode === null && Date.now() < deadline) await delay(50)
    const origin = backendLog.match(/Uvicorn running on (http:\/\/127\.0\.0\.1:\d+)/)?.[1]
    assert.ok(origin, backendLog)
    server = await vite({ root: join(root, 'web/frontend'), logLevel: 'warn',
      server: { host: '127.0.0.1', port: 0, hmr: false, watch: null, proxy: { '/api': origin, '/ws': { target: origin, ws: true } } } })
    await server.listen()
    base = server.resolvedUrls.local[0]
  }
  browser = await chromium.launch({ executablePath: process.env.WEBVSP_TEST_CHROMIUM,
    args: ['--no-sandbox', '--disable-dev-shm-usage', '--enable-unsafe-swiftshader'] })
  page = await browser.newPage()
  page.on('pageerror', error => errors.push(error.message))
  page.on('dialog', dialog => void dialog.accept())
  await page.addInitScript(() => {
    localStorage.setItem('webvsp.agent.base', window.location.origin)
    localStorage.setItem('webvsp-locale', 'en')
    const NativeSocket = window.WebSocket
    window.__phase1Host = null
    window.WebSocket = class extends NativeSocket {
      constructor(...args) {
        super(...args)
        if (new URL(String(args[0]), window.location.href).pathname === '/ws/host') window.__phase1Host = this
      }
    }
  })
  const ready = () => page.waitForFunction(() => window.__webvspFileIO && window.__webvspEngine &&
    window.__webvspIsolated && document.querySelector('[data-ready="1"]'), null, { timeout: 60000 })
  await page.goto(new URL('?python=1', base).href, { waitUntil: 'domcontentloaded' })
  await ready()
  const original = (await readFile(fixture)).toString('base64')
  await page.evaluate(b64 => window.__webvspFileIO.put('phase1-open.vsp3', b64), original)
  await page.getByTestId('workspace-open').click()
  await page.getByTestId('ws-row-phase1-open.vsp3').dblclick()
  const openDialog = page.getByRole('dialog', { name: 'Confirm opening model' })
  await openDialog.getByRole('button', { name: 'Open model' }).click()
  await openDialog.waitFor({ state: 'hidden' })
  const target = await page.evaluate(async (requestedWing) => {
    const request = window.__webvspEngine.request
    const model = await request('GET', '/model')
    const wing = model.geoms.find(geom => geom.type.toUpperCase() === 'WING' && (!requestedWing || geom.name === requestedWing))
    const body = model.geoms.find(geom => geom.id !== wing?.id && geom.type.toUpperCase() === 'FUSELAGE')
    if (!wing || !body) throw new Error('The fixture needs a wing and fuselage')
    const setup = await window.__runPython(`
import openvsp as vsp
wing = ${JSON.stringify(wing.id)}
body = ${JSON.stringify(body.id)}
[vsp.FindParm(wing, 'X_Rel_Rotation', 'XForm'), vsp.FindParm(body, 'Z_Rel_Location', 'XForm'), vsp.FindParm(body, 'Y_Rel_Location', 'XForm')]
`)
    return { wing, body, setup }
  }, process.env.WEBVSP_PHASE1_WING || null)
  const [wingParm, manualParm, extraParm] = target.setup
  patchTarget = { id: target.wing.id, parm: wingParm }
  const tree = () => page.evaluate(() => window.__webvspEngine.request('GET', '/model'))
  const rawParam = (id, parm) => page.evaluate(async ([id, parm]) => {
    const row = await window.__webvspEngine.request('GET', `/geoms/${id}/parms/${parm}`)
    return row.value
  }, [id, parm])
  const readValues = () => Promise.all([rawParam(target.wing.id, wingParm), rawParam(target.body.id, manualParm), rawParam(target.body.id, extraParm)])
  const manualWrite = async (parm, value, id = target.body.id) => page.evaluate(([id, parm, value]) =>
    window.__webvspEngine.request('PUT', `/geoms/${id}/parms/${parm}`, { value }), [id, parm, value])
  const select = async geom => {
    await page.getByTestId('geometry-open').click()
    await page.locator('.geom-tree').getByText(geom.name, { exact: true }).first().click()
    await page.waitForFunction(async id => (await window.__webvspEngine.request('GET', '/model')).active.includes(id), geom.id)
  }
  async function consoleWrite(parm, value) {
    await page.getByTestId('console-open').click()
    const editor = page.getByTestId('console-window').locator('.cm-content')
    await editor.fill(`import openvsp as vsp\nvsp.SetParmValUpdate(${JSON.stringify(parm)}, ${value})`)
    await page.getByTestId('console-run').click()
    await page.getByTestId('console-output').locator('.python-output-entry').last().locator('.success').waitFor()
  }
  async function waitParam(id, parm, wanted) {
    await page.waitForFunction(async ([id, parm, wanted]) => {
      const result = await window.__webvspEngine.request('GET', `/geoms/${id}/parms/${parm}`)
      return Math.abs(result.value - wanted) < 1e-9
    }, [id, parm, wanted])
  }
  const originalZ = await rawParam(target.body.id, manualParm)
  await consoleWrite(manualParm, originalZ + .10)
  await waitParam(target.body.id, manualParm, originalZ + .10)
  await select(target.wing)
  const initial = await readValues()
  assert.ok(initial.every(Number.isFinite), JSON.stringify(target))
  patchValue = initial[0] + 1
  await page.getByTestId('agent-open').click()
  await page.getByTestId('agent-input').waitFor()
  async function startTurn(text) {
    await page.getByTestId('agent-input').fill(text)
    const [queued] = await Promise.all([
      page.waitForResponse(response => response.url().endsWith('/turns') && response.request().method() === 'POST'),
      page.getByTestId('agent-send').click(),
    ])
    assert.equal(queued.status(), 202, await queued.text())
    return queued.json()
  }
  async function completion(turn, expected = 'done') {
    const deadline = Date.now() + 120000
    while (Date.now() < deadline) {
      const run = await http(base, `/api/agent3/runs/${turn.run.id}`)
      if (['done', 'failed', 'cancelled'].includes(run.status)) {
        assert.equal(run.status, expected, JSON.stringify(run))
        const thread = await http(base, `/api/agent3/threads/${turn.thread_id}`)
        return { ...thread, turnEvents: thread.events.filter(event => event.run_id === turn.run.id) }
      }
      await delay(125)
    }
    throw new Error(`Run did not settle: ${turn.run.id}`)
  }
  const receipts = (result, tool) => result.turnEvents.filter(event => event.type === 'tool_result' && event.payload.tool === tool).map(event => event.payload)
  const identityBefore = await tree()
  const readTurn = await completion(await startTurn('Explain the selected part on the open model.'))
  assert.ok(receipts(readTurn, 'geometry_inspect')[0]?.ok)
  const sent = readTurn.turnEvents.find(event => event.type === 'user_message')
  const visible = requests.find(request => request.mode === 'read')?.context ?? ''
  assert.ok(visible.includes('/work/phase1-open.vsp3') && visible.includes('"dirty":true') &&
    visible.includes(target.wing.id) && visible.includes('"named_sets":[{'), visible)
  assert.ok(sent)
  assert.deepEqual(await readValues(), initial)
  assert.equal((await tree()).rev, identityBefore.rev)

  mode = 'edit'
  const edit = await completion(await startTurn('Prepare a small isolated change on the selected wing.'))
  const patch = receipts(edit, 'vsp_edit')[0]
  assert.equal(patch?.data?.apply_mode, 'patch_edit', JSON.stringify(patch))
  const unchanged = [...initial]
  await consoleWrite(manualParm, initial[1] + .25)
  await waitParam(target.body.id, manualParm, initial[1] + .25)
  const manual = await rawParam(target.body.id, manualParm)
  await select(target.wing)
  await page.getByTestId('agent-open').click()
  const cards = page.getByTestId('turn-deliverable')
  await cards.filter({ has: page.getByTestId('delivery-apply') }).last().waitFor()
  const card = cards.nth(await cards.count() - 1)
  await card.getByTestId('delivery-apply').click()
  await card.getByTestId('candidate-rebase').waitFor()
  assert.deepEqual(await readValues(), [initial[0], manual, initial[2]])
  // A write to the patch's own target must also prevent the isolated replay.
  await manualWrite(wingParm, initial[0] + .4, target.wing.id)
  await card.getByTestId('candidate-rebase').click()
  await card.getByRole('alert').filter({ hasText: 'Rebase conflict' }).waitFor()
  assert.deepEqual(await readValues(), [initial[0] + .4, manual, initial[2]])
  await manualWrite(wingParm, initial[0], target.wing.id)
  await card.getByTestId('candidate-rebase').click()
  await card.getByRole('button', { name: 'Apply rebased preview' }).waitFor()
  await card.getByTestId('candidate-save-copy').click()
  const savedMessage = card.getByTestId('candidate-action-status').filter({ hasText: 'Copy saved to /work/' })
  await savedMessage.waitFor()
  const path = (await savedMessage.textContent()).split('Copy saved to ')[1]
  const saved = await page.evaluate(path => window.__webvspFileIO.read(path), path)
  const file = typeof saved === 'string' ? saved : saved.base64
  assert.equal(typeof file, 'string')
  const reopened = await page.evaluate(nativeReopen, file)
  assert.equal(reopened.geometries?.length ?? reopened.geometry?.length, identityBefore.geoms.length)
  for (const [name, parm, expected] of [[target.wing.name, 'X_Rel_Rotation', patchValue],
    [target.body.name, 'Z_Rel_Location', manual]]) {
    const geometry = reopened.geometries.find(geometry => geometry.name === name)
    const value = geometry?.parameters.find(parameter => parameter.name === parm)?.value
    assert.equal(value, expected, JSON.stringify(geometry).slice(0, 500))
  }

  mode = 'mergebase'
  const baseTurn = await completion(await startTurn('Freeze the current model for controlled analysis.'))
  refs = { base: receipts(baseTurn, 'design_snapshot')[0]?.data?.base_ref }
  assert.ok(refs.base)
  const branch = { verified: false }
  if (target.wing.children?.length) {
    await page.getByTestId('geometry-open').click()
    const collapse = page.getByRole('button', { name: `Collapse children of ${target.wing.name}`, exact: true })
    await collapse.click()
    await page.getByRole('button', { name: `Expand children of ${target.wing.name}`, exact: true }).waitFor()
    await page.getByTestId('agent-open').click()
  }
  await card.getByRole('button', { name: 'Apply rebased preview' }).click()
  await card.getByTestId('delivery-undo').waitFor()
  assert.deepEqual(await readValues(), [patchValue, manual, initial[2]])
  const afterApply = await tree()
  assert.ok(afterApply.active.includes(target.wing.id))
  if (target.wing.children?.length) {
    await page.getByTestId('geometry-open').click()
    await page.getByRole('button', { name: `Expand children of ${target.wing.name}`, exact: true }).waitFor()
    branch.verified = true
    await page.getByTestId('agent-open').click()
  }
  await card.getByTestId('delivery-undo').click()
  await card.getByTestId('candidate-action-status').filter({ hasText: 'Restored the pre-apply model' }).waitFor()
  assert.deepEqual(await readValues(), [unchanged[0], manual, unchanged[2]])
  await page.getByTestId('agent-input').waitFor()
  // Make a fresh patch on the new model epoch before testing dirty undo.
  mode = 'edit'
  const second = await completion(await startTurn('Prepare the same patch on this model revision.'))
  await cards.filter({ has: page.getByTestId('delivery-apply') }).last().waitFor()
  const latest = cards.nth(await cards.count() - 1)
  await latest.getByTestId('delivery-apply').click()
  await latest.getByTestId('delivery-undo').waitFor()
  await consoleWrite(extraParm, initial[2] + .5)
  await waitParam(target.body.id, extraParm, initial[2] + .5)
  const extra = await rawParam(target.body.id, extraParm)
  await page.getByTestId('agent-open').click()
  await latest.getByTestId('delivery-undo').click()
  await latest.getByTestId('candidate-force-undo').waitFor()
  assert.deepEqual(await readValues(), [patchValue, manual, extra])
  await latest.getByTestId('candidate-save-manual').click()
  await latest.getByText(/Manual edits saved to \/work\//).waitFor()
  await latest.getByTestId('candidate-force-undo').click()
  await latest.getByText('Restored the pre-apply snapshot.').waitFor()
  assert.deepEqual(await readValues(), [initial[0], manual, initial[2]])
  refs.changed = receipts(second, 'vsp_edit')[0]?.data?.candidate_ref
  assert.ok(refs.changed)

  if (process.env.WEBVSP_PHASE1_GEOMETRY_ONLY !== '1') {
    mode = 'solve'
    const result = await completion(await startTurn('Run the two native VSPAERO analyses at matching conditions.'))
    const analyses = receipts(result, 'vsp_analyze')
    assert.equal(analyses.length, 2, JSON.stringify(result.turnEvents.slice(-12)))
    assert.ok(analyses.every(receipt => receipt.ok))
    for (const { data } of analyses) {
      assert.equal(data.digest.configuration.alpha_source, process.env.WEBVSP_PHASE1_ALPHA ? 'explicit' : 'captured')
      assert.equal(data.digest.effective_setup.ThinGeomSet,
        data.digest.configuration.overrides.ThinGeomSet ?? data.digest.configuration.captured.ThinGeomSet)
      if (process.env.WEBVSP_PHASE1_ALPHA) {
        assert.equal(data.digest.effective_setup.AlphaStart, JSON.parse(process.env.WEBVSP_PHASE1_ALPHA).alpha_start_deg)
      }
    }
    const comparison = receipts(result, 'design_candidate_compare')[0]?.data?.engineering
    assert.equal(comparison?.comparable, true, JSON.stringify(comparison))
    const { fields } = comparison.metrics
    assert.ok(Number.isFinite(fields.residual.a) && Number.isFinite(fields.residual.b) && Math.abs(fields.cl.delta) > 1e-6)
    verifiedComparison = comparison.metrics
    const card = page.getByTestId('turn-deliverable').filter({ has: page.getByTestId('delivery-adb') }).last()
    const buttons = await card.getByTestId('delivery-adb').all()
    assert.equal(buttons.length, 2)
    for (const [index, button] of buttons.entries()) {
      await button.click()
      await page.locator('.results-viewer .results-case').waitFor()
      if (index === 0) {
        mode = 'viewer'
        await completion(await startTurn('Explain the active VSPAERO result and operating point.'))
        const visible = requests.find(request => request.mode === 'viewer')?.context ?? ''
        const context = JSON.parse(visible.match(/<live_ui_context>[^\n]*\n[^\n]*\n([^\n]+)/)?.[1] ?? '{}')
        assert.ok(context.active_results?.name.endsWith('.adb') && Number.isFinite(context.active_results?.current?.alpha) &&
          Number.isFinite(context.active_results?.best?.ld), visible)
      }
      await page.locator('.results-titlebuttons button').last().click()
    }
    refs.evidence = analyses.map(receipt => receipt.data.evidence.artifact_ref)
    mode = 'refusals'
    const refused = await completion(await startTurn('Verify the comparison rejects incompatible native evidence.'))
    refs.xcgEvidence = receipts(refused, 'vsp_analyze')[0]?.data?.evidence?.artifact_ref
    assert.ok(refs.xcgEvidence)
    const failures = receipts(refused, 'design_candidate_compare')
    assert.equal(failures.length, 3, JSON.stringify(failures))
    assert.equal(failures[0].data.engineering.comparable, false)
    assert.match(failures[0].data.engineering.note, /Xcg/i)
    assert.equal(failures[1].data.engineering.comparable, false)
    assert.match(failures[1].data.engineering.note, /bracketed/)
    assert.equal(failures[2].ok, false)
    assert.equal(failures[2].data.error?.code ?? failures[2].data.code, 'INVALID_EVIDENCE')

    // Run traditional workspace VSPAERO on the live model, import /work/*.polar + .vspaero
    // via fltk_workspace_import, and verify controlled vsp_compare + counterfactual refusals.
    const fltkSettings = process.env.WEBVSP_PHASE1_SETTINGS ? JSON.parse(process.env.WEBVSP_PHASE1_SETTINGS) : {
      GeomSet: -1, ThinGeomSet: 3, RefFlag: 0, Sref: 100, bref: 50, cref: 5, Xcg: 0, MachStart: .1,
      WakeNumIter: 24, NumWakeNodes: 8,
    }
    const fltkAlpha = process.env.WEBVSP_PHASE1_ALPHA ? JSON.parse(process.env.WEBVSP_PHASE1_ALPHA) : null
    await page.evaluate(async ({ settings, alpha }) => {
      const containerParms = { ...settings, CpSliceFlag: 0 }
      if ('NumWakeNodes' in containerParms) {
        containerParms.RootWakeNodes = containerParms.NumWakeNodes
        delete containerParms.NumWakeNodes
      }
      if (alpha) {
        containerParms.AlphaStart = alpha.alpha_start_deg
        containerParms.AlphaEnd = alpha.alpha_end_deg
        containerParms.AlphaNpts = alpha.alpha_points
      }
      await window.__runPython(`
import openvsp as vsp
cid = vsp.GetVSPAEROSettingsID()
for name, val in ${JSON.stringify(containerParms)}.items():
    p = vsp.FindParm(cid, name, 'VSPAERO')
    if p:
        vsp.SetParmVal(p, val)
vsp.Update()
vsp.WriteVSPFile('/work/fltk-baseline.vsp3')
vsp.SetVSP3FileName('/work/fltk-baseline.vsp3')
1
`)
    }, { settings: fltkSettings, alpha: fltkAlpha })
    mode = 'mergebase'
    const fltkFreeze = await completion(await startTurn('Freeze the live workspace model for traditional FLTK VSPAERO import.'))
    refs.fltkBase = receipts(fltkFreeze, 'design_snapshot')[0]?.data?.base_ref
    assert.ok(refs.fltkBase)
    const fltkBytesResp = await fetch(new URL(`/api/projects/${fltkFreeze.thread.project_id}/artifacts/${refs.fltkBase}/raw`, base))
    assert.ok(fltkBytesResp.ok)
    const fltkBase64 = Buffer.from(await fltkBytesResp.arrayBuffer()).toString('base64')
    await page.evaluate(async ({ b64, settings, alpha }) => {
      await window.__webvspFileIO.put('fltk-baseline.vsp3', b64)
      await window.__runPython(`
import openvsp as vsp
vsp.ClearVSPModel()
vsp.ReadVSPFile('/work/fltk-baseline.vsp3')
vsp.SetVSP3FileName('/work/fltk-baseline.vsp3')
vsp.SetAnalysisInputDefaults('VSPAEROComputeGeometry')
settings = ${JSON.stringify(settings)}
if 'GeomSet' in settings: vsp.SetIntAnalysisInput('VSPAEROComputeGeometry', 'GeomSet', [int(settings['GeomSet'])])
if 'ThinGeomSet' in settings: vsp.SetIntAnalysisInput('VSPAEROComputeGeometry', 'ThinGeomSet', [int(settings['ThinGeomSet'])])
vsp.ExecAnalysis('VSPAEROComputeGeometry')
vsp.SetAnalysisInputDefaults('VSPAEROSweep')
int_keys = {'GeomSet', 'ThinGeomSet', 'RefFlag', 'WakeNumIter', 'NumWakeNodes'}
for k, v in settings.items():
    if k in int_keys:
        vsp.SetIntAnalysisInput('VSPAEROSweep', k, [int(v)])
    else:
        vsp.SetDoubleAnalysisInput('VSPAEROSweep', k, [float(v)])
${alpha ? `vsp.SetDoubleAnalysisInput('VSPAEROSweep', 'AlphaStart', [${alpha.alpha_start_deg}])
vsp.SetDoubleAnalysisInput('VSPAEROSweep', 'AlphaEnd', [${alpha.alpha_end_deg}])
vsp.SetIntAnalysisInput('VSPAEROSweep', 'AlphaNpts', [${alpha.alpha_points}])` : ''}
vsp.ExecAnalysis('VSPAEROSweep')
1
`)
    }, { b64: fltkBase64, settings: fltkSettings, alpha: fltkAlpha })
    mode = 'fltk_import'
    const fltkTurn = await completion(await startTurn('Import the traditional FLTK VSPAERO polar and compare against the Agent candidate.'))
    const fltkImport = receipts(fltkTurn, 'vsp_analyze')[0]
    assert.equal(fltkImport?.ok, true, JSON.stringify(fltkImport))
    assert.equal(fltkImport.data.source, 'fltk_workspace_import')
    assert.equal(fltkImport.data.solver_launches, 0)
    const fltkComparisons = receipts(fltkTurn, 'design_candidate_compare')
    assert.equal(fltkComparisons.length, 3, JSON.stringify(fltkComparisons))
    const fltkPos = fltkComparisons[0].data.engineering
    assert.equal(fltkPos.comparable, true, JSON.stringify(fltkPos))
    assert.ok(Number.isFinite(fltkPos.metrics.fields.residual.a) && Number.isFinite(fltkPos.metrics.fields.residual.b) &&
      Math.abs(fltkPos.metrics.fields.cl.delta) > 1e-6, JSON.stringify(fltkPos))
    assert.equal(fltkComparisons[1].data.engineering.comparable, false)
    assert.match(fltkComparisons[1].data.engineering.note, /Xcg/i)
    assert.equal(fltkComparisons[2].data.engineering.comparable, false)
    assert.match(fltkComparisons[2].data.engineering.note, /bracketed/)
    refs.fltkComparison = { source: fltkImport.data.source, solver_launches: fltkImport.data.solver_launches,
      metrics: fltkPos.metrics, xcg_refused: true, cl_refused: true }

    mode = 'disconnect'
    const interrupted = await startTurn('Run a new native analysis and interrupt the host transport.')
    await page.waitForFunction(() => document.querySelector('.wb-solver-stream')?.textContent?.includes('VSPAERO solving'), null, { timeout: 40000 })
    await page.evaluate(() => window.__phase1Host.close())
    const stopped = await completion(interrupted, 'cancelled')
    assert.ok(stopped.turnEvents.some(event => event.type === 'task_suspended' && event.payload.status === 'waiting_browser' &&
      event.payload.code === 'ISOLATED_INTERRUPTED'))
    await page.reload()
    await ready()
    await page.getByTestId('wb-resume').waitFor()
    await page.getByText('Browser disconnected during isolated work', { exact: true }).waitFor()
    assert.ok(await page.evaluate(path => window.__webvspFileIO.stat(path), path))
    const reopenedThread = await http(base, `/api/agent3/threads/${interrupted.thread_id}`)
    assert.equal(reopenedThread.thread.status, 'waiting_browser')
    await http(base, `/api/projects/${reopenedThread.thread.project_id}/artifacts/${refs.evidence[0]}`)
  }
  await page.getByTestId('workspace-open').click()
  await page.getByTestId(`ws-row-${path.split('/').at(-1)}`).dblclick()
  await openDialog.getByRole('button', { name: 'Open model' }).click()
  await openDialog.waitFor({ state: 'hidden' })
  assert.deepEqual(await readValues(), [patchValue, manual, initial[2]])
  if (process.env.WEBVSP_PHASE1_GEOMETRY_ONLY === '1') {
    mode = 'full'
    await page.getByTestId('agent-open').click()
    const turn = await completion(await startTurn('Prepare a separate replacement model with one wing.'))
    const candidate = receipts(turn, 'vsp_python')[0]
    assert.equal(candidate?.data?.apply_mode, 'full_model', JSON.stringify(candidate))
    const replacement = cards.filter({ has: page.getByTestId('delivery-apply') }).last()
      .getByRole('button', { name: 'Replace live model…' })
    await replacement.click()
    await cards.getByTestId('delivery-undo').last().waitFor()
    assert.match((await tree()).fileName, /^Untitled\.vsp3$/)
    assert.equal((await tree()).geoms.length, 1)
    await cards.getByTestId('delivery-undo').last().click()
    await cards.getByText('Restored the pre-apply model.', { exact: true }).last().waitFor()
    assert.equal((await tree()).rawFileName, path)
    assert.deepEqual(await readValues(), [patchValue, manual, initial[2]])
  }
  assert.deepEqual(errors, [])
  const evidence = { fixture, selected: target.wing.name, read_only: true, stale_apply_refused: true,
    manual_ui_edit: true, rebase_parameter_conflict: true, rebase_and_undo: true, dirty_undo_refused: true,
    forced_undo_after_copy: true, saved_copy: path, reopened_in_workspace: true,
    ...(branch.verified ? { collapsed_branch_preserved: true } : {}), ...(!refs.evidence ? { full_model_replacement: true } : {}),
    ...(refs.evidence ? { analyses: refs.evidence, thread_id: second.thread.id,
      project_id: second.thread.project_id, comparison: verifiedComparison, incompatible_comparisons_refused: 3,
      fltk_workspace_import: refs.fltkComparison,
      adb: true, active_viewer_context: true, interrupted: true } : {}),
    elapsed_ms: Math.round(performance.now() - start) }
  if (process.env.WEBVSP_EVIDENCE_PATH) await writeFile(process.env.WEBVSP_EVIDENCE_PATH, JSON.stringify(evidence, null, 2) + '\n')
  console.log(JSON.stringify(evidence))
} catch (error) {
  console.error(errors)
  if (page && !page.isClosed()) console.error(await page.locator('.wb-stream').textContent({ timeout: 1000 }).catch(() => ''))
  throw error
} finally {
  await browser?.close()
  await server?.close()
  if (backend && backend.exitCode === null && backend.signalCode === null) {
    const exit = once(backend, 'exit')
    backend.kill('SIGTERM')
    await Promise.race([exit, delay(5000, null, { ref: false }).then(() => {
      if (backend.exitCode === null && backend.signalCode === null) backend.kill('SIGKILL')
    })])
  }
  provider.closeAllConnections()
  provider.close()
  await rm(home, { recursive: true, force: true })
}
