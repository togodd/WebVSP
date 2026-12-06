#!/usr/bin/env node
/**
 * Golden E2E 2 — General Multi-Propulsion Aero / MDO / Engineering Ledger Loop
 *
 * Exercises through real Chromium + real Agent backend + real OpenVSP / AeroSandbox /
 * NeuralFoil / IPOPT / SciPy (zero physics/engine mocks):
 *  1. NeuralFoil 0.3.3 2D polar -> Kulfan CST airfoil fit.
 *  2. Three distinct propulsion/regime configurations:
 *     - Electric fixed-wing (tradeoff + Pareto)
 *     - Fuel turboprop (Breguet + BSFC IPOPT Pareto + reverse-mode AD on bsfc_kg_kw_hr +
 *       CST 3D build -> single-call parallel 4-analysis batch [MassProp 6 inertia + ParasiteDrag +
 *       VSPAERO sweep/load + VSPAERO stab] -> single-call linked buildup+dynamics+loads_weight+mission_closure)
 *     - Supersonic WaveDrag (Mach 1.4) + eVTOL dual ModeMgr (hover + cruise)
 *  3. Traditional FLTK .polar import, coupled DAG invalidation, and unverified guard when native truth is absent.
 *  4. Real Chromium verification that all 6 pure-SVG decision charts render non-empty geometry in LedgerPanel:
 *     wb-svg-constraint, wb-svg-spanwise, wb-svg-vn, wb-svg-cg-sm, wb-svg-dynamics, wb-svg-pareto.
 */
import assert from 'node:assert/strict'
import { setTimeout as delay } from 'node:timers/promises'
import {
  apiJson, assertLocalTarget, launchBrowser, openWebVspPage,
  startScriptedProvider, waitForThreadDone,
} from './_helpers.mjs'

const pageUrl = process.env.WEBVSP_TEST_PAGE ?? 'http://127.0.0.1:8090'
const providerHost = process.env.WEBVSP_PROVIDER_HOST ?? '127.0.0.1'
assertLocalTarget(pageUrl)

function buildTurbopropCode(kulfan) {
  return `
import math, openvsp as vsp, vspkit as vk
kulfan = ${JSON.stringify(kulfan)}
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
    wing = vk.add_wing("MainWing", span=11.2, area=14.0, taper=0.55, sweep_le_deg=2.0, dihedral_deg=2.0, x=2.0, z=0.55, airfoil=kulfan)["geom_id"]
    htail = vk.add_wing("HTail", span=3.8, area=2.6, taper=0.65, x=6.6, z=-0.05)["geom_id"]
    vtail = vk.add_wing("VTail", span=1.5, area=1.4, taper=0.6, x=6.5, z=0.10, rotate_x=90, sym="none")["geom_id"]
    fuse = vk.add_fuselage("Fuselage", length=7.8, max_width=1.15, max_height=1.25)["geom_id"]
    vk.add_control_surface(htail, "Elevator", u_start=0.15, u_end=0.85, chord_frac=0.30, mode="pitch")
    vk.add_control_surface(vtail, "Rudder", u_start=0.15, u_end=0.85, chord_frac=0.30, mode="yaw")
    lifting = vk.geometry_set("Lifting", (wing, htail, vtail))
    vk.set_mass_props(wing, mass_kg=185.0, cg=(0.55, 0.0, 0.0))
    vk.set_mass_props(htail, mass_kg=28.0, cg=(0.25, 0.0, 0.0))
    vk.set_mass_props(vtail, mass_kg=22.0, cg=(0.25, 0.0, 0.5))
    vk.set_mass_props(fuse, mass_kg=565.0, cg=(2.25, 0.0, 0.0))
    vk.configure_vspaero(mode="vlm", GeomSet=-1, ThinGeomSet=lifting, RefFlag=0,
                         Sref=14.0, bref=11.2, cref=cref, Xcg=2.55, Ycg=0.0, Zcg=0.10,
                         Vinf=vinf, Rho=rho, MachStart=mach, ReCref=re_cref, WakeNumIter=12)
print("TURBOPROP_READY", round(rho, 6), round(mach, 6), round(re_cref, 1), lifting)
`.trim()
}

