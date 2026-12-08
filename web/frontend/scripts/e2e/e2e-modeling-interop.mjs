#!/usr/bin/env node
/**
 * Golden E2E 1 — Modeling, Native Interop & Manual-Edit Delta Sensing
 * (Also serves as the CI Docker smoke suite via WEBVSP_TEST_PAGE + WEBVSP_TEST_PROD=1)
 *
 * Verifies in real Chromium + OpenVSP 3.55.0 WASM + Pyodide (zero mocks):
 *  1. Free-topology construction with Kulfan CST airfoil (ContLERad=0 + TE_Close_Thick_Chord),
 *     AdvLink, VarPreset, ModeMgr, .des round-trip, and vk.batch() cross-thread compression + error recovery.
 *  2. Traditional Python console (window.__runPython) 1:1 reproduction & independent fresh-WASM reopen.
 *  3. Existing large multi-component model (Boeing_777-9x_ref.vsp3) native inspection, sets & child IDs.
 *  4. FLTK / 3D manual edit < 500 B automatic delta sensing (0 RPC when unchanged; exact parm delta on edit).
 */
import assert from 'node:assert/strict'
import { readFile } from 'node:fs/promises'
import { setTimeout as delay } from 'node:timers/promises'
import { assertLocalTarget, launchBrowser, openWebVspPage, reopenInFreshWasm } from './_helpers.mjs'

const pageUrl = process.env.WEBVSP_TEST_PAGE ?? 'http://127.0.0.1:8090'
assertLocalTarget(pageUrl)

const MODEL_SCRIPT = `
import json
import openvsp as vsp
import vspkit as vk

kulfan = {
    "upper_weights": [0.1766, 0.1938, 0.2243, 0.1766, 0.2120, 0.2038],
    "lower_weights": [-0.1678, -0.1117, -0.0968, -0.0900, -0.0759, -0.0748],
    "TE_thickness": 0.00258,
    "leading_edge_weight": 0.0409,
}

with vk.batch():
    body = vk.add_fuselage("InteropFuse", length=6.8, max_width=1.15, max_height=1.25)["geom_id"]
    wing = vk.add_wing("InteropWing", span=10.4, area=12.8, taper=0.52,
                       sweep_le_deg=3.0, dihedral_deg=2.5, x=2.1, z=0.45, airfoil=kulfan)["geom_id"]
    htail = vk.add_wing("InteropHTail", span=3.4, area=2.2, taper=0.60, x=5.9, z=-0.10, airfoil="0012")["geom_id"]
    vtail = vk.add_wing("InteropVTail", span=1.45, area=1.25, taper=0.55, x=5.8, z=0.15,
                        rotate_x=90, sym="none", airfoil="0012")["geom_id"]
    vk.add_control_surface(wing, "Aileron", u_start=0.58, u_end=0.86, chord_frac=0.25, mode="roll")
    vk.add_control_surface(htail, "Elevator", u_start=0.15, u_end=0.85, chord_frac=0.30, mode="pitch")
    vk.set_mass_props(body, mass_kg=420.0, cg=(2.6, 0.0, 0.0))
    vk.set_mass_props(wing, mass_kg=160.0, cg=(0.4, 0.0, 0.0))
    vk.set_mass_props(htail, mass_kg=22.0, cg=(0.2, 0.0, 0.0))
    vk.set_mass_props(vtail, mass_kg=18.0, cg=(0.25, 0.0, 0.45))

# Verify CST ContLERad=0 & TE_Close_Thick_Chord readback on MainWing root XSec
xsec_surf = vsp.GetXSecSurf(wing, 0)
root_xsec = vsp.GetXSec(xsec_surf, 1)
assert vsp.GetXSecShape(root_xsec) == 13, f"Expected XS_CST_AIRFOIL (13), got {vsp.GetXSecShape(root_xsec)}"
cont_le = vsp.FindParm(root_xsec, "ContLERad", "XSecCurve")
te_close = vsp.FindParm(root_xsec, "TE_Close_Thick_Chord", "XSecCurve")
if cont_le:
    assert abs(vsp.GetParmVal(cont_le)) < 1e-6, f"ContLERad expected 0, got {vsp.GetParmVal(cont_le)}"
if te_close:
    assert vsp.GetParmVal(te_close) >= 0.0

# AdvLink + VarPreset + ModeMgr + .des round-trip
span_p = vsp.FindParm(wing, "TotalSpan", "WingGeom")
ht_span_p = vsp.FindParm(htail, "TotalSpan", "WingGeom")
vk.add_adv_link("TailSpanCouple", {"ws": span_p}, {"hs": ht_span_p}, "hs = 0.33 * ws;")
preset = vk.add_var_preset("MissionPose", {"nominal": {span_p: 10.4}, "extended": {span_p: 11.0}})
nom_id = preset["settings"][0]["id"]
lifting = vk.geometry_set("Lifting", (wing, htail, vtail))
mode = vk.add_mode("CruiseVLM", vsp.SET_NONE, lifting, {preset["id"]: nom_id})
vk.apply_var_preset(preset["id"], nom_id)
vk.configure_vspaero(mode="vlm", GeomSet=-1, ThinGeomSet=lifting, RefFlag=0,
                     Sref=12.8, bref=10.4, cref=1.23, Xcg=2.55, Ycg=0.0, Zcg=0.1,
                     Vinf=80.0, Rho=0.909, MachStart=0.243, ReCref=5.3e6, WakeNumIter=8)
vk.bind_vspaero_mode(mode["id"])
vsp.AddDesignVar(span_p, vsp.XDDM_VAR)
written = vk.write_des("/work/interop.des")
reread = vk.read_des("/work/interop.des")
assert abs(written[span_p] - 10.4) < 1e-4 and abs(reread[span_p] - 10.4) < 1e-4
print(json.dumps({"wing": wing, "body": body, "htail": htail, "vtail": vtail, "lifting": lifting, "mode": mode["id"]}))
`.trim()

