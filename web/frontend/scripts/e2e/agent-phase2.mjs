// Real Chromium/WASM workflow with a disposable Agent and scripted provider.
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

const root = fileURLToPath(new URL('../../../../', import.meta.url))
const home = await mkdtemp(join(tmpdir(), 'webvsp-phase2-'))
const builtScript = `
import openvsp as vsp
import vspkit as vk
from ambiance import Atmosphere

body = vk.add_fuselage("Cabin", 6.0, 1.0, 1.15)["geom_id"]
wing = vk.add_wing("High wing", 9.0, 13.0, taper=.55, dihedral_deg=12.0,
                   projected_span=8.75, x=1.5, z=.60, parent=body)["geom_id"]
fin = vk.add_wing("Fin", 1.4, 1.05, taper=.6, rotate_x=90, sym="none",
                  parent=body, x=4.8, z=.65)["geom_id"]
hinge = vk.add_hinge("Tilt mount", wing, "y", 0.0, 0.8, 0.0, .35)["geom_id"]
lift = [
    vk.add_prop("Lift " + str(i+1), 1.1, blades=3, normal=(0,0,1), rpm=2350, ct=.075, cp=.046,
                parent=hinge, x=x, y=y, z=.30)["geom_id"]
    for i, (x, y) in enumerate([(0.,-2.5),(0.,2.5),(1.55,-2.5),(1.55,2.5)])
]
duct = vk.add_duct("Cruise ring", 1.2, .4, parent=body, x=6.2)["geom_id"]
cruise = vk.add_prop("Cruise rotor", .72, 3, parent=duct, x=.2)["geom_id"]
vk.add_duct("Stack ring", .4, .3, parent=hinge, geom_type="STACK", z=.65)
bay = vk.add_conformal("Internal cabin", body, .06)["geom_id"]
pod = vk.add_pod("Paired ballast pod", .45, .15, parent=wing, y=1.7)["geom_id"]
vsp.SetParmValUpdate(pod, 'Sym_Planar_Flag', 'Sym', vsp.SYM_XZ)
vk.set_mass_props(pod, mass_kg=24.0)
lift_set = vk.geometry_set("Lift rotors", lift)
vk.geometry_set("Cruise rotor", [cruise])
wing_set = vk.geometry_set("Lifting surfaces", [wing, fin])
try:
    vk.configure_vspaero(mode="vlm")
except ValueError as error:
    assert "would remove existing actuator disks" in str(error), str(error)
else:
    raise AssertionError("Exclusive lifting set would lose four disk records")
vk.configure_vspaero(mode="hybrid", GeomSet=lift_set, ThinGeomSet=wing_set,
                     Sref=13.0, bref=8.75, cref=1.45, RefFlag=0)
assert 1.22 < float(Atmosphere(0).density[0]) < 1.23
body_length = vsp.FindParm(body, "Length", "Design")
ballast_ratio = vsp.FindParm(pod, "FineRatio", "Design")
hinge_angle = vsp.FindParm(hinge, "JointRotate", "Hinge")
vk.add_adv_link("Cabin to ballast ratio", {"cabin":body_length}, {"ratio":ballast_ratio}, "ratio = 0.5 * cabin;")
preset = vk.add_var_preset("Mount configurations", {"level":{hinge_angle:0}, "raised":{hinge_angle:15}})
level, raised = [setting["id"] for setting in preset["settings"]]
mode = vk.add_mode("Civil geometry", lift_set, wing_set, {preset["id"]:level})
study = vk.study({body_length:[6, 6.2]}, lambda: {"ratio":vsp.GetParmVal(ballast_ratio)},
                 presets={preset["id"]:[level, raised]}, max_evaluations=4)
assert len(study["samples"]) == 4
assert all(abs(row["metrics"]["ratio"] - .5 * row["parameters"][body_length]) < 1e-8 for row in study["samples"])
trim = vk.trim({hinge_angle:(-5,5)}, lambda:[vsp.GetParmVal(hinge_angle)-2.0], max_evaluations=12)
assert abs(trim["parameters"][hinge_angle] - 2) < 1e-4
vk.apply_var_preset(preset["id"], level)
vk.bind_vspaero_mode(mode["id"])
print("Measured civil demonstrator")
`.trimStart()
const appendScript = `import openvsp as vsp
import vspkit as vk

wing, = vsp.FindGeomsWithName("Wing")
pod = vk.add_pod("Wing instrument pod", 0.8, 0.20, y=1.5, z=-0.6, parent=wing)["geom_id"]
vk.geometry_set("Instrumentation", [pod])
vk.configure_vspaero(mode="vlm")
`

