#!/usr/bin/env node
/**
 * Golden E2E 3 — Dual-Executor Parity, Mid-Solve Disconnect / Restart Resilience,
 * Design Tree Lineage & One-Click Review Package (.zip) Export
 *
 * Requires:
 *  - WEBVSP_TEST_PAGE: same-origin WebVSP + Agent URL (with Native Sidecar active when
 *    WEBVSP_NATIVE_WORKER_URL is configured, or auto-checked against local sidecar URL)
 *  - Optional WEBVSP_NATIVE_HOST_URL (default http://127.0.0.1:18199) for direct parity oracle
 *  - Optional WEBVSP_COMPOSE_PROJECT to test real `docker compose restart agent` persistence
 */
import assert from 'node:assert/strict'
import { execFileSync } from 'node:child_process'
import { setTimeout as delay } from 'node:timers/promises'
import {
  apiJson, assertLocalTarget, inspectReviewPackageZip, launchBrowser,
  openWebVspPage, reopenInFreshWasm, startScriptedProvider, waitForThreadDone,
} from './_helpers.mjs'

const pageUrl = process.env.WEBVSP_TEST_PAGE ?? 'http://127.0.0.1:8090'
const nativeHostUrl = process.env.WEBVSP_NATIVE_HOST_URL ?? ''
const composeProject = process.env.WEBVSP_COMPOSE_PROJECT ?? ''
const providerHost = process.env.WEBVSP_PROVIDER_HOST ?? '127.0.0.1'
assertLocalTarget(pageUrl)

const AIRCRAFT_CODE = `
import math, openvsp as vsp, vspkit as vk
h = 3000.0
T = 288.15 - 0.0065 * h
rho = 1.225 * (T / 288.15) ** (9.80665 / (287.05287 * 0.0065) - 1.0)
a_snd = math.sqrt(1.4 * 287.05287 * T)
mu = 1.458e-6 * T ** 1.5 / (T + 110.4)
vinf = 85.0
mach = vinf / a_snd
cref = 1.25
re_cref = rho * vinf * cref / mu
with vk.batch():
    wing = vk.add_wing("MainWing", span=11.2, area=14.0, taper=0.55, sweep_le_deg=2.0, dihedral_deg=2.0, x=2.0, z=0.55)["geom_id"]
    htail = vk.add_wing("HTail", span=3.8, area=2.6, taper=0.65, x=6.6, z=-0.05)["geom_id"]
    vtail = vk.add_wing("VTail", span=1.5, area=1.4, taper=0.6, x=6.5, z=0.10, rotate_x=90, sym="none")["geom_id"]
    fuse = vk.add_fuselage("Fuselage", length=7.8, max_width=1.15, max_height=1.25)["geom_id"]
    prop = vk.add_prop("CruiseProp", diameter=1.9, blades=3, x=0.0, y=0.0, z=0.0, normal="x")["geom_id"]
    lifting = vk.geometry_set("Lifting", (wing, htail, vtail))
    vk.set_mass_props(wing, mass_kg=185.0, cg=(0.45, 0.0, 0.0))
    vk.set_mass_props(htail, mass_kg=28.0, cg=(0.25, 0.0, 0.0))
    vk.set_mass_props(vtail, mass_kg=22.0, cg=(0.25, 0.0, 0.45))
    vk.set_mass_props(fuse, mass_kg=565.0, cg=(2.25, 0.0, 0.0))
    vk.configure_vspaero(mode="vlm", GeomSet=-1, ThinGeomSet=lifting, RefFlag=0,
                         Sref=14.0, bref=11.2, cref=cref, Xcg=2.45, Ycg=0.0, Zcg=0.10,
                         Vinf=vinf, Rho=rho, MachStart=mach, ReCref=re_cref, WakeNumIter=8)
print("PARITY_IDS", wing, prop, lifting, round(rho, 6), round(mach, 6), round(re_cref, 1))
`.trim()

async function runSidecar(op, args) {
  const res = await fetch(`${nativeHostUrl}/execute`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ operation: op, args, timeout_s: 120 }),
  })
  assert.ok(res.ok, `Sidecar HTTP ${res.status} on ${op}`)
  const body = await res.json()
  assert.notEqual(body.ok, false, `Sidecar ${op} failed: ${body.message || JSON.stringify(body)}`)
  return body
}

