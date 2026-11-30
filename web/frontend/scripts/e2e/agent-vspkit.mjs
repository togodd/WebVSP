import assert from 'node:assert/strict'
import { writeFile } from 'node:fs/promises'
import { chromium } from 'playwright-core'
import { nativeReopen } from './agent-concept-native-reopen.mjs'

const origin = process.env.WEBVSP_TEST_PAGE ?? 'http://127.0.0.1:5197'
assert.ok(['127.0.0.1', 'localhost'].includes(new URL(origin).hostname))
assert.ok(!['8090', '8765'].includes(new URL(origin).port), 'Use a disposable workspace')
const browser = await chromium.launch({ executablePath: process.env.WEBVSP_TEST_CHROMIUM, args: ['--no-sandbox'] })
try {
  const page = await browser.newPage()
  await page.goto(`${origin}/?python=1`)
  await page.waitForFunction(() => !!window.__webvspIsolated)
  const result = await page.evaluate(async () => {
    const api = window.__webvspIsolated
    const blank = await api.captureBlankDesignBase()
    const built = await api.runIsolatedPython({ bytes: blank.bytes, name: 'kit' }, `
wing = vk.add_wing('Wing', 4, 2.2, taper=.45, sweep_le_deg=20, dihedral_deg=3, twist_tip_deg=-2)
vk.add_control_surface(wing['geom_id'], 'Elevon', .2, .8, .25, mode='pitch')
vk.add_fuselage('Body', 3, .25, .3)
vk.add_wing('Fin', .8, .3, taper=.5, sym='none', rotate_x=90, x=2)
vk.add_prop('Lift rotor', .6, blades=3, x=1, normal=(0,0,1), rpm=4200, ct=.08, cp=.04)
vk.add_boom('Boom', 2, .1, y=.5)
vk.configure_vspaero(sref=2.2,bref=4,cref=.55,xcg=1.1,vinf=30,mach=.09)
assert abs(vsp.GetParmVal(wing['geom_id'],'Twist','XSec_1')+2) < 1e-8
`, 'vspkit-regression')
    const profiles = []
    for (const spec of ['23012', {type:'six_series',series:'63',tc:.1,ideal_cl:.2,a:1},
      {type:'cst',upper:[.15,.2,.1],lower:[-.15,-.1,-.1]},
      {type:'points',upper:[[0,0],[.3,.08],[1,0]],lower:[[0,0],[.3,-.04],[1,0]]}]) {
      const changed = await api.runIsolatedPython({ bytes: built.bytes, name: 'profile' },
        `import json\nspec=json.loads(${JSON.stringify(JSON.stringify(spec))})\nvk.set_airfoil(vsp.FindGeomsWithName('Wing')[0],spec)`, 'vspkit-regression')
      profiles.push({ spec, summary: changed.model_summary })
    }
    let hint
    try { await api.runIsolatedPython({ bytes: built.bytes, name: 'error' }, 'vsp.GetContainerParmIDs("x")', 'vspkit-regression') }
    catch (error) { hint = error.message }
    api.disposeIsolatedEngines()
    return { summary: built.model_summary, profiles, hint,
      b64: btoa(Array.from(built.bytes, b => String.fromCharCode(b)).join('')) }
  })
  assert.equal(result.summary.wing.span, 4)
  assert.ok(Math.abs(result.summary.wing.area - 2.2) < 1e-8)
  assert.equal(result.summary.geometries.length, 5)
  assert.equal(result.summary.actuator_disks.length, 1)
  assert.equal(result.summary.actuator_disks[0].RotorRPM, 4200)
  assert.ok(result.summary.wing.mac > 0)
  assert.match(result.hint, /Native API hints:.*FindContainerParmIDs/)
  const native = await page.evaluate(nativeReopen, result.b64)
  assert.equal(native.geometry_count, 5)
  const wing = native.geometries.find(g => g.name === 'Wing')
  assert.equal(wing.instance_count, 2)
  assert.equal(native.geometries.find(g => g.name === 'Fin').instance_count, 1)
  assert.equal(native.geometries.find(g => g.name === 'Lift rotor').parameters.find(p => p.name === 'Diameter').value, .6)
  const gains = native.control_groups[0].parameters.filter(p => p.name.endsWith('_Gain')).map(p => p.value).sort()
  assert.deepEqual(gains, [-1, 1])
  const evidence = { summary: result.summary, native, profiles: result.profiles.map(p => p.spec), api_hint: true }
  if (process.env.WEBVSP_EVIDENCE_PATH) await writeFile(process.env.WEBVSP_EVIDENCE_PATH, JSON.stringify(evidence, null, 2))
  console.log(JSON.stringify(evidence))
} finally { await browser.close() }
