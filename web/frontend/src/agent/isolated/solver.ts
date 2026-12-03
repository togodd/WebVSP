import { readSweepResults } from './solverResults'
import type { IsolatedEngine } from './engine'
import type { ModelQueries } from './model'
import type { IsolatedSweepResult, IsolatedStabilityResult, WorkerRequest } from './types'
import { readStability, solverProducts } from './stability'
import { BASE, DOUBLE, finite, INT, MESH, packet, sha256, STRING, SWEEP } from './utils'
import { nativeFlightGrid } from './flightGrid'
import { vspGeomProblem } from './vspGeomGuard'

import { geometryFailure } from './workerErrors'

export async function validateGeometrySets(model: ModelQueries, geomSet: number, thinSet: number) {
  const { call } = model
  const count = await call<number>('liveNumSets')
  const requested = [geomSet, thinSet]
  const diagnostic = { GeomSet: geomSet, ThinGeomSet: thinSet, set_count: count }
  const valid = (index: number) => Number.isInteger(index) && index >= 0 && index < count
  const members = new Map<number, string[]>()
  for (const index of new Set(requested.filter(valid))) {
    members.set(index, await call<string[]>('liveGeomSetAtIndex', '', '', index))
  }
  const thin = members.get(thinSet) ?? []
  const thinIds = new Set(thin)
  const overlap = (members.get(geomSet) ?? []).filter(id => thinIds.has(id))
  const invalid = requested.filter(index => index !== -1 && !valid(index))
  const empty = requested.filter(index => index !== -1 && members.get(index)?.length === 0)
  const code = invalid.length ? 'INVALID_GEOM_SET'
    : empty.length || requested.every(index => index === -1) ? 'EMPTY_GEOM_SET'
    : overlap.length ? 'OVERLAPPING_GEOM_SETS' : undefined
  const { geoms } = thin.length || overlap.length ? await model.geometryTree() : { geoms: [] }
  const describe = (ids: string[]) => ids.slice(0, 12).map(id => {
    const part = geoms.find(geom => geom.id === id)
    return { id, name: part?.name.slice(0, 80), type: part?.type }
  })
  const thickBodies = geoms.filter(geom => thinIds.has(geom.id) && ['FUSELAGE', 'POD'].includes(geom.type.toUpperCase()))
  const thin_body_warning = thickBodies.length ? {
    geometry: describe(thickBodies.map(part => part.id)),
    next_action: 'Check the surface representation. Move thick bodies to a disjoint GeomSet if they should be panelled.',
  } : undefined
  if (!code) return { ...diagnostic, thin_body_warning }

  const nonempty_sets = []
  for (let index = 0; index < count && nonempty_sets.length < 16; index++) {
    const ids = members.get(index) ?? await call<string[]>('liveGeomSetAtIndex', '', '', index)
    if (!ids.length) continue
    const name = await call<string>('liveSetName', '', '', index)
    nonempty_sets.push({ index, name: name.slice(0, 80), member_count: ids.length })
  }
  const message = code === 'INVALID_GEOM_SET' ? `Native geometry set index out of range: ${invalid.join(', ')}.`
    : code === 'OVERLAPPING_GEOM_SETS' ? `Thick and thin geometry sets share ${overlap.length} part(s).`
    : empty.length ? `Requested native set(s) ${empty.join(', ')} contain no geometry.`
    : 'Both GeomSet and ThinGeomSet are -1 (disabled).'
  throw geometryFailure(code, 'preflight', message,
    'Use nonempty disjoint native sets or populate the requested set with vsp_design set_geom_set. Use -1 only for the unused representation.',
    { ...diagnostic, nonempty_sets, overlap: describe(overlap), thin_body_warning })
}

