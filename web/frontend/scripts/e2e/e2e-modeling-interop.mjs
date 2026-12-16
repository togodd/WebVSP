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
import math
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
    fuse_sections = vk.fuselage_stations(body, sample_count=24)
    stations = fuse_sections["stations"]
    assert fuse_sections["coordinate_frame"] == "geometry_local (not world coordinates)"
    assert len(stations) >= 4 and all(len(station["sample_points_local"]) == 24 for station in stations)
    assert all(station["bounds_local"]["min"][2] <= station["lower_surface_point_local"][2] <= station["bounds_local"]["max"][2]
               for station in stations)
    wing = vk.add_wing("InteropWing", span=10.4, area=12.8, taper=0.52,
                       sweep_le_deg=3.0, dihedral_deg=2.5, x=2.1, z=0.45, airfoil=kulfan)["geom_id"]
    original_profile = vk.airfoil_profile(wing)
    resized = vk.set_wing_area(wing, 14.4)
    actual = resized["after"]
    assert abs(actual["TotalArea"] - 14.4) < 1e-8 and abs(actual["TotalSpan"] - 10.4) < 1e-8
    assert abs(actual["TotalAR"] - actual["TotalProjectedSpan"] ** 2 / 14.4) < 1e-8
    assert actual["TotalAR"] < actual["span_squared_over_area"]
    summary = vk.model_summary()["wing"]
    assert summary["span_squared_over_area"] == actual["span_squared_over_area"]
    assert summary["mac"] == actual["MAC"] and summary["mac"] != summary["total_chord"]
    panel = resized["panels"]["XSec_1"]
    assert abs(panel["Root_Chord"] - 2 * 14.4 / (10.4 * 1.52)) < 1e-8
    assert abs(panel["Tip_Chord"] / panel["Root_Chord"] - 0.52) < 1e-8
    assert vk.airfoil_profile(wing) == original_profile
    vk.set_wing_area(wing, 12.8)
    htail = vk.add_wing("InteropHTail", span=3.4, area=2.2, taper=0.60, x=5.9, z=-0.10, airfoil="0012")["geom_id"]
    vtail = vk.add_wing("InteropVTail", span=1.45, area=1.25, taper=0.55, x=5.8, z=0.15,
                        rotate_x=90, sym="none", airfoil="0012")["geom_id"]
    vk.add_control_surface(wing, "Aileron", u_start=0.58, u_end=0.86, chord_frac=0.25, mode="roll")
    vk.add_control_surface(htail, "Elevator", u_start=0.15, u_end=0.85, chord_frac=0.30, mode="pitch")
    vk.set_mass_props(body, mass_kg=420.0, cg=(2.6, 0.0, 0.0))
    vk.set_mass_props(wing, mass_kg=160.0, cg=(0.4, 0.0, 0.0))
    vk.set_mass_props(htail, mass_kg=22.0, cg=(0.2, 0.0, 0.0))
    cg_names = ("CGx", "CGy", "CGz")
    prior_local_cg = [vsp.GetParmVal(vsp.FindParm(htail, name, "Mass_Props")) for name in cg_names]
    mass_only_update = vk.set_mass_props(htail, mass_kg=22.0)
    assert all(abs(a - b) < 1e-9 for a, b in zip(mass_only_update["cg"], prior_local_cg, strict=True))
    assert all(abs(vsp.GetParmVal(vsp.FindParm(htail, name, "Mass_Props")) - value) < 1e-9
               for name, value in zip(cg_names, prior_local_cg, strict=True))
    vk.set_mass_props(vtail, mass_kg=18.0, cg=(0.25, 0.0, 0.45))