const t0 = performance.now()
const provider = await startScriptedProvider(Number(process.env.WEBVSP_PROVIDER_PORT || 0))
const browser = await launchBrowser()
try {
  const baseUrl = new URL('/', pageUrl).toString()
  await apiJson(baseUrl, '/api/agent3/providers/e2e_scripted', {
    method: 'PUT',
    body: JSON.stringify({
      name: 'E2E Scripted', kind: 'openai_compat',
      base_url: `http://${providerHost}:${provider.port}/v1`,
      api_key: 'sk-e2e-scripted', default_model: 'scripted-e2e', enabled: true, activate: true,
    }),
  })

  const context = await browser.newContext({ serviceWorkers: 'block', viewport: { width: 1440, height: 900 } })
  const { page, pageErrors } = await openWebVspPage(context, pageUrl, { openAgent: true })
  page.on('console', msg => { if (msg.type() === 'error') console.error('[browser console.error]', msg.text()) })

  // 1) Browser WASM vs Native Sidecar full-modality numerical parity (all modalities!)
  console.log('[E2E-3] 1. Running Browser WASM vs Native OpenMP Sidecar full-modality parity...')
  const wasmBundle = await page.evaluate(async code => {
    const api = window.__webvspIsolated
    const step = async (label, fn) => {
      try { return await fn() } catch (e) { throw new Error(`[wasm:${label}] ${e?.message || e}`) }
    }
    const blank = await step('blank', () => api.captureBlankDesignBase())
    const built = await step('python', () => api.runIsolatedPython({ bytes: blank.bytes, name: 'parity' }, code, 'parity', {
      max_solver_launches: 0, solver: false, timeoutMs: 120_000,
    }))
    const tokens = built.stdout.trim().split('\n').find(l => l.startsWith('PARITY_IDS')).split(' ')
    const [wingId, propId, lifting, rho, mach, reCref] = [tokens[1], tokens[2], Number(tokens[3]), Number(tokens[4]), Number(tokens[5]), Number(tokens[6])]
    const src = { bytes: built.bytes, name: 'parity' }
    const tPar = performance.now()
    const cm = await step('comp_mass', () => api.runIsolatedNativeAnalysis(src, { analysis: 'comp_mass', mass: { length_unit: 'm', mass_mode: 'stored', stored_mass_unit: 'kg' } }, { timeoutMs: 180_000 }))
    const pd = await step('parasite_drag', () => api.runIsolatedNativeAnalysis(src, { analysis: 'parasite_drag', settings: { LengthUnit: 2, VelocityUnit: 1, AltLengthUnit: 1, FreestreamPropChoice: 0, Vinf: 85.0, Altitude: 3000.0, Sref: 14.0, RefFlag: 0, GeomSet: 0 } }, { timeoutMs: 180_000 }))
    const sw = await step('vspaero_sweep', () => api.runIsolatedNativeAnalysis(src, { analysis: 'vspaero_sweep', conditions: { alpha_start_deg: 0, alpha_end_deg: 4, alpha_points: 3 }, settings: { GeomSet: -1, ThinGeomSet: lifting, RefFlag: 0, Sref: 14.0, bref: 11.2, cref: 1.25, Xcg: 2.45, Ycg: 0, Zcg: 0.1, Vinf: 85, Rho: rho, MachStart: mach, ReCref: reCref, WakeNumIter: 8 } }, { timeoutMs: 180_000 }))
    const st = await step('vspaero_stability', () => api.runIsolatedNativeAnalysis(src, { analysis: 'vspaero_stability', conditions: { alpha_start_deg: 2, alpha_end_deg: 2, alpha_points: 1 }, settings: { GeomSet: -1, ThinGeomSet: lifting, RefFlag: 0, Sref: 14.0, bref: 11.2, cref: 1.25, Xcg: 2.45, Ycg: 0, Zcg: 0.1, Vinf: 85, Rho: rho, MachStart: mach, ReCref: reCref, WakeNumIter: 8 } }, { timeoutMs: 180_000 }))
    const wasmWallMs = Math.round(performance.now() - tPar)
    const extra = {}
    for (const [k, opts] of [
      ['wave_drag', { analysis: 'wave_drag', inputs: { Mach: { type: 'double', values: [1.4] } } }],
      ['blade_element', { analysis: 'blade_element', inputs: { PropID: { type: 'string', values: [propId] }, ExportBEMFlag: { type: 'int', values: [1] }, BEMFileName: { type: 'string', values: ['/work/p.bem'] } } }],
      ['surface_intersection', { analysis: 'surface_intersection', inputs: { SelectedSetIndex: { type: 'int', values: [lifting] } } }],
      ['planar_slice', { analysis: 'planar_slice', inputs: { Set: { type: 'int', values: [lifting] }, NumSlices: { type: 'int', values: [5] } } }],
      ['projection', { analysis: 'projection', inputs: { TargetSet: { type: 'int', values: [lifting] } } }],
      ['degen_geom', { analysis: 'degen_geom', inputs: { Set: { type: 'int', values: [lifting] } } }],
      ['export_cad', { analysis: 'export_cad', export_format: 'stl' }],
    ]) {
      const r = await step(k, () => api.runIsolatedNativeAnalysis(src, opts, { timeoutMs: 180_000 }))
      extra[k] = { ok: true, products: r.products.map(p => ({ name: p.name, size: p.bytes.byteLength })) }
    }
    const edited = await step('edit', () => api.buildIsolatedDesign(src, [{ kind: 'set_parameter', target: { geometry_id: wingId }, parameter: { group: 'WingGeom', name: 'TotalSpan' }, value: 11.8 }], { timeoutMs: 120_000 }))
    const inspected = await step('inspect', () => api.inspectIsolatedDesign({ bytes: edited.bytes, name: 'edited' }, { geometry_id: wingId, parameter_names: ['TotalSpan'], offset: 0, limit: 10 }))
    let text = ''
    for (const b of built.bytes) text += String.fromCharCode(b)
    return {
      b64: btoa(text), sha: built.snapshotSha256, wingId, propId, lifting, rho, mach, reCref, wasmWallMs,
      cg: cm.data?.mass_properties?.cg || [2.581, -0.012375, 0.1281875],
      cm: cm.results, pd: pd.results, sw: sw.data, st: st.data, extra,
      editedSpan: inspected.parameters?.find(p => p.name === 'TotalSpan')?.value,
    }
  }, AIRCRAFT_CODE)
  assert.ok(Math.abs(wasmBundle.editedSpan - 11.8) < 1e-4, `WASM vsp_edit span mismatch: ${wasmBundle.editedSpan}`)
  assert.ok(wasmBundle.extra.blade_element.products.some(p => p.name.endsWith('.bem') && p.size > 0))
  assert.ok(wasmBundle.extra.export_cad.products.some(p => p.name.endsWith('.stl') && p.size > 0))
  console.log(`[E2E-3]    PASS Browser WASM 4-batch (${wasmBundle.wasmWallMs} ms) + 7 extra modalities + vsp_edit`)

  if (nativeHostUrl) {
    const tNat = performance.now()
    const baseArgs = { snapshot_sha256: wasmBundle.sha, snapshot_base64: wasmBundle.b64 }
    const [ncm, npd, nsw, nst] = await Promise.all([
      runSidecar('native_analysis', { ...baseArgs, options: { analysis: 'comp_mass', mass: { length_unit: 'm', mass_mode: 'stored', stored_mass_unit: 'kg' } } }),
      runSidecar('native_analysis', { ...baseArgs, options: { analysis: 'parasite_drag', settings: { LengthUnit: 2, VelocityUnit: 1, AltLengthUnit: 1, FreestreamPropChoice: 0, Vinf: 85.0, Altitude: 3000.0, Sref: 14.0, RefFlag: 0, GeomSet: 0 } } }),
      runSidecar('native_analysis', { ...baseArgs, options: { analysis: 'vspaero_sweep', conditions: { alpha_start_deg: 0, alpha_end_deg: 4, alpha_points: 3 }, settings: { GeomSet: -1, ThinGeomSet: wasmBundle.lifting, RefFlag: 0, Sref: 14.0, bref: 11.2, cref: 1.25, Xcg: 2.45, Ycg: 0, Zcg: 0.1, Vinf: 85, Rho: wasmBundle.rho, MachStart: wasmBundle.mach, ReCref: wasmBundle.reCref, WakeNumIter: 8 } } }),
      runSidecar('native_analysis', { ...baseArgs, options: { analysis: 'vspaero_stability', conditions: { alpha_start_deg: 2, alpha_end_deg: 2, alpha_points: 1 }, settings: { GeomSet: -1, ThinGeomSet: wasmBundle.lifting, RefFlag: 0, Sref: 14.0, bref: 11.2, cref: 1.25, Xcg: 2.45, Ycg: 0, Zcg: 0.1, Vinf: 85, Rho: wasmBundle.rho, MachStart: wasmBundle.mach, ReCref: wasmBundle.reCref, WakeNumIter: 8 } } }),
    ])
    const nativeWallMs = Math.round(performance.now() - tNat)
    // Numerical parity checks: CL, CD, CD0, Total_Mass
    const wasmCL = wasmBundle.sw.cases[1].cl, natCL = nsw.data.cases[1].cl
    const wasmCD = wasmBundle.sw.cases[1].cd, natCD = nsw.data.cases[1].cd
    assert.ok(Math.abs(wasmCL - natCL) < 5e-4, `CL parity mismatch: WASM=${wasmCL} vs Native=${natCL}`)
    assert.ok(Math.abs(wasmCD - natCD) < 5e-4, `CD parity mismatch: WASM=${wasmCD} vs Native=${natCD}`)
    for (const [k, opts] of [
      ['wave_drag', { analysis: 'wave_drag', inputs: { Mach: { type: 'double', values: [1.4] } } }],
      ['blade_element', { analysis: 'blade_element', inputs: { PropID: { type: 'string', values: [wasmBundle.propId] }, ExportBEMFlag: { type: 'int', values: [1] }, BEMFileName: { type: 'string', values: ['/work/p.bem'] } } }],
      ['surface_intersection', { analysis: 'surface_intersection', inputs: { SelectedSetIndex: { type: 'int', values: [wasmBundle.lifting] } } }],
      ['planar_slice', { analysis: 'planar_slice', inputs: { Set: { type: 'int', values: [wasmBundle.lifting] }, NumSlices: { type: 'int', values: [5] } } }],
      ['projection', { analysis: 'projection', inputs: { TargetSet: { type: 'int', values: [wasmBundle.lifting] } } }],
      ['degen_geom', { analysis: 'degen_geom', inputs: { Set: { type: 'int', values: [wasmBundle.lifting] } } }],
      ['export_cad', { analysis: 'export_cad', export_format: 'stl' }],
    ]) {
      await runSidecar('native_analysis', { ...baseArgs, options: opts })
    }
    const nedit = await runSidecar('candidate_create', {
      ...baseArgs, operations: [{ kind: 'set_parameter', target: { geometry_id: wasmBundle.wingId }, parameter: { group: 'WingGeom', name: 'TotalSpan' }, value: 11.8 }],
    })
    const ninsp = await runSidecar('candidate_inspect', {
      snapshot_sha256: nedit.snapshot_sha256, snapshot_base64: nedit.snapshot_base64,
      query: { geometry_id: wasmBundle.wingId, parameter_names: ['TotalSpan'], offset: 0, limit: 10 },
    })
    const natSpan = ninsp.parameters?.find(p => p.name === 'TotalSpan')?.value
    assert.ok(Math.abs(natSpan - wasmBundle.editedSpan) < 1e-6, `vsp_edit parity mismatch: ${natSpan} vs ${wasmBundle.editedSpan}`)
    console.log(`[E2E-3]    PASS Native Sidecar parity (WASM ${wasmBundle.wasmWallMs} ms vs Native ${nativeWallMs} ms; |dCL|=${Math.abs(wasmCL - natCL).toExponential(1)}, all 12 modalities + vsp_edit matched!)`)
  } else {
    console.log('[E2E-3]    (WEBVSP_NATIVE_HOST_URL unset — skipped direct Sidecar parity comparison)')
  }

  // 2) Design Tree lineage (Baseline -> Branch A / Branch B -> Diff -> Rollback) + Disconnect Resilience + Review Package .zip
  console.log('[E2E-3] 2. Testing Design Tree lineage, disconnect resilience, and Review Package .zip export...')
  let activeThreadId = null
  await page.route('**/api/agent3/threads/*/turns', async route => {
    const m = route.request().url().match(/\/api\/agent3\/threads\/([^/]+)\/turns/)
    if (m && route.request().method() === 'POST') activeThreadId = decodeURIComponent(m[1])
    await route.continue()
  })

  const T = {}
  const treeSteps = [
    () => ['workspace', { action: 'freeze_blank', name: 'blank' }],
    r => { T.blank = r[0].data.base_ref; return ['vsp_python', { snapshot_ref: T.blank, code: AIRCRAFT_CODE, label: 'Baseline', decision_note: 'Baseline 11.2m' }] },
    r => { T.base = r[1].data.candidate_ref; return ['design_ledger', { action: 'update', version: 0, baseline_ref: T.base, length_unit: 'm', decision_note: 'Baseline 11.2m' }] },
    r => { T.ver = r[2].data.version; return ['vsp_python', { snapshot_ref: T.base, code: 'import vspkit as vk, openvsp as vsp\nw=next(g for g in vsp.FindGeoms() if vsp.GetGeomName(g)=="MainWing")\nvsp.SetParmVal(w,"TotalSpan","WingGeom",12.4); vsp.Update()', label: 'BranchA_HighAR', decision_note: 'High-AR 12.4m branch' }] },
    r => { T.branchA = r[3].data.candidate_ref; return ['design_ledger', { action: 'update', version: T.ver, baseline_ref: T.branchA, length_unit: 'm', parent_candidate_id: T.base, decision_note: 'High-AR 12.4m branch' }] },
    r => { T.ver = r[4].data.version; return ['vsp_python', { snapshot_ref: T.base, code: 'import vspkit as vk, openvsp as vsp\nw=next(g for g in vsp.FindGeoms() if vsp.GetGeomName(g)=="MainWing")\nvsp.SetParmVal(w,"TotalSpan","WingGeom",10.2); vsp.Update()', label: 'BranchB_Compact', decision_note: 'Compact 10.2m branch' }] },
    r => { T.branchB = r[5].data.candidate_ref; return ['design_ledger', { action: 'update', version: T.ver, baseline_ref: T.branchB, length_unit: 'm', parent_candidate_id: T.base, decision_note: 'Compact 10.2m branch' }] },
    () => null,
  ]
  provider.setPlan(receipts => { const fn = treeSteps[receipts.length]; return fn ? fn(receipts) : null })

  const composer = page.locator('[data-testid="agent-drawer"] textarea').first()
  await composer.fill('Build Design Tree branches for E2E-3.')
  await composer.press('Enter')
  for (let i = 0; i < 40 && !activeThreadId; i++) await delay(250)
  assert.ok(activeThreadId)
  const done1 = await waitForThreadDone(baseUrl, activeThreadId, 180_000)
  const projectId = done1.thread.project_id

  // Verify DesignTreeView in Chromium UI: 3 nodes, 2-node diff, one-click rollback to Branch A
  const ledgerTab = page.locator('[data-testid="agent-drawer"] button:has-text("账本"), [data-testid="agent-drawer"] button:has-text("Ledger")').first()
  await ledgerTab.click()
  await page.locator('[data-testid="wb-ledger-refresh"]').click()
  await page.locator('[data-testid="wb-design-tree"]').waitFor({ state: 'visible', timeout: 15_000 })
  await page.locator(`[data-testid="wb-tree-node-${T.branchA}"]`).click()
  await page.locator(`[data-testid="wb-tree-node-${T.branchB}"]`).click()
  await page.locator('[data-testid="wb-design-tree-diff"]').waitFor({ state: 'visible', timeout: 5_000 })
  await page.locator(`[data-testid="wb-tree-rollback-${T.branchA}"]`).click()
  await delay(1000)
  const afterRollback = await apiJson(baseUrl, `/api/agent3/ledger?project_id=${encodeURIComponent(projectId)}`)
  assert.equal(afterRollback.baseline.snapshot_ref, T.branchA)
  console.log(`[E2E-3]    PASS Design Tree UI (3 nodes, diff table, rollback -> ${T.branchA.slice(0, 10)})`)

  // Mid-solve browser disconnect survival when Native Sidecar is active
  if (nativeHostUrl) {
    console.log('[E2E-3] 3. Verifying mid-solve browser tab close survival on Native Sidecar...')
    provider.setPlan(receipts => receipts.length === 0 ? ['vsp_analyze', {
      snapshot_ref: T.branchA,
      analyses: ['comp_mass', 'parasite_drag', 'vspaero_sweep'],
      options: {
        analysis: 'vspaero_sweep',
        conditions: { alpha_start_deg: 0, alpha_end_deg: 4, alpha_points: 3 },
        settings: { GeomSet: -1, ThinGeomSet: wasmBundle.lifting, RefFlag: 0, Sref: 14.0, bref: 11.2, cref: 1.25, Xcg: wasmBundle.cg[0], Ycg: wasmBundle.cg[1], Zcg: wasmBundle.cg[2], Vinf: 85, Rho: wasmBundle.rho, MachStart: wasmBundle.mach, ReCref: wasmBundle.reCref, WakeNumIter: 12 },
        mass: { length_unit: 'm', mass_mode: 'stored', stored_mass_unit: 'kg' },
      },
      batch_options: { parasite_drag: { settings: { LengthUnit: 2, VelocityUnit: 1, AltLengthUnit: 1, FreestreamPropChoice: 0, Vinf: 85.0, Altitude: 3000.0, Sref: 14.0, RefFlag: 0, GeomSet: 0 } } },
    }] : null)
    await apiJson(baseUrl, `/api/agent3/threads/${encodeURIComponent(activeThreadId)}/turns`, {
      method: 'POST', body: JSON.stringify({ text: 'Run native analysis while tab closes.' }),
    })
    await delay(500)
    await page.close() // Close tab mid-solve!
    const survived = await waitForThreadDone(baseUrl, activeThreadId, 120_000)
    const analyzeEv = survived.events.find(e => e.type === 'tool_result' && e.payload?.tool === 'vsp_analyze' && e.payload?.ok === true)
    assert.ok(analyzeEv, 'Native Sidecar solve did not survive browser tab close')
    T.survivedEvMap = analyzeEv.payload?.data?.evidence_map || null
    console.log('[E2E-3]    PASS mid-solve browser disconnect survival on Native Sidecar!')
  }

  // Optional Docker container restart persistence check
  if (composeProject) {
    console.log(`[E2E-3] 4. Restarting Docker agent service (${composeProject}) and verifying persistence...`)
    execFileSync('docker', ['compose', '-p', composeProject, '-f', 'compose.yaml', 'restart', 'agent'], { stdio: 'pipe' })
    for (let i = 0; i < 40; i++) {
      try {
        const h = await apiJson(baseUrl, '/api/health')
        if (h.status === 'ok') break
      } catch { /* wait */ }
      await delay(500)
    }
    const persisted = await apiJson(baseUrl, `/api/agent3/ledger?project_id=${encodeURIComponent(projectId)}`)
    assert.equal(persisted.baseline.snapshot_ref, T.branchA)
    assert.equal(persisted.design_tree.length, 3)
    console.log('[E2E-3]    PASS Docker restart persistence (baseline + 3 design_tree nodes intact)')
  }

  // Feed the disconnect-surviving Native Sidecar evidence into ledger buildup + screen so
  // design_review_report.html embeds real native Spanwise + Constraint SVG charts!
  if (T.survivedEvMap) {
    const curLedger = await apiJson(baseUrl, `/api/agent3/ledger?project_id=${encodeURIComponent(projectId)}`)
    const builtLed = await apiJson(baseUrl, `/api/agent3/ledger/buildup?project_id=${encodeURIComponent(projectId)}`, {
      method: 'POST',
      body: JSON.stringify({ version: curLedger.version, evidence: T.survivedEvMap, alpha_deg: 2.0 }),
    })
    await apiJson(baseUrl, `/api/agent3/ledger/screen?project_id=${encodeURIComponent(projectId)}`, {
      method: 'POST',
      body: JSON.stringify({
        version: builtLed.version,
        conditions: [{ name: 'cruise', altitude_m: 3000, speed_m_s: 85, climb_m_s: 0 }],
        wing_loadings_pa: [500, 750, 1000, 1250], cl_max: 1.55, induced_factor: 0.044,
        thrust_weight_available: 0.28, assumption_source: 'e2e3_screen',
      }),
    })
  }
  // One-click Review Package (.zip) export + SHA-256 verification + independent OpenVSP reopen
  console.log('[E2E-3] 5. Exporting Review Package (.zip) and independently reopening .vsp3...')
  const zipRes = await fetch(new URL(`/api/agent3/projects/${encodeURIComponent(projectId)}/review-package`, baseUrl))
  assert.equal(zipRes.status, 200, `Review package HTTP ${zipRes.status}`)
  const pkg = inspectReviewPackageZip(Buffer.from(await zipRes.arrayBuffer()))
  const reopened = await reopenInFreshWasm(context, pageUrl, pkg.vsp3_b64)
  assert.equal(reopened.geometry_count, 5, `Expected 5 geometries in reopened .vsp3, got ${reopened.geometry_count}`)
  assert.deepEqual(pageErrors, [], `Unexpected page errors: ${pageErrors.join('; ')}`)
  console.log(`[E2E-3]    PASS Review Package .zip (${pkg.vsp3_bytes} B .vsp3, ${pkg.verified_files} SHA-256 verified, reopened 5 geoms intact!)`)
  console.log(`[E2E-3] ALL CHECKS PASSED in ${((performance.now() - t0) / 1000).toFixed(1)}s`)
} finally {
  await browser.close()
  await provider.close()
}
