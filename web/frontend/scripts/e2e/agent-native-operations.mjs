import assert from 'node:assert/strict'
import { writeFile } from 'node:fs/promises'
import { chromium } from 'playwright-core'
const origin = process.env.WEBVSP_TEST_PAGE ?? 'http://127.0.0.1:5197'
assert.ok(['127.0.0.1', 'localhost'].includes(new URL(origin).hostname))
assert.ok(!['8090','8765'].includes(new URL(origin).port))
const browser = await chromium.launch({ executablePath: process.env.WEBVSP_TEST_CHROMIUM, args: ['--no-sandbox'] })
try {
  const context = await browser.newContext()
  const page = await context.newPage()
  await page.goto(`${origin}/?python=1`)
  await page.waitForFunction(() => !!window.__webvspIsolated)
  const evidence = await page.evaluate(async () => {
    const api = window.__webvspIsolated
    const blank = await api.captureBlankDesignBase()
    const base = await api.buildIsolatedDesign({ bytes: blank.bytes, name: '' }, [
      { kind: 'add_geometry', ref: 'wing', type: 'WING', name: 'Wing' },
      { kind: 'add_geometry', ref: 'pod', type: 'POD', name: 'Body' },
    ])
    const snapshot = { bytes: base.bytes, name: 'primitives' }
    const parts = await api.inspectIsolatedDesign(snapshot, { offset: 0, limit: 20 })
    const wing = parts.geometries.find(g => g.name === 'Wing').id
    const pod = parts.geometries.find(g => g.name === 'Body').id
    const query = { geometry_id: pod, parameter_names: ['X_Rel_Location','Y_Rel_Location','Z_Rel_Location','Density','PointMass'], offset: 0, limit: 20 }
    const before = await api.inspectIsolatedDesign(snapshot, query)
    const field = name => before.parameters.find(p => p.name === name).id
    const wingPlanform = await api.inspectIsolatedDesign(snapshot, {
      geometry_id: wing, parameter_names: ['Root_Chord', 'Tip_Chord', 'Taper'], offset: 0, limit: 20,
    })
    const wingUnion = await api.inspectIsolatedDesign(snapshot, {
      geometry_id: wing, parameter_names: ['Root_Chord', 'TotalArea'],
      parameter_query: 'Chord|Span|Area|Taper', offset: 0, limit: 20,
    })
    const rootParameter = wingPlanform.parameters.find(parameter => parameter.name === 'Root_Chord').id
    const targetless = await api.buildIsolatedDesign(snapshot, [{
      kind: 'set_parameter', parameter: { parameter_ref: rootParameter }, value: 4.25,
    }])
    const targetlessInspect = await api.inspectIsolatedDesign(
      { bytes: targetless.bytes, name: 'targetless-parameter' },
      { geometry_id: wing, parameter_names: ['Root_Chord'], offset: 0, limit: 20 },
    )
    const shorthandBuild = await api.buildIsolatedDesign(snapshot, [
      { kind: 'add_geometry', ref: 'auto_geometry_0', type: 'WING', name: 'Shorthand Wing' },
      { kind: 'set_parameter', target: { ref: 'auto_geometry_0' }, parameter: { name: 'Span', group: 'XSec' }, value: 2 },
      { kind: 'set_parameter', target: { ref: 'auto_geometry_0' }, parameter: { name: 'Root_Chord', group: 'XSec' }, value: .625 },
      { kind: 'set_parameter', target: { ref: 'auto_geometry_0' }, parameter: { name: 'Tip_Chord', group: 'XSec' }, value: .375 },
      { kind: 'set_parameter', target: { ref: 'auto_geometry_0' }, parameter: { name: 'Taper', group: 'XSec' }, value: .6 },
    ])
    const shorthandPython = await api.runIsolatedPython(
      { bytes: shorthandBuild.bytes, name: 'shorthand-wing' },
      `import json\nprint(json.dumps(vk.model_summary()))`,
      'native-operations',
    )
    const shorthandGeometry = JSON.parse(shorthandPython.stdout.trim()).wings.find(item => item.name === 'Shorthand Wing')
    const wingSource = await api.inspectIsolatedDesign(snapshot, {
      geometry_id: wing, section: { surface_index: 0, section_index: 0 },
      parameter_names: ['Root_Chord', 'Tip_Chord', 'Taper'], offset: 0, limit: 20,
    })
    const wingInspect = await api.inspectIsolatedDesign(snapshot, { geometry_id: wing, parameter_names: ['X_Rel_Location'], offset: 0, limit: 20 })
    const changed = await api.buildIsolatedDesign(snapshot, [
      { kind: 'transform_geometry', target: { geometry_id: pod }, translation: [1,2,3] },
      { kind: 'set_mass_props', target: { geometry_id: pod }, properties: { Density: 2, PointMass: 4 } },
      { kind: 'set_geom_set', target: { geometry_id: pod }, set_index: 3, enabled: true },
      { kind: 'add_control_surface', target: { geometry_id: wing }, name: 'Elevon', surface_index: 0, u_start: .2, u_end: .8, chord_fraction: .3 },
      { kind: 'batch_set_parameters', target: { geometry_id: pod }, values: [{ parameter_ref: field('X_Rel_Location'), value: 2 }, { parameter_ref: field('Y_Rel_Location'), value: 4 }] },
      { kind: 'add_parm_link', source: field('X_Rel_Location'), destination: wingInspect.parameters[0].id, scale: 2, offset: 1 },
    ])
    const reopened = await api.inspectIsolatedDesign({ bytes: changed.bytes, name: '' }, query)
    const linked = await api.inspectIsolatedDesign({ bytes: changed.bytes, name: '' }, { geometry_id: wing, parameter_names: ['X_Rel_Location'], offset: 0, limit: 20 })
    const verify = await api.runIsolatedPython({ bytes: changed.bytes, name: '' }, `
import openvsp as vsp, json
wing = vsp.FindGeomsWithName('Wing')[0]
pod = vsp.FindGeomsWithName('Body')[0]
assert vsp.GetSetFlag(pod, 3)
assert vsp.GetNumControlSurfaceGroups() > 0
vsp.SetParmVal(pod, 'X_Rel_Location', 'XForm', 3)
vsp.Update()
linked = vsp.GetParmVal(wing, 'X_Rel_Location', 'XForm')
assert linked == 7, linked
print(json.dumps({'link_after_reopen': linked, 'control_groups': vsp.GetNumControlSurfaceGroups(), 'set_member': vsp.GetSetFlag(pod, 3)}))
`, 'native-operations')
    const profiles = [
      { family: 'naca5', code: '23012' },
      { family: 'six_series', series: '64', thickness_ratio: .12, ideal_cl: .4, a: 1 },
      { family: 'cst', upper: [.2,.15,.1], lower: [-.2,-.15,-.1] },
      { family: 'biconvex', thickness_ratio: .1 },
      { family: 'wedge', thickness_ratio: .1 },
      { family: 'coordinates', data: 'Symmetric test\n1 0\n0.8 0.035\n0.5 0.06\n0.2 0.05\n0.05 0.025\n0 0\n0.05 -0.025\n0.2 -0.05\n0.5 -0.06\n0.8 -0.035\n1 0\n' },
    ]
    const airfoils = []
    for (const profile of profiles) {
      const built = await api.buildIsolatedDesign(snapshot, [{ kind: 'set_airfoil_profile', target: { geometry_id: wing }, section: { surface_index: 0, section_index: 1 }, profile }])
      const read = await api.runIsolatedPython({ bytes: built.bytes, name: '' }, `
import openvsp as vsp, json
wing = vsp.FindGeomsWithName('Wing')[0]
station = vsp.GetXSec(vsp.GetXSecSurf(wing, 0), 1)
print(json.dumps({'shape': vsp.GetXSecShape(station)}))
`, 'native-operations')
      airfoils.push({ family: profile.family, shape: JSON.parse(read.stdout).shape, readback: built.readback[0] })
    }
    api.disposeIsolatedEngines()
    return {
      readback: changed.readback, reopened: reopened.parameters, linked: linked.parameters,
      wingPlanform: wingPlanform.parameters, wingUnion: wingUnion.parameters,
      targetless: targetlessInspect.parameters,
      shorthand: shorthandGeometry,
      wingSource: wingSource.parameters,
      native: JSON.parse(verify.stdout), airfoils,
    }
  })
  assert.equal(evidence.linked[0].value, 5)
  assert.equal(evidence.native.link_after_reopen, 7)
  assert.equal(evidence.native.set_member, true)
  assert.equal(evidence.reopened.find(p => p.name === 'Density').value, 2)
  assert.equal(evidence.reopened.find(p => p.name === 'PointMass').value, 4)
  assert.ok(evidence.wingPlanform.length > 0)
  assert.ok(evidence.wingPlanform.every(parameter => parameter.group !== 'XSec_0'))
  assert.deepEqual(evidence.wingUnion.slice(0, 2).map(parameter => parameter.name), [
    'Root_Chord', 'TotalArea',
  ])
  assert.ok(evidence.wingUnion.some(parameter => parameter.group === 'XSec_1'))
  assert.equal(evidence.targetless[0].value, 4.25)
  assert.equal(evidence.shorthand.span, 4, JSON.stringify(evidence.shorthand))
  assert.equal(evidence.shorthand.area, 2, JSON.stringify(evidence.shorthand))
  assert.ok(evidence.wingSource.length > 0)
  assert.ok(
    evidence.wingSource.every(parameter => parameter.group === 'XSec_0'),
    JSON.stringify(evidence.wingSource),
  )
  assert.deepEqual(evidence.airfoils.map(a => a.shape), [16,8,13,9,10,12])
  if (process.env.WEBVSP_EVIDENCE_PATH) await writeFile(process.env.WEBVSP_EVIDENCE_PATH, JSON.stringify(evidence, null, 2))
  console.log(JSON.stringify(evidence))
  await context.close()
} finally { await browser.close() }