let plan, backendLog = '', backend, server, browser, page
const provider = createServer(async (req, res) => {
  try {
    let raw = ''
    for await (const chunk of req) raw += chunk
    const { messages, stream } = JSON.parse(raw)
    const user = messages.findLastIndex(message => message.role === 'user' &&
      typeof message.content === 'string' && !message.content.includes('<runtime_data>'))
    const results = messages.slice(user + 1).filter(message => message.role === 'tool')
      .map(message => JSON.parse(message.content))
    const call = results.every(result => result.ok) ? plan(results) : undefined
    const msg = call ? { role: 'assistant', tool_calls: [
      { index: 0, id: 'call-' + crypto.randomUUID(), type: 'function', function: {
        name: call[0], arguments: JSON.stringify(call[1]),
      } },
    ] } : { role: 'assistant', content: 'The native receipts are ready.' }
    const finish_reason = call ? 'tool_calls' : 'stop'
    const common = { id: crypto.randomUUID(), created: 1, model: 'phase2-fixture' }
    if (stream) {
      res.writeHead(200, { 'Content-Type': 'text/event-stream' })
      for (const [delta, reason] of [[msg, null], [{}, finish_reason]]) {
        res.write(`data: ${JSON.stringify({ ...common, object: 'chat.completion.chunk', choices: [
          { index: 0, delta, finish_reason: reason },
        ] })}\n\n`)
      }
      res.end('data: [DONE]\n\n')
    } else {
      res.writeHead(200, { 'Content-Type': 'application/json' })
      res.end(JSON.stringify({ ...common, object: 'chat.completion', choices: [{ index: 0, message: msg, finish_reason }] }))
    }
  } catch (error) {
    res.writeHead(400).end(String(error))
  }
})
const near = (actual, expected, label) =>
  assert.ok(Number.isFinite(actual) && Math.abs(actual - expected) <= 1e-7 * Math.max(1, Math.abs(expected)),
    `${label}: ${actual} != ${expected}`)
const param = (part, group, name) => part.native_parameters.find(parameter => parameter.group === group && parameter.name === name)
const link = (ref, query = {}) => ['vsp_inspect', { action: 'candidate', candidate_ref: ref, include: ['links'], ...query }]
const byName = model => new Map(model.geometries.map(part => [part.name, part]))
const receipts = (events, tool) => events.filter(item => item.tool === tool)
function requireReceipt(events, tool) {
  const result = receipts(events, tool).at(-1)
  assert.ok(result?.ok, JSON.stringify(result))
  return result.data
}

