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
  page.on('console', message => { if (message.text().startsWith('analysis-check:')) console.log(message.text()) })
  await page.goto(`${origin}/?python=1`)
  await page.waitForFunction(() => !!window.__webvspIsolated)
  const evidence = await page.evaluate(async () => {
    const api = window.__webvspIsolated
    const blank = await api.captureBlankDesignBase()
    const build = async operations => {
      const candidate = await api.buildIsolatedDesign({ bytes: blank.bytes, name: '' }, operations)
      return { bytes: candidate.bytes, name: 'analysis-test' }
    }
    const wing = await build([{ kind: 'add_geometry', ref: 'wing', type: 'WING', name: 'Wing' }])
    const body = await build([{ kind: 'add_geometry', ref: 'pod', type: 'POD', name: 'Pod' }])
    const prop = await build([{ kind: 'add_geometry', ref: 'prop', type: 'PROP', name: 'Prop' }])
    const propTree = await api.inspectIsolatedDesign(prop, { offset: 0, limit: 20 })
    const records = {}
    async function analyze(name, snapshot, options) {
      console.log(`analysis-check: ${name}`)
      const start = performance.now()
      const result = await api.runIsolatedNativeAnalysis(snapshot, options)
      records[name] = { elapsed_ms: performance.now() - start, ...result,
        products: result.products.map(product => ({ name: product.name, bytes: product.bytes.length, sha256: product.sha256 })) }
    }
    await analyze('parasite_drag', wing, { analysis: 'parasite_drag', inputs: {
      LengthUnit: { type: 'int', values: [2] }, VelocityUnit: { type: 'int', values: [1] },
      RefFlag: { type: 'int', values: [0] }, Sref: { type: 'double', values: [45] },
      Vinf: { type: 'double', values: [50] },
    } })
    await analyze('wave_drag', body, { analysis: 'wave_drag', inputs: {
      Mach: { type: 'double', values: [1.5] }, NumSlices: { type: 'int', values: [20] }, NumRotSects: { type: 'int', values: [4] },
    } })
    await analyze('blade_element', prop, { analysis: 'blade_element', inputs: { PropID: { type: 'string', values: [propTree.geometries[0].id] } } })
    await analyze('surface_intersection', body, { analysis: 'surface_intersection' })
    for (const format of ['stl','obj','iges','degen_geom']) await analyze(`export_${format}`, wing, { analysis: 'export_cad', export_format: format })
    const grid = { alpha_start_deg: 2, alpha_end_deg: 2, alpha_points: 1 }
    const settings = { WakeNumIter: 3, GeomSet: -1, ThinGeomSet: 0 }
    const sweep = await api.runIsolatedSweep(wing, grid, { settings, products: true })
    records.sweep = { cases: sweep.cases, reference: sweep.reference, spanwise_loads: sweep.spanwise_loads,
      products: sweep.products.map(product => ({ name: product.name, bytes: product.bytes.length, sha256: product.sha256 })) }
    const stored = await api.buildIsolatedDesign(body, [{ kind: 'set_mass_props', target: { name: 'Pod' }, properties: { Density: 2, PointMass: 4 } }])
    const massSnapshot = { bytes: stored.bytes, name: 'stored-mass' }
    const tree = await api.inspectIsolatedDesign(massSnapshot, { offset: 0, limit: 20 })
    const effective = await api.inspectCompMass(massSnapshot, { length_unit: 'm', densities_kg_m3: { [tree.geometries[0].id]: 2 } })
    const native = await api.inspectCompMass(massSnapshot, { length_unit: 'm', mass_mode: 'stored', stored_mass_unit: 'kg' })
    const pounds = await api.inspectCompMass(massSnapshot, { length_unit: 'm', mass_mode: 'stored', stored_mass_unit: 'lbm' })
    records.stored_mass = { effective, native, pounds }
    const controlled = await api.buildIsolatedDesign(wing, [{ kind: 'add_control_surface', target: { name: 'Wing' }, name: 'Elevon', surface_index: 0, u_start: .2, u_end: .8, chord_fraction: .25 }])
    await analyze('flight_grid', { bytes: controlled.bytes, name: 'grid' }, { analysis: 'vspaero_sweep', conditions: grid, settings,
      flight_grid: { beta_deg: [0,2], mach: [.1,.2], control: { group_index: 0, deflection_deg: [0,5] } } })
    let unchecked = false
    try { await api.runIsolatedNativeAnalysis(body, { analysis: 'geometry_check' }) } catch (error) { unchecked = /no configured interference cases/.test(String(error)) }
    if (!unchecked) throw new Error('An unconfigured geometry check must not claim success')
    const stability = await api.runIsolatedStability(wing, grid, { settings })
    records.stability = { ...stability, products: stability.products.map(product => ({ name: product.name, bytes: product.bytes.length, sha256: product.sha256 })) }
    const structural = await api.runIsolatedPython(wing, `
import openvsp as vsp
wing = vsp.FindGeomsWithName('Wing')[0]
index = vsp.AddFeaStruct(wing, True)
vsp.SetFeaMeshStructID(vsp.GetFeaStructID(wing, index))
print(vsp.GetFeaStructID(wing, index))
`, 'analyses')
    await analyze('fea_mesh', { bytes: structural.bytes, name: 'structure' }, { analysis: 'fea_mesh', fea_structure_id: structural.stdout.trim(), inputs: {
      BaseLen: { type: 'double', values: [3] }, MinLen: { type: 'double', values: [1] },
    } })
    api.disposeIsolatedEngines()
    return records
  })
  for (const format of ['stl','obj','iges','degen_geom']) assert.ok(evidence[`export_${format}`].products.some(product => product.bytes > 0))
  assert.ok(evidence.sweep.cases.every(row => ['cfx','cfy','cfz','cmx','cmy','cmz'].every(key => Number.isFinite(row[key]))))
  assert.ok(evidence.sweep.products.some(product => product.name.endsWith('.adb')))
  assert.ok(evidence.sweep.spanwise_loads.length > 0)
  assert.equal(evidence.flight_grid.data.runs.length, 8)
  const mass = evidence.stored_mass
  assert.ok(Math.abs(mass.native.mass_properties.mass_kg - mass.effective.mass_properties.mass_kg - 4) < 1e-6)
  assert.ok(Math.abs(mass.pounds.mass_properties.mass_kg / mass.native.mass_properties.mass_kg - .45359237) < 1e-10)
  assert.ok(evidence.stability.solver.args.includes('-stab'))
  assert.ok(evidence.stability.stability.length > 0)
  if (process.env.WEBVSP_EVIDENCE_PATH) await writeFile(process.env.WEBVSP_EVIDENCE_PATH, JSON.stringify(evidence, null, 2))
  console.log(JSON.stringify(Object.fromEntries(Object.entries(evidence).map(([name, result]) => [name, { elapsed_ms: result.elapsed_ms, products: result.products, objects: result.results?.objects.map(object => object.name) }]))))
  await context.close()
} finally { await browser.close() }
