import { sha256Hex } from '../../lib/crypto'
import { readSweepResults } from './solverResults'
import type { IsolatedEngine } from './engine'
import { applyGeometryMode } from './geometryMode'
import type { ModelQueries } from './model'
import type { IsolatedSweepResult, IsolatedStabilityResult, SweepRequest } from './types'
import { readStability, solverProducts } from './stability'
import { BASE, DOUBLE, finite, INT, MESH, packet, STRING, SWEEP } from './utils'
import { expandedAxis, nativeFlightGrid } from './flightGrid'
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
  const setError = invalid.length ? 'INVALID_GEOM_SET'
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
  const code = setError ?? (geomSet === -1 && thickBodies.length ? 'THICK_BODY_IN_THIN_SET' : undefined)
  if (!code) return {
    ...diagnostic,
    thick_members: members.get(geomSet) ?? [],
    thin_members: thin,
    thin_body_warning,
  }

  const nonempty_sets = []
  for (let index = 0; index < count && nonempty_sets.length < 16; index++) {
    const ids = members.get(index) ?? await call<string[]>('liveGeomSetAtIndex', '', '', index)
    if (!ids.length) continue
    const name = await call<string>('liveSetName', '', '', index)
    nonempty_sets.push({ index, name: name.slice(0, 80), member_count: ids.length })
  }
  const setSummary = nonempty_sets.map(s => `${s.index}:${s.name}(${s.member_count})`).join(', ') || 'none'
  const message = code === 'INVALID_GEOM_SET' ? `Native geometry set index out of range: ${invalid.join(', ')}. Nonempty sets on this snapshot: [${setSummary}].`
    : code === 'OVERLAPPING_GEOM_SETS' ? `Thick set GeomSet=${geomSet} and thin set ThinGeomSet=${thinSet} share ${overlap.length} part(s). Nonempty sets on this snapshot: [${setSummary}]. To disable the thick set for thin VLM, explicitly pass settings.GeomSet=-1 alongside settings.ThinGeomSet=<lifting-only set index> (do NOT leave GeomSet=0/All).`
    : code === 'THICK_BODY_IN_THIN_SET' ? `Thin-only VLM set ${thinSet} contains thick bodies: ${thickBodies.map(g => g.name).join(', ')}.`
    : empty.length ? `Requested native set(s) ${empty.join(', ')} contain no geometry. Nonempty sets on this snapshot: [${setSummary}].`
    : 'Both GeomSet and ThinGeomSet are -1 (disabled).'
  throw geometryFailure(code, 'preflight', message,
    'User sets start at set_index >= 3 (0=All, 1=Shown, 2=NotShown are built-in read-only). For thin VLM, add ONLY lifting wings/tails (no Fuselage/Pod) to a user set via vk.geometry_set("LiftingThin", [wing_ids]) inside run_python(runtime="vsp"), then run vsp_analyze on the NEW returned candidate_ref with settings.GeomSet=-1, settings.ThinGeomSet=<that_index>, RefFlag=0, Sref, bref, cref.',
    { ...diagnostic, nonempty_sets, overlap: describe(overlap), thin_body_warning })
}