try {
  provider.listen(0, '127.0.0.1')
  await once(provider, 'listening')
  const cwd = join(root, 'agent/backend')
  backend = spawn(join(cwd, '.venv/bin/python'), ['-m', 'uvicorn', 'app.api.main:create_app', '--factory',
    '--host', '127.0.0.1', '--port', '0', '--no-access-log'], { cwd, stdio: ['ignore', 'ignore', 'pipe'], env: {
    ...process.env, WEBVSP_AGENT_HOME: home, WEBVSP_AGENT_LLM_BASE_URL: `http://127.0.0.1:${provider.address().port}/v1`,
    WEBVSP_AGENT_LLM_MODEL: 'phase2-fixture', WEBVSP_AGENT_LLM_API_KEY: 'phase2-test',
    WEBVSP_AGENT_FIXED_PROVIDER: '1', WEBVSP_AGENT_REASONING_EFFORT: 'none', WEBVSP_DISABLE_AUTO_MEMORY: '1',
    NO_PROXY: '127.0.0.1,localhost', no_proxy: '127.0.0.1,localhost',
  } })
  backend.stderr.setEncoding('utf8').on('data', data => { backendLog = (backendLog + data).slice(-12000) })
  const deadline = Date.now() + 15000
  while (!backendLog.includes('Uvicorn running on') && backend.exitCode === null && Date.now() < deadline) await delay(50)
  const backendUrl = backendLog.match(/Uvicorn running on (http:\/\/127\.0\.0\.1:\d+)/)?.[1]
  assert.ok(backendUrl, backendLog)
  server = await vite({ root: join(root, 'web/frontend'), logLevel: 'warn',
    server: { host: '127.0.0.1', port: 0, hmr: false, watch: null, proxy: { '/api': backendUrl, '/ws': { target: backendUrl, ws: true } } } })
  await server.listen()
  const base = server.resolvedUrls.local[0]
  browser = await chromium.launch({ executablePath: process.env.WEBVSP_TEST_CHROMIUM,
    args: ['--no-sandbox', '--disable-dev-shm-usage', '--enable-unsafe-swiftshader'] })
  page = await browser.newPage()
  await page.addInitScript(() => {
    localStorage.setItem('webvsp.agent.base', window.location.origin)
    localStorage.setItem('webvsp-locale', 'en')
    localStorage.setItem('webvsp.console.draft', '# my unsaved manual work')
  })
  await page.goto(new URL('?python=1&viewport=off', base).href, { waitUntil: 'domcontentloaded' })
  await page.waitForFunction(() => window.__webvspFileIO && window.__webvspIsolated && document.querySelector('[data-ready="1"]'))
  const tab = await browser.newPage()
  await tab.route('**/__reopen__', route => route.fulfill({ body: '<!doctype html>', contentType: 'text/html',
    headers: { 'Cross-Origin-Opener-Policy': 'same-origin', 'Cross-Origin-Embedder-Policy': 'require-corp' } }))
  async function reopen(b64) {
    await tab.goto(new URL('/__reopen__', base).href)
    return tab.evaluate(nativeReopen, { b64, include_links: true })
  }
  const get = async path => {
    const response = await fetch(new URL(path, base))
    assert.ok(response.ok, `HTTP ${response.status} ${path}`)
    return response
  }
  async function turn(text, scenario) {
    plan = scenario
    await page.getByTestId('agent-input').fill(text)
    const [sent] = await Promise.all([
      page.waitForResponse(response => response.url().endsWith('/turns') && response.request().method() === 'POST'),
      page.getByTestId('agent-send').click(),
    ])
    assert.equal(sent.status(), 202, await sent.text())
    const delivery = await sent.json()
    const deadline = Date.now() + 180000
    while (Date.now() < deadline) {
      const run = await (await get(`/api/agent3/runs/${delivery.run.id}`)).json()
      if (['done', 'failed', 'cancelled'].includes(run.status)) {
        const thread = await (await get(`/api/agent3/threads/${delivery.thread_id}`)).json()
        const events = thread.events.filter(event => event.run_id === run.id && event.type === 'tool_result').map(event => event.payload)
        assert.equal(run.status, 'done', JSON.stringify({ run, events }))
        return { project: thread.thread.project_id, events }
      }
      await delay(200)
    }
    throw new Error('Agent turn did not settle')
  }
  const artifact = async (project, ref) => Buffer.from(await (await get(`/api/projects/${project}/artifacts/${ref}/raw`)).arrayBuffer()).toString('base64')
  await page.getByTestId('agent-open').click()
  const startA = performance.now()
  const a = await turn('Build a clean-sheet civil demonstrator and deliver the script.', rows => [
    ['vsp_inspect', { action: 'python_api', module: 'vspkit', query: 'add_wing' }],
    ['vsp_inspect', { action: 'python_api', module: 'openvsp', query: 'GetGeomSet' }],
    ['workspace', { action: 'freeze_blank', name: 'Phase 2 blank' }],
    rows[2] && ['vsp_python', { snapshot_ref: rows[2].data.base_ref, label: 'Civil demonstrator', code: builtScript }],
    rows[3] && ['vsp_analyze', { snapshot_ref: rows[3].data.candidate_ref, options: {
      analysis: 'comp_mass', mass: { length_unit: 'm', mass_mode: 'stored', stored_mass_unit: 'kg' },
    } }],
    rows[3] && ['vsp_analyze', { snapshot_ref: rows[3].data.candidate_ref, options: {
      analysis: 'parasite_drag', settings: { LengthUnit: 2, VelocityUnit: 1, Vinf: 50, Altitude: 0, RefFlag: 0, Sref: 13.0 },
    } }],
    rows[3] && ['vsp_analyze', { snapshot_ref: rows[3].data.candidate_ref, options: {
      analysis: 'vspaero_sweep', conditions: { alpha_start_deg: 2, alpha_end_deg: 2, alpha_points: 1 },
      settings: { MachStart: 0.15, WakeNumIter: 6, NumWakeNodes: 8 },
    } }],
  ][rows.length])
  const api = receipts(a.events, 'python_api')
  assert.equal(api.length, 2)
  assert.match(api[0].data.matches[0].signature, /projected_span=None/)
  assert.ok(api[1].data.matches.some(item => item.name === 'GetGeomSetAtIndex'))
  assert.ok(!api[1].data.matches.some(item => item.name === 'GetGeomSetVector'))
  const isolatedA = requireReceipt(a.events, 'vsp_python')
  const analysesA = receipts(a.events, 'vsp_analyze')
  assert.equal(analysesA.length, 3, JSON.stringify(analysesA))
  assert.ok(analysesA.every(r => r.ok), JSON.stringify(analysesA))
  const [massA, dragA, aeroA] = analysesA.map(r => r.data)
  assert.equal(massA.analysis, 'comp_mass')
  assert.equal(dragA.analysis, 'parasite_drag')
  assert.equal(aeroA.analysis, 'vspaero_sweep')
  assert.equal(aeroA.digest?.configuration?.mode?.name, 'Civil geometry', JSON.stringify(aeroA.digest))
  const card = page.getByTestId('turn-deliverable').filter({ has: page.getByTestId('delivery-python-save') }).last()
  await page.evaluate(() => window.__webvspFileIO.put('Civil_demonstrator.py', btoa('# existing workspace script')))
  await card.getByTestId('delivery-python-save').click()
  await card.getByText('Saved script to /work/Civil_demonstrator-2.py').waitFor()
  const existing = await page.evaluate(() => window.__webvspFileIO.read('/work/Civil_demonstrator.py'))
  assert.equal(atob(existing), '# existing workspace script')
  const saved = await page.evaluate(() => window.__webvspFileIO.read('/work/Civil_demonstrator-2.py'))
  assert.equal(Buffer.from(saved, 'base64').toString(), builtScript)
  await card.getByTestId('delivery-python-open').click()
  const confirmation = page.getByRole('alertdialog', { name: 'Replace current draft?' })
  await confirmation.getByRole('button', { name: 'Cancel' }).click()
  const editor = page.getByTestId('console-window').locator('.cm-content')
  assert.equal(await editor.innerText(), '# my unsaved manual work')
  const pythonEvidenceUrl = `**/artifacts/${isolatedA.python_evidence.artifact_ref}/raw`
  const legacyEvidence = async route => {
    const response = await route.fetch()
    const evidence = await response.json()
    delete evidence.code
    await route.fulfill({ response, json: evidence })
  }
  // Historical snapshots kept the original source on the bound candidate.
  await page.route(pythonEvidenceUrl, legacyEvidence)
  await page.getByTestId('agent-open').click()
  await card.getByTestId('delivery-python-open').click()
  await confirmation.getByRole('button', { name: 'Replace draft' }).click()
  await page.unroute(pythonEvidenceUrl, legacyEvidence)
  await page.waitForFunction(code => localStorage.getItem('webvsp.console.draft') === code, builtScript)
  await page.getByTestId('console-run').click()
  const output = page.getByTestId('console-output')
  await output.locator('.python-output-entry').last().waitFor({ timeout: 180000 })
  assert.match(await output.innerText(), /Measured civil demonstrator/)
  await page.evaluate(() => window.__runPython('import openvsp as vsp\nvsp.WriteVSPFile("/work/console.vsp3")\n42'))
  const liveBytes = await page.evaluate(() => window.__webvspFileIO.read('/work/console.vsp3'))
  const isolated = await reopen(await artifact(a.project, isolatedA.candidate_ref))
  const consoleModel = await reopen(liveBytes)
  function comparable(model) {
    const names = new Map(model.geometries.map(part => [part.id, part.name]))
    const params = rows => rows.map(({ group, name, value }) => [group, name, value]).sort((a,b) =>
      JSON.stringify(a.slice(0,2)).localeCompare(JSON.stringify(b.slice(0,2))) || a[2] - b[2])
    return {
      geometries: model.geometries.map(part => ({ name: part.name, type: part.type, parent: names.get(part.parent),
        parameters: params(part.native_parameters), sections: part.xsecs.map(({ id, ...station }) => station) })),
      sets: model.named_sets.map(set => ({ name: set.name, members: set.geometry_ids.map(id => names.get(id)).sort() })),
      // OpenVSP numbers Rotor_N groups by regenerated geom ID order. Bind to
      // each disk's parent geometry and compare every native parameter value.
      disks: model.actuator_disks.map(disk => ({ name: names.get(disk.geom_id),
        parameters: params(disk.parameters.map(p => ({ ...p, group: p.group.replace(/^Rotor_\d+$/, 'Rotor') }))) }))
        .sort((a,b)=>a.name.localeCompare(b.name)),
      vspaero: model.vspaero_settings,
    }
  }
  const snapshots = [comparable(isolated), comparable(consoleModel)]
  function equalNative(a, b, path = 'model') {
    if (Number.isFinite(a) && typeof a === 'number') return near(b, a, path)
    if (a && typeof a === 'object') {
      assert.deepEqual(Object.keys(b), Object.keys(a), path)
      for (const key of Object.keys(a)) equalNative(a[key], b[key], `${path}.${key}`)
    } else assert.deepEqual(b, a, path)
  }
  equalNative(...snapshots)
  const geomA = byName(isolated)
  assert.equal(geomA.size, 13)
  near(param(geomA.get('High wing'), 'WingGeom', 'TotalProjectedSpan').value, 8.75, 'Projected span')
  near(param(geomA.get('High wing'), 'WingGeom', 'TotalArea').value, 13, 'Area')
  near(param(geomA.get('Fin'), 'Sym', 'Sym_Planar_Flag').value, 0, 'One-sided fin')
  const ballast = geomA.get('Paired ballast pod')
  assert.equal(ballast.instance_count, 2)
  near(param(ballast, 'Mass_Props', 'PointMass').value * ballast.instance_count, 24, 'Ballast total')
  const liftIds = isolated.named_sets.find(set => set.name === 'Lift rotors').geometry_ids
  const cruiseIds = isolated.named_sets.find(set => set.name === 'Cruise rotor').geometry_ids
  assert.equal(liftIds.length, 4)
  assert.equal(cruiseIds.length, 1)
  assert.ok(liftIds.every(id => !cruiseIds.includes(id)))
  for (const [index, id] of liftIds.entries()) {
    const part = isolated.geometries.find(part => part.id === id)
    assert.equal(part.parent, geomA.get('Tilt mount').id)
    near(param(part, 'XForm', 'Y_Rel_Rotation').value, -90, 'Vertical axis')
    const disk = isolated.actuator_disks.find(entry => entry.geom_id === id)
    for (const [name,value] of [['RotorRPM',2350],['RotorCT',.075],['RotorCP',.046]]) {
      near(disk.parameters.find(parameter => parameter.name === name).value, value, `Lift ${index+1} ${name}`)
    }
  }
  const aMs = Math.round(performance.now() - startA)
  console.log('PASS A', aMs, 'ms')

  const startB = performance.now()
  const fixture = (await readFile(new URL('./fixtures/uber2.vsp3', import.meta.url))).toString('base64')
  await page.evaluate(b64 => window.__webvspFileIO.put('phase2-existing.vsp3', b64), fixture)
  await page.getByTestId('workspace-open').click()
  await page.getByTestId('ws-row-phase2-existing.vsp3').dblclick()
  const open = page.getByRole('dialog', { name: 'Confirm opening model' })
  await open.getByRole('button', { name: 'Open model' }).click()
  await open.waitFor({ state: 'hidden' })
  // Seed an ordinary native link on the disposable copy. The checked-in file remains untouched.
  await page.evaluate(() => window.__runPython(`import openvsp as vsp
body, = vsp.FindGeomsWithName("Fuselage")
tail, = vsp.FindGeomsWithName("VerticalTail")
a = vsp.FindParm(body, "X_Rel_Location", "XForm")
b = vsp.FindParm(tail, "X_Rel_Location", "XForm")
assert vsp.AddParmLink(a, b)
free = [i for i in range(vsp.SET_FIRST_USER, vsp.GetNumSets())
        if vsp.GetSetName(i) == f"Set_{i-vsp.SET_FIRST_USER}" and not vsp.GetGeomSetAtIndex(i)]
vsp.SetSetName(free[-1], "Instrumentation")
vsp.SetSetFlag(tail, free[-1], True)
vsp.SetSetName(free[-2], "WebVSP_VLM_Thin")
vsp.Update()
vsp.WriteVSPFile("/work/phase2-before.vsp3")
42
`))
  const before = await reopen(await page.evaluate(() => window.__webvspFileIO.read('/work/phase2-before.vsp3')))
  assert.equal(before.links.length, 1)
  const geomB = byName(before), wing = geomB.get('Wing')
  const source = param(geomB.get('AftCorotating1'), 'XForm', 'Y_Rel_Location')
  const target = param(geomB.get('AftCorotating2'), 'XForm', 'Y_Rel_Location')
  const twist = param(wing, 'XForm', 'X_Rel_Rotation')
  await page.getByTestId('agent-open').click()
  const b = await turn('Append an instrument pod to the wing of this project.', rows => [
    ['vsp_inspect', { action: 'live' }],
    rows[0] && ['workspace', { action: 'freeze_live', model_ref: rows[0].data.model_ref }],
    rows[1] && ['vsp_inspect', { action: 'candidate', candidate_ref: rows[1].data.base_ref,
      container_name: 'VSPAEROSettings', parameter_query: 'Wake', limit: 5 }],
    rows[1] && link(rows[1].data.base_ref),
    rows[1] && ['vsp_python', { snapshot_ref: rows[1].data.base_ref, label: 'Existing model addition', code: appendScript }],
  ][rows.length])
  const baseRef = requireReceipt(b.events, 'design_snapshot').base_ref
  const inspected = receipts(b.events, 'design_candidate_inspect')
  assert.ok(inspected[0]?.data?.parameters?.some(row => row.name.includes('Wake')))
  assert.equal(inspected[1]?.data?.links?.length, 1)
  const addition = requireReceipt(b.events, 'vsp_python')
  const appended = await reopen(await artifact(b.project, addition.candidate_ref))
  const pod = byName(appended).get('Wing instrument pod')
  assert.equal(pod.parent, wing.id)
  assert.equal(appended.geometry_count, before.geometry_count + 1)
  assert.deepEqual(appended.links, before.links)
  for (const set of before.named_sets.filter(set => set.geometry_ids.length || set.name !== `Set_${set.index - 3}`)) {
    const added = appended.named_sets.find(candidate => candidate.index === set.index)
    assert.equal(added.name, set.name)
    assert.deepEqual(added.geometry_ids.filter(id => id !== pod.id), set.geometry_ids)
  }
  assert.equal(appended.named_sets.find(set => set.name === 'WebVSP_VLM_Thin').geometry_ids.length, 0)
  assert.ok(appended.named_sets.find(set => set.name === 'WebVSP_VLM_Thin_2').geometry_ids.includes(wing.id))
  assert.ok(appended.named_sets.find(set => set.name === 'Instrumentation').geometry_ids.includes(pod.id))
  for (const part of before.geometries) {
    const after = byName(appended).get(part.name)
    equalNative(part.native_parameters.filter(row => row.group !== 'BBox'),
      after.native_parameters.filter(row => row.group !== 'BBox'), part.name)
  }
  const editOps = [
    { kind: 'set_parameter', target: { geometry_id: wing.id }, parameter: { parameter_ref: twist.id }, value: twist.value + .2 },
    { kind: 'add_parm_link', source: source.id, destination: target.id, scale: 1, offset: target.value - source.value },
    { kind: 'set_geom_set', target: { geometry_id: wing.id }, name: 'Instrumentation', enabled: true },
  ]
  const patch = await turn('Prepare a local edit with a native link, set membership and a new fuselage station.', rows =>
    rows.length === 0 ? ['vsp_edit', { candidate_ref: baseRef, label: 'Local native edit', operations: editOps }]
      : rows.length === 1 ? link(rows[0].data.candidate_ref) : undefined)
  const edit = requireReceipt(patch.events, 'vsp_edit')
  assert.equal(edit.apply_mode, 'patch_edit')
  await page.getByTestId('turn-deliverable').filter({ hasText: `#${edit.snapshot_sha256.slice(0, 6)}` })
    .getByRole('button', { name: 'Apply to live model', exact: true }).waitFor()
  const edited = await reopen(await artifact(patch.project, edit.candidate_ref))
  const inspectedLinks = requireReceipt(patch.events, 'design_candidate_inspect').links
  assert.equal(inspectedLinks.length, 2)
  assert.deepEqual(edited.links[0], before.links[0])
  assert.ok(edited.links.some(entry => entry.source === source.id && entry.target === target.id))
  const geoms = byName(edited)
  near(param(geoms.get('Wing'), 'XForm', 'X_Rel_Rotation').value, twist.value + .2, 'Patch rotation')
  assert.equal(geoms.get('Fuselage').xsecs.length, geomB.get('Fuselage').xsecs.length)
  const instrumentSet = before.named_sets.find(set => set.name === 'Instrumentation')
  assert.deepEqual(edited.named_sets.find(set => set.name === 'Instrumentation').geometry_ids,
    [...instrumentSet.geometry_ids, wing.id].sort())
  for (const set of before.named_sets.filter(set => set.name !== 'Instrumentation')) {
    assert.deepEqual(edited.named_sets[set.index-3], set)
  }
  const unaffected = geomB.get('FrontTailLiftProp-1')
  equalNative(unaffected.native_parameters, geoms.get(unaffected.name).native_parameters, unaffected.name)
  const refused = await turn('Verify that an existing native link cannot take a second driver.', rows => rows.length ? undefined :
    ['vsp_edit', { candidate_ref: edit.candidate_ref, operations: [
      { kind: 'add_parm_link', source: twist.id, destination: target.id, scale: 1, offset: 0 },
    ] }])
  const badLink = receipts(refused.events, 'vsp_edit').at(-1)
  assert.equal(badLink?.ok, false)
  assert.match(JSON.stringify(badLink), /already has a native parameter link/i)
  const manualParm = param(unaffected, 'Mass_Props', 'Density')
  const manualValue = manualParm.value + .24
  const manualReadback = await page.evaluate(({ id, value }) => window.__runPython(`import openvsp as vsp
vsp.SetParmValUpdate(${JSON.stringify(id)}, ${value})
vsp.GetParmVal(${JSON.stringify(id)})
`), { id: manualParm.id, value: manualValue })
  near(Number(manualReadback), manualValue, 'Live manual change before rebase')
  const cards = page.getByTestId('turn-deliverable')
  const membership = await turn('Add only the wing to the existing named instrumentation set.', rows => rows.length ? undefined :
    ['vsp_edit', { candidate_ref: baseRef, operations: [editOps[2]] }])
  const membershipPatch = requireReceipt(membership.events, 'vsp_edit')
  const membershipCard = cards.filter({ hasText: `#${membershipPatch.snapshot_sha256.slice(0, 6)}` })
  await membershipCard.getByTestId('delivery-apply').click()
  await membershipCard.getByTestId('candidate-rebase').click()
  await membershipCard.getByTestId('candidate-action-status').filter({ hasText: 'Rebased preview is ready' }).waitFor()
  await membershipCard.getByTestId('delivery-apply').click()
  await membershipCard.getByTestId('delivery-undo').waitFor()
  const replayed = await reopen(await page.evaluate(async () => {
    await window.__runPython('import openvsp as vsp\nvsp.WriteVSPFile("/work/replayed.vsp3")\n42')
    return window.__webvspFileIO.read('/work/replayed.vsp3')
  }))
  assert.deepEqual(replayed.named_sets.find(set => set.name === 'Instrumentation').geometry_ids,
    [...instrumentSet.geometry_ids, wing.id].sort())
  near(param(byName(replayed).get(unaffected.name), 'Mass_Props', 'Density').value, manualValue, 'Manual change after rebase')
  assert.deepEqual(replayed.links, before.links)
  const bMs = Math.round(performance.now() - startB)
  const evidence = {
    sceneA: { geometries: geomA.size, projected_span: 8.75, area: 13, mass: 24, vertical_disks: 4,
      analyses: ['comp_mass', 'parasite_drag', 'vspaero_sweep'], mode_bound_vspaero: aeroA.digest.configuration.mode.name,
      console_reopen_equal: true, historical_code_recovered: true, draft_preserved: true, no_overwrite: true, elapsed_ms: aMs },
    sceneB: { original_geometries: before.geometry_count, appended_parent: wing.id, named_sets_preserved: true,
      existing_link_preserved: true, links_after_patch: edited.links.length, existing_stations_preserved: true,
      existing_driver_refused: true, membership_rebase_preserved_manual_edit: true,
      elapsed_ms: bMs },
  }
  if (process.env.WEBVSP_EVIDENCE_PATH) await writeFile(process.env.WEBVSP_EVIDENCE_PATH, JSON.stringify(evidence, null, 2) + '\n')
  console.log(JSON.stringify(evidence))
} catch (error) {
  if (page && !page.isClosed()) console.error(await page.locator('.wb-stream').textContent({ timeout: 500 }).catch(() => ''))
  throw error
} finally {
  await browser?.close()
  await server?.close()
  if (backend && backend.exitCode === null && backend.signalCode === null) {
    const exited = once(backend, 'exit')
    backend.kill('SIGTERM')
    await Promise.race([exited, delay(5000, null, { ref: false }).then(() => {
      if (backend.exitCode === null && backend.signalCode === null) backend.kill('SIGKILL')
    })])
  }
  provider.closeAllConnections()
  provider.close()
  await rm(home, { recursive: true, force: true })
}