const EVTOL_SUPERSONIC_CODE = `
import openvsp as vsp, vspkit as vk
with vk.batch():
    body = vk.add_fuselage("DualModeFuse", length=5.2, max_width=0.95, max_height=1.0)["geom_id"]
    wing = vk.add_wing("DualWing", span=8.4, area=8.0, taper=0.5, sweep_le_deg=18.0, x=1.6, z=0.3)["geom_id"]
    rotor = vk.add_prop("LiftRotor", diameter=1.8, blades=3, x=1.8, y=1.5, z=0.6, normal="z")["geom_id"]
    s_hover = vk.geometry_set("HoverSet", (body, wing, rotor))
    s_cruise = vk.geometry_set("CruiseSet", (wing,))
    rotor_tilt = vsp.GetParm(rotor, "Y_Rel_Rotation", "XForm")
    p = vk.add_var_preset("FlightMode", {"hover": {rotor_tilt: 0.0}, "cruise": {rotor_tilt: -90.0}})
    m_hover = vk.add_mode("eVTOL_Hover", s_hover, vsp.SET_NONE, {p["id"]: p["settings"][0]["id"]})
    m_cruise = vk.add_mode("eVTOL_Cruise", vsp.SET_NONE, s_cruise, {p["id"]: p["settings"][1]["id"]})
print("DUAL_MODE_OK", m_hover["id"], m_cruise["id"])
`.trim()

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

  const context = await browser.newContext({ serviceWorkers: 'block', locale: 'en-US', viewport: { width: 1440, height: 900 } })
  const { page, pageErrors } = await openWebVspPage(context, pageUrl, { openAgent: false })

  // 0. Create clean Wing, configure VLM VSPAERO settings via Python console, and save /work/fltk_ref.vsp3 via FLTK File -> Save As...
  console.log('[E2E-2] 0. Configuring VLM Wing & saving clean /work/fltk_ref.vsp3 via FLTK File -> Save As...')
  await page.evaluate(() => window.__webvspEngine.request('POST', '/geoms', { type: 'WING' }))
  await page.getByTestId('console-open').click()
  const pyInput = page.locator('[data-testid="console-input"], #right-pane-python textarea').first()
  await pyInput.waitFor({ state: 'visible', timeout: 20_000 })
  await pyInput.fill([
    'import openvsp as vsp',
    'cid = vsp.GetVSPAEROSettingsID()',
    'for k, val in [("GeomSet", -1), ("ThinGeomSet", 0), ("RefFlag", 0), ("Sref", 100.0), ("bref", 50.0), ("cref", 5.0), ("Xcg", 0.0), ("MachStart", 0.1), ("MachEnd", 0.1), ("MachNpts", 1), ("CpSliceFlag", 0), ("WakeNumIter", 24), ("RootWakeNodes", 8), ("AlphaStart", 0.0), ("AlphaEnd", 4.0), ("AlphaNpts", 3)]:',
    '    p = vsp.FindParm(cid, k, "VSPAERO")',
    '    if p: vsp.SetParmVal(p, val)',
    'vsp.Update()',
    'print("VLM_CFG_OK")',
  ].join('\n'))
  await page.getByTestId('console-run').click()
  await page.locator('[data-testid="console-output"]').getByText('VLM_CFG_OK').waitFor({ timeout: 30_000 })
  const clickMenu = async (top, items) => {
    await page.locator('.m-menubar .menu', { hasText: top }).first().locator('button').first().click()
    for (const label of items) await page.getByRole('button', { name: label }).first().click()
  }
  await clickMenu('File', [/^Save As\.\.\./])
  await page.getByRole('textbox', { name: 'Workspace filename' }).fill('fltk_ref.vsp3')
  await page.getByRole('dialog').getByRole('button', { name: 'Save', exact: true }).click()
  await page.waitForFunction(() => /fltk_ref\.vsp3/.test(document.querySelector('.model-context')?.textContent ?? ''), { timeout: 20_000 })

  const agentBtn = page.getByTestId('agent-open')
  if (await agentBtn.getAttribute('aria-selected') !== 'true') await agentBtn.click({ force: true, timeout: 15_000 })
  const drawer = page.locator('[data-testid="agent-drawer"]')
  await drawer.waitFor({ state: 'visible', timeout: 30_000 })
  await delay(1500)

  // Capture active project & thread created by the UI
  let activeThreadId = null
  await page.route('**/api/agent3/threads/*/turns', async route => {
    const m = route.request().url().match(/\/api\/agent3\/threads\/([^/]+)\/turns/)
    if (m && route.request().method() === 'POST') activeThreadId = decodeURIComponent(m[1])
    await route.continue()
  })

  // Shared state across scripted tool calls
  const S = {}
  const steps = [
    // 0: Inspect live /work/fltk_ref.vsp3
    () => ['vsp_inspect', { action: 'live' }],
    // 1: Freeze clean /work/fltk_ref.vsp3 snapshot before FLTK VSPAERO runs
    r => ['workspace', { action: 'freeze_live', model_ref: r[0].data.model_ref }],
    // 2: NeuralFoil 2D airfoil -> Kulfan CST
    r => {
      S.fltkLiveRef = r[1].data.base_ref
      assert.ok(S.fltkLiveRef, `freeze_live failed: ${JSON.stringify(r[1])}`)
      return ['design_ledger', { action: 'airfoil', version: 0, airfoil: { name: 'naca2412', reynolds: 3.0e6, mach: 0.25, n_weights_per_side: 6 } }]
    },
    // 3: Freeze blank base
    r => {
      const af = r[2].data.airfoil_studies.at(-1)
      S.kulfan = af.kulfan_parameters
      S.ver = r[2].data.version
      assert.ok(af.summary.cl_max > 1.3 && af.summary.mach_dd > 0.65, `Bad airfoil summary: ${JSON.stringify(af.summary)}`)
      return ['workspace', { action: 'freeze_blank', name: 'blank' }]
    },
    // 4: Build 3D CST turboprop in one vk.batch() script
    r => {
      S.blankRef = r[3].data.base_ref
      return ['vsp_python', { snapshot_ref: S.blankRef, code: buildTurbopropCode(S.kulfan), label: 'TP_Baseline', decision_note: 'CST turboprop baseline' }]
    },
    // 5: Probe native comp_mass first for exact CG
    r => {
      S.tpRef = r[4].data.candidate_ref
      const tokens = r[4].data.stdout.trim().split('\n').find(l => l.startsWith('TURBOPROP_READY')).split(' ')
      S.rho = Number(tokens[1]); S.mach = Number(tokens[2]); S.reCref = Number(tokens[3]); S.lifting = Number(tokens[4])
      return ['vsp_analyze', { snapshot_ref: S.tpRef, options: { analysis: 'comp_mass', mass: { length_unit: 'm', mass_mode: 'stored', stored_mass_unit: 'kg' } } }]
    },
    // 6: Single-call parallel 4-analysis batch on frozen snapshot
    r => {
      const mp = r[5].data.digest.mass_properties
      S.cg = mp.cg
      assert.ok(mp.inertia_kg_length2?.Ixx > 0 && mp.inertia_kg_length2?.Iyy > 0 && mp.inertia_kg_length2?.Izz > 0, 'Missing 6-term MassProp inertia')
      return ['vsp_analyze', {
        snapshot_ref: S.tpRef,
        analyses: ['comp_mass', 'parasite_drag', 'vspaero_sweep', 'vspaero_stability'],
        options: {
          analysis: 'vspaero_sweep',
          conditions: { alpha_start_deg: -2.0, alpha_end_deg: 6.0, alpha_points: 5 },
          settings: {
            GeomSet: -1, ThinGeomSet: S.lifting, RefFlag: 0,
            Sref: 14.0, bref: 11.2, cref: 1.25,
            Xcg: S.cg[0], Ycg: S.cg[1], Zcg: S.cg[2],
            Vinf: 85.0, Rho: S.rho, MachStart: S.mach, ReCref: S.reCref, WakeNumIter: 12,
          },
          mass: { length_unit: 'm', mass_mode: 'stored', stored_mass_unit: 'kg' },
        },
        batch_options: {
          parasite_drag: { settings: { LengthUnit: 2, VelocityUnit: 1, AltLengthUnit: 1, FreestreamPropChoice: 0, Vinf: 85.0, Altitude: 3000.0, Sref: 14.0, RefFlag: 0, GeomSet: 0 } },
          vspaero_stability: { conditions: { alpha_start_deg: 2.0, alpha_end_deg: 2.0, alpha_points: 1 } },
        },
      }]
    },
    // 7: Update ledger with baseline + turboprop fuel mission + load cases
    r => {
      S.evMap = r[6].data.evidence_map
      assert.equal(Object.keys(S.evMap).length, 4, `Expected 4 batch evidence refs: ${JSON.stringify(S.evMap)}`)
      return ['design_ledger', {
        action: 'update', version: S.ver, baseline_ref: S.tpRef, length_unit: 'm', decision_note: 'Turboprop baseline MDO',
        mission: {
          name: 'Turboprop Regional', propulsion_type: 'fuel', engine_type: 'turboprop',
          fuel_available_kg: 185.0, bsfc_kg_kw_hr: 0.30, propulsive_efficiency: 0.82,
          reserve_fraction: 0.15, cl_max: 1.55, assumption_source: 'user_input + prior',
          segments: [{ name: 'cruise', kind: 'cruise', altitude_m: 3000, speed_m_s: 85, climb_m_s: 0, duration_s: 7200 }],
        },
        load_cases: [
          { name: 'empty', items: [] },
          { name: 'mtow', items: [{ mass_kg: 260.0, position_m: [S.cg[0], 0.0, S.cg[2]] }, { mass_kg: 185.0, position_m: [S.cg[0] + 0.1, 0.0, S.cg[2]] }] },
        ],
      }]
    },
    // 8: Unverified counterfactual guard — calling buildup WITHOUT vspaero_stability must NOT fabricate dynamics!
    r => {
      S.ver = r[7].data.version
      return ['design_ledger', {
        action: 'buildup', version: S.ver,
        evidence: { comp_mass: S.evMap.comp_mass, parasite_drag: S.evMap.parasite_drag, vspaero_sweep: S.evMap.vspaero_sweep },
        alpha_deg: 2.0, include_dynamics: true,
      }]
    },
    // 9: Re-run vspaero_stability at exact aft loaded CG from weight_balance
    r => {
      S.ver = r[8].data.version
      const dynUnv = r[8].data.dynamics
      assert.ok(!dynUnv || dynUnv.status === 'unverified', `Expected unverified dynamics without stability evidence: ${JSON.stringify(dynUnv)}`)
      const wbCases = r[8].data.weight_balance?.cases || []
      const aft = wbCases.reduce((best, c) => (!best || c.cg_m[0] > best.cg_m[0] ? c : best), null)?.cg_m
      assert.ok(Array.isArray(aft) && aft.length === 3, `Missing weight_balance aft CG: ${JSON.stringify(r[8].data.weight_balance)}`)
      return ['vsp_analyze', {
        snapshot_ref: S.tpRef,
        options: {
          analysis: 'vspaero_stability',
          conditions: { alpha_start_deg: 2, alpha_end_deg: 2, alpha_points: 1 },
          inputs: {
            Xcg: { type: 'double', values: [aft[0]] },
            Ycg: { type: 'double', values: [aft[1]] },
            Zcg: { type: 'double', values: [aft[2]] },
          },
        },
      }]
    },
    // 10: Full atomic buildup + dynamics + Class II/V-n loads_weight + mission_closure
    r => {
      assert.ok(r[9].ok && r[9].data.evidence?.artifact_ref, `Aft-CG stability failed: ${JSON.stringify(r[9])}`)
      const evWithAftStab = { ...S.evMap, vspaero_stability: r[9].data.evidence.artifact_ref }
      return ['design_ledger', {
        action: 'buildup', version: S.ver, evidence: evWithAftStab, alpha_deg: 2.0,
        include_dynamics: true, dynamics: { max_deflection_deg: 25.0 },
        loads: {
          aircraft_class: 'ga', category: 'normal', mtow_kg: 1245, sref_m2: 14.0, aspect_ratio: 8.96,
          taper_ratio: 0.55, t_c_ratio: 0.12, sweep_c4_deg: 1.5, fuselage_length_m: 7.8, fuselage_diameter_m: 1.2,
          htail_area_m2: 2.6, vtail_area_m2: 1.4, altitude_m: 3000, v_cruise_m_s: 85, cl_max: 1.55,
          fuel_mass_kg: 185, payload_mass_kg: 260,
        },
      }]
    },
    // 11: Constraint screen (populates wb-svg-constraint!)
    r => {
      assert.ok(r[10].ok, `Full buildup failed: ${JSON.stringify(r[10])}`)
      const d = r[10].data || {}
      S.ver = d.version ?? (S.ver + 1)
      return ['design_ledger', {
        action: 'screen', version: S.ver,
        conditions: [
          { name: 'cruise', altitude_m: 3000, speed_m_s: 85, climb_m_s: 0 },
          { name: 'climb', altitude_m: 0, speed_m_s: 45, climb_m_s: 5.0 },
        ],
        wing_loadings_pa: [500, 750, 1000, 1250, 1500], cl_max: 1.55, induced_factor: 0.044,
        thrust_weight_available: 0.28, assumption_source: 'user_input + native_cd0', options: { propulsion_type: 'fuel' },
      }]
    },
    // 12: Turboprop BSFC IPOPT Pareto + reverse-mode AD (populates wb-svg-pareto!)
    r => {
      assert.ok(r[11].ok, `Constraint screen failed: ${JSON.stringify(r[11])}`)
      S.ver = r[11].data?.version ?? (S.ver + 1)
      return ['design_ledger', {
        action: 'tradeoff', version: S.ver,
        study: {
          propulsion_type: 'fuel', engine_type: 'turboprop', altitude_m: 3000, speed_m_s: 85, duration_s: 7200,
          payload_mass_kg: 260, ar_bounds: [7.0, 12.0], ws_bounds: [700, 1600], cl_max: 1.55,
          thrust_weight_available: 0.28, oswald_e: 0.80, empty_weight_fraction: 0.56,
          propulsive_efficiency: 0.82, reserve_fraction: 0.15, bsfc_kg_kw_hr: 0.30, assumption_source: 'user_input',
        },
      }]
    },
    // 13: eVTOL dual-mode + supersonic build
    r => {
      assert.ok(r[12].ok, `Turboprop tradeoff failed: ${JSON.stringify(r[12])}`)
      S.ver = r[12].data?.version ?? (S.ver + 1)
      return ['vsp_python', { snapshot_ref: S.blankRef, code: EVTOL_SUPERSONIC_CODE, label: 'DualMode_eVTOL_WaveDrag' }]
    },
    // 14: Supersonic WaveDrag (Mach 1.4) on dual-mode geometry
    r => {
      S.dualRef = r[13].data.candidate_ref
      assert.ok(r[13].data.stdout.includes('DUAL_MODE_OK'))
      return ['vsp_analyze', {
        snapshot_ref: S.dualRef,
        options: { analysis: 'wave_drag', inputs: { Mach: { type: 'double', values: [1.4] } } },
      }]
    },
    // 15: eVTOL tradeoff verification
    r => {
      assert.ok(r[14].ok, `WaveDrag failed: ${JSON.stringify(r[14])}`)
      return ['design_ledger', {
        action: 'tradeoff', version: S.ver,
        study: {
          propulsion_type: 'evtol', altitude_m: 1000, speed_m_s: 55, duration_s: 2400,
          payload_mass_kg: 180, ar_bounds: [6.0, 11.0], ws_bounds: [400, 1100], cl_max: 1.5,
          thrust_weight_available: 0.35, oswald_e: 0.78, empty_weight_fraction: 0.52,
          propulsive_efficiency: 0.80, reserve_fraction: 0.20, battery_specific_energy_wh_kg: 260,
          hover_disk_loading_pa: 600, figure_of_merit: 0.75, hover_duration_s: 180,
          cd0: 0.025, assumption_source: 'user_input + evtol_prior',
        },
      }]
    },
    // 16: Electric fixed-wing tradeoff
    r => {
      assert.ok(r[15].ok, `eVTOL tradeoff failed: ${JSON.stringify(r[15])}`)
      S.ver = r[15].data?.version ?? (S.ver + 1)
      return ['design_ledger', {
        action: 'tradeoff', version: S.ver,
        study: {
          propulsion_type: 'electric', altitude_m: 1500, speed_m_s: 38, duration_s: 3600,
          payload_mass_kg: 25, ar_bounds: [8.0, 14.0], ws_bounds: [200, 700], cl_max: 1.45,
          thrust_weight_available: 0.25, oswald_e: 0.82, empty_weight_fraction: 0.45,
          propulsive_efficiency: 0.80, reserve_fraction: 0.15, battery_specific_energy_wh_kg: 260,
          cd0: 0.020, assumption_source: 'user_input + electric_prior',
        },
      }]
    },
    r => {
      assert.ok(r[16].ok, `Electric tradeoff failed: ${JSON.stringify(r[16])}`)
      S.ver = r[16].data?.version ?? (S.ver + 1)
      return null
    },
  ]

  provider.setPlan(receipts => {
    const fn = steps[receipts.length]
    return fn ? fn(receipts) : null
  })

  console.log('[E2E-2] 1. Running multi-propulsion Aero/MDO/Ledger closed loop (Turboprop + Electric + eVTOL + WaveDrag + FLTK polar)...')
  const composer = page.locator('[data-testid="agent-drawer"] textarea').first()
  await composer.fill('Execute E2E-2 multi-propulsion MDO closed loop.')
  await composer.press('Enter')
  for (let i = 0; i < 40 && !activeThreadId; i++) await delay(250)
  assert.ok(activeThreadId, 'Expected activeThreadId')
  const threadData = await waitForThreadDone(baseUrl, activeThreadId, 240_000)
  assert.equal(provider.errors.length, 0, `Scripted provider errors: ${provider.errors.join('; ')}`)
  const projectId = threadData.thread.project_id
  const tradeoffResults = (threadData.events || [])
    .filter(e => e.type === 'tool_result' && e.payload?.tool === 'ledger_tradeoff' && e.payload?.ok)
    .map(e => e.payload.data?.tradeoff)
  assert.equal(tradeoffResults.length, 3, `Expected 3 Pareto tradeoff results (turboprop/evtol/electric), got ${tradeoffResults.length}`)
  assert.ok(tradeoffResults[0]?.pareto_front?.length >= 3, 'Turboprop Pareto front too small')
  assert.ok((tradeoffResults[0]?.sensitivity?.ranked_sensitivities || []).some(s => s.variable === 'bsfc_kg_kw_hr'), 'Missing AD sensitivity on bsfc_kg_kw_hr')
  assert.ok(tradeoffResults[1]?.pareto_front?.length >= 2, 'eVTOL Pareto front too small')
  assert.ok(tradeoffResults[2]?.pareto_front?.length >= 2, 'Electric Pareto front too small')
  console.log(`[E2E-2]    PASS closed loop (project=${projectId}, pareto=[tp:${tradeoffResults[0].pareto_front.length}, evtol:${tradeoffResults[1].pareto_front.length}, elec:${tradeoffResults[2].pareto_front.length}])`)

  // Verify ALL 6 pure-SVG decision charts render non-empty SVG primitives in real Chromium!
  console.log('[E2E-2] 2. Verifying all 6 pure-SVG decision charts in Chromium LedgerPanel...')
  const ledgerTab = page.locator('[data-testid="agent-drawer"] button:has-text("账本"), [data-testid="agent-drawer"] button:has-text("Ledger")').first()
  await ledgerTab.click()
  await page.locator('[data-testid="wb-ledger-refresh"]').click()
  await delay(1000)
  const expectedCharts = ['wb-svg-constraint', 'wb-svg-spanwise', 'wb-svg-vn', 'wb-svg-cg-sm', 'wb-svg-dynamics', 'wb-svg-pareto']
  for (const tid of expectedCharts) {
    const chart = page.locator(`[data-testid="${tid}"] svg`).first()
    await chart.waitFor({ state: 'visible', timeout: 15_000 })
    const shapes = await chart.locator('path, circle, line, rect, polygon, polyline').count()
    assert.ok(shapes >= 3, `SVG chart ${tid} rendered only ${shapes} primitives`)
    console.log(`[E2E-2]    PASS ${tid}: ${shapes} SVG primitives`)
  }

  // 2b. Real traditional FLTK GUI VSPAERO sweep -> cryptographic polar_path import (0 extra solver launches)
  console.log('[E2E-2] 2b. Running real FLTK GUI VSPAERO sweep & zero-solver cryptographic polar_path import...')
  await clickMenu('Analysis', [/^Aero/, /^VSPAERO\.\.\./])
  const launchBtn = page.getByRole('button', { name: 'Launch Solver', exact: true })
  await launchBtn.waitFor({ timeout: 30_000 })
  await launchBtn.click()
  const wsBtn = page.getByTestId('workspace-open')
  if (await wsBtn.getAttribute('aria-selected') !== 'true') await wsBtn.click({ force: true })
  await page.locator('#right-pane-workspace').waitFor({ state: 'visible', timeout: 20_000 })
  await page.waitForFunction(() => {
    const txt = document.querySelector('#right-pane-workspace')?.textContent ?? ''
    return txt.includes('fltk_ref.polar') && txt.includes('fltk_ref.adb')
  }, { timeout: 120_000 })
  await delay(500)
  await agentBtn.click({ force: true })
  await drawer.waitFor({ state: 'visible', timeout: 20_000 })
  const chatTab = page.locator('[data-testid="agent-drawer"] button:has-text("对话"), [data-testid="agent-drawer"] button:has-text("Chat")').first()
  if (await chatTab.count()) await chatTab.click({ force: true })
  provider.setPlan(receipts => {
    if (receipts.length === 0) return ['vsp_analyze', { snapshot_ref: S.fltkLiveRef, polar_path: '/work/fltk_ref.polar' }]
    assert.ok(receipts[0].ok && receipts[0].data.evidence?.artifact_ref, `FLTK polar import failed: ${JSON.stringify(receipts[0])}`)
    assert.equal(receipts[0].data.solver_launches, 0, `FLTK polar import should not launch solver: ${JSON.stringify(receipts[0])}`)
    assert.equal(receipts[0].data.source, 'fltk_workspace_import')
    return null
  })
  const prevEvents = (threadData.events || []).length
  const composer2 = page.locator('[data-testid="agent-drawer"] textarea').first()
  await composer2.fill('Import traditional FLTK /work/fltk_ref.polar as immutable evidence.')
  await composer2.press('Enter')
  const deadline2 = Date.now() + 60_000
  let fltkImported = false
  while (Date.now() < deadline2) {
    const td2 = await apiJson(baseUrl, `/api/agent3/threads/${encodeURIComponent(activeThreadId)}`)
    const newEvs = (td2.events || []).slice(prevEvents)
    if (newEvs.some(e => e.type === 'tool_result' && e.payload?.tool === 'vsp_analyze' && e.payload?.ok && e.payload?.data?.source === 'fltk_workspace_import')) {
      fltkImported = true
    }
    if (fltkImported && ['idle', 'completed'].includes(td2.thread.status)) break
    if (td2.thread.status === 'failed') break
    await delay(500)
  }
  assert.equal(provider.errors.length, 0, `Scripted provider errors in Turn 2: ${provider.errors.join('; ')}`)
  assert.ok(fltkImported, 'Expected fltk_workspace_import evidence receipt')
  console.log('[E2E-2]    PASS real FLTK GUI VSPAERO sweep + cryptographic /work/fltk_ref.polar import (solver_launches=0)')

  // 3. Verify persisted full ledger & coupled DAG invalidation on mission parameter change
  console.log('[E2E-2] 3. Verifying persisted ledger closure & coupled DAG invalidation...')
  const beforeInv = await apiJson(baseUrl, `/api/agent3/ledger?project_id=${encodeURIComponent(projectId)}`)
  assert.equal(beforeInv.buildup?.status, 'pass', JSON.stringify(beforeInv.buildup))
  assert.equal(beforeInv.dynamics?.status, 'pass', JSON.stringify(beforeInv.dynamics))
  assert.ok(beforeInv.dynamics.overall_mil_level <= 2, `Unexpected MIL level: ${beforeInv.dynamics.overall_mil_level}`)
  assert.equal(beforeInv.loads_weight?.status, 'pass', JSON.stringify(beforeInv.loads_weight))
  assert.equal(beforeInv.mission_closure?.status, 'pass', JSON.stringify(beforeInv.mission_closure))
  const afterInv = await apiJson(baseUrl, `/api/agent3/ledger/update?project_id=${encodeURIComponent(projectId)}`, {
    method: 'POST',
    body: JSON.stringify({
      version: beforeInv.version,
      mission: { ...beforeInv.mission, fuel_available_kg: 140.0 },
    }),
  })
  assert.notEqual(afterInv.mission_closure?.status, 'pass', 'Expected mission_closure invalidation after fuel change')
  assert.deepEqual(pageErrors, [], `Unexpected page errors: ${pageErrors.join('; ')}`)
  console.log(`[E2E-2]    PASS coupled DAG invalidation (mission_closure -> ${afterInv.mission_closure?.status ?? 'cleared'})`)
  console.log(`[E2E-2] ALL CHECKS PASSED in ${((performance.now() - t0) / 1000).toFixed(1)}s`)
} finally {
  await browser.close()
  await provider.close()
}