fuse_sections = vk.fuselage_stations(body, sample_count=24)
stations = fuse_sections["stations"]
strut = vk.add_strut_between("InteropStrut", [1.0, 0.4, -0.2], [1.35, 0.8, 0.15], 0.06)
strut_readback = vk.geometry_readback(strut["geom_id"])
assert abs(strut["centerline_length"] - ((0.35**2 + 0.4**2 + 0.35**2) ** 0.5)) < 1e-6
assert strut_readback["bbox"]["min"][0] <= 1.0 and strut_readback["bbox"]["max"][0] >= 1.35
assert strut_readback["bbox"]["min"][1] <= 0.4 and strut_readback["bbox"]["max"][1] >= 0.8
assert strut_readback["bbox"]["min"][2] <= -0.2 and strut_readback["bbox"]["max"][2] >= 0.15
assert fuse_sections["coordinate_frame"] == "geometry_local (not world coordinates)"
assert len(stations) >= 4 and all(len(station["sample_points_local"]) == 24 for station in stations)
assert all(station["bounds_local"]["min"][2] <= station["lower_surface_point_local"][2] <= station["bounds_local"]["max"][2]
           for station in stations)

# Independent OpenVSP surface-point readback covers diagonal, vertical, and reverse-X axes.
for index, (start, end) in enumerate([
    ([1.0, 0.4, -0.2], [1.35, 0.8, 0.15]),
    ([0.0, 0.0, 0.0], [0.0, 0.0, 1.0]),
    ([3.0, 0.2, 0.5], [2.0, 0.5, 0.8]),
    ([0.0, 0.0, 0.0], [1.0, 0.0, 0.0]),
]):
    probe = vk.add_strut_between("StrutAxisProbe" + str(index), start, end, 0.04)
    actual_start = list(vsp.CompPnt01(probe["geom_id"], 0, 0.0, 0.0))
    actual_end = list(vsp.CompPnt01(probe["geom_id"], 0, 1.0, 0.0))
    assert all(abs(actual - expected) < 1e-5 for actual, expected in zip(actual_start, start, strict=True)), (start, actual_start)
    assert all(abs(actual - expected) < 1e-5 for actual, expected in zip(actual_end, end, strict=True)), (end, actual_end)
    vsp.DeleteGeom(probe["geom_id"])
parent = vk.add_fuselage("StrutParentProbe", length=5, max_width=2, max_height=2,
                         x=10, y=20, z=30, rotate_x=15, rotate_y=10, rotate_z=20)["geom_id"]
parent_start = [1.0, 2.0, 3.0]
parent_end = [2.0, 3.0, 4.0]
child = vk.add_strut_between("StrutParentChildProbe", parent_start, parent_end, 0.04, parent=parent)
def expected_parent_world(point):
    x, y, z = point
    rz, ry, rx = (math.radians(value) for value in (20, 10, 15))
    x, y = math.cos(rz) * x - math.sin(rz) * y, math.sin(rz) * x + math.cos(rz) * y
    x, z = math.cos(ry) * x + math.sin(ry) * z, -math.sin(ry) * x + math.cos(ry) * z
    y, z = math.cos(rx) * y - math.sin(rx) * z, math.sin(rx) * y + math.cos(rx) * z
    return [10 + x, 20 + y, 30 + z]
for actual, expected in zip(child["centerline_readback_world"].values(),
                            (expected_parent_world(parent_start), expected_parent_world(parent_end)), strict=True):
    assert all(abs(a - e) < 1e-5 for a, e in zip(actual, expected, strict=True)), (actual, expected)
vsp.DeleteGeom(child["geom_id"])
vsp.DeleteGeom(parent)
vsp.Update()

