import type { ModelQueries } from './model'
import type { DesignBuildState } from './designState'
import type { DesignResolution } from './designResolution'
import type { DesignParameters } from './designParameters'
import type { VspModule } from './engineTypes'
import type { DesignOperation, DesignReadback } from './types'
import { finite } from './utils'

export async function applyAirfoilProfile(op: Extract<DesignOperation, { kind: 'set_airfoil_profile' | 'set_airfoil' }>, model: ModelQueries,
  state: DesignBuildState, resolution: DesignResolution, parameters: DesignParameters, fs: VspModule['FS']) {
  const id = resolution.targetId(op.target)
  const section = await resolution.sectionId(id, op.section)
  const profile = op.profile ?? (op.kind === 'set_airfoil' && op.naca4 ? { family: 'naca4' as const, code: op.naca4 } : undefined)
  if (!profile) throw new Error('An explicit airfoil profile is required')
  const shapes = { naca4: 7, naca5: 16, six_series: 8, cst: 13, biconvex: 9, wedge: 10, coordinates: 12 }
  const shape = shapes[profile.family]
  if (shape === undefined) throw new Error('Unknown native airfoil family')
  await model.call('liveChangeXSecShape', section, String(shape))
  await model.call('liveUpdate')
  const station = await resolution.sectionId(id, op.section)
  if (await model.call<number>('liveXSecShape', station) !== shape) throw new Error('Native airfoil shape readback mismatch')
  const requested: Record<string, number> = {}
  const details: Record<string, unknown> = { family: profile.family, shape }
  const read: NonNullable<DesignReadback['parameters']> = []
  if (profile.family === 'naca4') {
    if (!/^(?:00|[1-9][1-9])(?:0[1-9]|[1-9][0-9])$/.test(profile.code)) throw new Error('Invalid NACA four-digit code')
    Object.assign(requested, { CamberInputFlag: 0, Camber: Number(profile.code[0])/100,
      CamberLoc: Number(profile.code[1])/10 || .2, ThickChord: Number(profile.code.slice(2))/100 })
    details.code = profile.code
  } else if (profile.family === 'naca5') {
    if (!/^[1-6][1-5]0(?:0[1-9]|[1-9][0-9])$/.test(profile.code)) throw new Error('Native five-digit family supports non-reflex codes; supply reflex sections as coordinates or CST')
    Object.assign(requested, { IdealCl: Number(profile.code[0]) * .15, CamberLoc: Number(profile.code[1]) * .05, ThickChord: Number(profile.code.slice(3)) / 100 })
    details.code = profile.code
  } else if (profile.family === 'six_series') {
    const series = ['63','64','65','66','67','63A','64A','65A'].indexOf(profile.series)
    if (series < 0 || !finite(profile.ideal_cl) || profile.ideal_cl < 0 || profile.ideal_cl > 2 || !finite(profile.a) || profile.a < 0 || profile.a > 1) throw new Error('Invalid six-series parameters')
    Object.assign(requested, { Series: series, IdealCl: profile.ideal_cl, ThickChord: profile.thickness_ratio, ...(series < 5 ? { A: profile.a } : {}) })
    details.series = profile.series
    details.effective_a = series < 5 ? profile.a : .8
  } else if (profile.family === 'cst') {
    for (const [side, values] of [['Upper', profile.upper], ['Lower', profile.lower]] as const) {
      if (!Array.isArray(values) || values.length < 2 || values.length > 32 || !values.every(finite)) throw new Error('CST needs 2–32 finite coefficients per side')
      await model.api(`Set${side}CST`, 'sL', station, values.length - 1, values.join('\n'))
      const actual = await model.api<number[]>(`Get${side}CSTCoefs`, 'L', station)
      if (actual.length !== values.length || actual.some((value, i) => !finite(value) || Math.abs(value - values[i]) > 1e-10)) throw new Error('Native CST coefficients readback mismatch')
      details[side.toLowerCase()] = actual
    }
  } else if (profile.family === 'coordinates') {
    if (!profile.data?.trim() || profile.data.length > 256_000 || profile.data.includes('\0')) throw new Error('A bounded Selig/Lednicer .dat payload is required')
    const path = '/work/agent-airfoil.dat'
    fs.writeFile(path, new TextEncoder().encode(profile.data))
    await model.api('ReadFileAirfoil', 'ss', station, path)
    fs.unlink(path)
    details.input_bytes = new TextEncoder().encode(profile.data).byteLength
  } else requested.ThickChord = profile.thickness_ratio
  for (const [name, value] of Object.entries(requested)) {
    if (!finite(value) || name === 'ThickChord' && (value <= 0 || value > .5)) throw new Error('Invalid native airfoil parameter')
    read.push(...await parameters.setParameter(station, true, { name }, value))
  }
  await model.call('liveUpdate')
  state.airfoilChecks.push({ geometry: id, section: op.section, shape })
  state.readback.push({ kind: op.kind, geometry_id: id, section_id: station, parameters: read, details,
    ...(profile.family === 'naca4' ? { naca4: profile.code } : {}) })
}