export async function computeVspGeometry(engine: Pick<IsolatedEngine, 'fs' | 'call'>,
  path: string, diagnostic: Record<string, unknown>) {
  const { fs, call } = engine
  const action = 'Check the effective thick and thin sets for valid, nonintersecting OpenVSP surfaces, then edit the geometry before retrying.'
  const slash = path.lastIndexOf('/')
  if (fs.readdir(path.slice(0, slash)).includes(path.slice(slash + 1))) fs.unlink(path)
  let meshId: string
  try {
    meshId = await call<string>('liveAnalysisRun', MESH)
  } catch {
    throw geometryFailure('VSPGEOM_NOT_GENERATED', 'compute_geometry', 'OpenVSP failed while preparing the VSPAERO mesh.', action, diagnostic)
  }
  let mesh: Uint8Array<ArrayBuffer>
  try {
    mesh = new Uint8Array(fs.readFile(path))
  } catch {
    throw geometryFailure('VSPGEOM_NOT_GENERATED', 'compute_geometry', 'OpenVSP did not generate a readable VSPAERO mesh.', action, diagnostic)
  }
  if (!mesh.byteLength) throw geometryFailure('VSPGEOM_EMPTY', 'compute_geometry', 'OpenVSP generated an empty VSPAERO mesh.', action, diagnostic)
  const problem = vspGeomProblem(mesh)
  if (problem || !meshId) throw geometryFailure('VSPGEOM_INVALID', 'compute_geometry',
    problem ?? 'OpenVSP did not return a VSPAERO geometry result ID.', action, diagnostic)
  return { mesh, meshId }
}