# The full fuselage catalogue crosses the small synchronous response limit.
rows = vk.find_parms(body)
assert len(json.dumps(rows, separators=(",", ":")).encode()) > 65536
assert [r["id"] for r in rows] == list(vsp.GetGeomParmIDs(body))
point_mass = vsp.FindParm(body, "PointMass", "Mass_Props")
assert next(r["value"] for r in rows if r["id"] == point_mass) == vsp.GetParmVal(point_mass)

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
print(json.dumps({"wing": wing, "body": body, "htail": htail, "vtail": vtail, "lifting": lifting, "mode": mode["id"], "strut_rotation_deg": strut["rotation_deg"]}))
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
      strutRotationDeg: { X: Math.atan2(0.4, -0.35) * 180 / Math.PI, Y: Math.atan2(Math.hypot(0.4, 0.35), 0.35) * 180 / Math.PI, Z: 0 },
    }
  }, MODEL_SCRIPT)
  assert.equal(iso.errCaught, true, 'Invalid Python script should fail cleanly')
  assert.equal(iso.geomCount, 5, `Expected 5 geometries, got ${iso.geomCount}`)
  console.log(`[E2E-1]    PASS isolated build (${iso.batchMs} ms, sha=${iso.sha.slice(0, 12)}, geoms=${iso.geomCount}) + error recovery`)

  // Independent fresh-WASM reopen oracle check
  const reopenedIso = await reopenInFreshWasm(context, pageUrl, iso.b64, {
    includeLinks: true, includePodCenterlineEndpoints: true,
    extraParmNames: ['CGx', 'CGy', 'CGz', 'X_Rel_Rotation', 'Y_Rel_Rotation', 'Z_Rel_Rotation'],
  })
  assert.equal(reopenedIso.geometry_count, 5)
  const isoWing = reopenedIso.geometries.find(g => g.name === 'InteropWing')
  assert.ok(isoWing && Math.abs(isoWing.parms.TotalArea - 12.8) < 1e-4, `Wing TotalArea mismatch: ${JSON.stringify(isoWing)}`)
  assert.ok(isoWing.airfoils.some(a => a.shape === 13 && a.cst?.upper?.length >= 6), 'CST airfoil weights missing on reopen')
  assert.ok(reopenedIso.adv_links >= 1, `Expected AdvLink >= 1, got ${reopenedIso.adv_links}`)
  assert.ok(reopenedIso.control_groups.some(c => c.name === 'Aileron') && reopenedIso.control_groups.some(c => c.name === 'Elevator'))
  const reopenedStrut = reopenedIso.geometries.find(g => g.name === 'InteropStrut')
  assert.ok(reopenedStrut, 'Strut missing after independent reopen')
  assert.ok(Math.abs(reopenedStrut.parms.X_Rel_Rotation - iso.strutRotationDeg.X) < 1e-6)
  assert.ok(Math.abs(reopenedStrut.parms.Y_Rel_Rotation - iso.strutRotationDeg.Y) < 1e-6)
  assert.ok(Math.abs(reopenedStrut.parms.Z_Rel_Rotation - iso.strutRotationDeg.Z) < 1e-6)
  for (const [actual, expected] of [
    [reopenedStrut.centerline_endpoints.start, [1.0, 0.4, -0.2]],
    [reopenedStrut.centerline_endpoints.end, [1.35, 0.8, 0.15]],
  ]) {
    assert.ok(actual.every((value, axis) => Math.abs(value - expected[axis]) < 1e-8),
      `Independently reopened POD endpoint mismatch: ${JSON.stringify({ actual, expected })}`)
  }
  const reopenedHTail = reopenedIso.geometries.find(g => g.name === 'InteropHTail')
  assert.ok(reopenedHTail, 'HTail missing after independent reopen')
  assert.deepEqual(
    ['CGx', 'CGy', 'CGz'].map(name => reopenedHTail.parms[name]), [0.2, 0, 0],
    'Mass-only update must preserve and serialize the prior local CG',
  )
  console.log(`[E2E-1]    PASS independent OpenVSP 3.55.0 reopen (CST shape=13, AdvLinks=${reopenedIso.adv_links}, controls=${reopenedIso.control_groups.length})`)

  // Unequal panel spans expose scaling errors hidden by a single trapezoid.
  const resizedB64 = await page.evaluate(async () => {
    const api = window.__webvspIsolated
    const base = await api.captureBlankDesignBase()
    const resized = await api.runIsolatedPython({ bytes: base.bytes, name: 'two-panel' }, `
import vspkit as vk
with vk.batch():
    wing = vk.add_wing_panels('TwoPanel', [
        dict(semi_span=3, root_chord=2, tip_chord=1.2, sweep_le_deg=5, dihedral_deg=2, airfoil='2412'),
        dict(semi_span=1, root_chord=1.2, tip_chord=.6, sweep_le_deg=14, dihedral_deg=6, airfoil='0012'),
    ])
    attitude = vk.set_wing_incidence(wing, -1.5)
    assert attitude['before']['Y_Rel_Rotation'] == 0
    assert attitude['after']['Y_Rel_Rotation'] == -1.5
    assert vk.model_summary()['wings'][-1]['rel_rotation_deg'] == {'X': 0, 'Y': -1.5, 'Z': 0}
    changed = vk.set_wing_area(wing, 12.54)
    assert abs(changed['before']['TotalArea'] - 11.4) < 1e-8
    inner, outer = changed['panels']['XSec_1'], changed['panels']['XSec_2']
    assert abs(inner['Root_Chord'] - 2.2) < 1e-8 and abs(inner['Tip_Chord'] - 1.32) < 1e-8
    assert abs(outer['Root_Chord'] - 1.32) < 1e-8 and abs(outer['Tip_Chord'] - .66) < 1e-8
    assert (inner['Span'], outer['Span'], inner['Sweep'], outer['Sweep']) == (3, 1, 5, 14)
`, 'two-panel', { max_solver_launches: 0, solver: false, timeoutMs: 60_000 })
    let text = ''
    for (const byte of resized.bytes) text += String.fromCharCode(byte)
    return btoa(text)
  })
  const twoPanel = await reopenInFreshWasm(context, pageUrl, resizedB64, {
    extraParmNames: ['X_Rel_Rotation', 'Y_Rel_Rotation', 'Z_Rel_Rotation'],
  })
  const resized = twoPanel.geometries.find(g => g.name === 'TwoPanel')
  assert.ok(resized && Math.abs(resized.parms.TotalArea - 12.54) < 1e-8)
  assert.ok(Math.abs(resized.parms.TotalSpan - 8) < 1e-8)
  assert.ok(Math.abs(resized.parms.TotalProjectedSpan - (6 * Math.cos(Math.PI / 90) + 2 * Math.cos(Math.PI / 30))) < 1e-8)
  assert.deepEqual(['X', 'Y', 'Z'].map(axis => resized.parms[`${axis}_Rel_Rotation`]), [0, -1.5, 0])
  console.log('[E2E-1]    PASS two unequal panels, incidence, fixed span and independent reopen')

  // 2) Traditional Python Console 1:1 reproduction + independent reopen
  console.log('[E2E-1] 2. Reproducing exact script 1:1 in traditional Python console...')
  await page.waitForFunction(() => Boolean(window.__runPython), null, { timeout: 60_000 })
  const consoleB64 = await page.evaluate(async code => {
    const out = await window.__runPython(`import openvsp as vsp\nvsp.ClearVSPModel()\n${code}\nvsp.WriteVSPFile("/work/console_repro.vsp3")\nTrue`)
    if (out !== true) throw new Error(`Traditional console returned ${String(out)}`)
    return await window.__webvspFileIO.read('/work/console_repro.vsp3')
  }, MODEL_SCRIPT)
  const reopenedConsole = await reopenInFreshWasm(context, pageUrl, consoleB64)
  assert.equal(reopenedConsole.geometry_count, 5)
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
    const btn = page.locator('[data-testid="agent-open"], button[title*="Agent"], button[aria-label*="Agent"], button:has-text("Agent")').first()
    if (await btn.count()) await btn.click()
  }
  await page.waitForFunction(() => Boolean(window.__webvspManualEditDiff), null, { timeout: 30_000 })
  // The active VSPAERO Mode reapplies the 10.4 m preset on update. Release
  // that binding for the free edit while leaving the tail AdvLink active.
  await page.evaluate(async () => {
    const ok = await window.__runPython('import vspkit as vk\nvk.configure_vspaero(UseMode=0)\nTrue')
    if (ok !== true) throw new Error('Could not release the active span preset')
  })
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
  const hit = changed.find(p => p.geom_name === 'InteropWing' && p.parm === 'TotalSpan')
  assert.ok(hit && hit.old === spanInfo.oldVal && hit.val === targetSpan, `Expected exact TotalSpan delta in diff: ${JSON.stringify(manualDiff)}`)
  await delay(100)
  console.log(`[E2E-1]    PASS manual edit diff (${diffBytes} B < 500 B, truncated=${manualDiff.truncated ?? 0}): ${hit.geom_name}.${hit.parm} ${hit.old} -> ${hit.val}`)

  // 5) Studio UI Contracts: PinParamPicker lock + RelayBar chip + Modes + Shortcuts + Split FLTK + Responsive
  console.log('[E2E-1] 5. Verifying Studio PinParamPicker, layout modes, Shortcuts, Split FLTK & responsive...')
  const draft = '保留主翼展长，请核对尾翼面积。'
  const composer = page.getByTestId('copilot-input')
  await composer.fill(draft)
  await page.locator('.geom-row', { hasText: 'InteropWing' }).first().click()
  await page.locator('[data-testid="pin-param-picker-btn"]').click()
  await page.locator('[data-testid="pin-param-search"]').waitFor({ state: 'visible', timeout: 10_000 })
  await page.locator('[data-testid="pin-param-search"]').fill('TotalSpan')
  const pinRow = page.locator('.pin-picker-row[data-parm-name="TotalSpan"]').first()
  await pinRow.waitFor({ state: 'visible', timeout: 10_000 })
  await page.locator('[data-testid^="fltk-dock-tab-"]').first().waitFor({ state: 'visible' })
  assert.equal(await page.getByTestId('pin-param-search').inputValue(), 'TotalSpan')
  await pinRow.click()
  await page.keyboard.press('Escape')
  await page.locator('[data-testid="relay-bar"] .inline-ctx-chip.is-pinned').first().waitFor({ state: 'visible', timeout: 10_000 })

  await page.locator('.studio-mode-seg button', { hasText: /^Design$|^设计$/ }).click()
  await page.locator('[data-testid="fltk-inspector"]').waitFor({ state: 'visible', timeout: 10_000 })
  await page.locator('.studio-mode-seg button', { hasText: /^Aero$|^气动$/ }).click()
  await page.locator('[data-testid="aero-performance-pane"]').waitFor({ state: 'visible', timeout: 10_000 })
  await page.locator('.studio-mode-seg button', { hasText: /^Co-Design$|^协同$/ }).click()

  assert.equal(await composer.inputValue(), draft, 'Draft lost during native parameter editing')
  await page.getByTestId('topbar-shortcuts-btn').click()
  await page.getByTestId('shortcuts-search-input').fill('Python')
  await page.keyboard.press('Escape')
  assert.equal(await page.getByTestId('shortcuts-search-input').inputValue(), '')
  await page.keyboard.press('Escape')
  await page.getByTestId('shortcuts-modal').waitFor({ state: 'hidden' })

  await page.locator('[data-testid="right-tab-split"]').click()
  await page.locator('[data-testid="agent-drawer"]').waitFor({ state: 'visible' })
  await page.locator('[data-testid="fltk-inspector"]').waitFor({ state: 'visible' })
  assert.equal(await composer.inputValue(), draft, 'Draft lost when splitting panes')
  const fltkBox = await page.locator('.studio-wing-pane.is-split-fltk').boundingBox()
  assert.ok(fltkBox && fltkBox.width >= 440, `Expected Split FLTK pane width >= 440px, got ${fltkBox?.width}`)

  await page.setViewportSize({ width: 1280, height: 800 })
  await delay(250)
  assert.equal(await page.locator('.studio-wing-pane.is-split-fltk').count(), 0, 'Split should auto-disable below 1360px')
  await page.setViewportSize({ width: 820, height: 800 })
  await delay(250)
  const overflow = await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth)
  assert.ok(overflow <= 2, `Unexpected horizontal overflow at 820px: ${overflow}px`)
  await page.setViewportSize({ width: 1440, height: 900 })

  assert.deepEqual(pageErrors, [], `Unexpected page errors: ${pageErrors.join('; ')}`)
  console.log('[E2E-1]    PASS Studio PinParamPicker + modes + Shortcuts + Split FLTK + responsive')
  console.log(`[E2E-1] ALL CHECKS PASSED in ${((performance.now() - t0) / 1000).toFixed(1)}s`)
} finally {
  await browser.close()
}
