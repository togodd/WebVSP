#!/usr/bin/env node
/**
 * E2E-4 full-stack Step 3 verification (real Chromium/WASM + Docker Compose --profile native-worker):
 *  1) Dual-executor parity & speedup: same frozen .vsp3 on BrowserWasmExecutor (-msimd128) vs NativeOpenVspExecutor (OpenMP)
 *  2) Mid-solve browser disconnect survival: close tab mid-solve -> Sidecar completes & persists -> reopen ledger & ADB
 *  3) AeroSandbox AD sensitivity + 2D Pareto -> 2 differentiated OpenVSP 3D candidates -> design_ledger reconciliation
 *  4) LedgerPanel pure-SVG decision views (T/W-W/S, CG-Xnp, Pareto + Multi-Candidate Table) & 3D/FLTK/ADB联动
 *  5) Sidecar-off graceful fallback to BrowserWasmExecutor + offline traditional modeling check
 */
import assert from 'node:assert/strict'
import { execFileSync } from 'node:child_process'
import http from 'node:http'
import { setTimeout as delay } from 'node:timers/promises'
import { chromium } from 'playwright-core'

const pageUrl = process.env.WEBVSP_TEST_PAGE
const nativeWorkerHostUrl = process.env.WEBVSP_NATIVE_HOST_URL || 'http://127.0.0.1:18099'
const composeProject = process.env.WEBVSP_COMPOSE_PROJECT || 'webvsp-step3'
const mockPort = Number(process.env.WEBVSP_MOCK_PORT || 18097)
assert.ok(pageUrl, 'Set WEBVSP_TEST_PAGE to the running WebVSP URL')

// Programmable mock OpenAI tool-call server for deterministic E2E-4 orchestration
let turnQueue = []
let activeIdx = 0
let lastToolResults = []

function parseToolResults(messages) {
  const out = []
  for (const m of messages || []) {
    if (m.role !== 'tool') continue
    try {
      const parsed = JSON.parse(typeof m.content === 'string' ? m.content : JSON.stringify(m.content))
      out.push(parsed)
    } catch {
      out.push({ raw: m.content })
    }
  }
  return out
}

const mockServer = http.createServer((req, res) => {
  if (req.method === 'GET' && req.url === '/v1/models') {
    res.setHeader('Content-Type', 'application/json')
    return res.end(JSON.stringify({ object: 'list', data: [{ id: 'mock-step3', object: 'model' }] }))
  }
  if (req.method === 'POST' && req.url === '/v1/chat/completions') {
    let body = ''
    req.on('data', c => { body += c })
    req.on('end', () => {
      const parsed = JSON.parse(body)
      lastToolResults = parseToolResults(parsed.messages)
      const step = turnQueue[activeIdx++]
      let message
      if (!step) {
        message = { role: 'assistant', content: 'Step 3 scripted turn complete.' }
      } else if (typeof step === 'function') {
        const dyn = step(lastToolResults)
        message = dyn.tool
          ? { role: 'assistant', content: null, tool_calls: [{ id: `call_${activeIdx}`, type: 'function', function: { name: dyn.tool, arguments: JSON.stringify(dyn.args) } }] }
          : { role: 'assistant', content: dyn.text || 'Done.' }
      } else if (step.tool) {
        message = { role: 'assistant', content: null, tool_calls: [{ id: `call_${activeIdx}`, type: 'function', function: { name: step.tool, arguments: JSON.stringify(step.args) } }] }
      } else {
        message = { role: 'assistant', content: step.text || 'Done.' }
      }
      if (parsed.stream) {
        res.setHeader('Content-Type', 'text/event-stream')
        const id = `chatcmpl-${activeIdx}`
        const created = Math.floor(Date.now() / 1000)
        const emit = obj => res.write(`data: ${JSON.stringify(obj)}\n\n`)
        if (message.tool_calls) {
          const tc = message.tool_calls[0]
          emit({
            id, object: 'chat.completion.chunk', created, model: 'mock-step3',
            choices: [{ index: 0, delta: { role: 'assistant', tool_calls: [{ index: 0, id: tc.id, type: 'function', function: { name: tc.function.name, arguments: tc.function.arguments } }] }, finish_reason: null }],
          })
          emit({ id, object: 'chat.completion.chunk', created, model: 'mock-step3', choices: [{ index: 0, delta: {}, finish_reason: 'tool_calls' }] })
        } else {
          emit({ id, object: 'chat.completion.chunk', created, model: 'mock-step3', choices: [{ index: 0, delta: { role: 'assistant', content: message.content }, finish_reason: null }] })
          emit({ id, object: 'chat.completion.chunk', created, model: 'mock-step3', choices: [{ index: 0, delta: {}, finish_reason: 'stop' }] })
        }
        res.write('data: [DONE]\n\n')
        return res.end()
      }
      res.setHeader('Content-Type', 'application/json')
      res.end(JSON.stringify({
        id: `chatcmpl-${activeIdx}`,
        object: 'chat.completion',
        created: Math.floor(Date.now() / 1000),
        model: 'mock-step3',
        choices: [{ index: 0, message, finish_reason: message.tool_calls ? 'tool_calls' : 'stop' }],
        usage: { prompt_tokens: 100, completion_tokens: 40, total_tokens: 140 },
      }))
    })
    return
  }
  res.statusCode = 404
  res.end('not found')
})