export async function computeVspGeometry(engine: Pick<IsolatedEngine, 'fs' | 'call'>,
  path: string, diagnostic: Record<string, unknown>) {
  const { fs, call } = engine
  const thinWarn = diagnostic.thin_body_warning as { geometry?: Array<{ name?: string; type?: string }> } | undefined
  const thickInThinNames = (thinWarn?.geometry ?? []).map(g => `${g.name || g.type}`).filter(Boolean).join(', ')
  const action = thickInThinNames
    ? `Thick body (${thickInThinNames}) is inside ThinGeomSet=${diagnostic.ThinGeomSet}; OpenVSP cannot panel thick fuselages as thin VLM surfaces. Create lifting-only user set via vk.geometry_set("LiftingThin", [wing_ids]) on wings/tails ONLY in run_python(runtime="vsp"), then run vsp_analyze on the NEW returned candidate_ref with GeomSet=-1, ThinGeomSet=<that_index>, RefFlag=0, Sref, bref, cref.`
    : 'Check the effective thick and thin sets for valid, nonintersecting OpenVSP surfaces, then edit the geometry before retrying.'
  const slash = path.lastIndexOf('/')
  try {
    if (slash > 0 && fs.readdir(path.slice(0, slash)).includes(path.slice(slash + 1))) fs.unlink(path)
  } catch {
    /* directory or stale mesh file not present yet */
  }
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
    (problem ?? 'OpenVSP did not return a VSPAERO geometry result ID.') + (thickInThinNames ? ` Thick body (${thickInThinNames}) is inside ThinGeomSet=${diagnostic.ThinGeomSet}; use a lifting-only user set (set_index=3, wings/tails only) with GeomSet=-1, ThinGeomSet=3.` : ''),
    action, diagnostic)
  return { mesh, meshId }
}

function verifyLaunchSetup(setup: string, inputs: Record<string, number | string>) {
  const fields = new Map(setup.split(/\r?\n/).flatMap(line => {
    const [key, value] = line.split('=')
    return value === undefined ? [] : [[key.trim(), value.trim().split(',').map(item => Number(item.trim()))] as const]
  }))
  const compare = (key: string, expected: number[]) => {
    const actual = fields.get(key) ?? []
    if (expected.length !== actual.length || expected.some((value, index) =>
      !finite(actual[index]) || Math.abs(value - actual[index]) > 1e-9 * Math.max(1, Math.abs(value)))) {
      throw geometryFailure('VSPAERO_SETUP_MISMATCH', 'preflight',
        `VSPAERO setup ${key}: expected ${expected.join(', ')}, read ${actual.join(', ')}.`,
        'Inspect the frozen model settings and use compatible explicit overrides.', {})
    }
  }
  for (const [key, input] of [['Sref', 'Sref'], ['Bref', 'bref'], ['Cref', 'cref'],
    ['X_cg', 'Xcg'], ['Y_cg', 'Ycg'], ['Z_cg', 'Zcg'], ['Vinf', 'Vinf'], ['Rho', 'Rho']]) {
    compare(key, [Number(inputs[input])])
  }
  compare('WakeIters', [inputs.FixedWakeFlag ? 0 : Number(inputs.WakeNumIter)])
  for (const [key, start, end, count] of [['AoA', 'AlphaStart', 'AlphaEnd', 'AlphaNpts'],
    ['Beta', 'BetaStart', 'BetaEnd', 'BetaNpts'], ['Mach', 'MachStart', 'MachEnd', 'MachNpts'],
    ['ReCref', 'ReCref', 'ReCrefEnd', 'ReCrefNpts']]) {
    compare(key, expandedAxis(inputs, start, end, count))
  }
}

