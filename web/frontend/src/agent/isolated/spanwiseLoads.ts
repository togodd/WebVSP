import type { ModelQueries } from './model'
import type { SpanwiseLoadEntry, SpanwiseSurfaceSummary } from './types'
import { finite } from './utils'

const SPANWISE_FIELDS = [
  'FC_AoA_', 'FC_Beta_', 'FC_Mach_', 'FC_Sref_', 'FC_Bref_', 'FC_Cref_',
  'VortexSheet', 'TrailVort', 'Xavg', 'Yavg', 'Zavg', 'dSpan', 'SoverB',
  'Chord', 'dArea', 'cl', 'cd', 'cs', 'cli', 'cdi',
  'cx', 'cy', 'cz', 'cmx', 'cmy', 'cmz',
  'cl*c/cref', 'cd*c/cref', 'cmy*c/cref', 'StallFact',
] as const

export function summarizeSpanwiseSurfaces(
  fields: Record<string, unknown>,
  sref: number,
  bref: number,
): SpanwiseSurfaceSummary[] {
  const sheets = Array.isArray(fields.VortexSheet) ? (fields.VortexSheet as number[]) : []
  const yavg = Array.isArray(fields.Yavg) ? (fields.Yavg as number[]) : []
  const chord = Array.isArray(fields.Chord) ? (fields.Chord as number[]) : []
  const dspan = Array.isArray(fields.dSpan) ? (fields.dSpan as number[]) : []
  const soverb = Array.isArray(fields.SoverB) ? (fields.SoverB as number[]) : []
  const cl = Array.isArray(fields.cl) ? (fields.cl as number[]) : []
  const cd = Array.isArray(fields.cd) ? (fields.cd as number[]) : []
  const cmy = Array.isArray(fields.cmy) ? (fields.cmy as number[]) : []
  const clccref = Array.isArray(fields['cl*c/cref']) ? (fields['cl*c/cref'] as number[]) : []
  const n = Math.min(yavg.length, cl.length)
  if (!n) return []

  const groups = new Map<number, number[]>()
  for (let i = 0; i < n; i += 1) {
    const key = i < sheets.length && Number.isInteger(sheets[i]) ? sheets[i] : 0
    const list = groups.get(key)
    if (list) list.push(i)
    else groups.set(key, [i])
  }

  const denom = finite(sref) && sref > 0 && finite(bref) && bref > 0 ? sref * bref : 0
  const halfSpan = finite(bref) && bref > 0 ? bref / 2 : 0
  const out: SpanwiseSurfaceSummary[] = []
  for (const [vortexSheet, indices] of [...groups.entries()].sort((a, b) => a[0] - b[0])) {
    const ys = indices.map((i) => yavg[i]).filter(finite)
    const cls = indices.map((i) => cl[i]).filter(finite)
    const cds = indices.map((i) => cd[i]).filter(finite)
    const cmys = indices.map((i) => cmy[i]).filter(finite)
    const etas = indices.map((i) => {
      if (i < soverb.length && finite(soverb[i])) return soverb[i]
      return halfSpan > 0 && finite(yavg[i]) ? Math.abs(yavg[i]) / halfSpan : 0
    })
    let rootMomentPos = 0
    let rootMomentNeg = 0
    for (const i of indices) {
      if (i < chord.length && i < dspan.length && finite(yavg[i]) && finite(cl[i]) && finite(chord[i]) && finite(dspan[i])) {
        const contrib = Math.abs(yavg[i]) * cl[i] * chord[i] * dspan[i]
        if (yavg[i] >= 0) rootMomentPos += contrib
        else rootMomentNeg += contrib
      }
    }
    const maxHalfMoment = Math.max(Math.abs(rootMomentPos), Math.abs(rootMomentNeg))
    const rbmCoeff = denom > 0 ? maxHalfMoment / denom : null
    const clcc = indices.map((i) => (i < clccref.length && finite(clccref[i]) ? clccref[i] : null))
    out.push({
      vortex_sheet: vortexSheet,
      points: indices.length,
      y_min: ys.length ? Math.min(...ys) : null,
      y_max: ys.length ? Math.max(...ys) : null,
      eta_min: etas.length ? Math.min(...etas) : null,
      eta_max: etas.length ? Math.max(...etas) : null,
      cl_min: cls.length ? Math.min(...cls) : null,
      cl_max: cls.length ? Math.max(...cls) : null,
      cd_min: cds.length ? Math.min(...cds) : null,
      cd_max: cds.length ? Math.max(...cds) : null,
      cmy_min: cmys.length ? Math.min(...cmys) : null,
      cmy_max: cmys.length ? Math.max(...cmys) : null,
      cl_c_cref_max: clcc.some((v) => v !== null) ? Math.max(...(clcc.filter((v): v is number => v !== null))) : null,
      root_bending_moment_coeff: rbmCoeff !== null && finite(rbmCoeff) ? rbmCoeff : null,
    })
  }
  return out
}

export async function readSpanwiseLoads(
  model: ModelQueries,
  loadIds: string[],
  sref: number,
  bref: number,
): Promise<SpanwiseLoadEntry[]> {
  const { call } = model
  return Promise.all(
    loadIds.map(async (id) => {
      const available = await call<string[]>('liveResultNames', id)
      const names = SPANWISE_FIELDS.filter((name) => available.includes(name))
      const entries = await Promise.all(
        names.map(async (name) => {
          const { value } = await call<{ value: unknown[] }>('liveResultValues', id, name)
          if (!Array.isArray(value) || value.some((item) => typeof item === 'number' && !finite(item))) {
            throw new Error(`Invalid spanwise load ${name}`)
          }
          return [name, value] as const
        }),
      )
      if (!names.includes('Yavg') || !names.includes('cl')) {
        throw new Error('Missing sectional load coordinates or lift')
      }
      const fields = Object.fromEntries(entries)
      const scalar = (k: string) => {
        const v = fields[k]
        return Array.isArray(v) && v.length && finite(v[0]) ? Number(v[0]) : null
      }
      return {
        id,
        alpha_deg: scalar('FC_AoA_'),
        beta_deg: scalar('FC_Beta_'),
        mach: scalar('FC_Mach_'),
        fields,
        surfaces: summarizeSpanwiseSurfaces(fields, scalar('FC_Sref_') ?? sref, scalar('FC_Bref_') ?? bref),
      }
    }),
  )
}
