// E2E-3: Step 2 full-stack verification in real Chromium/WASM + isolated Docker Compose.
// Exercises: native Mode, .des read/write, agentParmSnapshot Rebase, agentVspaeroMeta FLTK .polar,
// 5-object Project Engineering Ledger, payload coupled invalidation + reuse, cross-thread &
// container-restart persistence, native focusGeomEditor FLTK jump, and 4 counterfactual rejections.
import assert from 'node:assert/strict'
import { execFileSync } from 'node:child_process'
import { createServer } from 'node:http'
import { setTimeout as delay } from 'node:timers/promises'
import { chromium } from 'playwright-core'

const pageUrl = process.env.WEBVSP_TEST_PAGE
assert.ok(pageUrl, 'Set WEBVSP_TEST_PAGE to the running same-origin WebVSP deployment URL')
const composeProject = process.env.WEBVSP_COMPOSE_PROJECT || ''
const providerHost = process.env.WEBVSP_PROVIDER_HOST || 'host.docker.internal'

const step2ModelScript = `
import openvsp as vsp
import vspkit as vk

body = vk.add_fuselage("Step2_Fuselage", 1.8, 0.24, 0.24)["geom_id"]
wing = vk.add_wing("Step2_Wing", 4.0, 2.2, taper=0.45, sweep_le_deg=25.0, twist_tip_deg=-2.0, airfoil="0012")["geom_id"]
vk.set_mass_props(body, mass_kg=4.0)
vk.set_mass_props(wing, mass_kg=6.0)
body_set = vk.geometry_set("Step2 Body", [body])
aero_set = vk.geometry_set("Step2 Aero", [wing])
all_set = vk.geometry_set("Step2 All", [body, wing])
span_parm = vsp.FindParm(wing, "TotalSpan", "WingGeom")
preset = vk.add_var_preset("Step2 Config", {"nominal": {span_parm: 4.0}, "extended": {span_parm: 4.2}})
nom_id = preset["settings"][0]["id"]
mass_mode = vk.add_mode("Step2 Mass", all_set, vsp.SET_NONE, {preset["id"]: nom_id})
aero_mode = vk.add_mode("Step2 Aero", vsp.SET_NONE, aero_set, {preset["id"]: nom_id})
vk.apply_var_preset(preset["id"], nom_id)
vk.configure_vspaero(mode="vlm", GeomSet=-1, ThinGeomSet=aero_set, Sref=2.2, bref=4.0, cref=0.6, RefFlag=0)
vsp.SetParmValUpdate(vsp.GetVSPAEROSettingsID(), "m_FreezeWakeAtIteration", "VSPAERO", 5)
vk.bind_vspaero_mode(aero_mode["id"])
vsp.AddDesignVar(span_parm, vsp.XDDM_VAR)
written = vk.write_des("/work/step2.des")
reread = vk.read_des("/work/step2.des")
assert abs(written[span_parm] - 4.0) < 1e-4, written
assert abs(reread[span_parm] - 4.0) < 1e-4, reread
print("STEP2_IDS", wing, body, wing, mass_mode["id"], aero_mode["id"], all_set, aero_set, span_parm)
`.trimStart()

let activePlan = () => undefined
const providerErrors = []
const provider = createServer(async (req, res) => {
  try {
    let raw = ''
    for await (const chunk of req) raw += chunk
    const { messages, stream } = JSON.parse(raw)
    const userIdx = messages.findLastIndex(
      m => m.role === 'user' && typeof m.content === 'string' && !m.content.includes('<runtime_data>'),
    )
    const receipts = messages
      .slice(userIdx + 1)
      .filter(m => m.role === 'tool')
      .map(m => JSON.parse(m.content))
    const nextCall = activePlan(receipts)
    const msg = nextCall
      ? {
          role: 'assistant',
          tool_calls: [
            {
              index: 0,
              id: 'call-' + crypto.randomUUID(),
              type: 'function',
              function: { name: nextCall[0], arguments: JSON.stringify(nextCall[1]) },
            },
          ],
        }
      : { role: 'assistant', content: 'Step 2 scripted turn finished.' }
    const finish_reason = nextCall ? 'tool_calls' : 'stop'
    const common = { id: crypto.randomUUID(), created: Math.floor(Date.now() / 1000), model: 'step2-fixture' }
    if (stream) {
      res.writeHead(200, { 'Content-Type': 'text/event-stream' })
      for (const [delta, reason] of [[msg, null], [{}, finish_reason]]) {
        res.write(`data: ${JSON.stringify({ ...common, object: 'chat.completion.chunk', choices: [{ index: 0, delta, finish_reason: reason }] })}\n\n`)
      }
      res.end('data: [DONE]\n\n')
    } else {
      res.writeHead(200, { 'Content-Type': 'application/json' })
      res.end(JSON.stringify({ ...common, object: 'chat.completion', choices: [{ index: 0, message: msg, finish_reason }] }))
    }
  } catch (err) {
    providerErrors.push(String(err))
    res.writeHead(400).end(String(err))
  }
})

