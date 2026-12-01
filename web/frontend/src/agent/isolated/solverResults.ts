import type { IsolatedEngine } from './engine'
import type { ModelQueries } from './model'
import type { IsolatedSweepResult, SweepSettings, WorkerRequest } from './types'
import { finite, near } from './utils'
export async function readSweepResults(
  engine: IsolatedEngine,
  model: ModelQueries,
  request: Extract<WorkerRequest, { kind: 'sweep' }>,
  snapshotSha256: string,
  rootId: string,
  meshSha256: string,
  sweepInputs: Record<string, string | number>,
  geometryInputs: Record<string, string | number>,
): Promise<IsolatedSweepResult> {
  const { call } = model
  const { conditions, settings = {}, name } = request
  async function fields(id: string, names: readonly string[]) {
    const entries = await Promise.all(
      names.map(async (field) => {
        const { value } = await call<{ value: unknown[] }>('liveResultValues', id, field).catch(
          (error) => {
            throw new Error(
              `VSPAERO field ${field}: ${error instanceof Error ? error.message : String(error)}`,
            )
          },
        )
        if (!Array.isArray(value) || !value.length || !value.every(finite)) {
          throw new Error(`Invalid VSPAERO result field ${field}`)
        }
        return [field, value] as const
      }),
    )
    return Object.fromEntries(entries)
  }

  const { value: children } = await call<{ value: string[] }>(
    'liveResultValues',
    rootId,
    'ResultsVec',
  )
  if (!Array.isArray(children) || !children.length || new Set(children).size !== children.length) {
    throw new Error('VSPAERO result root is missing unique child results')
  }
  const childNames = await Promise.all(
    children.map(async (id) => ({
      id,
      name: await call('liveResultName', id),
    })),
  )
  const histories = childNames.filter((child) => child.name === 'VSPAERO_History')
  const polars = childNames.filter((child) => child.name === 'VSPAERO_Polar')
  const count = conditions.alpha_points
  if (histories.length !== count || polars.length !== 1)
    throw new Error('VSPAERO returned an incomplete alpha sweep')

  function setupValues(key: string) {
    const entries = engine.launch!.setup.split('\n').filter((line) => line.startsWith(`${key} = `))
    if (entries.length !== 1) throw new Error(`Missing or ambiguous VSPAERO setup setting ${key}`)
    return entries[0]
      .slice(key.length + 3)
      .split(',')
      .map((text) => {
        const value = Number(text)
        if (!text.trim() || !finite(value)) throw new Error(`Invalid VSPAERO setup setting ${key}`)
        return value
      })
  }
  function scalarSetup(key: string) {
    const values = setupValues(key)
    if (values.length !== 1) throw new Error(`Expected one VSPAERO setup value for ${key}`)
    return values[0]
  }
  const requestedAlpha = Array.from(
    { length: count },
    (_, index) =>
      conditions.alpha_start_deg +
      index *
        (count === 1 ? 0 : (conditions.alpha_end_deg - conditions.alpha_start_deg) / (count - 1)),
  )
  const setupAlpha = setupValues('AoA')
  const setupMach = scalarSetup('Mach'),
    setupBeta = scalarSetup('Beta'),
    setupReynolds = scalarSetup('ReCref')
  if (
    setupAlpha.length !== count ||
    setupAlpha.some((alpha, index) => !near(alpha, requestedAlpha[index], 1e-10)) ||
    setupMach !== sweepInputs.MachStart ||
    setupBeta !== sweepInputs.BetaStart ||
    setupReynolds !== sweepInputs.ReCref
  ) {
    throw new Error('VSPAERO setup did not match the requested flow conditions')
  }
  const setupReference = {
    sref: scalarSetup('Sref'),
    bref: scalarSetup('Bref'),
    cref: scalarSetup('Cref'),
    xcg: scalarSetup('X_cg'),
    ycg: scalarSetup('Y_cg'),
    zcg: scalarSetup('Z_cg'),
  }
  const setupChecks = {
    Vinf: 'Vinf',
    Rho: 'Rho',
    Sref: 'Sref',
    bref: 'Bref',
    cref: 'Cref',
    Xcg: 'X_cg',
    Ycg: 'Y_cg',
    Zcg: 'Z_cg',
  } as const
  for (const [key, field] of Object.entries(setupChecks)) {
    const requested = settings[key as keyof SweepSettings]
    if (requested !== undefined && scalarSetup(field) !== requested) {
      throw new Error(`Effective VSPAERO setup did not match the ${key} override`)
    }
  }
  const setupWake = scalarSetup('WakeIters')
  if (setupWake !== (sweepInputs.FixedWakeFlag ? 0 : sweepInputs.WakeNumIter)) {
    throw new Error('VSPAERO setup did not match the captured wake settings')
  }

  const polar = await fields(polars[0].id, [
    'Alpha',
    'Beta',
    'Mach',
    'Re_1e6',
    'CLtot',
    'CDtot',
    'CMytot',
    'CFxtot', 'CFytot', 'CFztot', 'CMxtot', 'CMztot',
    'L_D',
  ])
  if (Object.values(polar).some((column) => column.length !== count))
    throw new Error('VSPAERO polar is incomplete')
  const rows = await Promise.all(
    histories.map(async ({ id }) => {
      // One diverged case must not throw away the whole sweep: read the numeric columns
      // leniently and mark the case invalid, so the caller can report it as unusable.
      let h: Record<string, number[]>
      try {
        h = await fields(id, [
          'FC_AoA_',
          'FC_Beta_',
          'FC_Mach_',
          'FC_ReCref_',
          'FC_Sref_',
          'FC_Bref_',
          'FC_Cref_',
          'FC_Xcg_',
          'FC_Ycg_',
          'FC_Zcg_',
          'WakeIter',
          'CLtot',
          'CDtot',
          'CDi',
          'CDiw',
          'CMytot',
          'CFxtot', 'CFytot', 'CFztot', 'CMxtot', 'CMztot',
          'L/D',
          'log10( L2Residual )',
          'log10( MaxResidual )',
        ])
      } catch (error) {
        const detail = error instanceof Error ? error.message : String(error)
        if (!/non-finite/.test(detail)) throw error
        const header = await fields(id, ['FC_AoA_', 'FC_Beta_', 'FC_Mach_', 'FC_ReCref_'])
        return {
          alpha_deg: header.FC_AoA_[0],
          beta_deg: header.FC_Beta_[0],
          mach: header.FC_Mach_[0],
          reynolds: header.FC_ReCref_[0],
          cl: NaN,
          cd: NaN,
          cmy: NaN,
          cfx: NaN, cfy: NaN, cfz: NaN, cmx: NaN, cmz: NaN,
          ld: NaN,
          log10_l2_residual: NaN,
          log10_max_residual: NaN,
          wake_iteration: 0,
          history_id: id,
          invalid: 'VSPAERO produced a non-finite coefficient for this case. ' +
            `GeomSet=${geometryInputs.GeomSet}, ThinGeomSet=${geometryInputs.ThinGeomSet}. ` +
            'Check whether thick bodies entered ThinGeomSet or whether surfaces are coincident/intersecting.',
        }
      }
      const index = h.WakeIter.length - 1
      if (
        ['CLtot', 'CDtot', 'CMytot', 'CFxtot', 'CFytot', 'CFztot', 'CMxtot', 'CMztot', 'L/D', 'log10( L2Residual )', 'log10( MaxResidual )'].some(
          (key) => h[key].length !== index + 1,
        ) ||
        h.WakeIter.some(
          (iteration, i) =>
            !Number.isInteger(iteration) || (i > 0 && iteration <= h.WakeIter[i - 1]),
        )
      ) {
        throw new Error('VSPAERO history has incomplete or invalid iteration data')
      }
      for (const [field, key] of [
        ['FC_Sref_', 'sref'],
        ['FC_Bref_', 'bref'],
        ['FC_Cref_', 'cref'],
      ] as const) {
        if (
          h[field].length !== 1 ||
          h[field][0] <= 0 ||
          !near(h[field][0], setupReference[key], 1e-7)
        ) {
          throw new Error('VSPAERO history reference quantities differ from the solver setup')
        }
      }
      for (const [field, key] of [
        ['FC_Xcg_', 'xcg'],
        ['FC_Ycg_', 'ycg'],
        ['FC_Zcg_', 'zcg'],
      ] as const) {
        // The history header writes 7 decimal places. Keep the full setup precision in the result.
        if (h[field].length !== 1 || !near(h[field][0], setupReference[key], 1e-7)) {
          throw new Error('VSPAERO history moment center differs from the solver setup')
        }
      }
      // The history header stores angles as float and writes 7 decimal places.
      // VSPAERO raises small Mach internally; the polar may retain the setup value.
      const historyMach = h.FC_Mach_[0]
      const smallMach = setupMach < 0.001 && near(historyMach, 0.001, 1e-7)
      if (
        !near(h.FC_Beta_[0], setupBeta, 2e-5) ||
        (!near(historyMach, setupMach, 1e-7) && !smallMach) ||
        h.FC_ReCref_[0] !== setupReynolds
      )
        throw new Error('VSPAERO history flow conditions differ from the solver setup')
      return {
        alpha_deg: h.FC_AoA_[0],
        beta_deg: h.FC_Beta_[0],
        mach: historyMach,
        reynolds: h.FC_ReCref_[0],
        cl: h.CLtot[index],
        cd: h.CDtot[index],
        cdi: h.CDi[index],
        cdi_wake: h.CDiw[index],
        cmy: h.CMytot[index],
        cfx: h.CFxtot[index], cfy: h.CFytot[index], cfz: h.CFztot[index], cmx: h.CMxtot[index], cmz: h.CMztot[index],
        ld: h['L/D'][index],
        log10_l2_residual: h['log10( L2Residual )'][index],
        log10_max_residual: h['log10( MaxResidual )'][index],
        wake_iteration: h.WakeIter[index],
        history_id: id,
      }
    }),
  )
  rows.sort((left, right) => left.alpha_deg - right.alpha_deg)
  const polarAlphas = polar.Alpha.map((alpha, index) => ({
    alpha,
    index,
  })).sort((left, right) => left.alpha - right.alpha)
  for (let i = 0; i < count; i++) {
    const { alpha, index } = polarAlphas[i]
    if (
      !near(rows[i].alpha_deg, requestedAlpha[i], 2e-5) ||
      !near(alpha, requestedAlpha[i], 2e-5) ||
      !near(polar.Beta[index], setupBeta, 2e-5) ||
      !near(polar.Mach[index], setupMach, 1e-6) ||
      !near(polar.Re_1e6[index] * 1e6, setupReynolds, 1) ||
      (i > 0 && (rows[i].alpha_deg <= rows[i - 1].alpha_deg || alpha <= polarAlphas[i - 1].alpha))
    ) {
      throw new Error('VSPAERO results did not cover the requested alpha grid')
    }
    // An invalid case has no meaningful moment to cross-check against the polar.
    if (Number.isFinite(rows[i].cmy) && !near(rows[i].cmy, polar.CMytot[index], 1e-10)) {
      throw new Error('VSPAERO final history pitching moment differs from the polar')
    }
    for (const [column, key] of [['CFxtot','cfx'],['CFytot','cfy'],['CFztot','cfz'],['CMxtot','cmx'],['CMztot','cmz']] as const) {
      if (Number.isFinite(rows[i][key]) && !near(rows[i][key], polar[column][index], 1e-10)) throw new Error(`VSPAERO final ${column} differs between history and polar`)
    }
  }
  return {
    snapshotSha256,
    modelName: name,
    rootId,
    cases: rows,
    spanwise_loads: await Promise.all(childNames.filter(child => child.name === 'VSPAERO_Load').map(async ({ id }) => {
      // Rotor-only efficiency fields can be undefined on a fixed wing. Read the
      // native dimensional coordinates and sectional coefficients explicitly.
      const available = await call<string[]>('liveResultNames', id)
      const names = ['FC_AoA_', 'FC_Beta_', 'FC_Mach_', 'VortexSheet', 'TrailVort', 'Xavg', 'Yavg', 'Zavg', 'dSpan', 'Chord', 'dArea', 'cl', 'cd', 'cs', 'cx', 'cy', 'cz', 'cmx', 'cmy', 'cmz'].filter(name => available.includes(name))
      const entries = await Promise.all(names.map(async name => {
        const { value } = await call<{ value: unknown[] }>('liveResultValues', id, name)
        if (!Array.isArray(value) || value.some(item => typeof item === 'number' && !finite(item))) throw new Error(`Invalid spanwise load ${name}`)
        return [name, value] as const
      }))
      if (!names.includes('Yavg') || !names.includes('cl')) throw new Error('Missing sectional load coordinates or lift')
      return { id, fields: Object.fromEntries(entries) }
    })),
    reference: setupReference,
    solver: {
      exitCode: 0,
      args: engine.launch!.args,
      setup: engine.launch!.setup,
      version: engine.version!,
      meshSha256,
    },
    geometryInputs,
    sweepInputs,
  }
}
