import type { IsolatedEngine } from './engine'
import type { ModelQueries } from './model'
import type { IsolatedSweepResult, SweepSettings, SweepRequest } from './types'
import { expectedFlightCases, expandedAxis, sameFlightCase } from './flightGrid'
import { finite, near } from './utils'
export async function readSweepResults(
  engine: IsolatedEngine,
  model: ModelQueries,
  request: SweepRequest & Required<Pick<SweepRequest, 'conditions'>>,
  snapshotSha256: string,
  rootId: string,
  meshSha256: string,
  sweepInputs: Record<string, string | number>,
  geometryInputs: Record<string, string | number>,
): Promise<IsolatedSweepResult> {
  const { call } = model
  const { conditions, settings = {}, name } = request
  // VSPAERO writes L/D as CL/CD. At a single zero-lift, inviscid point it can
  // be 0/0 and serialize as NaN even though every coefficient is valid.
  const liftToDrag = (cl: number, cd: number) => finite(cl) && finite(cd) && cd !== 0 ? cl / cd : NaN
  async function fields(id: string, names: readonly string[], lenient: readonly string[] = []) {
    const entries = await Promise.all(
      names.map(async (field) => {
        const { value } = await call<{ value: unknown[] }>('liveResultValues', id, field).catch(
          (error) => {
            throw new Error(
              `VSPAERO field ${field}: ${error instanceof Error ? error.message : String(error)}`,
            )
          },
        )
        if (Array.isArray(value) && value.length && !value.every((item) => finite(item) || (lenient.includes(field) && typeof item === 'number'))) throw new Error(`VSPAERO non-finite result field ${field}`)
        if (!Array.isArray(value) || !value.length) {
          throw new Error(`Invalid VSPAERO result field ${field}`)
        }
        return [field, value as number[]] as const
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
  const allHistories = childNames.filter((child) => child.name === 'VSPAERO_History')
  const polars = childNames.filter((child) => child.name === 'VSPAERO_Polar')
  const expected = expectedFlightCases(sweepInputs)
  const count = expected.length
  // The native reader expands Reynolds force recalculations into synthetic
  // history records, copying the original solve's convergence history.
  if (allHistories.length !== count || polars.length !== 1)
    throw new Error(`VSPAERO returned incomplete coverage: ${allHistories.length} histories and ${polars.length} polars for ${count} cases`)
  const headers = await Promise.all(allHistories.map(async history => ({ ...history,
    header: await fields(history.id, ['FC_AoA_', 'FC_Beta_', 'FC_Mach_', 'FC_ReCref_']) })))
  const seen = new Set<number>()
  for (const { header } of headers) {
    const index = expected.findIndex((wanted, i) => !seen.has(i) && sameFlightCase({ alpha: header.FC_AoA_[0], beta: header.FC_Beta_[0], mach: header.FC_Mach_[0], reynolds: header.FC_ReCref_[0] }, wanted))
    if (index < 0) throw new Error('Native history headers contain duplicate or unrequested flight cases')
    seen.add(index)
  }
  // Native synthesized Reynolds histories mix scalar copies with full vectors.
  // Read convergence from the actual first-Re solve; coefficients come from
  // the independently matched polar row, never from a synthesized time history.
  const histories = headers.filter(({ header }) => near(header.FC_ReCref_[0], Number(sweepInputs.ReCref), 1))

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
    { length: conditions.alpha_points },
    (_, index) =>
      conditions.alpha_start_deg +
      index *
        (conditions.alpha_points === 1 ? 0 : (conditions.alpha_end_deg - conditions.alpha_start_deg) / (conditions.alpha_points - 1)),
  )
  const setupAlpha = setupValues('AoA')
  const axes = [
    ['Mach', 'MachStart', 'MachEnd', 'MachNpts'], ['Beta', 'BetaStart', 'BetaEnd', 'BetaNpts'],
    ['ReCref', 'ReCref', 'ReCrefEnd', 'ReCrefNpts'],
  ] as const
  if (setupAlpha.length !== requestedAlpha.length || setupAlpha.some((value, i) => !near(value, requestedAlpha[i], 1e-9)))
    throw new Error('VSPAERO setup did not match the requested alpha conditions')
  for (const [name, start, end, count] of axes) {
    const actual = setupValues(name), wanted = expandedAxis(sweepInputs, start, end, count)
    if (actual.length !== wanted.length || actual.some((value, i) => !near(value, wanted[i], 1e-9)))
      throw new Error(`VSPAERO setup did not match requested ${name} conditions`)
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
  ], ['L_D'])
  if (Object.values(polar).some((column) => column.length !== count))
    throw new Error('VSPAERO polar is incomplete')
  const historyRows = await Promise.all(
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
        ], ['L/D'])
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
        throw new Error(`VSPAERO history has incomplete or invalid iteration data (Re=${h.FC_ReCref_[0]}, WakeIter=${h.WakeIter.length}, fields=${Object.entries(h).map(([key,value])=>`${key}:${value.length}`).join(',')})`)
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
      if (!expected.some(item => sameFlightCase({ alpha: h.FC_AoA_[0], beta: h.FC_Beta_[0], mach: historyMach, reynolds: h.FC_ReCref_[0] }, item)))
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
        ld: finite(h['L/D'][index]) ? h['L/D'][index] : liftToDrag(h.CLtot[index], h.CDtot[index]),
        log10_l2_residual: h['log10( L2Residual )'][index],
        log10_max_residual: h['log10( MaxResidual )'][index],
        wake_iteration: h.WakeIter[index],
        history_id: id,
      }
    }),
  )
  // Native VSPAERO solves once per Alpha/Beta/Mach. Subsequent Reynolds
  // cases use ReCalculateForces, sharing that inviscid convergence history.
  const usedPolar = new Set<number>()
  const usedHistories = new Set<string>()
  const rows = expected.map(wanted => {
    const index = polar.Alpha.findIndex((alpha, i) => !usedPolar.has(i) && sameFlightCase({ alpha, beta: polar.Beta[i], mach: polar.Mach[i], reynolds: polar.Re_1e6[i] * 1e6 }, wanted))
    if (index < 0) throw new Error('VSPAERO polar has missing, duplicate or unrequested flight cases')
    usedPolar.add(index)
    const history = historyRows.filter(row => sameFlightCase({ alpha: row.alpha_deg, beta: row.beta_deg, mach: row.mach, reynolds: row.reynolds }, { ...wanted, reynolds: Number(sweepInputs.ReCref) }))
    if (history.length !== 1) throw new Error('VSPAERO convergence history is missing or ambiguous')
    const row = history[0]
    usedHistories.add(row.history_id)
    const recalculated = !near(wanted.reynolds, Number(sweepInputs.ReCref), 1)
    if (!recalculated) {
      for (const [column, key] of [['CLtot','cl'],['CDtot','cd'],['CMytot','cmy'],['CFxtot','cfx'],['CFytot','cfy'],['CFztot','cfz'],['CMxtot','cmx'],['CMztot','cmz']] as const) {
        if (finite(row[key]) && !near(row[key], polar[column][index], 1e-10)) throw new Error(`VSPAERO final ${column} differs between history and polar`)
      }
    }
    return { ...row, alpha_deg: wanted.alpha, beta_deg: wanted.beta, mach: polar.Mach[index], reynolds: wanted.reynolds,
      cl: polar.CLtot[index], cd: polar.CDtot[index], cmy: polar.CMytot[index],
      ld: finite(polar.L_D[index]) ? polar.L_D[index] : liftToDrag(polar.CLtot[index], polar.CDtot[index]),
      cfx: polar.CFxtot[index], cfy: polar.CFytot[index], cfz: polar.CFztot[index], cmx: polar.CMxtot[index], cmz: polar.CMztot[index],
      force_recalculated: recalculated, convergence_reynolds: Number(sweepInputs.ReCref) }
  })
  if (usedHistories.size !== historyRows.length) throw new Error('Unrequested native convergence history')
  rows.sort((a, b) => a.alpha_deg - b.alpha_deg || a.beta_deg - b.beta_deg || a.mach - b.mach || a.reynolds - b.reynolds)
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
