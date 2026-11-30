import assert from 'node:assert/strict'
import { readFile, writeFile } from 'node:fs/promises'
import { chromium } from 'playwright-core'

const origin = process.env.WEBVSP_TEST_PAGE ?? 'http://127.0.0.1:5197'
assert.ok(['127.0.0.1', 'localhost'].includes(new URL(origin).hostname))
assert.ok(!['8090', '8765'].includes(new URL(origin).port))
const scripts = JSON.parse(await readFile(process.env.WEBVSP_STUDY_SCRIPTS ?? '/tmp/webvsp-m4-study-code.json', 'utf8'))
const browser = await chromium.launch({ executablePath: process.env.WEBVSP_TEST_CHROMIUM, args: ['--no-sandbox'] })
try {
  const context = await browser.newContext()
  const page = await context.newPage()
  page.on('console', m => { if (m.text().startsWith('study-check:')) console.log(m.text()) })
  await page.goto(`${origin}/?python=1`)
  await page.waitForFunction(() => !!window.__webvspIsolated)
  const evidence = await page.evaluate(async scripts => {
    const api = window.__webvspIsolated
    const blank = await api.captureBlankDesignBase()
    const candidate = await api.buildIsolatedDesign({ bytes: blank.bytes, name: '' }, [
      { kind: 'add_geometry', ref: 'wing', type: 'WING', name: 'Wing' },
      { kind: 'add_control_surface', target: { ref: 'wing' }, name: 'Elevon', surface_index: 0, u_start: .2, u_end: .8, chord_fraction: .25 },
    ])
    const setup = await api.runIsolatedPython({ bytes: candidate.bytes, name: 'source' }, `
import openvsp as vsp
container=vsp.FindContainer('VSPAEROSettings',0)
vsp.SetParmValUpdate(vsp.FindParm(container,'Xcg','VSPAERO'),2.6)
# Declarative symmetric mixing must already survive the frozen native round trip.
group=vsp.GetControlSurfaceGroupIDVec()[0]
gains=[p for p in vsp.FindContainerParmIDs(group) if vsp.GetParmName(p).endswith('_Gain')]
assert len(gains)==2
for p in gains:
    assert vsp.GetParmVal(p)==(-1 if vsp.GetParmName(p).endswith('_1_Gain') else 1)
wing=vsp.FindGeomsWithName('Wing')[0]
print(vsp.FindParm(wing,'Sweep','XSec_1'))
`, 'studies')
    const snapshot = { bytes: setup.bytes, name: 'controlled-wing' }
    const records = {}
    let trimmed
    for (const name of ['study', 'trim']) {
      console.log(`study-check: ${name}`)
      const start = performance.now()
      const result = await api.runIsolatedPython(snapshot, scripts[name].replaceAll('__PARM__', setup.stdout.trim()), 'studies', { solver: true, timeoutMs: 290000 })
      const line = result.stdout.split('\n').find(line => line.startsWith('WEBVSP_STUDY_REPORT='))
      if (!line) throw new Error('Missing native study report: ' + result.stdout)
      records[name] = { ...JSON.parse(line.slice('WEBVSP_STUDY_REPORT='.length)), elapsed_ms: performance.now() - start, candidate_bytes: result.bytes.length }
      if (name === 'trim') trimmed = { bytes: result.bytes, name: 'trimmed-wing' }
    }
    const trim = records.trim
    if (new Set(trim.samples.map(row => JSON.stringify(row.x))).size !== trim.samples.length) throw new Error('Repeated native study points bypassed the cache')
    const rho = 1.225000018, speed = 30, sound = 340.293988
    const mass = .5 * rho * speed ** 2 * 100 * trim.best.cl / 9.80665
    const configured = await api.runIsolatedPython(trimmed, `
import openvsp as vsp
wing=vsp.FindGeomsWithName('Wing')[0]
# Stored point mass/inertia is replicated with this wing's two symmetric copies.
for name,value in {'Density':0,'PointMass':${mass / 2},'CGx':2.6,'CGy':0,'CGz':0,'Ixx':5000,'Iyy':10000,'Izz':15000}.items():
    vsp.SetParmValUpdate(vsp.FindParm(wing,name,'Mass_Props'),value)
`, 'studies')
    const physical = { bytes: configured.bytes, name: 'physical-trim' }
    records.native_model_base64 = btoa(Array.from(physical.bytes, b => String.fromCharCode(b)).join(''))
    const settings = { WakeNumIter: 30, GeomSet: -1, ThinGeomSet: 0, Vinf: speed, Rho: rho, MachStart: speed / sound }
    const stripProducts = result => ({ ...result, products: result.products.map(p => ({ name: p.name, sha256: p.sha256, bytes: p.bytes.length })) })
    console.log('study-check: native mass + stability + mission polar')
    records.mass = await api.runIsolatedNativeAnalysis(physical, { analysis: 'comp_mass', mass: { length_unit: 'm', mass_mode: 'stored', stored_mass_unit: 'kg' } })
    records.stability = stripProducts(await api.runIsolatedNativeAnalysis(physical, { analysis: 'vspaero_stability', settings,
      conditions: { alpha_start_deg: trim.alpha_deg, alpha_end_deg: trim.alpha_deg, alpha_points: 1 } }))
    records.polar = stripProducts(await api.runIsolatedNativeAnalysis(physical, { analysis: 'vspaero_sweep', settings,
      conditions: { alpha_start_deg: 7, alpha_end_deg: 13, alpha_points: 3 } }))
    records.parasite = stripProducts(await api.runIsolatedNativeAnalysis(physical, { analysis: 'parasite_drag', inputs: {
      AltLengthUnit: { type: 'int', values: [1] }, Altitude: { type: 'double', values: [0] },
      LengthUnit: { type: 'int', values: [2] }, VelocityUnit: { type: 'int', values: [1] },
      RefFlag: { type: 'int', values: [0] }, Sref: { type: 'double', values: [100] }, Vinf: { type: 'double', values: [speed] },
    } }))
    records.physical = { mass_kg: mass, density_kg_m3: rho, speed_mps: speed, sound_speed_mps: sound }
    api.disposeIsolatedEngines()
    return records
  }, scripts)
  assert.equal(evidence.study.samples.length, 3)
  assert.ok(evidence.trim.converged)
  assert.ok(Math.abs(evidence.trim.best.cl - .25) <= .001)
  assert.ok(Math.abs(evidence.trim.best.cmy) <= .001)
  assert.ok(evidence.trim.samples.length <= 40)
  assert.ok(evidence.trim.samples.every(row => row.log10_max_residual <= -2))
  if (process.env.WEBVSP_EVIDENCE_PATH) await writeFile(process.env.WEBVSP_EVIDENCE_PATH, JSON.stringify(evidence, null, 2))
  console.log(JSON.stringify({ study_evaluations: evidence.study.samples.length, trim_evaluations: evidence.trim.samples.length, trim: evidence.trim.best, stability_histories: evidence.stability.data.convergence }))
  await context.close()
} finally { await browser.close() }