await new Promise(r => mockServer.listen(mockPort, '0.0.0.0', r))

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

const browser = await chromium.launch({
  executablePath: process.env.WEBVSP_TEST_CHROMIUM,
  headless: true,
  args: ['--no-sandbox', '--disable-dev-shm-usage', '--enable-unsafe-swiftshader'],
})

try {
  // Verify native sidecar health directly first
  const health = await (await fetch(`${nativeWorkerHostUrl}/healthz`)).json()
  assert.equal(health.ok, true, 'Native worker healthz failed')
  assert.ok(health.openmp_threads >= 2, `Expected OpenMP threads >= 2, got ${health.openmp_threads}`)
  console.log(`[E2E-4] Native sidecar healthy: OpenVSP ${health.version}, OpenMP threads=${health.openmp_threads}`)

  const context = await browser.newContext({ viewport: { width: 1440, height: 900 } })
  const page = await context.newPage()
  page.on('dialog', d => void d.accept())
  await page.addInitScript(() => {
    localStorage.setItem('webvsp.agent.base', window.location.origin)
    localStorage.setItem('webvsp-locale', 'zh')
  })

  await page.goto(new URL('?python=1', pageUrl).href, { waitUntil: 'domcontentloaded' })
  await page.waitForFunction(() => Boolean(window.__webvspFileIO && window.__webvspEngine && document.querySelector('[data-ready="1"]')), null, { timeout: 60_000 })

  // Build realistic SI swept flying wing model in live session (16x25 mesh for meaningful solver timing)
  const modelMeta = await page.evaluate(async () => {
    return window.__runPython(`
import openvsp as vsp
import vspkit as vk
vsp.ClearVSPModel()
body = vk.add_fuselage("E2E4_Body", 1.8, 0.24, 0.24)
wing = vk.add_wing("E2E4_Wing", 4.0, 2.2, taper=0.45, sweep_le_deg=25.0, twist_tip_deg=-2.0, airfoil="0012")
vsp.SetParmVal(vsp.FindParm(wing["geom_id"], "SectTess_U", "XSec_1"), 16)
vsp.SetParmVal(vsp.FindParm(wing["geom_id"], "Tess_W", "Shape"), 25)
vk.set_mass_props(body, mass_kg=4.0)
vk.set_mass_props(wing, mass_kg=6.0)
all_set = vk.geometry_set("Mass_Set", [body, wing])
aero_set = vk.geometry_set("Aero_Set", [wing])
mass_mode = vk.add_mode("Mass_Mode", all_set, vsp.SET_NONE)
aero_mode = vk.add_mode("Aero_Mode", vsp.SET_NONE, aero_set)
vk.configure_vspaero(mode="vlm", GeomSet=-1, ThinGeomSet=aero_set, Sref=2.2, bref=4.0, cref=0.6, RefFlag=0, m_FreezeWakeAtIteration=5)
vk.bind_vspaero_mode(aero_mode)
vsp.Update()
{"wing_id": wing["geom_id"], "mass_mode": mass_mode["id"], "aero_mode": aero_mode["id"]}
`)
  })
  console.log('[E2E-4] Built SI baseline model:', JSON.stringify(modelMeta))

  // Open Agent workbench & configure mock provider
  await page.getByTestId('agent-open').click()
  await page.getByTestId('agent-input').waitFor({ timeout: 30_000 })
  const projHandle = await page.waitForFunction(() => localStorage.getItem('webvsp.agent.project'), null, { timeout: 30_000 })
  const projId = await projHandle.jsonValue()
  const provResp = await api('/api/agent3/provider', {
    method: 'PUT',
    body: JSON.stringify({
      base_url: `http://host.docker.internal:${mockPort}/v1`,
      api_key: 'mock-key',
      model: 'mock-step3',
    }),
  })
  assert.ok(provResp.ok, `Provider PUT failed: ${JSON.stringify(provResp)}`)

  async function runScriptedTurn(targetPage, label, steps, { closeAfterStart = false } = {}) {
    turnQueue = steps
    activeIdx = 0
    await targetPage.getByTestId('wb-nav-chat').click()
    await targetPage.getByTestId('agent-input').waitFor({ timeout: 15_000 })
    await targetPage.getByTestId('agent-input').fill(label)
    const [queued] = await Promise.all([
      targetPage.waitForResponse(r => r.url().endsWith('/turns') && r.request().method() === 'POST'),
      targetPage.getByTestId('agent-send').click(),
    ])
    assert.equal(queued.status(), 202, await queued.text())
    const { run, thread_id: threadId } = await queued.json()
    if (closeAfterStart) {
      // Wait briefly until the native tool call has been dispatched, then close the browser page!
      await delay(1200)
      await targetPage.close()
    }
    const approved = new Set()
    const deadline = Date.now() + 240_000
    while (Date.now() < deadline) {
      const r = (await api(`/api/agent3/runs/${run.id}`)).body
      const t = (await api(`/api/agent3/threads/${threadId}`)).body
      const evs = (t.events || []).filter(e => e.run_id === run.id)
      for (const ev of evs) {
        if (ev.type === 'approval_requested') {
          const id = ev.payload?.approval_id || ev.payload?.id
          if (id && !approved.has(id)) {
            approved.add(id)
            await api(`/api/agent3/approvals/${id}`, { method: 'POST', body: JSON.stringify({ approved: true, scope: 'once' }) })
          }
        }
      }
      if (['done', 'failed', 'cancelled'].includes(r.status)) {
        const results = evs.filter(e => e.type === 'tool_result').map(e => e.payload)
        assert.equal(r.status, 'done', `${label} failed: ${JSON.stringify(results.filter(x => !x.ok))}`)
        return { threadId, runId: run.id, results }
      }
      await delay(250)
    }
    throw new Error(`${label} timed out`)
  }

  // ===== STAGE 1: Freeze baseline + Dual-Executor Parity & Speedup =====
  let baseRef, baseSha, nativeMassRef, nativePdRef, nativeSweepRef, nativeStabRef, pdFlow
  const tNative0 = Date.now()
  await runScriptedTurn(page, 'E2E4 Stage 1: Native OpenMP baseline analyses', [
    { tool: 'vsp_inspect', args: { action: 'live' } },
    res => ({ tool: 'workspace', args: { action: 'freeze_live', model_ref: res.at(-1).data.model_ref } }),
    res => {
      baseRef = res.at(-1).data.base_ref
      baseSha = res.at(-1).data.snapshot_sha256
      return {
        tool: 'vsp_analyze',
        args: {
          snapshot_ref: baseRef,
          options: { analysis: 'comp_mass', mode_id: modelMeta.mass_mode, mass: { length_unit: 'm', mass_mode: 'stored', stored_mass_unit: 'kg' } },
        },
      }
    },
    res => {
      nativeMassRef = res.at(-1).data.evidence.artifact_ref
      return {
        tool: 'vsp_analyze',
        args: {
          snapshot_ref: baseRef,
          options: {
            analysis: 'parasite_drag',
            mode_id: modelMeta.mass_mode,
            inputs: {
              LengthUnit: { type: 'int', values: [2] },
              VelocityUnit: { type: 'int', values: [1] },
              AltLengthUnit: { type: 'int', values: [1] },
              FreestreamPropChoice: { type: 'int', values: [0] },
              Altitude: { type: 'double', values: [0.0] },
              Vinf: { type: 'double', values: [25.0] },
              Sref: { type: 'double', values: [2.2] },
            },
          },
        },
      }
    },
    res => {
      const d = res.at(-1).data
      nativePdRef = d.evidence.artifact_ref
      pdFlow = d.digest.freestream
      return {
        tool: 'vsp_analyze',
        args: {
          snapshot_ref: baseRef,
          options: {
            analysis: 'vspaero_sweep',
            mode_id: modelMeta.aero_mode,
            conditions: { alpha_start_deg: 0, alpha_end_deg: 8, alpha_points: 5 },
            settings: {
              Sref: 2.2, bref: 4.0, cref: 0.6, RefFlag: 0, WakeNumIter: 12,
              MachStart: pdFlow.mach, Vinf: pdFlow.vinf, Rho: pdFlow.rho, ReCref: pdFlow.re_per_length * 0.6,
              Xcg: 0, Ycg: 0, Zcg: 0,
            },
          },
        },
      }
    },
    res => {
      nativeSweepRef = res.at(-1).data.evidence.artifact_ref
      return {
        tool: 'vsp_analyze',
        args: {
          snapshot_ref: baseRef,
          options: {
            analysis: 'vspaero_stability',
            mode_id: modelMeta.aero_mode,
            conditions: { alpha_start_deg: 4, alpha_end_deg: 4, alpha_points: 1 },
            settings: {
              Sref: 2.2, bref: 4.0, cref: 0.6, RefFlag: 0, WakeNumIter: 12,
              MachStart: pdFlow.mach, Vinf: pdFlow.vinf, Rho: pdFlow.rho, ReCref: pdFlow.re_per_length * 0.6,
              Xcg: 0.1, Ycg: 0, Zcg: 0,
            },
          },
        },
      }
    },
    res => {
      nativeStabRef = res.at(-1).data.evidence.artifact_ref
      return { text: 'Native baseline analyses complete.' }
    },
  ])
  const nativeAllMs = Date.now() - tNative0

  // Time ONLY the 5-AoA vspaero_sweep on Native OpenMP vs Browser WASM SIMD on the EXACT same frozen .vsp3
  const frozenBytesB64 = Buffer.from(
    await (await fetch(new URL(`/api/projects/${projId}/artifacts/${baseRef}/raw`, pageUrl))).arrayBuffer(),
  ).toString('base64')
  const sweepOpts = {
    analysis: 'vspaero_sweep',
    mode_id: modelMeta.aero_mode,
    conditions: { alpha_start_deg: 0, alpha_end_deg: 8, alpha_points: 5 },
    settings: {
      Sref: 2.2, bref: 4.0, cref: 0.6, RefFlag: 0, WakeNumIter: 12,
      MachStart: pdFlow.mach, Vinf: pdFlow.vinf, Rho: pdFlow.rho, ReCref: pdFlow.re_per_length * 0.6,
      Xcg: 0, Ycg: 0, Zcg: 0,
    },
  }
  const tNat0 = Date.now()
  const natSweep = await (await fetch(`${nativeWorkerHostUrl}/execute`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ operation: 'native_analysis', args: { snapshot_sha256: baseSha, snapshot_base64: frozenBytesB64, options: sweepOpts } }),
  })).json()
  const nativeSweepMs = Date.now() - tNat0
  assert.equal(natSweep.snapshot_sha256, baseSha)

  const tNatCm0 = Date.now()
  const natMass = await (await fetch(`${nativeWorkerHostUrl}/execute`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({
      operation: 'native_analysis',
      args: { snapshot_sha256: baseSha, options: { analysis: 'comp_mass', mode_id: modelMeta.mass_mode, mass: { length_unit: 'm', mass_mode: 'stored', stored_mass_unit: 'kg' } } },
    }),
  })).json()
  const natPd = await (await fetch(`${nativeWorkerHostUrl}/execute`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({
      operation: 'native_analysis',
      args: {
        snapshot_sha256: baseSha,
        options: {
          analysis: 'parasite_drag', mode_id: modelMeta.mass_mode,
          inputs: {
            LengthUnit: { type: 'int', values: [2] }, VelocityUnit: { type: 'int', values: [1] },
            AltLengthUnit: { type: 'int', values: [1] }, FreestreamPropChoice: { type: 'int', values: [0] },
            Altitude: { type: 'double', values: [0.0] }, Vinf: { type: 'double', values: [25.0] }, Sref: { type: 'double', values: [2.2] },
          },
        },
      },
    }),
  })).json()

  // Now run the EXACT same 3 analyses in BrowserWasmExecutor (-msimd128) by calling the browser isolated worker directly via window.__webvspTestBench or temporarily pausing sidecar!
  // Stopping vsp-worker lets us test BOTH BrowserWasmExecutor parity AND Sidecar-off graceful fallback!
  execFileSync('docker', ['compose', '-f', 'compose.yaml', '-p', composeProject, 'stop', 'vsp-worker'], { stdio: 'pipe' })
  await delay(1500)

  // Run the exact same 3 analyses through the Agent while vsp-worker is stopped -> MUST smoothly fall back to BrowserWasmExecutor!
  let wasmMass, wasmPd, wasmSweepRef, wasmSweepStartMs, wasmSweepMs
  const tWasmAll0 = Date.now()
  await runScriptedTurn(page, 'E2E4 Stage 1b: Browser WASM SIMD fallback & parity', [
    {
      tool: 'vsp_analyze',
      args: {
        snapshot_ref: baseRef,
        options: { analysis: 'comp_mass', mode_id: modelMeta.mass_mode, mass: { length_unit: 'm', mass_mode: 'stored', stored_mass_unit: 'kg' } },
      },
    },
    res => {
      wasmMass = res.at(-1).data.digest
      return {
        tool: 'vsp_analyze',
        args: {
          snapshot_ref: baseRef,
          options: {
            analysis: 'parasite_drag', mode_id: modelMeta.mass_mode,
            inputs: {
              LengthUnit: { type: 'int', values: [2] }, VelocityUnit: { type: 'int', values: [1] },
              AltLengthUnit: { type: 'int', values: [1] }, FreestreamPropChoice: { type: 'int', values: [0] },
              Altitude: { type: 'double', values: [0.0] }, Vinf: { type: 'double', values: [25.0] }, Sref: { type: 'double', values: [2.2] },
            },
          },
        },
      }
    },
    res => {
      wasmPd = res.at(-1).data.digest
      wasmSweepStartMs = Date.now()
      return { tool: 'vsp_analyze', args: { snapshot_ref: baseRef, options: sweepOpts } }
    },
    res => {
      wasmSweepMs = Date.now() - wasmSweepStartMs
      wasmSweepRef = res.at(-1).data.evidence.artifact_ref
      return { text: 'Browser WASM fallback & parity complete.' }
    },
  ])
  const wasmAllMs = Date.now() - tWasmAll0

  // Read full immutable WASM sweep artifact so all 5 AoA cases are compared against Native OpenMP
  const wasmSweepFull = await (await fetch(new URL(`/api/projects/${projId}/artifacts/${wasmSweepRef}/raw`, pageUrl))).json()
  const natPdObj = (natPd.results.objects || []).find(o => o.name === 'Parasite_Drag')
  const natCd0 = natPdObj.fields.find(f => f.name === 'Total_CD_Total').value[0]
  const wasmCd0 = wasmPd.drag.total_cd0
  const natCases = natSweep.data.cases
  const wasmCases = wasmSweepFull.data.cases
  assert.equal(natCases.length, 5, `Expected 5 native cases, got ${natCases.length}`)
  assert.equal(wasmCases.length, 5, `Expected 5 WASM cases, got ${wasmCases.length}`)
  let maxClDiff = 0, maxCdiDiff = 0, maxCmyDiff = 0
  for (let i = 0; i < 5; i++) {
    maxClDiff = Math.max(maxClDiff, Math.abs(natCases[i].cl - wasmCases[i].cl))
    maxCdiDiff = Math.max(maxCdiDiff, Math.abs(natCases[i].cdi - wasmCases[i].cdi))
    maxCmyDiff = Math.max(maxCmyDiff, Math.abs(natCases[i].cmy - wasmCases[i].cmy))
  }
  const natCase4 = natCases.find(c => Math.abs(c.alpha_deg - 4) < 1e-4)
  const wasmCase4 = wasmCases.find(c => Math.abs(c.alpha_deg - 4) < 1e-4)

  const parity = {
    aoa_points: 5,
    mass_diff_kg: Math.abs(natMass.data.mass_properties.mass_kg - wasmMass.mass_properties.mass_kg),
    wet_area_diff: Math.abs(natMass.data.totals.wet_area - wasmMass.totals.wet_area),
    cd0_diff: Math.abs(natCd0 - wasmCd0),
    max_cl_diff: maxClDiff,
    max_cdi_diff: maxCdiDiff,
    max_cmy_diff: maxCmyDiff,
    native_cl4: natCase4.cl,
    wasm_cl4: wasmCase4.cl,
    native_res4: natCase4.log10_max_residual,
    wasm_res4: wasmCase4.log10_max_residual,
    native_sweep_ms: nativeSweepMs,
    wasm_sweep_ms: wasmSweepMs,
    sweep_speedup_x: Number((wasmSweepMs / Math.max(nativeSweepMs, 1)).toFixed(2)),
    native_all4_ms: nativeAllMs,
    wasm_all3_ms: wasmAllMs,
  }
  console.log('[E2E-4] STAGE 1 Dual-Executor Parity & Fallback:', JSON.stringify(parity))
  assert.ok(parity.mass_diff_kg < 1e-4, `Mass mismatch: ${parity.mass_diff_kg}`)
  assert.ok(parity.wet_area_diff < 1e-4, `Wet area mismatch: ${parity.wet_area_diff}`)
  assert.ok(parity.cd0_diff < 1e-5, `CD0 mismatch: ${parity.cd0_diff}`)
  assert.ok(parity.max_cl_diff < 5e-4, `CL mismatch: ${parity.max_cl_diff}`)
  assert.ok(parity.max_cdi_diff < 5e-4, `CDi mismatch: ${parity.max_cdi_diff}`)
  assert.ok(parity.native_res4 <= -2.0 && parity.wasm_res4 <= -2.0, 'Both executors must converge <= -2.0')

  // Bring vsp-worker back up and wait until healthy
  execFileSync('docker', ['compose', '-f', 'compose.yaml', '-p', composeProject, 'start', 'vsp-worker'], { stdio: 'pipe' })
  for (let i = 0; i < 30; i++) {
    try {
      const h = await (await fetch(`${nativeWorkerHostUrl}/healthz`)).json()
      if (h.ok) break
    } catch {}
    await delay(500)
  }
  await delay(5200) // Wait past 5s health TTL so RoutingEngineExecutor picks up healthy sidecar immediately

  // ===== STAGE 2: Mid-Solve Browser Disconnect Survival =====
  // Trigger a 5-AoA native solve + ledger update + buildup, CLOSE the browser page immediately,
  // and verify the backend + NativeOpenVspExecutor complete & persist without any browser tab!
  const disconnectTurn = await runScriptedTurn(page, 'E2E4 Stage 2: Disconnect-resilient native solve', [
    {
      tool: 'vsp_analyze',
      args: {
        snapshot_ref: baseRef,
        options: {
          analysis: 'vspaero_sweep',
          mode_id: modelMeta.aero_mode,
          conditions: { alpha_start_deg: 2, alpha_end_deg: 6, alpha_points: 5 },
          settings: {
            Sref: 2.2, bref: 4.0, cref: 0.6, RefFlag: 0, WakeNumIter: 14,
            MachStart: pdFlow.mach, Vinf: pdFlow.vinf, Rho: pdFlow.rho, ReCref: pdFlow.re_per_length * 0.6,
            Xcg: 0, Ycg: 0, Zcg: 0,
          },
        },
      },
    },
    res => {
      const discSweepRef = res.at(-1).data.evidence.artifact_ref
      assert.ok(res.at(-1).data.products.some(p => p.name.endsWith('.adb')), 'Missing .adb product from offline native solve')
      return {
        tool: 'design_ledger',
        args: {
          action: 'update',
          version: 0,
          baseline_ref: baseRef,
          length_unit: 'm',
          load_cases: [{ name: 'Nominal', items: [{ mass_kg: 10.0, position_m: [0.20, 0, 0] }] }],
          mission: {
            name: 'Cruise1h',
            segments: [{ name: 'Cruise', altitude_m: 0, speed_m_s: 25.0, climb_m_s: 0, duration_s: 3600 }],
            reserve_fraction: 0.15,
            energy_available_wh: 400,
            propulsive_efficiency: 0.72,
            cl_max: 1.4,
            assumption_source: 'E2E-4 Mission',
          },
          specs: [
            { id: 'cruise_cd', name: 'Cruise CD', quantity: 'drag', unit: '1', upper: 0.10, hard: true, condition: { mach: pdFlow.mach, reynolds: pdFlow.re_per_length * 0.6, beta_deg: 0, alpha_deg: 4 } },
            { id: 'min_sm', name: 'Static Margin', quantity: 'static_margin', unit: '1', lower: 0.05, hard: true, condition: { mach: pdFlow.mach, reynolds: pdFlow.re_per_length * 0.6, beta_deg: 0, alpha_deg: 4 } },
          ],
        },
      }
    },
    res => ({
      tool: 'design_ledger',
      args: {
        action: 'buildup',
        version: res.at(-1).data.version,
        alpha_deg: 4,
        evidence: {
          comp_mass: nativeMassRef,
          parasite_drag: nativePdRef,
          vspaero_sweep: nativeSweepRef,
          vspaero_stability: nativeStabRef,
        },
      },
    }),
    res => ({
      tool: 'design_ledger',
      args: {
        action: 'screen',
        version: res.at(-1).data.version,
        conditions: [{ name: 'Cruise', altitude_m: 0, speed_m_s: 25.0, climb_m_s: 0 }],
        wing_loadings_pa: [60, 100, 150, 200, 260],
        cl_max: 1.4,
        induced_factor: 0.05,
        thrust_weight_available: 0.35,
        assumption_source: 'E2E-4 Raymer screening',
      },
    }),
    { text: 'Completed while browser was disconnected.' },
  ], { closeAfterStart: true })
  assert.equal(page.isClosed(), true, 'Browser page must have been closed mid-solve')
  const ledgerAfterDisc = (await api(`/api/agent3/ledger?project_id=${encodeURIComponent(projId)}`)).body
  assert.equal(ledgerAfterDisc.recommendation_blocked, false, `Ledger blocked after disconnect solve: ${JSON.stringify(ledgerAfterDisc.blocking)}`)
  assert.ok(ledgerAfterDisc.constraint_envelope?.curves?.length > 0, 'Missing constraint envelope curves')
  console.log(`[E2E-4] STAGE 2 Disconnect Survival PASSED! Ledger v${ledgerAfterDisc.version} persisted with browser closed.`)

  // ===== STAGE 3: Reopen Browser + AeroSandbox AD Sensitivity & 2D Pareto -> 2 OpenVSP 3D Candidates =====
  const page2 = await context.newPage()
  page2.on('dialog', d => void d.accept())
  await page2.goto(new URL('?python=1', pageUrl).href, { waitUntil: 'domcontentloaded' })
  await page2.waitForFunction(() => Boolean(window.__webvspFileIO && window.__webvspEngine && document.querySelector('[data-ready="1"]')), null, { timeout: 60_000 })
  // Reopen the baseline model in live session so FLTK focusGeomEditor has the wing geometry loaded
  await page2.evaluate(async (b64) => {
    await window.__webvspFileIO.put('e2e4_base.vsp3', b64)
    await window.__webvspFileIO.openModel('/work/e2e4_base.vsp3')
  }, frozenBytesB64)
  if (!(await page2.getByTestId('agent-input').isVisible().catch(() => false))) {
    await page2.getByTestId('agent-open').click()
  }
  await page2.getByTestId('agent-input').waitFor({ timeout: 30_000 })

  let candARHighRef, candARLowRef, highMassRef, highPdRef, highSweepRef, highStabRef, lowMassRef, lowPdRef, lowSweepRef, lowStabRef
  let highFlow, lowFlow
  await runScriptedTurn(page2, 'E2E4 Stage 3: AD sensitivity + 2D Pareto + 2 native 3D candidates', [
    {
      tool: 'design_ledger',
      args: {
        action: 'tradeoff',
        version: ledgerAfterDisc.version,
        study: {
          altitude_m: 0, speed_m_s: 25.0, duration_s: 3600, payload_mass_kg: 4.0,
          ar_bounds: [6.0, 13.0], ws_bounds: [80.0, 220.0], n_points: 7,
          cl_max: 1.4, thrust_weight_available: 0.35, oswald_e: 0.8,
          empty_weight_fraction: 0.45, battery_specific_energy_wh_kg: 220.0,
          propulsive_efficiency: 0.72, reserve_fraction: 0.15,
          assumption_source: 'E2E-4 AeroSandbox AD Tradeoff',
        },
      },
    },
    // Build Candidate A (Higher AR / longer span = 4.6 m, Sref = 2.2 m2) via vsp_python on Native Sidecar
    () => ({
      tool: 'vsp_python',
      args: {
        snapshot_ref: baseRef,
        label: 'Cand_HighAR',
        max_solver_launches: 0,
        code: `
import openvsp as vsp
wid = "${modelMeta.wing_id}"
vsp.SetParmVal(vsp.FindParm(wid, "TotalSpan", "WingGeom"), 4.6)
vsp.SetParmVal(vsp.FindParm(wid, "TotalArea", "WingGeom"), 2.2)
vsp.Update()
`,
      },
    }),
    res => {
      candARHighRef = res.at(-1).data.candidate_ref
      return {
        tool: 'vsp_analyze',
        args: {
          snapshot_ref: candARHighRef,
          options: { analysis: 'comp_mass', mode_id: modelMeta.mass_mode, mass: { length_unit: 'm', mass_mode: 'stored', stored_mass_unit: 'kg' } },
        },
      }
    },
    res => {
      highMassRef = res.at(-1).data.evidence.artifact_ref
      return {
        tool: 'vsp_analyze',
        args: {
          snapshot_ref: candARHighRef,
          options: {
            analysis: 'parasite_drag', mode_id: modelMeta.mass_mode,
            inputs: {
              LengthUnit: { type: 'int', values: [2] }, VelocityUnit: { type: 'int', values: [1] },
              AltLengthUnit: { type: 'int', values: [1] }, FreestreamPropChoice: { type: 'int', values: [0] },
              Altitude: { type: 'double', values: [0.0] }, Vinf: { type: 'double', values: [25.0] }, Sref: { type: 'double', values: [2.2] },
            },
          },
        },
      }
    },
    res => {
      highPdRef = res.at(-1).data.evidence.artifact_ref
      highFlow = res.at(-1).data.digest.freestream
      return {
        tool: 'vsp_analyze',
        args: {
          snapshot_ref: candARHighRef,
          options: {
            analysis: 'vspaero_sweep', mode_id: modelMeta.aero_mode,
            conditions: { alpha_start_deg: 4, alpha_end_deg: 4, alpha_points: 1 },
            settings: {
              Sref: 2.2, bref: 4.6, cref: 0.52, RefFlag: 0, WakeNumIter: 12,
              MachStart: highFlow.mach, Vinf: highFlow.vinf, Rho: highFlow.rho, ReCref: highFlow.re_per_length * 0.52,
              Xcg: 0, Ycg: 0, Zcg: 0,
            },
          },
        },
      }
    },
    res => {
      highSweepRef = res.at(-1).data.evidence.artifact_ref
      return {
        tool: 'vsp_analyze',
        args: {
          snapshot_ref: candARHighRef,
          options: {
            analysis: 'vspaero_stability', mode_id: modelMeta.aero_mode,
            conditions: { alpha_start_deg: 4, alpha_end_deg: 4, alpha_points: 1 },
            settings: {
              Sref: 2.2, bref: 4.6, cref: 0.52, RefFlag: 0, WakeNumIter: 12,
              MachStart: highFlow.mach, Vinf: highFlow.vinf, Rho: highFlow.rho, ReCref: highFlow.re_per_length * 0.52,
              Xcg: 0.1, Ycg: 0, Zcg: 0,
            },
          },
        },
      }
    },
    // Build Candidate B (Compact Span = 3.4 m, Sref = 2.2 m2)
    res => {
      highStabRef = res.at(-1).data.evidence.artifact_ref
      return {
        tool: 'vsp_python',
        args: {
          snapshot_ref: baseRef,
          label: 'Cand_Compact',
          max_solver_launches: 0,
          code: `
import openvsp as vsp
wid = "${modelMeta.wing_id}"
vsp.SetParmVal(vsp.FindParm(wid, "TotalSpan", "WingGeom"), 3.4)
vsp.SetParmVal(vsp.FindParm(wid, "TotalArea", "WingGeom"), 2.2)
vsp.Update()
`,
        },
      }
    },
    res => {
      candARLowRef = res.at(-1).data.candidate_ref
      return {
        tool: 'vsp_analyze',
        args: {
          snapshot_ref: candARLowRef,
          options: { analysis: 'comp_mass', mode_id: modelMeta.mass_mode, mass: { length_unit: 'm', mass_mode: 'stored', stored_mass_unit: 'kg' } },
        },
      }
    },
    res => {
      lowMassRef = res.at(-1).data.evidence.artifact_ref
      return {
        tool: 'vsp_analyze',
        args: {
          snapshot_ref: candARLowRef,
          options: {
            analysis: 'parasite_drag', mode_id: modelMeta.mass_mode,
            inputs: {
              LengthUnit: { type: 'int', values: [2] }, VelocityUnit: { type: 'int', values: [1] },
              AltLengthUnit: { type: 'int', values: [1] }, FreestreamPropChoice: { type: 'int', values: [0] },
              Altitude: { type: 'double', values: [0.0] }, Vinf: { type: 'double', values: [25.0] }, Sref: { type: 'double', values: [2.2] },
            },
          },
        },
      }
    },
    res => {
      lowPdRef = res.at(-1).data.evidence.artifact_ref
      lowFlow = res.at(-1).data.digest.freestream
      return {
        tool: 'vsp_analyze',
        args: {
          snapshot_ref: candARLowRef,
          options: {
            analysis: 'vspaero_sweep', mode_id: modelMeta.aero_mode,
            conditions: { alpha_start_deg: 4, alpha_end_deg: 4, alpha_points: 1 },
            settings: {
              Sref: 2.2, bref: 3.4, cref: 0.68, RefFlag: 0, WakeNumIter: 12,
              MachStart: lowFlow.mach, Vinf: lowFlow.vinf, Rho: lowFlow.rho, ReCref: lowFlow.re_per_length * 0.68,
              Xcg: 0, Ycg: 0, Zcg: 0,
            },
          },
        },
      }
    },
    res => {
      lowSweepRef = res.at(-1).data.evidence.artifact_ref
      return {
        tool: 'vsp_analyze',
        args: {
          snapshot_ref: candARLowRef,
          options: {
            analysis: 'vspaero_stability', mode_id: modelMeta.aero_mode,
            conditions: { alpha_start_deg: 4, alpha_end_deg: 4, alpha_points: 1 },
            settings: {
              Sref: 2.2, bref: 3.4, cref: 0.68, RefFlag: 0, WakeNumIter: 12,
              MachStart: lowFlow.mach, Vinf: lowFlow.vinf, Rho: lowFlow.rho, ReCref: lowFlow.re_per_length * 0.68,
              Xcg: 0.1, Ycg: 0, Zcg: 0,
            },
          },
        },
      }
    },
    res => {
      lowStabRef = res.at(-1).data.evidence.artifact_ref
      return {
        tool: 'design_ledger',
        args: {
          action: 'tradeoff',
          version: ledgerAfterDisc.version + 1,
          candidates: [
            {
              candidate_ref: candARHighRef, label: 'High-AR 4.6m', role: 'min_energy',
              geometry_id: modelMeta.wing_id, alpha_deg: 4,
              evidence: { comp_mass: highMassRef, parasite_drag: highPdRef, vspaero_sweep: highSweepRef, vspaero_stability: highStabRef },
            },
            {
              candidate_ref: candARLowRef, label: 'Compact 3.4m', role: 'compact_span',
              geometry_id: modelMeta.wing_id, alpha_deg: 4,
              evidence: { comp_mass: lowMassRef, parasite_drag: lowPdRef, vspaero_sweep: lowSweepRef, vspaero_stability: lowStabRef },
            },
          ],
        },
      }
    },
    { text: 'Multi-fidelity tradeoff complete.' },
  ])

  const finalLedger = (await api(`/api/agent3/ledger?project_id=${encodeURIComponent(projId)}`)).body
  assert.equal(finalLedger.tradeoff.verified_candidates.length, 2, 'Expected 2 verified 3D candidates in tradeoff')
  assert.ok(finalLedger.tradeoff.sensitivity.ranked_sensitivities.length === 5, 'Expected 5 AD sensitivities')
  assert.ok(finalLedger.tradeoff.pareto_front.length >= 5, 'Expected >= 5 Pareto front points')
  const highRow = finalLedger.tradeoff.verified_candidates.find(c => c.label === 'High-AR 4.6m')
  const lowRow = finalLedger.tradeoff.verified_candidates.find(c => c.label === 'Compact 3.4m')
  assert.ok(highRow.native_ld > lowRow.native_ld, `Expected higher AR candidate L/D (${highRow.native_ld}) > compact (${lowRow.native_ld})`)
  console.log('[E2E-4] STAGE 3 Multi-Fidelity Tradeoff PASSED:', JSON.stringify({
    highAR: { span: highRow.native_span, cd: highRow.native_cd_total, ld: highRow.native_ld, sm: highRow.native_static_margin, cd_delta: highRow.cd_delta },
    compact: { span: lowRow.native_span, cd: lowRow.native_cd_total, ld: lowRow.native_ld, sm: lowRow.native_static_margin, cd_delta: lowRow.cd_delta },
  }))

  // ===== STAGE 4: Verify 3 Pure-SVG Decision Views in LedgerPanel + 3D / FLTK / ADB 联动 =====
  await page2.getByTestId('wb-nav-ledger').click()
  await page2.getByTestId('wb-ledger-panel').waitFor({ timeout: 15_000 })
  await page2.getByTestId('wb-ledger-refresh').click()
  await page2.getByTestId('wb-svg-constraint').waitFor({ timeout: 15_000 })
  await page2.getByTestId('wb-svg-cg-sm').waitFor({ timeout: 15_000 })
  await page2.getByTestId('wb-svg-pareto').waitFor({ timeout: 15_000 })
  await page2.getByTestId('wb-tradeoff-sensitivity').waitFor({ timeout: 15_000 })
  await page2.getByTestId('wb-tradeoff-table').waitFor({ timeout: 15_000 })

  // Click 3D preview on first candidate
  await page2.getByTestId('tradeoff-preview').first().click()
  await delay(1000)
  // Click native FLTK focusGeomEditor button on first candidate -> switches RightToolDock to Geometry & opens FLTK Wing editor
  await page2.getByTestId('tradeoff-focus-fltk').first().click()
  await page2.waitForFunction(() => {
    const props = document.querySelector('.right-geometry-props, .right-geometry-mirror:not([data-tree])')
    return /Plan|Sect|Airfoil|XForm|Wing/i.test(props?.textContent || '')
  }, null, { timeout: 15_000 })
  const activeAfterFocus = await page2.evaluate(() => window.__webvspEngine.request('GET', '/model').then(m => m.active))
  const activeList = Array.isArray(activeAfterFocus) ? activeAfterFocus : [activeAfterFocus]
  assert.ok(activeList.includes(modelMeta.wing_id), `Expected active geom ${modelMeta.wing_id}, got ${JSON.stringify(activeAfterFocus)}`)
  // Return to Agent Ledger tab and click ADB viewer on first candidate
  await page2.getByTestId('agent-open').click()
  await page2.getByTestId('wb-nav-ledger').click()
  await page2.getByTestId('tradeoff-open-adb').first().click()
  await delay(1200)
  console.log('[E2E-4] STAGE 4 Pure-SVG Decision Views + 3D/FLTK/ADB联动 PASSED!')

  // ===== STAGE 5: Offline Traditional Modeling (Agent blocked) =====
  await page2.route('**/api/**', route => route.abort())
  const offlineOk = await page2.evaluate(async () => {
    const res = await window.__webvspEngine.request('POST', '/geoms', { type: 'POD' })
    const model = await window.__webvspEngine.request('GET', '/model')
    return Boolean(res?.id && (model?.geoms?.length || 0) >= 3)
  })
  assert.equal(offlineOk, true, 'Offline traditional modeling failed when /api/** is blocked')
  console.log('[E2E-4] STAGE 5 Offline Traditional Modeling PASSED!')
  console.log('[E2E-4] ALL 5 STAGES PASSED!')
} finally {
  await browser.close().catch(() => {})
  mockServer.close()
}