const t0 = performance.now()
const browser = await launchBrowser()
try {
  const context = await browser.newContext({ serviceWorkers: 'block', viewport: { width: 1440, height: 900 } })
  const { page, pageErrors } = await openWebVspPage(context, pageUrl, { query: '?python=1&viewport=off' })

  // 1) Isolated vk.batch() + CST + AdvLink + VarPreset + ModeMgr + .des + error recovery
  console.log('[E2E-1] 1. Running isolated vk.batch() + CST + AdvLink/VarPreset/Mode/.des + error recovery...')
  const iso = await page.evaluate(async code => {
    const api = window.__webvspIsolated
    const blank = await api.captureBlankDesignBase()
    const tBatch = performance.now()
    const built = await api.runIsolatedPython({ bytes: blank.bytes, name: 'interop-batch' }, code, 'interop-batch', {
      max_solver_launches: 0, solver: false, timeoutMs: 120_000,
    })
    const batchMs = Math.round(performance.now() - tBatch)
    // Error recovery: intentional bad script must fail cleanly without poisoning subsequent calls
    let errCaught = false
    try {
      await api.runIsolatedPython({ bytes: built.bytes, name: 'bad-write' },
        'import openvsp as vsp\nvsp.SetParmVal("NONEXISTENT_PARM_ID", 99.0)\nraise ValueError("expected-failure")',
        'bad-write', { max_solver_launches: 0, solver: false, timeoutMs: 60_000 })
    } catch { errCaught = true }
    // Verify engine still healthy right after failure
    const after = await api.inspectIsolatedDesign({ bytes: built.bytes, name: 'interop-batch' }, { include: ['sets'], offset: 0, limit: 20 })
    let text = ''
    for (const b of built.bytes) text += String.fromCharCode(b)
    return {
      batchMs, errCaught, b64: btoa(text), sha: built.snapshotSha256,
      ids: JSON.parse(built.stdout.trim().split('\n').at(-1)),
      geomCount: after.geometries.length, sets: after.sets,
    }
  }, MODEL_SCRIPT)
  assert.equal(iso.errCaught, true, 'Invalid Python script should fail cleanly')
  assert.equal(iso.geomCount, 4, `Expected 4 geometries, got ${iso.geomCount}`)
  console.log(`[E2E-1]    PASS isolated build (${iso.batchMs} ms, sha=${iso.sha.slice(0, 12)}, geoms=${iso.geomCount}) + error recovery`)

  // Independent fresh-WASM reopen oracle check
  const reopenedIso = await reopenInFreshWasm(context, pageUrl, iso.b64, { includeLinks: true })
  assert.equal(reopenedIso.geometry_count, 4)
  const isoWing = reopenedIso.geometries.find(g => g.name === 'InteropWing')
  assert.ok(isoWing && Math.abs(isoWing.parms.TotalArea - 12.8) < 1e-4, `Wing TotalArea mismatch: ${JSON.stringify(isoWing)}`)
  assert.ok(isoWing.airfoils.some(a => a.shape === 13 && a.cst?.upper?.length >= 6), 'CST airfoil weights missing on reopen')
  assert.ok(reopenedIso.adv_links >= 1, `Expected AdvLink >= 1, got ${reopenedIso.adv_links}`)
  assert.ok(reopenedIso.control_groups.some(c => c.name === 'Aileron') && reopenedIso.control_groups.some(c => c.name === 'Elevator'))
  console.log(`[E2E-1]    PASS independent OpenVSP 3.55.0 reopen (CST shape=13, AdvLinks=${reopenedIso.adv_links}, controls=${reopenedIso.control_groups.length})`)

  // 2) Traditional Python Console 1:1 reproduction + independent reopen
  console.log('[E2E-1] 2. Reproducing exact script 1:1 in traditional Python console...')
  await page.waitForFunction(() => Boolean(window.__runPython), null, { timeout: 60_000 })
  const consoleB64 = await page.evaluate(async code => {
    const out = await window.__runPython(`import openvsp as vsp\nvsp.ClearVSPModel()\n${code}\nvsp.WriteVSPFile("/work/console_repro.vsp3")\nTrue`)
    if (out !== true) throw new Error(`Traditional console returned ${String(out)}`)
    return await window.__webvspFileIO.read('/work/console_repro.vsp3')
  }, MODEL_SCRIPT)
  const reopenedConsole = await reopenInFreshWasm(context, pageUrl, consoleB64)
  assert.equal(reopenedConsole.geometry_count, 4)
  const conWing = reopenedConsole.geometries.find(g => g.name === 'InteropWing')
  assert.ok(conWing && Math.abs(conWing.parms.TotalArea - isoWing.parms.TotalArea) < 1e-6)
  assert.ok(Math.abs(conWing.parms.TotalSpan - isoWing.parms.TotalSpan) < 1e-6)
  console.log('[E2E-1]    PASS traditional Python console 1:1 reproduction & independent reopen')

  // 3) Existing large multi-component model (Boeing_777-9x_ref.vsp3) inspection + sets + child IDs
  console.log('[E2E-1] 3. Verifying existing large model (Boeing_777-9x_ref.vsp3) inspection & sets...')
  const b777B64 = (await readFile(new URL('../../public/starters/Boeing_777-9x_ref.vsp3', import.meta.url))).toString('base64')
  const b777Check = await page.evaluate(async b64 => {
    const api = window.__webvspIsolated
    const bytes = Uint8Array.from(atob(b64), c => c.charCodeAt(0))
    const tree = await api.inspectIsolatedDesign({ bytes, name: 'b777' }, { include: ['sets'], offset: 0, limit: 50 })
    const wings = tree.geometries.filter(g => /wing/i.test(g.type))
    const detail = await api.inspectIsolatedDesign({ bytes, name: 'b777' }, {
      geometry_id: wings[0].id, include: ['sets', 'children'],
      parameter_names: ['TotalProjectedSpan', 'TotalArea'], offset: 0, limit: 20,
    })
    return { geomCount: tree.geometries.length, setCount: tree.sets.length, wingSpan: detail.parameters?.find(p => p.name === 'TotalProjectedSpan')?.value }
  }, b777B64)
  assert.ok(b777Check.geomCount >= 5 && b777Check.setCount >= 1 && b777Check.wingSpan > 0, JSON.stringify(b777Check))
  console.log(`[E2E-1]    PASS Boeing_777-9x_ref.vsp3 (geoms=${b777Check.geomCount}, sets=${b777Check.setCount}, span=${b777Check.wingSpan.toFixed(2)})`)

  // 4) FLTK / 3D Manual Edit < 500 B Automatic Delta Sensing
  console.log('[E2E-1] 4. Verifying FLTK/3D manual edit < 500 B automatic delta sensing...')
  // Agent copilot is visible by default in Studio v4.1; ensure agent-drawer & manualEditDiff hook are ready
  const drawer = page.locator('[data-testid="agent-drawer"]')
  if (!await drawer.isVisible().catch(() => false)) {
    const btn = page.locator('[data-testid="agent-open"], button[title*="Agent"], button[aria-label*="Agent"], [data-testid="toggle-agent"], button:has-text("Agent")').first()
    if (await btn.count()) await btn.click()
  }
  await page.waitForFunction(() => Boolean(window.__webvspManualEditDiff), null, { timeout: 30_000 })
  const spanInfo = await page.evaluate(async () => {
    const model = await window.__webvspEngine.request('GET', '/model')
    const w = model.geoms.find(g => g.name === 'InteropWing') || model.geoms.find(g => g.type === 'WING')
    const ids = await window.__webvspEngine.request('GET', `/geoms/${w.id}/parms`)
    for (const id of ids) {
      const p = await window.__webvspEngine.request('GET', `/geoms/${w.id}/parms/${id}`)
      if (p?.name === 'TotalSpan') return { parmId: p.id, oldVal: p.value }
    }
    throw new Error('TotalSpan parm not found')
  })
  const zeroDiff = await page.evaluate(async () => {
    await window.__webvspManualEditDiff.syncBaseline()
    return await window.__webvspManualEditDiff.captureDiff()
  })
  assert.equal(zeroDiff, undefined, `Expected undefined diff when unedited, got ${JSON.stringify(zeroDiff)}`)

  const targetSpan = Number((spanInfo.oldVal + 1.5).toFixed(2))
  const manualDiff = await page.evaluate(async ({ parmId, target }) => {
    await window.__webvspEngine.request('PUT', `/parms/${parmId}`, { value: target })
    await new Promise(r => setTimeout(r, 500))
    return await window.__webvspManualEditDiff.captureDiff()
  }, { parmId: spanInfo.parmId, target: targetSpan })
  assert.ok(manualDiff, 'Expected structured manual_edit_diff after TotalSpan edit')
  const diffBytes = new TextEncoder().encode(JSON.stringify(manualDiff)).length
  assert.ok(diffBytes < 500, `manual_edit_diff exceeded 500 B: ${diffBytes} B`)
  const changed = manualDiff.changed_parms || []
  const hit = changed.find(p => p.parm === 'TotalSpan' || p.parm === 'Span')
  assert.ok(hit && hit.val > hit.old, `Expected Span/TotalSpan delta in diff: ${JSON.stringify(manualDiff)}`)
  await delay(100)
  console.log(`[E2E-1]    PASS manual edit diff (${diffBytes} B < 500 B, truncated=${manualDiff.truncated ?? 0}): ${hit.geom_name}.${hit.parm} ${hit.old} -> ${hit.val}`)

  // 5) Studio UI Contracts: PinParamPicker lock + RelayBar chip + Modes + Command Palette + Split FLTK + Responsive
  console.log('[E2E-1] 5. Verifying Studio PinParamPicker, layout modes, Command Palette, Split FLTK & responsive...')
  await page.locator('.geom-row', { hasText: 'InteropWing' }).first().click()
  await page.locator('[data-testid="pin-param-picker-btn"]').click()
  await page.locator('[data-testid="pin-param-search"]').waitFor({ state: 'visible', timeout: 10_000 })
  await page.locator('[data-testid="pin-param-search"]').fill('TotalSpan')
  const pinRow = page.locator('.pin-picker-row[data-parm-name="TotalSpan"]').first()
  await pinRow.waitFor({ state: 'visible', timeout: 10_000 })
  await pinRow.click()
  await page.keyboard.press('Escape')
  await page.locator('[data-testid="relay-bar"] .inline-ctx-chip.is-pinned').first().waitFor({ state: 'visible', timeout: 10_000 })

  await page.locator('.studio-mode-seg button', { hasText: /^Design$|^设计$/ }).click()
  await page.locator('[data-testid="fltk-inspector"]').waitFor({ state: 'visible', timeout: 10_000 })
  await page.locator('.studio-mode-seg button', { hasText: /^Aero$|^气动$/ }).click()
  await page.locator('[data-testid="constraints-polar-pane"]').waitFor({ state: 'visible', timeout: 10_000 })
  await page.locator('.studio-mode-seg button', { hasText: /^Co-Design$|^协同$/ }).click()

  await page.locator('.studio-cmd-trigger').click()
  await page.locator('.cmd-input').waitFor({ state: 'visible', timeout: 5_000 })
  await page.locator('.cmd-item', { hasText: /Studio gray|中灰影棚/ }).first().click()
  assert.equal(await page.locator('[data-testid="studio-viewport"]').getAttribute('data-vp-bg'), 'studio')

  await page.locator('[data-testid="right-tab-split"]').click()
  await page.locator('[data-testid="agent-drawer"]').waitFor({ state: 'visible' })
  await page.locator('[data-testid="fltk-inspector"]').waitFor({ state: 'visible' })
  const fltkBox = await page.locator('.studio-right-pane.is-split-fltk').boundingBox()
  assert.ok(fltkBox && fltkBox.width >= 440, `Expected Split FLTK pane width >= 440px, got ${fltkBox?.width}`)

  await page.setViewportSize({ width: 1280, height: 800 })
  await delay(250)
  assert.equal(await page.locator('.studio-right-pane.is-split-fltk').count(), 0, 'Split should auto-disable below 1360px')
  await page.setViewportSize({ width: 820, height: 800 })
  await delay(250)
  const overflow = await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth)
  assert.ok(overflow <= 2, `Unexpected horizontal overflow at 820px: ${overflow}px`)
  await page.setViewportSize({ width: 1440, height: 900 })

  assert.deepEqual(pageErrors, [], `Unexpected page errors: ${pageErrors.join('; ')}`)
  console.log('[E2E-1]    PASS Studio PinParamPicker + modes + Command Palette + Split FLTK + responsive')
  console.log(`[E2E-1] ALL CHECKS PASSED in ${((performance.now() - t0) / 1000).toFixed(1)}s`)
} finally {
  await browser.close()
}