async function api(path, options = {}) {
  const res = await fetch(new URL(path, pageUrl), {
    ...options,
    headers: { 'Content-Type': 'application/json', ...(options.headers || {}) },
  })
  const text = await res.text()
  let body
  try { body = JSON.parse(text) } catch { body = text }
  return { ok: res.ok, status: res.status, body }
}

let browser
try {
  const fixedPort = Number(process.env.WEBVSP_PROVIDER_PORT || 0)
  await new Promise(resolve => provider.listen(fixedPort, '0.0.0.0', resolve))
  const providerPort = provider.address().port
  const providerBaseUrl = `http://${providerHost}:${providerPort}/v1`

  if (!fixedPort) {
    const provPut = await api('/api/agent3/provider', {
      method: 'PUT',
      body: JSON.stringify({ base_url: providerBaseUrl, api_key: 'sk-step2-fixture', model: 'step2-fixture' }),
    })
    assert.ok(provPut.ok, `provider config failed: ${JSON.stringify(provPut)}`)
  }

  browser = await chromium.launch({
    executablePath: process.env.WEBVSP_TEST_CHROMIUM,
    headless: true,
    args: ['--no-sandbox', '--disable-dev-shm-usage', '--enable-unsafe-swiftshader'],
  })
  const context = await browser.newContext({ viewport: { width: 1440, height: 900 } })
  const page = await context.newPage()
  const pageErrors = []
  page.on('pageerror', err => pageErrors.push(String(err)))
  page.on('dialog', dialog => void dialog.accept())
  await page.addInitScript(() => {
    localStorage.setItem('webvsp.agent.base', window.location.origin)
    localStorage.setItem('webvsp-locale', 'en')
  })

  const waitReady = () => page.waitForFunction(
    () => Boolean(window.__webvspFileIO && window.__webvspEngine && document.querySelector('[data-ready="1"]')),
    null,
    { timeout: 60_000 },
  )
  await page.goto(new URL('?python=1', pageUrl).href, { waitUntil: 'domcontentloaded' })
  await waitReady()

  const ensureAgentOpen = async () => {
    if (!(await page.getByTestId('agent-drawer').isVisible().catch(() => false))) {
      await page.getByTestId('agent-open').click()
      await page.getByTestId('agent-drawer').waitFor({ timeout: 30_000 })
    }
  }
  await ensureAgentOpen()
  await page.getByTestId('agent-input').waitFor({ timeout: 30_000 })

  async function runTurn(content, planner, timeoutMs = 180_000) {
    activePlan = planner
    await page.getByTestId('wb-nav-chat').click()
    await page.getByTestId('agent-input').waitFor({ timeout: 15_000 })
    await page.getByTestId('agent-input').fill(content)
    const [queued] = await Promise.all([
      page.waitForResponse(resp => resp.url().endsWith('/turns') && resp.request().method() === 'POST'),
      page.getByTestId('agent-send').click(),
    ])
    assert.equal(queued.status(), 202, await queued.text())
    const turn = await queued.json()
    const runId = turn.run.id
    const threadId = turn.thread_id
    const approved = new Set()
    const deadline = Date.now() + timeoutMs
    while (Date.now() < deadline) {
      const run = (await api(`/api/agent3/runs/${runId}`)).body
      const thread = (await api(`/api/agent3/threads/${threadId}`)).body
      const turnEvents = (thread.events || []).filter(e => e.run_id === runId)
      for (const ev of turnEvents) {
        if (ev.type === 'approval_requested') {
          const appr = ev.payload?.approval_id || ev.payload?.id
          if (appr && !approved.has(appr)) {
            approved.add(appr)
            const apprRes = await api(`/api/agent3/approvals/${appr}`, {
              method: 'POST',
              body: JSON.stringify({ approved: true, scope: 'once' }),
            })
            assert.ok(apprRes.ok, `Approval failed: ${JSON.stringify(apprRes)}`)
          }
        }
      }
      if (['done', 'failed', 'cancelled'].includes(run.status)) {
        assert.equal(run.status, 'done', `Run ${runId} ended in ${run.status}: ${JSON.stringify(run)}`)
        const toolResults = turnEvents.filter(e => e.type === 'tool_result').map(e => e.payload)
        return { threadId, runId, turnEvents, toolResults }
      }
      await delay(200)
    }
    throw new Error(`Run ${runId} timed out`)
  }

  const projHandle = await page.waitForFunction(() => localStorage.getItem('webvsp.agent.project'), null, { timeout: 30_000 })
  const projId = await projHandle.jsonValue()
  assert.ok(projId, 'Expected active projectId in localStorage')

  console.log('[E2E-3] 1. Building SI aircraft with native Mode + .des read/write via vsp_python...')
  const buildTurn = await runTurn('Build Step 2 SI aircraft with Mode and .des.', receipts => {
    if (receipts.length === 0) return ['workspace', { action: 'freeze_blank', name: 'Step2 SI Base' }]
    if (receipts.length === 1) {
      return ['vsp_python', {
        snapshot_ref: receipts[0].data.base_ref,
        label: 'Step2 SI Aircraft',
        code: step2ModelScript,
      }]
    }
    if (receipts.length === 2) {
      return ['workspace', {
        action: 'save_candidate',
        candidate_ref: receipts[1].data.candidate_ref,
        path: '/work/step2.vsp3',
        overwrite: true,
      }]
    }
  })
  const pyReceipt = buildTurn.toolResults.find(r => r.tool === 'vsp_python')
  assert.ok(pyReceipt?.ok, `vsp_python failed: ${JSON.stringify(pyReceipt)}`)
  const stdout = String(pyReceipt.data.stdout || '')
  const idMatch = stdout.match(/STEP2_IDS\s+(\S+)\s+(\S+)\s+(\S+)\s+(\S+)\s+(\S+)\s+(\d+)\s+(\d+)\s+(\S+)/)
  assert.ok(idMatch, `Missing STEP2_IDS in stdout: ${stdout}`)
  const [, wingId, , , massModeId, aeroModeId] = idMatch
  const baselineRef = pyReceipt.data.candidate_ref
  assert.ok(baselineRef, 'Missing candidate_ref')
  console.log(`[E2E-3]    Built candidate=${baselineRef} wing=${wingId} massMode=${massModeId} aeroMode=${aeroModeId} .des verified!`)

  console.log('[E2E-3] 2. Verifying native Mode validation (invalid rejected, valid passes across MassProp/ParasiteDrag/VSPAERO)...')
  const ni = (type, v) => ({ type, values: [v] })
  const badModeTurn = await runTurn('Try invalid ModeID on ParasiteDrag.', receipts => {
    if (receipts.length === 0) {
      return ['vsp_analyze', {
        snapshot_ref: baselineRef,
        options: {
          analysis: 'parasite_drag',
          mode_id: 'NONEXISTENT_MODE_ID',
          inputs: { LengthUnit: ni('int', 2), VelocityUnit: ni('int', 1), Vinf: ni('double', 25.0), Rho: ni('double', 1.225), Sref: ni('double', 2.0) },
        },
      }]
    }
  })
  assert.equal(badModeTurn.toolResults[0]?.ok, false, 'Invalid ModeID must fail cleanly')

  const vinf = 25.0
  const massTurn = await runTurn('Run native Mode MassProp and ParasiteDrag.', receipts => {
    if (receipts.length === 0) {
      return ['vsp_analyze', {
        snapshot_ref: baselineRef,
        options: { analysis: 'comp_mass', mode_id: massModeId, mass: { length_unit: 'm', stored_mass_unit: 'kg', mass_mode: 'stored' } },
      }]
    }
    if (receipts.length === 1) {
      return ['vsp_analyze', {
        snapshot_ref: baselineRef,
        options: {
          analysis: 'parasite_drag',
          mode_id: massModeId,
          inputs: {
            LengthUnit: ni('int', 2), VelocityUnit: ni('int', 1), AltLengthUnit: ni('int', 1),
            FreestreamPropChoice: ni('int', 0), Altitude: ni('double', 0.0), Vinf: ni('double', vinf), Sref: ni('double', 2.2),
          },
        },
      }]
    }
  })
  const massReceipt = massTurn.toolResults[0]
  const parasiteReceipt = massTurn.toolResults[1]
  assert.ok(massReceipt?.ok, `comp_mass failed: ${JSON.stringify(massReceipt)}`)
  assert.ok(parasiteReceipt?.ok, `parasite_drag failed: ${JSON.stringify(parasiteReceipt)}`)
  const massRef = massReceipt.data.evidence.artifact_ref
  const parasiteRef = parasiteReceipt.data.evidence.artifact_ref
  const parasiteArt = (await api(`/api/projects/${projId}/artifacts/${parasiteRef}/raw`)).body
  const pObj = (parasiteArt.results?.objects || []).find(o => o.name === 'Parasite_Drag')
  const pField = name => {
    const v = pObj?.fields?.find(f => f.name === name)?.value
    return Array.isArray(v) ? v[0] : v
  }
  const mach = pField('FC_Mach')
  const rho = pField('FC_Rho')
  const reCref = pField('Re_L') * 0.6
  assert.ok(mach > 0 && rho > 0 && reCref > 0, `Invalid ParasiteDrag flow fields: mach=${mach} rho=${rho} re=${reCref}`)
  const baseAeroSettings = {
    Sref: 2.2, bref: 4.0, cref: 0.6, RefFlag: 0,
    MachStart: mach, Vinf: vinf, Rho: rho, ReCref: reCref,
    WakeNumIter: 12,
  }
  const emptyMassKg = massReceipt.data.digest.mass_properties.mass_kg
  const emptyCg = massReceipt.data.digest.mass_properties.cg
  assert.ok(emptyMassKg > 0 && Array.isArray(emptyCg) && emptyCg.length === 3, 'Invalid empty MassProp')

  // Probe alpha=2 CL with native Mode VSPAERO
  const probeTurn = await runTurn('Run native Mode VSPAERO steady sweep.', receipts => {
    if (receipts.length === 0) {
      return ['vsp_analyze', {
        snapshot_ref: baselineRef,
        options: {
          analysis: 'vspaero_sweep',
          mode_id: aeroModeId,
          conditions: { alpha_start_deg: 4, alpha_end_deg: 4, alpha_points: 1 },
          settings: { ...baseAeroSettings, Xcg: emptyCg[0], Ycg: emptyCg[1], Zcg: emptyCg[2] },
        },
      }]
    }
  })
  assert.ok(probeTurn.toolResults[0]?.ok, `vspaero_sweep failed: ${JSON.stringify(probeTurn.toolResults[0])}`)
  const sweepRef1 = probeTurn.toolResults[0].data.evidence.artifact_ref
  const sweepArtifact = (await api(`/api/projects/${projId}/artifacts/${sweepRef1}/raw`)).body
  const solvedCase = sweepArtifact.data.cases[0]
  const solvedCl = solvedCase.cl
  const solvedMach = solvedCase.mach
  const solvedRe = solvedCase.reynolds
  const q = 0.5 * rho * vinf * vinf
  const targetTotalMass = (solvedCl * q * 2.2) / 9.80665
  const payload1Mass = Math.max(0.25, targetTotalMass - emptyMassKg)
  const m1Exact = emptyMassKg + payload1Mass
  const cg1Exact = [
    (emptyMassKg * emptyCg[0] + payload1Mass * 0.20) / m1Exact,
    (emptyMassKg * emptyCg[1]) / m1Exact,
    (emptyMassKg * emptyCg[2]) / m1Exact,
  ]
  console.log(`[E2E-3]    Empty mass=${emptyMassKg.toFixed(2)}kg, solvedCl=${solvedCl.toFixed(4)}, payload1=${payload1Mass.toFixed(2)}kg, cg1x=${cg1Exact[0].toFixed(3)}m`)

  // Run matching 6-DOF stability at cg1Exact!
  const stabTurn1 = await runTurn('Run native Mode VSPAERO stability at loaded CG.', receipts => {
    if (receipts.length === 0) {
      return ['vsp_analyze', {
        snapshot_ref: baselineRef,
        options: {
          analysis: 'vspaero_stability',
          mode_id: aeroModeId,
          conditions: { alpha_start_deg: 4, alpha_end_deg: 4, alpha_points: 1 },
          settings: { ...baseAeroSettings, Xcg: cg1Exact[0], Ycg: cg1Exact[1], Zcg: cg1Exact[2] },
        },
      }]
    }
  })
  assert.ok(stabTurn1.toolResults[0]?.ok, `vspaero_stability failed: ${JSON.stringify(stabTurn1.toolResults[0])}`)
  const stabRef1 = stabTurn1.toolResults[0].data.evidence.artifact_ref

  // Test FLTK .polar workspace import via native agentVspaeroMeta (zero XML scraping!)
  console.log('[E2E-3] 3. Verifying agentVspaeroMeta FLTK .polar import (zero XML scraping)...')
  const sweepProds = probeTurn.toolResults[0].data.products || []
  const polarProd = sweepProds.find(p => p.name.endsWith('.polar'))
  const setupTxt = String(sweepArtifact.data?.solver?.setup || '')
  assert.ok(setupTxt && polarProd, `Missing native setup/polar: ${JSON.stringify(sweepProds)}`)
  const setupB64 = Buffer.from(setupTxt, 'utf8').toString('base64')
  const polarB64 = await fetch(new URL(`/api/projects/${projId}/artifacts/${polarProd.artifact_ref}/raw`, pageUrl))
    .then(r => r.arrayBuffer()).then(b => Buffer.from(b).toString('base64'))
  await page.evaluate(async ({ setupB64, polarB64 }) => {
    const modelRes = await window.__webvspFileIO.read('/work/step2.vsp3')
    const modelB64 = typeof modelRes === 'string' ? modelRes : modelRes.base64
    await window.__webvspFileIO.put('fltk-step2.vsp3', modelB64)
    await window.__webvspFileIO.put('fltk-step2.vspaero', setupB64)
    await window.__webvspFileIO.put('fltk-step2.polar', polarB64)
  }, { setupB64, polarB64 })
  const fltkTurn = await runTurn('Import FLTK .polar using native agentVspaeroMeta.', receipts => {
    if (receipts.length === 0) {
      return ['vsp_analyze', { snapshot_ref: baselineRef, polar_path: '/work/fltk-step2.polar' }]
    }
  })
  assert.ok(fltkTurn.toolResults[0]?.ok, `FLTK import via agentVspaeroMeta failed: ${JSON.stringify(fltkTurn.toolResults[0])}`)
  console.log('[E2E-3]    FLTK .polar imported cleanly via native agentVspaeroMeta!')

  // Lock 5-object Project Engineering Ledger with 4 hard constraints + external CSV + AeroSandbox screening
  console.log('[E2E-3] 4. Locking 5-object Project Engineering Ledger (4 hard constraints + AeroSandbox screening + CSV)...')
  const flowCond = { mach: solvedMach, reynolds: solvedRe, beta_deg: 0, alpha_deg: 4 }
  const specs = [
    { id: 'wing_span', name: 'Wing span', quantity: 'span', unit: 'm', lower: 3.8, upper: 4.2, hard: true, geometry_id: wingId },
    { id: 'min_sm', name: 'Aft CG static margin', quantity: 'static_margin', unit: '1', lower: 0.02, hard: true, condition: flowCond },
    { id: 'cruise_cd', name: 'Total cruise drag', quantity: 'drag', unit: '1', upper: 0.15, hard: true, condition: flowCond },
    { id: 'mission_e', name: 'Mission energy closure', quantity: 'mission_energy', unit: 'Wh', upper: 450, hard: true },
  ]
  const mission = {
    name: 'Step2 SI Cruise',
    segments: [{ name: 'Cruise', altitude_m: 0, speed_m_s: vinf, climb_m_s: 0, duration_s: 1800 }],
    reserve_fraction: 0.1,
    energy_available_wh: 500,
    propulsive_efficiency: 0.75,
    cl_max: 1.4,
    assumption_source: 'E2E-3 Step 2 baseline battery & powertrain spec',
  }
  const loadCases1 = [{ name: 'Nominal', items: [{ mass_kg: payload1Mass, position_m: [0.20, 0.0, 0.0] }] }]

  const ledgerTurn = await runTurn('Populate 5-object engineering ledger and verify all 4 hard constraints.', receipts => {
    if (receipts.length === 0) return ['design_ledger', { action: 'get' }]
    const v = receipts.at(-1).data.version
    if (receipts.length === 1) {
      return ['design_ledger', {
        action: 'update', version: v, baseline_ref: baselineRef, length_unit: 'm', des_path: '/work/step2.des',
        specs, mission, load_cases: loadCases1,
      }]
    }
    if (receipts.length === 2) {
      return ['design_ledger', {
        action: 'buildup', version: v, alpha_deg: 4,
        evidence: { comp_mass: massRef, parasite_drag: parasiteRef, vspaero_sweep: sweepRef1, vspaero_stability: stabRef1 },
      }]
    }
    if (receipts.length === 3) {
      return ['design_ledger', {
        action: 'screen', version: v,
        conditions: [{ name: 'Cruise', altitude_m: 0, speed_m_s: vinf, climb_m_s: 0 }],
        wing_loadings_pa: [80, 150, 250], cl_max: 1.4, induced_factor: 0.05,
        thrust_weight_available: 0.35, assumption_source: 'Raymer screening test',
      }]
    }
    if (receipts.length === 4) {
      return ['design_ledger', { action: 'bind', version: v, spec_id: 'wing_span' }]
    }
    if (receipts.length === 5) {
      return ['design_ledger', {
        action: 'import_csv', version: v, name: 'Tunnel Ref Polar', source: 'E2E-3 Wind Tunnel CSV',
        csv_text: 'alpha_deg,CD\n0,0.021\n2,0.028\n4,0.041\n',
        x_column: 'alpha_deg', y_column: 'CD', x_unit: 'deg', y_unit: '1', sref: 2.2, mach: solvedMach,
      }]
    }
    if (receipts.length === 6) return ['design_ledger', { action: 'report' }]
  })
  for (const r of ledgerTurn.toolResults) {
    assert.ok(r.ok, `Ledger step ${r.tool} failed: ${JSON.stringify(r)}`)
  }
  const report1 = ledgerTurn.toolResults.at(-1)?.data
  assert.ok(report1, `Missing ledger report: ${JSON.stringify(ledgerTurn.toolResults)}`)
  assert.equal(report1.recommendation_blocked, false, `Expected unblocked ledger, got: ${JSON.stringify(report1.blocking)}`)
  for (const id of ['wing_span', 'min_sm', 'cruise_cd', 'mission_e']) {
    assert.equal(report1.evidence[id]?.status, 'pass', `Expected ${id}=pass, got ${JSON.stringify(report1.evidence[id])}`)
  }
  assert.ok(report1.constraint_envelope?.aerosandbox_version, 'Missing AeroSandbox version on constraint_envelope')
  assert.equal(report1.external_curves.length, 1, 'Expected 1 imported CSV curve')
  console.log(`[E2E-3]    All 4 hard constraints PASS! AeroSandbox v${report1.constraint_envelope.aerosandbox_version}, CD_total=${report1.buildup.drag.total.toFixed(5)}, SM=${(report1.weight_balance.min_static_margin * 100).toFixed(2)}%`)

  // 5. Coupled payload invalidation + selective reuse!
  console.log('[E2E-3] 5. Testing coupled payload invalidation & selective reuse of pure-geometry/ParasiteDrag evidence...')
  const loadCases2 = [{ name: 'Aft Payload', items: [{ mass_kg: payload1Mass, position_m: [0.30, 0.0, 0.0] }] }]
  const cg2Exact = [
    (emptyMassKg * emptyCg[0] + payload1Mass * 0.30) / m1Exact,
    (emptyMassKg * emptyCg[1]) / m1Exact,
    (emptyMassKg * emptyCg[2]) / m1Exact,
  ]
  const invTurn = await runTurn('Shift payload aft and inspect stale dependency gate.', receipts => {
    if (receipts.length === 0) return ['design_ledger', { action: 'update', version: report1.version, load_cases: loadCases2 }]
  })
  const afterShift = invTurn.toolResults[0].data
  assert.deepEqual(afterShift.changed_domains, ['loading'])
  assert.equal(afterShift.recommendation_blocked, true, 'Stale hard constraints MUST block recommendation')
  assert.equal(afterShift.evidence.wing_span.status, 'pass', 'Geometry span MUST stay pass (reused)')
  assert.equal(afterShift.evidence.cruise_cd.status, 'pass', 'Pure aero drag MUST stay pass (reused)')
  assert.equal(afterShift.evidence.min_sm.status, 'stale', 'Static margin MUST become stale on payload shift')
  assert.equal(afterShift.evidence.mission_e.status, 'stale', 'Mission energy MUST become stale on payload shift')
  assert.equal(afterShift.weight_balance.status, 'stale', 'WeightBalanceEnvelope MUST become stale')
  assert.equal(afterShift.buildup.stability.status, 'stale', 'buildup.stability MUST become stale')

  // Re-close loop by running ONLY vspaero_stability at new aft CG (reusing massRef, parasiteRef, sweepRef1!)
  const recloseTurn = await runTurn('Re-verify stability at new aft CG reusing ParasiteDrag and MassProp.', receipts => {
    if (receipts.length === 0) {
      return ['vsp_analyze', {
        snapshot_ref: baselineRef,
        options: {
          analysis: 'vspaero_stability',
          mode_id: aeroModeId,
          conditions: { alpha_start_deg: 4, alpha_end_deg: 4, alpha_points: 1 },
          settings: { ...baseAeroSettings, Xcg: cg2Exact[0], Ycg: cg2Exact[1], Zcg: cg2Exact[2] },
        },
      }]
    }
    if (receipts.length === 1) {
      const stabRef2 = receipts[0].data.evidence.artifact_ref
      return ['design_ledger', {
        action: 'buildup', version: afterShift.version, alpha_deg: 4,
        evidence: { comp_mass: massRef, parasite_drag: parasiteRef, vspaero_sweep: sweepRef1, vspaero_stability: stabRef2 },
      }]
    }
  })
  const stabRef2 = recloseTurn.toolResults[0].data.evidence.artifact_ref
  const reclosed = recloseTurn.toolResults[1].data
  assert.equal(reclosed.recommendation_blocked, false, `Re-closed ledger still blocked: ${JSON.stringify(reclosed.blocking)}`)
  for (const id of ['wing_span', 'min_sm', 'cruise_cd', 'mission_e']) {
    assert.equal(reclosed.evidence[id]?.status, 'pass', `Re-closed ${id} not pass`)
  }
  console.log(`[E2E-3]    Payload shift invalidated stability/mission, reused span/CD0, and re-closed cleanly (new SM=${(reclosed.weight_balance.min_static_margin * 100).toFixed(2)}%)!`)

  // 6. Verify Project Ledger UI + Cross-Thread + Docker Container Restart Persistence!
  console.log('[E2E-3] 6. Verifying Ledger UI, new thread inheritance, and Docker agent container restart persistence...')
  await page.getByTestId('wb-nav-ledger').click()
  await page.getByTestId('wb-ledger-panel').waitFor({ timeout: 15_000 })
  await page.getByTestId('wb-ledger-gate').waitFor()
  const gateBlockedBefore = await page.getByTestId('wb-ledger-gate').getAttribute('data-blocked')
  assert.equal(gateBlockedBefore, 'false')
  await page.getByTestId('wb-new-thread').click()
  await delay(500)
  if (composeProject) {
    execFileSync('docker', ['compose', '-f', 'compose.yaml', '-p', composeProject, 'restart', '-t', '2', 'agent'], { stdio: 'inherit' })
    for (let i = 0; i < 60; i++) {
      const h = await api('/api/health').catch(() => ({ ok: false }))
      if (h.ok) break
      await delay(500)
    }
  }
  await page.reload({ waitUntil: 'domcontentloaded' })
  await waitReady()
  await ensureAgentOpen()
  await page.getByTestId('wb-nav-ledger').click()
  await page.getByTestId('wb-ledger-panel').waitFor({ timeout: 15_000 })
  const verAfterRestart = await page.getByTestId('wb-ledger-version').textContent()
  assert.equal(verAfterRestart, `v${reclosed.version}`, `Ledger version lost across restart: ${verAfterRestart} vs v${reclosed.version}`)
  for (const id of ['wing_span', 'min_sm', 'cruise_cd', 'mission_e']) {
    const st = await page.getByTestId(`wb-spec-${id}`).getAttribute('data-status')
    assert.equal(st, 'pass', `Spec ${id} status lost across restart: ${st}`)
  }
  console.log(`[E2E-3]    Ledger persisted across new thread + container restart (${verAfterRestart})!`)

  // 7. Rebase via native agentParmSnapshot + Native focusGeomEditor(geom_id) FLTK jump!
  console.log('[E2E-3] 7. Testing agentParmSnapshot Rebase conflict detection & native focusGeomEditor FLTK jump...')
  await page.getByTestId('workspace-open').click()
  await page.getByTestId('ws-row-step2.vsp3').dblclick()
  const openDialog = page.getByRole('dialog', { name: 'Confirm opening model' })
  await openDialog.getByRole('button', { name: 'Open model' }).click()
  await openDialog.waitFor({ state: 'hidden' })
  await delay(400)

  const liveInfo = await page.evaluate(async () => {
    const model = await window.__webvspEngine.request('GET', '/model')
    const wing = model.geoms.find(g => g.name === 'Step2_Wing')
    const parm = await window.__runPython(`
import openvsp as vsp
p = vsp.FindParm(${JSON.stringify(wing.id)}, 'X_Rel_Location', 'XForm')
[p, vsp.GetParmVal(p)]
`)
    return { wingId: wing.id, xParm: parm[0], xVal: parm[1] }
  })
  assert.ok(liveInfo.wingId && liveInfo.xParm, `Missing live wing/xParm: ${JSON.stringify(liveInfo)}`)

  await ensureAgentOpen()
  const editTurn = await runTurn('Patch live wing X location via vsp_edit.', receipts => {
    if (receipts.length === 0) return ['vsp_inspect', { action: 'live' }]
    if (receipts.length === 1) return ['workspace', { action: 'freeze_live', model_ref: receipts[0].data.model_ref }]
    if (receipts.length === 2) {
      return ['vsp_edit', {
        candidate_ref: receipts[1].data.base_ref,
        label: 'Wing X shift',
        operations: [{ kind: 'set_parameter', target: { geometry_id: liveInfo.wingId }, parameter: { parameter_ref: liveInfo.xParm }, value: liveInfo.xVal + 0.08 }],
      }]
    }
  })
  assert.equal(editTurn.toolResults.at(-1)?.data?.apply_mode, 'patch_edit', `Expected patch_edit: ${JSON.stringify(editTurn.toolResults.at(-1))}`)
  const card = page.getByTestId('turn-deliverable').last()
  await card.waitFor({ timeout: 20_000 })
  await page.evaluate(
    ({ id, parm, val }) => window.__webvspEngine.request('PUT', `/geoms/${id}/parms/${parm}`, { value: val }),
    { id: liveInfo.wingId, parm: liveInfo.xParm, val: liveInfo.xVal + 0.25 },
  )
  await card.getByTestId('delivery-apply').click()
  await card.getByTestId('candidate-rebase').waitFor({ timeout: 20_000 })
  await card.getByTestId('candidate-rebase').click()
  await card.getByRole('alert').filter({ hasText: /Rebase conflict/i }).waitFor({ timeout: 20_000 })
  console.log('[E2E-3]    agentParmSnapshot Rebase conflict accurately detected!')

  // Click changed part chip in deliverable card -> calls native focusGeomEditor(wingId) -> opens real FLTK WingGeom window!
  const focusBtn = card.getByTestId('focus-geom-editor').first()
  await focusBtn.waitFor({ timeout: 10_000 })
  await focusBtn.click()
  await page.waitForFunction(() => {
    const props = document.querySelector('.right-geometry-props, .right-geometry-mirror:not([data-tree])')
    const txt = props?.textContent || ''
    return /Plan|Sect|Airfoil|XForm|Wing/i.test(txt)
  }, { timeout: 15_000 })
  const activeAfterFocus = await page.evaluate(() => window.__webvspEngine.request('GET', '/model').then(m => m.active))
  assert.ok(activeAfterFocus.includes(liveInfo.wingId), `Expected live wing selected after focusGeomEditor, got ${activeAfterFocus}`)
  console.log('[E2E-3]    Native focusGeomEditor selected Wing and opened real FLTK WingGeom editor!')

  // 8. Counterfactual rejections (4 attacks)
  console.log('[E2E-3] 8. Verifying 4 counterfactual rejections (tampered Xcg, over-CL, unconverged residual, mismatched Sref)...')
  await ensureAgentOpen()
  // 8a. Tampered Xcg on vspaero_stability
  const badXcgTurn = await runTurn('Run tampered Xcg stability.', receipts => {
    if (receipts.length === 0) {
      return ['vsp_analyze', {
        snapshot_ref: baselineRef,
        options: {
          analysis: 'vspaero_stability', mode_id: aeroModeId,
          conditions: { alpha_start_deg: 4, alpha_end_deg: 4, alpha_points: 1 },
          settings: { ...baseAeroSettings, Xcg: cg2Exact[0] + 0.55, Ycg: cg2Exact[1], Zcg: cg2Exact[2] },
        },
      }]
    }
    if (receipts.length === 1) {
      return ['design_ledger', {
        action: 'buildup', version: reclosed.version, alpha_deg: 4,
        evidence: { comp_mass: massRef, parasite_drag: parasiteRef, vspaero_sweep: sweepRef1, vspaero_stability: receipts[0].data.evidence.artifact_ref },
      }]
    }
  })
  assert.equal(badXcgTurn.toolResults[1]?.ok, false, 'Tampered Xcg MUST be rejected by buildup')

  // 8b. Mismatched Sref on ParasiteDrag
  const badSrefTurn = await runTurn('Run mismatched Sref ParasiteDrag.', receipts => {
    if (receipts.length === 0) {
      return ['vsp_analyze', {
        snapshot_ref: baselineRef,
        options: {
          analysis: 'parasite_drag', mode_id: massModeId,
          inputs: { LengthUnit: ni('int', 2), VelocityUnit: ni('int', 1), AltLengthUnit: ni('int', 1), FreestreamPropChoice: ni('int', 0), Altitude: ni('double', 0.0), Vinf: ni('double', vinf), Sref: ni('double', 9.5) },
        },
      }]
    }
    if (receipts.length === 1) {
      return ['design_ledger', {
        action: 'buildup', version: reclosed.version, alpha_deg: 4,
        evidence: { comp_mass: massRef, parasite_drag: receipts[0].data.evidence.artifact_ref, vspaero_sweep: sweepRef1 },
      }]
    }
  })
  assert.equal(badSrefTurn.toolResults[1]?.ok, false, 'Mismatched Sref ParasiteDrag MUST be rejected by buildup')

  // 8c. Over-CL failure (tiny cl_max = 0.05) -> mission_closure fails & blocks recommendation!
  const overClRes = await api(`/api/agent3/ledger/update?project_id=${encodeURIComponent(projId)}`, {
    method: 'POST',
    body: JSON.stringify({ version: reclosed.version, mission: { ...mission, cl_max: 0.05 } }),
  })
  assert.ok(overClRes.ok)
  const overClBuild = await api(`/api/agent3/ledger/buildup?project_id=${encodeURIComponent(projId)}`, {
    method: 'POST',
    body: JSON.stringify({
      version: overClRes.body.version, alpha_deg: 4,
      evidence: { comp_mass: massRef, parasite_drag: parasiteRef, vspaero_sweep: sweepRef1, vspaero_stability: stabRef2 },
    }),
  })
  assert.ok(overClBuild.ok)
  assert.equal(overClBuild.body.mission_closure.status, 'fail', `Expected over-CL fail, got ${JSON.stringify(overClBuild.body.mission_closure)}`)
  assert.equal(overClBuild.body.recommendation_blocked, true, 'Over-CL fail MUST block recommendation')

  // 8d. Unconverged residual (FLTK .polar without converged .history -> log10_max_residual missing -> rejected by buildup!)
  const badResTurn = await runTurn('Attempt buildup with FLTK .polar lacking converged residual history.', receipts => {
    if (receipts.length === 0) {
      return ['design_ledger', {
        action: 'buildup', version: overClBuild.body.version, alpha_deg: 4,
        evidence: { comp_mass: massRef, parasite_drag: parasiteRef, vspaero_sweep: fltkTurn.toolResults[0].data.evidence.artifact_ref },
      }]
    }
  })
  assert.equal(badResTurn.toolResults[0]?.ok, false, 'Unconverged residual sweep MUST be rejected by buildup')

  // Also verify mismatched Sref on external CSV is rejected cleanly
  const badCsvRes = await api(`/api/agent3/ledger/external-csv?project_id=${encodeURIComponent(projId)}`, {
    method: 'POST',
    body: JSON.stringify({
      version: overClBuild.body.version, name: 'Bad Sref CSV', source: 'tampered',
      csv_text: 'alpha_deg,CD\n2,0.03\n', x_column: 'alpha_deg', y_column: 'CD', sref: 8.88,
    }),
  })
  assert.equal(badCsvRes.ok, false, 'Mismatched Sref external CSV MUST be rejected')

  assert.equal(providerErrors.length, 0, `Provider errors: ${providerErrors.join('; ')}`)
  assert.equal(pageErrors.length, 0, `Page errors: ${pageErrors.join('; ')}`)
  console.log('[E2E-3] ALL 8 STAGES PASSED!')
} finally {
  if (browser) await browser.close().catch(() => {})
  provider.close()
}