export async function runSweep(
  engine: IsolatedEngine,
  model: ModelQueries,
  request: Extract<WorkerRequest, { kind: 'sweep' }>,
  snapshotSha256: string,
): Promise<IsolatedSweepResult | IsolatedStabilityResult> {
  const { call, sweepSettingContainer, settingParm } = model
  const analysisType = {
    [INT]: 'Int',
    [DOUBLE]: 'Double',
    [STRING]: 'String',
  } as const
  async function bindInputs(
    analysis: string,
    changes: (inputs: Record<string, number | string>) => Record<string, number | string> | Promise<Record<string, number | string>>,
  ) {
    await call('liveAnalysisDefaults', analysis)
    const names = await call<string[]>('liveAnalysisInputNames', analysis)
    const bindings = await Promise.all(
      names.map(async (input) => {
        const type = await call<number>('liveAnalysisInputType', analysis, input)
        const suffix = analysisType[type as keyof typeof analysisType]
        if (!suffix) throw new Error(`Unsupported native input type for ${analysis}.${input}`)
        const values = await call<unknown[]>(`liveAnalysisGet${suffix}`, analysis, input)
        if (
          values.length !== 1 ||
          (type === STRING ? typeof values[0] !== 'string' : !finite(values[0]))
        ) {
          throw new Error(`Invalid native value for ${analysis}.${input}`)
        }
        return { input, suffix, value: values[0] as number | string }
      }),
    )
    const inputs = Object.fromEntries(bindings.map(({ input, value }) => [input, value]))
    const overrides = await changes(inputs)
    for (const [input, value] of Object.entries(overrides)) {
      const binding = bindings.find((item) => item.input === input)
      if (!binding) throw new Error(`Missing native input ${analysis}.${input}`)
      await call(`liveAnalysisSet${binding.suffix}`, analysis, packet(input, value))
      const [actual] = await call<(number | string)[]>(
        `liveAnalysisGet${binding.suffix}`,
        analysis,
        input,
      )
      if (actual !== value) throw new Error(`OpenVSP did not bind ${analysis}.${input}`)
      inputs[input] = actual
    }
    return inputs
  }

  const { conditions, settings = {} } = request
  const aliases: Record<string, string> = {
    WakeIters: 'WakeNumIter',
    RootWakeNodes: 'NumWakeNodes',
    WakeNodes: 'NumWakeNodes',
  }
  const normalized = Object.fromEntries(Object.entries(settings).map(([key, value]) => [aliases[key] ?? key, value]))
  await call('setVspFileName', `${BASE}.vsp3`)
  const container = await sweepSettingContainer()
  const { GeomSet: geomSetOverride, ThinGeomSet: thinSetOverride, ...sweepSettings } = normalized
  for (const [key, value] of Object.entries(sweepSettings)) {
    if (key === 'Stability') throw new Error("Select the 'stability' analysis mode; do not pass a VSPAERO override named Stability")
    if (!finite(value))
      throw new Error(`Unsupported VSPAERO override ${key}`)
    // NumWakeNodes is a VSPAEROSweep input, while the Parm container stores
    // the same source value under RootWakeNodes. Validate it in the native
    // analysis-input phase below rather than rejecting a valid sweep override.
    if (key === 'NumWakeNodes') {
      if (!Number.isInteger(value) || value < 1 || value > 1_000_000)
        throw new Error('NumWakeNodes must be a positive integer')
      continue
    }
    // Resolve against the captured VSPAERO container instead of a hardcoded
    // whitelist; native settings such as NumWakeNodes are valid overrides.
    const parm = await settingParm(container, key)
    if (
      (parm.lower !== null && value < parm.lower) ||
      (parm.upper !== null && value > parm.upper) ||
      (key === 'WakeNumIter' && !Number.isInteger(value))
    )
      throw new Error(`Outside native VSPAERO limits: ${key}`)
  }
  const slices = await call<number>('liveParmSet', container, 'VSPAERO\x1fCpSliceFlag', 0)
  if (slices !== 0) throw new Error('OpenVSP could not disable Cp slicing for this sweep')

  let diagnostic: Awaited<ReturnType<typeof validateGeometrySets>>
  const sweepInputs = await bindInputs(SWEEP, async (inputs) => {
    diagnostic = await validateGeometrySets(model, Number(geomSetOverride ?? inputs.GeomSet), Number(thinSetOverride ?? inputs.ThinGeomSet))
    if (inputs.UseModeFlag !== 0 || inputs.CGUseModeFlag !== 0) {
      throw new Error('Isolated alpha sweeps require VSPAERO geometry and CG sets instead of modes')
    }
    if (inputs.PropBladesMode !== 0 || !request.stability && inputs.UnsteadyType !== 0 || inputs.NoiseCalcFlag !== 0) {
      throw new Error(
        'Isolated alpha sweeps require the captured steady, static-blade VSPAERO configuration',
      )
    }
    if (
      (settings.Sref !== undefined || settings.bref !== undefined || settings.cref !== undefined) &&
      (settings.RefFlag ?? inputs.RefFlag) !== 0
    ) {
      throw new Error('Explicit reference dimensions require manual reference mode (RefFlag=0)')
    }
    if (settings.WakeNumIter !== undefined && inputs.FixedWakeFlag !== 0) {
      throw new Error(
        'A wake iteration override is not effective when the captured model uses a fixed wake',
      )
    }
    return {
      ...sweepSettings,
      GeomSet: geomSetOverride ?? inputs.GeomSet,
      ThinGeomSet: thinSetOverride ?? inputs.ThinGeomSet,
      UnsteadyType: request.stability ? ({ '6dof': 1, pitch: 5, adjoint: 6, roll_rate: 2, pitch_rate: 3, yaw_rate: 4 }[request.stability_mode ?? '6dof']) : 0,
      NCPU: 1,
      UseModeFlag: 0,
      StopBeforeRun: 0,
      RedirectFile: '',
      AlphaStart: conditions.alpha_start_deg,
      AlphaEnd: conditions.alpha_end_deg,
      AlphaNpts: conditions.alpha_points,
      ...nativeFlightGrid(request.flight_grid, { ...inputs, ...sweepSettings }, conditions.alpha_points),
    }
  })
  const geometryInputs = await bindInputs(MESH, () => ({
    UseModeFlag: 0,
    GeomSet: geomSetOverride ?? sweepInputs.GeomSet,
    ThinGeomSet: thinSetOverride ?? sweepInputs.ThinGeomSet,
    Symmetry: sweepInputs.Symmetry,
  }))
  const { mesh } = await computeVspGeometry(engine, `${BASE}.vspgeom`, diagnostic!)
  const meshSha256 = await sha256(mesh)
  const rootId = await call<string>('liveAnalysisRun', SWEEP)
  if (!rootId || engine.launch?.code !== 0 || !engine.version)
    throw new Error('VSPAERO did not finish with a verifiable solver result')
  if ((await call('liveResultName', rootId)) !== 'VSPAERO_Wrapper')
    throw new Error('Unexpected VSPAERO result root')
  if (request.stability) return { ...await readStability(engine, request, snapshotSha256, rootId, meshSha256, sweepInputs, geometryInputs),
    geometry_diagnostic: diagnostic! }
  const result = await readSweepResults(
    engine,
    model,
    request,
    snapshotSha256,
    rootId,
    meshSha256,
    sweepInputs,
    geometryInputs,
  )
  if (request.products) result.products = await solverProducts(engine)
  return { ...result, geometry_diagnostic: diagnostic! }
}
