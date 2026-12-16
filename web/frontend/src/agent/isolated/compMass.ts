import type { IsolatedEngine } from './engine'
import type { ModelQueries } from './model'
import type { CompMassOptions, IsolatedCompMass } from './types'
import { finite, packet } from './utils'

/** Native CSG and volume integration, always inside the disposable engine Worker. */
export async function computeCompMass(
  engine: IsolatedEngine, model: ModelQueries, snapshot: string, options: CompMassOptions, modeId?: string,
): Promise<IsolatedCompMass> {
  const { call } = engine
  const tree = await model.geometryTree()
  let geomSet = options.geom_set ?? 0
  if (modeId) {
    if (options.geom_set !== undefined || options.densities_kg_m3)
      throw new Error('Native Mode supplies the geometry set and stored material presets')
    if (!(await model.api<string[]>('GetAllModes', 'V0')).includes(modeId))
      throw new Error('Unknown native MassProp Mode')
    const normal = await call<string>('liveParmFind', modeId, 'Sets\x1fNormalSet')
    geomSet = Number((await model.getParm(normal)).value)
  }
  async function execute(analysis: string, ints: Record<string, number>) {
    await call('liveAnalysisDefaults', analysis)
    for (const [name, value] of Object.entries({ ...ints, UseModeFlag: modeId ? 1 : 0 }))
      await call('liveAnalysisSetInt', analysis, packet(name, value))
    if (modeId) await call('liveAnalysisSetString', analysis, packet('ModeID', modeId))
    return call<string>('liveAnalysisRun', analysis)
  }
  if (!Number.isInteger(geomSet) || geomSet < 0 || geomSet >= await call<number>('liveNumSets')) throw new Error('Unknown native geometry set')
  if (![0, 1, 2].includes(options.slice_dir ?? 0)) throw new Error('Invalid mass slicing axis')
  if (options.half_mesh && (options.mass_mode || options.densities_kg_m3)) throw new Error('Run half-mesh CompGeom separately from full-set MassProps')
  const membership = await Promise.all(tree.geoms.map(async geom => ({ geom, included: await call<boolean>('liveGetSetFlag', geom.id, '', geomSet) })))
  const geoms = membership.filter(row => row.included).map(row => row.geom)
  if (!geoms.length || geoms.length > 64) throw new Error('CompGeom requires 1–64 source geometries')
  const values = async <T>(id: string, key: string) => {
    const r = await call<{ value: T[] }>('liveResultValues', id, key)
    if (!Array.isArray(r.value) || !r.value.length) throw new Error(`Missing native result ${key}`)
    return r.value
  }
  const numbers = async (id: string, key: string) => {
    const r = await values<number>(id, key)
    if (!r.every(finite)) throw new Error(`Nonfinite native result ${key}`)
    return r
  }
  const id = await execute('CompGeom', { Set: geomSet, HalfMeshFlag: options.half_mesh ? 1 : 0 })
  const [mesh] = await values<string>(id, 'Mesh_GeomID')
  const names = await values<string>(id, 'Comp_Name')
  const fields = ['Wet_Area', 'Theo_Area', 'Wet_Vol', 'Theo_Vol'] as const
  const arrays = await Promise.all(fields.map(f => numbers(id, f)))
  if (arrays.some(a => a.length !== names.length)) throw new Error('CompGeom component arrays disagree')
  const components = names.map((name, i) => ({ name, wet_area: arrays[0][i], theoretical_area: arrays[1][i], wet_volume: arrays[2][i], theoretical_volume: arrays[3][i] }))
  const totals = {
    wet_area: (await numbers(id, 'Total_Wet_Area'))[0],
    theoretical_area: (await numbers(id, 'Total_Theo_Area'))[0],
    wet_volume: (await numbers(id, 'Total_Wet_Vol'))[0],
    theoretical_volume: (await numbers(id, 'Total_Theo_Vol'))[0],
  }
  if (totals.wet_area <= 0 || Object.values(totals).some(v => v < 0)) throw new Error('Invalid native CompGeom totals')
  // Exclude the mesh introduced by CSG from subsequent all-geometry mass integration.
  await call('liveDeleteGeom', mesh)
  const output: IsolatedCompMass = {
    snapshot_sha256: snapshot, length_unit: options.length_unit, components, totals,
    mass_properties: null, density_assumptions: options.densities_kg_m3 ?? {},
    wetted_reference_ratio: options.reference_area ? totals.wet_area / options.reference_area : null,
    warnings: ['Native tessellation/CSG approximation; intersections, open surfaces and slice resolution can affect results. Theoretical surface area is not projected wing planform area.',
      'Density and units are user assumptions. Geometry volume alone is not physical aircraft mass.'],
  }
  const STORED_MASS_SCALES: Record<string, number> = { kg: 1, lbm: 0.45359237, slug: 14.5939029372 }
  if (
    options.mass_mode === 'stored' &&
    (options.densities_kg_m3 || options.length_unit === 'native' || !(options.stored_mass_unit && options.stored_mass_unit in STORED_MASS_SCALES))
  ) {
    throw new Error('Stored mass requires explicit m/ft and native kg/lbm/slug mass units, without density overrides')
  }
  if (options.densities_kg_m3 || options.mass_mode === 'stored') {
    let excludedPointMassCount = 0
    let excludedPointMassSum = 0
    if (options.densities_kg_m3) {
    const source = geoms.filter(g => g.type.toLowerCase() !== 'blank')
    const keys = Object.keys(options.densities_kg_m3)
    if (options.length_unit === 'native' || keys.length !== source.length || source.some(g => !keys.includes(g.id)))
      throw new Error('Mass requires explicit m/ft units and a density for every nonblank source geometry')
    const scale = options.length_unit === 'ft' ? .3048 : 1
    for (const g of geoms) {
      const pmId = await call<string>('liveParmFind', g.id, 'Mass_Props\x1fPointMass').catch(() => '')
      if (pmId) {
        const pmVal = Number((await model.getParm(pmId)).value)
        if (finite(pmVal) && pmVal > 0) {
          excludedPointMassCount++
          excludedPointMassSum += pmVal
        }
      }
      await call('liveParmSet', g.id, 'Mass_Props\x1fPointMass', 0)
    }
    for (const g of source) {
      const density = options.densities_kg_m3[g.id]
      if (!finite(density) || density <= 0 || density > 1e7) throw new Error('Invalid effective solid density')
      for (const [key, value] of Object.entries({ Shell_Flag: 0, Density: density * scale ** 3 })) {
        const actual = await call<number>('liveParmSet', g.id, `Mass_Props\x1f${key}`, value)
        if (!finite(actual) || Math.abs(actual - value) > 1e-8 * Math.max(1, value)) throw new Error('Native density assumption did not read back')
      }
    }
    }
    const massSet = options.mass_set ?? geomSet
    if (!Number.isInteger(massSet) || massSet < 0 || massSet >= await call<number>('liveNumSets')) {
      throw new Error('Unknown native mass geometry set')
    }
    await call('liveUpdate')
    const massId = await execute('MassProp', {
      Set: massSet, NumMassSlices: options.slices ?? 40, MassSliceDir: options.slice_dir ?? 0,
    })
    const massScale =
      options.mass_mode === 'stored'
        ? (STORED_MASS_SCALES[options.stored_mass_unit ?? ''] ?? (() => { throw new Error(`Unsupported stored_mass_unit: ${options.stored_mass_unit}`) })())
        : 1
    const mass = (await numbers(massId, 'Total_Mass'))[0] * massScale
    const cg = (await values<number[]>(massId, 'Total_CG'))[0]
    const totalVolume = (await numbers(massId, 'Total_Volume'))[0]
    if (!finite(mass) || mass <= 0 || cg.length !== 3 || !cg.every(finite) || !finite(totalVolume) || totalVolume < 0)
      throw new Error('Invalid native mass/CG')
    const inertiaKeys = ['Ixx', 'Iyy', 'Izz', 'Ixy', 'Ixz', 'Iyz'] as const
    const inertia = Object.fromEntries(await Promise.all(inertiaKeys.map(async k => [k, (await numbers(massId, `Total_${k}`))[0] * massScale])))
    const compMasses = (await numbers(massId, 'Comp_Mass')).map(value => value * massScale)
    const compNames = await values<string>(massId, 'Comp_Name')
    const compIds = await values<string>(massId, 'Comp_ID')
    const compCgs = await values<number[]>(massId, 'Comp_CG')
    const compVols = await numbers(massId, 'Comp_Vol')
    const compInertiaCols = Object.fromEntries(
      await Promise.all(inertiaKeys.map(async k => [k, (await numbers(massId, `Comp_${k}`)).map(value => value * massScale)])),
    ) as Record<typeof inertiaKeys[number], number[]>
    if (
      compNames.length !== compMasses.length ||
      compIds.length !== compMasses.length ||
      compCgs.length !== compMasses.length ||
      compVols.length !== compMasses.length ||
      inertiaKeys.some(k => compInertiaCols[k].length !== compMasses.length)
    ) {
      throw new Error('Native MassProp component arrays disagree')
    }
    const massComponents = compNames.map((name, i) => {
      const compCg = compCgs[i]
      if (!Array.isArray(compCg) || compCg.length !== 3 || !compCg.every(finite))
        throw new Error(`Invalid native component CG for ${name}`)
      return {
        name,
        geom_id: compIds[i],
        mass_kg: compMasses[i],
        cg: [compCg[0], compCg[1], compCg[2]] as [number, number, number],
        volume: compVols[i],
        inertia_kg_length2: {
          Ixx: compInertiaCols.Ixx[i],
          Iyy: compInertiaCols.Iyy[i],
          Izz: compInertiaCols.Izz[i],
          Ixy: compInertiaCols.Ixy[i],
          Ixz: compInertiaCols.Ixz[i],
          Iyz: compInertiaCols.Iyz[i],
        },
      }
    })
    output.mass_properties = {
      mass_kg: mass,
      mass_set: massSet,
      cg,
      total_volume: totalVolume,
      length_unit: options.length_unit,
      inertia_unit: options.length_unit === 'ft' ? 'kg*ft^2' : options.length_unit === 'm' ? 'kg*m^2' : 'kg*native^2',
      inertia_kg_length2: inertia,
      component_masses_kg: compMasses,
      components: massComponents,
      approximation: options.mass_mode === 'stored'
        ? `Native stored solid/shell and point mass properties, interpreting model mass units as ${options.stored_mass_unit}. No equipment, fuel or payload budget is inferred.`
        : (excludedPointMassCount > 0
            ? `WARNING: This model ALREADY stores PointMass > 0 on ${excludedPointMassCount} component(s) (raw sum ${excludedPointMassSum.toFixed(2)}), which mass_mode="effective_solid" ZEROED AND EXCLUDED! Re-run comp_mass with mass_mode="stored", stored_mass_unit="kg", length_unit="m" to measure the model's actual stored masses. `
            : '') + 'Effective homogeneous solid densities override stored shell/material settings in this Worker only. Stored point masses are excluded. No equipment, fuel or payload budget is inferred.',
    }
  }
  return output
}
