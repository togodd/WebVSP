import assert from 'node:assert/strict'
import { readFile, writeFile } from 'node:fs/promises'
import { chromium } from 'playwright-core'
import { nativeReopen } from './agent-concept-native-reopen.mjs'

const origin = process.env.WEBVSP_TEST_PAGE ?? 'http://127.0.0.1:5197'
assert.ok(['127.0.0.1', 'localhost'].includes(new URL(origin).hostname))
assert.ok(process.env.WEBVSP_TEST_PROD === '1' || !['8090', '8765'].includes(new URL(origin).port), 'Use a disposable workspace')
const browser = await chromium.launch({ executablePath: process.env.WEBVSP_TEST_CHROMIUM, args: ['--no-sandbox'] })
const recipes = [
  { name: 'conventional', code: "vk.add_wing('Main',4,2); vk.add_fuselage('Body',3,.25,.3)" },
  { name: 'flying-wing', code: "vk.add_wing_panels('Wing',[dict(span=1,root_chord=1.2,tip_chord=.7),dict(span=1,root_chord=.7,tip_chord=.4)])" },
  { name: 'canard', code: "vk.add_wing('Main',4,2,x=1); vk.add_wing('Canard',1.5,.35,x=0)" },
  { name: 'supersonic', code: "vk.add_wing('Delta',3,3,taper=.15,sweep_le_deg=55)" },
  { name: 'evtol', code: "vk.add_wing('Cruise',6,5); vk.add_prop('Lift',.8,x=1,normal=(0,0,1),rpm=3500,ct=.08,cp=.04)" },
  { name: 'existing-model-redesign', code: "vk.add_wing('Existing wing',4,2)" },
]
try {
  const page = await browser.newPage()
  await page.goto(`${origin}/?python=1`)
  await page.waitForFunction(() => !!window.__webvspIsolated)
  const result = await page.evaluate(async () => {
    const api = window.__webvspIsolated
    const blank = await api.captureBlankDesignBase()
    const built = await api.runIsolatedPython({ bytes: blank.bytes, name: 'kit' }, `
import sys
import json
import vsp as vsp_short
import vk as vk_short
import numpy as np
assert vsp_short is vsp
assert vk_short is vk
assert abs(np.trapz([0, 1], [0, 1]) - .5) < 1e-12
wing = vk.add_wing('Wing', 4, 2.2, taper=.45, sweep_le_deg=20, dihedral_deg=3, twist_tip_deg=-2)
assert wing['id'] == wing['geom_id']
assert vsp.FindGeom(wing['geom_id']) == wing['geom_id']
assert vsp.FindGeom(wing['geom_id'], 0) == wing['geom_id']
assert vsp.FindGeom('Wing') == wing['geom_id']
assert vsp.FindGeom('Wing', 0) == wing['geom_id']
assert vsp.GetGeomID('Wing') == wing['geom_id']
assert vsp.GetNumGeoms() == len(vsp.FindGeoms())
assert vsp.GetNumGeomParmIDs(wing['geom_id']) == len(vsp.GetGeomParmIDs(wing['geom_id']))
assert vsp.GetGeomParmIDAtIndex(wing['geom_id'], 0) == vsp.GetGeomParmIDs(wing['geom_id'])[0]
assert len(vsp.GetGeomBBox(wing['geom_id'])) == 2
assert len(vsp.GetBoundingBox(wing['geom_id'])) == 6
assert len(vsp.GetGeomXform(wing['geom_id'])) == 6
assert isinstance(vsp.GetAttachFlag(wing['geom_id']), dict)
assert vsp.GetParm('not-a-parameter', '') == ''
assert len(vk.airfoil_profile(wing['geom_id'], .5)['stations']) == 2
assert vsp.GetGeom(wing['geom_id']).GetID() == wing['geom_id']
assert len(vsp.GetGeom(wing['geom_id']).GetBBox()) == 2
assert isinstance(vsp.GetSubSurfIDs(wing['geom_id']), list)
assert isinstance(vsp.FindContainers('ignored-compat-selector'), list)
assert 'vk.translate_geometry' in vk.find_api('translat')
assert vsp.GetLengthUnit() == 'native/unspecified'
assert vsp.GetProject().GetLengthUnit() == 'native/unspecified'
root_parameter = wing['panel_parms']['XSec_1']['Root_Chord']['id']
assert vsp.FindParm(wing['geom_id'], root_parameter, 'XSec_1') == root_parameter
assert abs(vsp.GetDoubleParm(root_parameter, 0) - wing['root_chord']) < 1e-8
assert abs(vsp.SetDoubleParm(root_parameter, wing['root_chord']) - wing['root_chord']) < 1e-8
vk.set_mass_props(wing['geom_id'],mass_kg=12,cg=(.2,0,0))
vk.add_control_surface(wing['geom_id'], 'Elevon', .2, .8, .25, mode='pitch')
vk.add_fuselage('Body', 3, .25, .3)
body_bbox = vsp.GetGeomBBox(vsp.FindGeomsWithName('Body')[0])
assert body_bbox[0][1] >= -.125 - 1e-6 and body_bbox[1][1] <= .125 + 1e-6
assert body_bbox[0][2] >= -.15 - 1e-6 and body_bbox[1][2] <= .15 + 1e-6
vk.add_wing('Fin', .8, .3, taper=.5, sym='none', rotate_x=90, x=2)
try:
    vk.add_control_surface(vsp.FindGeomsWithName('Fin')[0], 'Invalid', mode='bogus')
except ValueError:
    pass
assert len(vsp.GetSubSurfIDVec(vsp.FindGeomsWithName('Fin')[0])) == 0
alias = vk.add_control_surface(vsp.FindGeomsWithName('Fin')[0], 'Rudder', mode='rudder')
assert alias['mode'] == 'yaw'
vk.add_prop('Lift rotor', .6, blades=3, x=1, normal=(0,0,1), rpm=4200, ct=.08, cp=.04)
vk.add_boom('Boom', 2, .1, y=.5)
vk.configure_vspaero(mode='vlm',sref=2.2,bref=4,cref=.55,xcg=1.1,vinf=30,mach=.09,wakenumiter=20)
vk.configure_vspaero(MachStart=.1, WakeNumIter=24, SREF=2.2, BREF=4, CREF=.55)
assert abs(vsp.GetParmVal(wing['geom_id'],'Twist','XSec_1')+2) < 1e-8
print('WING_RECEIPT=' + json.dumps(wing))
`, 'vspkit-regression')
    const pointedBuilt = await api.runIsolatedPython({ bytes: blank.bytes, name: 'pointed-wing' }, `
pointed = vk.add_wing('Pointed', 3, 3, taper=0, x=5)
assert pointed['id'] == pointed['geom_id']
assert pointed['span'] == 3 and pointed['area'] == 3
axis_prop = vk.add_prop('Axis prop', .4, blades=2, x=2, normal='z', rpm=3000, ct=.05, cp=.02)
assert axis_prop['id'] == axis_prop['geom_id']
assert vk.add_wing('X symmetry', 2, 1, sym='x', x=4)['span'] == 2
assert vk.model_summary()['geometries'][-1]['instances'] == 2
before = vsp.GetNumGeoms()
try:
    vk.add_prop('Bad prop', .4, normal='diagonal')
except ValueError:
    pass
assert vsp.GetNumGeoms() == before
`, 'vspkit-regression')
    const massBuilt = await api.runIsolatedPython({ bytes: blank.bytes, name: 'mass-helper' }, `
import json
w = vk.add_wing('Mass wing',4,2)
print(json.dumps(vk.set_mass_props(w['geom_id'],mass_kg=12,cg=(.2,0,0))))
`, 'vspkit-regression')
    const datBuilt = await api.runIsolatedPython({ bytes: blank.bytes, name: 'dat-airfoil' }, `
import json
import math

def write_headerless(path):
    with open(path, 'w') as f:
        for x, z in [(1,0),(.75,.03),(.5,.06),(.25,.06),(0,0),
                     (.25,-.06),(.5,-.06),(.75,-.03),(1,0)]:
            f.write('%s %s\\n' % (x,z))

write_headerless('/work/headerless.dat')
with open('/work/concept.dat', 'w') as f:
    f.write('NACA 0012 concept\\n')
    f.write('analytic coordinates; not external test data\\n')
    for x, z in [(1,0),(.75,.03),(.5,.06),(.25,.06),(0,0),
                 (.25,-.06),(.5,-.06),(.75,-.03),(1,0)]:
        f.write('%s %s\\n' % (x,z))
with open('/work/dense.dat', 'w') as f:
    count = 81
    for i in range(count):
        x = 1 - i / (count - 1)
        f.write('%.10f %.10f\\n' % (x, .06 * math.sin(math.pi * (1 - x))))
    for i in range(1, count):
        x = i / (count - 1)
        f.write('%.10f %.10f\\n' % (x, -.06 * math.sin(math.pi * x)))
w = vk.add_wing('DAT wing', 4, 2)
result = vk.set_airfoil(w['id'], {'file':'/work/concept.dat'}, stations='all')
direct = vk.add_wing('Direct DAT', 3, 1.5, airfoil='/work/concept.dat')
headerless = vk.add_wing('Headerless DAT', 2, .8, airfoil='/work/headerless.dat')
dense = vk.add_wing('Dense DAT', 2, .8, airfoil='/work/dense.dat')
generated = vk.write_naca4_dat('/work/generated-naca.dat', '0012', 41)
generated_wing = vk.add_wing('Generated DAT', 2, .8, airfoil='/work/generated-naca.dat')
print(json.dumps({
    'result': result,
    'profile': vk.airfoil_profile(w['id']),
    'direct': vk.airfoil_profile(direct['id']),
    'headerless': vk.airfoil_profile(headerless['id']),
    'dense': vk.airfoil_profile(dense['id']),
    'generated': generated,
    'generated_profile': vk.airfoil_profile(generated_wing['id']),
}))
`, 'vspkit-regression')
    const normalized = await api.runIsolatedPython({ bytes: blank.bytes, name: 'vspaero-normalize' }, `
import json
vk.add_fuselage('Sym body',1,.1,.1,sym='none')
vk.add_wing('Lift',4,2)
vk.configure_vspaero(mode='vlm', thin_geom_set=2)
print(json.dumps(vk.vspaero_settings()))
`, 'vspkit-regression')
    const mass = await api.inspectCompMass({ bytes: massBuilt.bytes, name: 'mass' },
      { length_unit: 'm', mass_mode: 'stored', stored_mass_unit: 'kg' })
    const aliasSolve = await api.runIsolatedNativeAnalysis(
      { bytes: massBuilt.bytes, name: 'wake-alias' },
      { analysis: 'vspaero_sweep',
        conditions: { alpha_start_deg: 2, alpha_end_deg: 2, alpha_points: 1 },
        settings: { WakeNumIter: 10, RootWakeNodes: 12, GeomSet: -1, ThinGeomSet: 0 } })
    const profiles = []
    for (const spec of ['23012', {type:'six_series',series:'63',tc:.1,ideal_cl:.2,a:1},
      {type:'cst',upper:[.15,.2,.1],lower:[-.15,-.1,-.1]},
      {type:'points',upper:[[0,0],[.3,.08],[1,0]],lower:[[0,0],[.3,-.04],[1,0]]}]) {
      const changed = await api.runIsolatedPython({ bytes: built.bytes, name: 'profile' },
        `import json\nspec=json.loads(${JSON.stringify(JSON.stringify(spec))})\ng=vsp.FindGeomsWithName('Wing')[0]\nvk.set_airfoil(g,spec)\nprint(json.dumps(vk.airfoil_profile(g,include_points=True),allow_nan=False))`, 'vspkit-regression')
      profiles.push({ spec, summary: changed.model_summary, profile: JSON.parse(changed.stdout.trim().split('\n').pop()) })
    }
    let hint
    try { await api.runIsolatedPython({ bytes: built.bytes, name: 'error' }, 'vsp.DefinitelyMissingBrowserApi()', 'vspkit-regression') }
    catch (error) { hint = error.message }
    api.disposeIsolatedEngines()
    return { summary: built.model_summary,
      wing_receipt: JSON.parse(built.stdout.split('\n').find(line => line.startsWith('WING_RECEIPT=')).slice('WING_RECEIPT='.length)),
      pointed: pointedBuilt.model_summary.wing,
      dat_airfoil: JSON.parse(datBuilt.stdout.trim().split('\n').pop()), mass: mass.mass_properties,
      normalized: JSON.parse(normalized.stdout.trim().split('\n').pop()),
      alias_settings: aliasSolve.data.sweepInputs,
      mass_helper: JSON.parse(massBuilt.stdout.trim().split('\n').pop()), profiles, hint,
      b64: btoa(Array.from(built.bytes, b => String.fromCharCode(b)).join('')) }
  })
  assert.equal(result.summary.wing.span, 4)
  assert.ok(Math.abs(result.summary.wing.area - 2.2) < 1e-8)
  assert.ok(result.wing_receipt.panel_parms?.XSec_1?.Root_Chord?.id, JSON.stringify(result.wing_receipt))
  assert.ok(result.wing_receipt.panel_parms.XSec_1.Root_Chord.value > 0)
  assert.ok(result.wing_receipt.root_chord > 0)
  assert.ok(result.wing_receipt.tip_chord > 0)
  assert.ok(result.wing_receipt.aspect_ratio > 0)
  assert.ok(Math.abs(result.wing_receipt.taper - .45) < 1e-8)
  assert.equal(result.summary.geometries.length, 5)
  assert.equal(result.summary.actuator_disks.length, 1)
  assert.equal(result.summary.actuator_disks[0].RotorRPM, 4200)
  assert.equal(result.pointed.span, 3)
  assert.ok(Math.abs(result.pointed.area - 3) < 1e-8)
  assert.equal(result.dat_airfoil.profile.stations[0].shape, 12)
  assert.equal(result.dat_airfoil.direct.stations[0].shape, 12)
  assert.equal(result.dat_airfoil.headerless.stations[0].shape, 12)
  assert.equal(result.dat_airfoil.result.ok, true)
  assert.equal(result.dat_airfoil.result.stations.length, 2)
  assert.equal(result.dat_airfoil.result.stations[0].upper_count, 5)
  assert.equal(result.dat_airfoil.result.stations[0].lower_count, 5)
  assert.ok(result.dat_airfoil.result.stations[0].max_thickness > .1)
  assert.ok(result.dat_airfoil.result.stations[0].leading_edge_gap < 1e-6)
  assert.ok(result.dat_airfoil.result.stations[0].trailing_edge_gap < 1e-6)
  assert.equal(result.dat_airfoil.dense.stations[0].coordinate_counts.upper, 81)
  assert.equal(result.dat_airfoil.dense.stations[0].coordinate_counts.lower, 81)
  assert.equal(result.dat_airfoil.generated.closed, true)
  assert.equal(result.dat_airfoil.generated.point_count, 81)
  assert.equal(result.dat_airfoil.generated_profile.stations[0].shape, 12)
  assert.ok(Math.abs(result.mass.mass_kg - 12) < 1e-6, JSON.stringify(result.mass))
  assert.equal(result.mass_helper.copies, 2)
  assert.equal(result.mass_helper.point_mass_per_copy, 6)
  assert.equal(result.mass_helper.total_point_mass, 12)
  assert.equal(result.normalized.GeomSet, -1)
  assert.equal(result.normalized.ThinGeomSet, 2)
  assert.equal(result.alias_settings.NumWakeNodes, 12)
  assert.equal(result.alias_settings.WakeNumIter, 10)
  assert.deepEqual(result.summary.vspaero.GeomSet, -1)
  assert.deepEqual(result.summary.vspaero.ThinGeomSet, 0)
  assert.equal(result.summary.vspaero.WakeNumIter, 24)
  assert.ok(result.summary.wing.mac > 0)
  assert.equal(result.summary.wing.airfoils.length, 2)
  assert.equal(result.summary.geometries[0].parent, null)
  assert.deepEqual(result.summary.geometries[0].origin, [0,0,0])
  assert.deepEqual(result.profiles.map(profile =>
    profile.profile.stations.map(station => station.shape_name)
  ), [
    ['five_digit','five_digit'],
    ['six_series','six_series'],
    ['cst_airfoil','cst_airfoil'],
    ['file_airfoil','file_airfoil'],
  ])
  assert.ok(result.profiles[0].profile.stations[0].parameters.ThickChord > 0)
  assert.equal(result.profiles[2].profile.stations[0].cst_coefficients.upper.length, 3)
  assert.equal(result.profiles[3].profile.stations[0].coordinate_counts.upper, 3)
  assert.equal(result.profiles[3].profile.stations[0].coordinate_sides.upper.length, 3)
  assert.equal(result.profiles[3].profile.stations[0].coordinate_sides.lower.length, 3)
  assert.equal(result.profiles[3].profile.stations[0].coordinates.length, 5)
  assert.match(result.hint, /Native API hints:/)
  const native = await page.evaluate(nativeReopen, result.b64)
  assert.equal(native.geometry_count, 5)
  const wing = native.geometries.find(g => g.name === 'Wing')
  assert.equal(wing.instance_count, 2)
  assert.equal(native.geometries.find(g => g.name === 'Fin').instance_count, 1)
  assert.equal(native.geometries.find(g => g.name === 'Lift rotor').parameters.find(p => p.name === 'Diameter').value, .6)
  const gains = native.control_groups[0].parameters.filter(p => p.name.endsWith('_Gain')).map(p => p.value).sort()
  assert.deepEqual(gains, [-1, 1])
  const recipeResults = await page.evaluate(async recipes => {
    const api = window.__webvspIsolated, blank = await api.captureBlankDesignBase(), results = []
    for (const recipe of recipes) {
      const result = await api.runIsolatedPython({ bytes:blank.bytes,name:recipe.name },recipe.code,'skill-recipes')
      if (!result.model_summary || result.summary_error) throw new Error(result.summary_error ?? 'Missing SDK summary')
      results.push({name:recipe.name,summary:result.model_summary})
    }
    const combinations = await api.runIsolatedPython({bytes:blank.bytes,name:'controls'}, `
w=vk.add_wing('Wing',4,2)
vk.add_control_surface(w['geom_id'],'Pitch',mode='pitch')
vk.add_control_surface(w['geom_id'],'Roll',mode='roll')
vk.set_control_deflections({'Pitch':-2,'Roll':3})
`, 'skill-recipes')
    const advanced = await api.runIsolatedPython({bytes:blank.bytes,name:'advanced'}, `
w=vk.add_wing_panels('Multi',[
 dict(span=1.0,root_chord=.7,tip_chord=.5,sweep_le_deg=5,dihedral_deg=2,airfoil='2412'),
 dict(span=1.0,root_chord=.5,tip_chord=.3,sweep_le_deg=20,dihedral_deg=3,airfoil='0012'),
],sym='xz')
body=vk.add_fuselage('Body',3,sections=[
 dict(x=0,shape='point'),dict(x=.4,width=.2,height=.24,shape='ellipse'),
 dict(x=.8,width=.35,height=.4,shape='ellipse'),dict(x=1.2,width=.4,height=.45,shape='ellipse'),
 dict(x=1.6,width=.5,height=.45,shape='rounded_rect'),dict(x=2.0,width=.42,height=.4,shape='ellipse'),
 dict(x=2.6,width=.25,height=.3,shape='rounded_rect'),dict(x=3,shape='point'),
])
vk.add_control_surface(w['geom_id'],'Elevon',mode='elevon')
cs=vk.model_summary()['control_groups']
vsp.SetVSPAEROControlGroupName('Elevon_Roll_Renamed',vsp.GetControlSurfaceGroupIDVec()[1])
vk.configure_vspaero(xcg=1.25)
print(vsp.GetNumXSec(vsp.GetXSecSurf(body['geom_id'],0)))
print(vsp.GetVSPAEROControlGroupName('Elevon_Roll_Renamed'))
print(round(vk.vspaero_settings()['Xcg'],3))
`, 'skill-recipes')
    api.disposeIsolatedEngines()
    return {results, combinations:combinations.model_summary, advanced:advanced.model_summary, sections:advanced.stdout.trim().split('\n')}
  }, recipes)
  assert.equal(recipeResults.results.length,6)
  assert.deepEqual(recipeResults.combinations.control_groups.map(g=>g.parameters.DeflectionAngle),[-2,3])
  assert.equal(recipeResults.advanced.wing.span, 2)
  assert.equal(recipeResults.advanced.wing.area, 1)
  assert.deepEqual(recipeResults.sections, ['8','Elevon_Roll_Renamed','1.25'])
  assert.deepEqual(recipeResults.advanced.control_groups.map(g=>g.name), ['Elevon','Elevon_Roll_Renamed'])
  assert.deepEqual(recipeResults.advanced.control_groups.map(g =>
    Object.entries(g.parameters).filter(([key]) => key.endsWith('_Gain')).map(([, value]) => value)
  ), [[1,-1],[1,1]])
  const ecrm = (await readFile(new URL('./fixtures/uber2.vsp3', import.meta.url))).toString('base64')
  const attachment = await page.evaluate(async b64 => {
    const bytes = Uint8Array.from(atob(b64), char => char.charCodeAt(0))
    const api = window.__webvspIsolated
    const run = await api.runIsolatedPython({ bytes, name: 'ecrm-attachments' }, `
import json
summary = vk.model_summary()
wing = next(item for item in summary['geometries'] if item['name'] == 'Wing')
moved = vk.translate_geometry(wing['id'], dz=.01)
print(json.dumps({'wing': wing, 'moved': moved}, allow_nan=False))
`, 'vspkit-attachment', { timeoutMs: 120000 })
    api.disposeIsolatedEngines()
    return JSON.parse(run.stdout.trim().split('\n').pop())
  }, ecrm)
  const attachedWing = attachment.wing
  assert.equal(attachment.moved.geom_id, attachedWing.id)
  assert.equal(attachment.moved.topology_preserved, true)
  assert.ok(attachment.moved.followed_count >= 4)
  assert.ok(attachment.moved.descendant_geometries
    .filter(item => attachedWing.child_ids.includes(item.geom_id))
    .every(item => item.followed_parent === true))
  const evidence = { summary: result.summary, native, recipes: recipeResults,
    profiles: result.profiles.map(p => p.spec), attachment: {
      followed_count: attachment.moved.followed_count,
      topology_preserved: attachment.moved.topology_preserved,
    }, api_hint: true }
  if (process.env.WEBVSP_EVIDENCE_PATH) await writeFile(process.env.WEBVSP_EVIDENCE_PATH, JSON.stringify(evidence, null, 2))
  console.log(JSON.stringify(evidence))
} finally { await browser.close() }