export async function runSweep(
  engine: IsolatedEngine,
  model: ModelQueries,
  request: SweepRequest,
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

  const { settings = {} } = request
  const aliases: Record<string, string> = {
    WakeIters: 'WakeNumIter',
    RootWakeNodes: 'NumWakeNodes',
    WakeNodes: 'NumWakeNodes',
  }
  const normalized: Record<string, number> = {}
  for (const [key, value] of Object.entries(settings)) {
    const input = aliases[key] ?? key
    if (normalized[input] !== undefined && normalized[input] !== value)
      throw new Error(`Conflicting overrides for ${input}.`)
    normalized[input] = value
  }
  await call('setVspFileName', `${BASE}.vsp3`)
  const container = await sweepSettingContainer()
  const { GeomSet: geomSetOverride, ThinGeomSet: thinSetOverride, ...sweepSettings } = normalized
  const mode = await applyGeometryMode(model, container, request.mode_id, geomSetOverride, thinSetOverride)
  const thickSet = mode?.geomSet ?? geomSetOverride
  const thinSet = mode?.thinGeomSet ?? thinSetOverride
  for (const [key, value] of Object.entries(sweepSettings)) {
    if (['AlphaStart', 'AlphaEnd', 'AlphaNpts'].includes(key))
      throw new Error(`Set ${key} through options.conditions.`)
    if (key === 'WakeNumIter' && value > 64) throw new Error('WakeNumIter above 64 exceeds the isolated solver limit.')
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

  let captured: Record<string, string | number> = {}
  let alpha = request.conditions
  let diagnostic!: Awaited<ReturnType<typeof validateGeometrySets>>
  const sweepInputs = await bindInputs(SWEEP, async (inputs) => {
    captured = { ...inputs }
    const effective = { ...inputs, ...sweepSettings }
    if (inputs.CGUseModeFlag !== 0 || effective.CGUseModeFlag !== 0)
      throw new Error('VSPAERO CG Mode is unsupported. Use a fixed moment center or an explicit native CG set.')
    if (!mode && effective.UseModeFlag !== 0)
      throw new Error('Select geometry Mode with options.mode_id or the model binding.')
    if (effective.PropBladesMode !== 0 || !request.stability && effective.UnsteadyType !== 0 || effective.NoiseCalcFlag !== 0) {
      throw new Error('Use a steady, static-blade VSPAERO configuration with noise analysis disabled.')
    }
    if (['Sref', 'bref', 'cref'].some(key => sweepSettings[key] !== undefined) && effective.RefFlag !== 0)
      throw new Error(`Reference dimension overrides require RefFlag=0; effective RefFlag is ${effective.RefFlag}.`)
    if (sweepSettings.WakeNumIter !== undefined && effective.FixedWakeFlag !== 0)
      throw new Error(`WakeNumIter=${sweepSettings.WakeNumIter} conflicts with effective FixedWakeFlag=${effective.FixedWakeFlag}.`)
    if (effective.FixedWakeFlag === 0 && Number(effective.WakeNumIter) > 64)
      throw new Error(`Inherited WakeNumIter=${effective.WakeNumIter} exceeds 64; explicitly request a smaller value.`)
    if (effective.RefFlag !== 0 && effective.RefFlag !== 1) throw new Error('Unknown VSPAERO reference mode.')
    for (const key of ['Sref', 'bref', 'cref', 'Vinf', 'Rho', 'Xcg', 'Ycg', 'Zcg']) {
      const value = effective[key]
      if (!finite(value) || (!['Xcg', 'Ycg', 'Zcg'].includes(key) && value <= 0))
        throw new Error(`Invalid effective ${key}: ${value}.`)
    }
    if (effective.RefFlag === 1) {
      const wing = (await model.geometryTree()).geoms.find(geom => geom.id === effective.WingID)
      if (wing?.type.toUpperCase() !== 'WING')
        throw new Error('The captured component reference wing is missing (RefFlag=1 requires a valid WingID). Pass settings.RefFlag=0 with explicit positive Sref, bref, cref (recommended), or set WingID to an existing WING geom_id.')
    }
    const capturedCount = Number(inputs.AlphaNpts)
    const capturedStart = Number(inputs.AlphaStart)
    alpha ??= { alpha_start_deg: capturedStart,
      // The native one-point grid uses AlphaStart and ignores the saved endpoint.
      alpha_end_deg: capturedCount === 1 ? capturedStart : Number(inputs.AlphaEnd), alpha_points: capturedCount }
    const { alpha_start_deg: start, alpha_end_deg: end, alpha_points: count } = alpha
    const maxAlphaPoints = request.stability ? 5 : 41
    if (!finite(start) || !finite(end) || start < -180 || end > 180 || !Number.isInteger(count) || count < 1 ||
      count > maxAlphaPoints || (count === 1 ? start !== end : start >= end))
      throw new Error(
        `Invalid effective VSPAERO alpha grid: ${start} to ${end} with ${count} points ` +
        `(allowed alpha_points: 1..${maxAlphaPoints}${request.stability ? ' for vspaero_stability; use alpha_points=1 with alpha_start_deg==alpha_end_deg for a single operating AoA' : ''}; ` +
        `single-point requires start==end, multi-point requires start<end).`,
      )
    const flow = nativeFlightGrid(request.flight_grid, inputs, sweepSettings, count)
    const caseCount = count * flow.BetaNpts * flow.MachNpts * flow.ReCrefNpts
    if (caseCount > (request.caseLimit ?? 41)) throw new Error(`Effective flight grid exceeds ${request.caseLimit ?? 41} cases per control setting.`)
    if (request.stability && (caseCount !== count || request.stability_mode && !['6dof', 'pitch'].includes(request.stability_mode) && count !== 1))
      throw new Error('The requested stability mode requires a scalar flow grid.')
    diagnostic = await validateGeometrySets(model, Number(thickSet ?? inputs.GeomSet), Number(thinSet ?? inputs.ThinGeomSet))
    return {
      ...sweepSettings,
      GeomSet: thickSet ?? inputs.GeomSet,
      ThinGeomSet: thinSet ?? inputs.ThinGeomSet,
      UnsteadyType: request.stability ? ({ '6dof': 1, pitch: 5, adjoint: 6, roll_rate: 2, pitch_rate: 3, yaw_rate: 4 }[request.stability_mode ?? '6dof']) : 0,
      NCPU: 1, UseModeFlag: mode ? 1 : 0, ...(mode ? { ModeID: mode.id } : {}), StopBeforeRun: 0, RedirectFile: '',
      AlphaStart: start, AlphaEnd: end, AlphaNpts: count,
      ...flow,
    }
  })
  const geometryInputs = await bindInputs(MESH, () => ({
    UseModeFlag: mode ? 1 : 0,
    ...(mode ? { ModeID: mode.id } : {}),
    GeomSet: thickSet ?? sweepInputs.GeomSet,
    ThinGeomSet: thinSet ?? sweepInputs.ThinGeomSet,
    Symmetry: sweepInputs.Symmetry,
  }))
  const { mesh } = await computeVspGeometry(engine, `${BASE}.vspgeom`, diagnostic!)
  const meshSha256 = await sha256Hex(mesh)
  const configuration = {
    alpha_source: request.conditions ? 'explicit' : 'captured',
    captured: Object.fromEntries(Object.keys(sweepInputs).filter(key =>
      ['GeomSet', 'ThinGeomSet', 'AlphaStart', 'AlphaEnd', 'AlphaNpts', 'RefFlag', 'WingID', 'Sref', 'bref', 'cref',
        'Xcg', 'Ycg', 'Zcg', 'Vinf', 'Rho', 'MachStart', 'BetaStart', 'ReCref', 'WakeNumIter', 'FixedWakeFlag'].includes(key)
        || key in normalized).map(key => [key, captured[key]])),
    overrides: normalized,
    ...(mode ? { mode } : {}),
    flight_grid: request.flight_grid ?? null,
  }
  engine.setSetupGuard(setup => verifyLaunchSetup(setup, sweepInputs))
  const rootId = await call<string>('liveAnalysisRun', SWEEP)
  const verifiedRequest = { ...request, conditions: alpha! }
  if (!rootId || engine.launch?.code !== 0 || !engine.version)
    throw new Error('VSPAERO did not finish with a verifiable solver result')
  if ((await call('liveResultName', rootId)) !== 'VSPAERO_Wrapper')
    throw new Error('Unexpected VSPAERO result root')
  if (request.stability) return { ...await readStability(engine, verifiedRequest, snapshotSha256, rootId, meshSha256, sweepInputs, geometryInputs),
    geometry_diagnostic: diagnostic, configuration }
  const result = await readSweepResults(
    engine,
    model,
    verifiedRequest,
    snapshotSha256,
    rootId,
    meshSha256,
    sweepInputs,
    geometryInputs,
  )
  result.products = await solverProducts(engine)
  return { ...result, geometry_diagnostic: diagnostic, configuration }
}
