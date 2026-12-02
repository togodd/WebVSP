import { readSweepResults } from './solverResults'
import type { IsolatedEngine } from './engine'
import type { ModelQueries } from './model'
import type { IsolatedSweepResult, IsolatedStabilityResult, WorkerRequest } from './types'
import { readStability, solverProducts } from './stability'
import { BASE, DOUBLE, finite, INT, MESH, packet, sha256, STRING, SWEEP } from './utils'
import { nativeFlightGrid } from './flightGrid'
import { vspGeomProblem } from './vspGeomGuard'

export function geometrySetProblem(geomSet: number, thinGeomSet: number): string | null {
  if (geomSet === -1 && thinGeomSet === -1) {
    return 'Both GeomSet and ThinGeomSet are -1 (empty). Use GeomSet=0 (SET_ALL) or 1 (SET_SHOWN) ' +
      'with ThinGeomSet=-1 for thick-only, or GeomSet=-1 with ThinGeomSet=0 for thin-only.'
  }
  if (geomSet === thinGeomSet) {
    return `VSPAERO thick and thin geometry both use set ${geomSet}; ` +
      'use a different thin set or -1 for thick-only before submitting.'
  }
  return null
}

export async function runSweep(
  engine: IsolatedEngine,
  model: ModelQueries,
  request: Extract<WorkerRequest, { kind: 'sweep' }>,
  snapshotSha256: string,
): Promise<IsolatedSweepResult | IsolatedStabilityResult> {
  const { call, sweepSettingContainer, settingParm } = model
  const { fs } = engine
  const analysisType = {
    [INT]: 'Int',
    [DOUBLE]: 'Double',
    [STRING]: 'String',
  } as const
  async function bindInputs(
    analysis: string,
    changes: (inputs: Record<string, number | string>) => Record<string, number | string>,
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
    const overrides = changes(inputs)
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
  for (const [key, value] of [
    ['GeomSet', geomSetOverride],
    ['ThinGeomSet', thinSetOverride],
  ] as const) {
    if (value !== undefined && (!Number.isInteger(value) || value < -1 || value > 999)) {
      throw new Error(`Invalid VSPAERO geometry set ${key}`)
    }
  }
  const slices = await call<number>('liveParmSet', container, 'VSPAERO\x1fCpSliceFlag', 0)
  if (slices !== 0) throw new Error('OpenVSP could not disable Cp slicing for this sweep')

  const sweepInputs = await bindInputs(SWEEP, (inputs) => {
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
  const setProblem = geometrySetProblem(Number(geometryInputs.GeomSet), Number(geometryInputs.ThinGeomSet))
  if (setProblem) throw new Error(setProblem)
  const meshId = await call<string>('liveAnalysisRun', MESH)
  if (!meshId) throw new Error('OpenVSP did not return VSPAERO geometry results')
  const mesh = new Uint8Array(fs.readFile(`${BASE}.vspgeom`))
  if (!mesh.byteLength) throw new Error('OpenVSP generated an empty VSPAERO mesh')
  const meshProblem = vspGeomProblem(mesh)
  if (meshProblem) {
    throw new Error(
      `${meshProblem} GeomSet=${geometryInputs.GeomSet}, ThinGeomSet=${geometryInputs.ThinGeomSet}. ` +
      'Check for thick bodies in ThinGeomSet or coincident/intersecting lifting surfaces.',
    )
  }
  const meshSha256 = await sha256(mesh)
  const rootId = await call<string>('liveAnalysisRun', SWEEP)
  if (!rootId || engine.launch?.code !== 0 || !engine.version)
    throw new Error('VSPAERO did not finish with a verifiable solver result')
  if ((await call('liveResultName', rootId)) !== 'VSPAERO_Wrapper')
    throw new Error('Unexpected VSPAERO result root')
  if (request.stability) return readStability(engine, request, snapshotSha256, rootId, meshSha256, sweepInputs, geometryInputs)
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
  return result
}
