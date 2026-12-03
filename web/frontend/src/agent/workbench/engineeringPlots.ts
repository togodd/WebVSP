import { analysisReceipts, nativeScalars, record, type AnalysisReceipt } from './analysisViews'
import { acceptableConvergence } from './convergence'
export { record } from './analysisViews'

/** Plot only finite receipt values. Keep native surfaces and flight conditions separate. */
export type PlotSeries = { label: string; points: { x: number; y: number }[] }
export type EvidencePlot = { id: string; title: string; x: string; y: string; bars?: boolean; series: PlotSeries[] }
const rows = (value: unknown) => Array.isArray(value) ? value.map(record) : []
const numeric = (value: unknown): value is number => typeof value === 'number' && Number.isFinite(value)

export function engineeringPlots(
  payload: Record<string, unknown>,
  receipts: AnalysisReceipt[] = analysisReceipts(payload),
): EvidencePlot[] {
  const plots: EvidencePlot[] = []
  const add = (plot: EvidencePlot, analysis: unknown) => {
    const existing = plots.find((item) => item.id === plot.id)
    if (!existing) return plots.push(plot)
    const prefix = String(analysis ?? 'analysis')
    existing.series.push(...plot.series.map((series) => ({
      ...series,
      label: series.label.startsWith(`${prefix} · `) ? series.label : `${prefix} · ${series.label}`,
    })))
  }
  for (const receipt of receipts) {
    const native = record(receipt.data)
    const role = receipt.delivery_role === 'base' ? 'Base'
      : receipt.delivery_role === 'candidate' ? 'Candidate' : ''
    const cases = rows(native.cases)
    for (const [id, title, x, y, xlabel, ylabel] of [
      ['lift', 'CL–α', 'alpha_deg', 'cl', 'α (deg)', 'CL'],
      ['drag', 'CD–CL', 'cl', 'cd', 'CL', 'CD'],
      ['moment', 'Cm–α', 'alpha_deg', 'cmy', 'α (deg)', 'Cm'],
    ]) {
      const groups = new Map<string, PlotSeries>()
      for (const row of cases) {
        if (!numeric(row[x]) || !numeric(row[y]) || row.invalid) continue
        if (numeric(row.log10_max_residual) && !acceptableConvergence(row.log10_max_residual)) continue
        const label = `${role ? `${role} · ` : ''}Mach ${row.mach ?? 'native'} · β ${row.beta_deg ?? 0} · δ ${row.deflection_deg ?? 'native'}`
        const series = groups.get(label) ?? { label, points: [] }
        series.points.push({ x: row[x], y: row[y] }); groups.set(label, series)
      }
      if (groups.size) add({ id, title, x: xlabel, y: ylabel, series: [...groups.values()].map(s => ({ ...s, points: s.points.sort((a,b) => a.x-b.x) })) },
        role || receipt.analysis)
    }
    const spanwise: PlotSeries[] = []
    for (const load of rows(native.spanwise_loads)) {
      const f = record(load.fields)
      if (!Array.isArray(f.Yavg) || !Array.isArray(f.cl) || f.Yavg.length !== f.cl.length) continue
      const sheets = new Map<string, PlotSeries>()
      for (let i=0; i<f.Yavg.length; i++) {
        const x: unknown = f.Yavg[i], y: unknown = f.cl[i]
        if (!numeric(x) || !numeric(y)) continue
        const sheet = String(Array.isArray(f.VortexSheet) ? f.VortexSheet[i] : 'native')
        const series = sheets.get(sheet) ?? {
          label: `${role ? `${role} · ` : ''}α ${Array.isArray(f.FC_AoA_) ? f.FC_AoA_[0] : '?'} · sheet ${sheet}`,
          points: [],
        }
        series.points.push({ x, y }); sheets.set(sheet, series)
      }
      spanwise.push(...[...sheets.values()].map(s => ({ ...s, points: s.points.sort((a,b) => a.x-b.x) })))
    }
    if (spanwise.length) add({ id: 'spanwise', title: 'Cl(y)', x: 'y (native length)', y: 'section cl', series: spanwise },
      role || receipt.analysis)
    if (receipt.analysis === 'planar_slice') {
      const slice = rows(record(receipt.results).objects).find(item => item.name === 'Slice')
      const fields = rows(slice?.fields)
      const positions = fields.find(item => item.name === 'Slice_Loc')?.value
      const areas = fields.find(item => item.name === 'Slice_Area')?.value
      if (Array.isArray(positions) && Array.isArray(areas) && positions.length === areas.length) {
        const points = positions.flatMap((x, index) => numeric(x) && numeric(areas[index]) ? [{ x, y: areas[index] }] : [])
        if (points.length) add({ id: 'slices', title: 'PlanarSlice', x: 'Position (native)', y: 'Area (native²)',
          series: [{ label: role || 'PlanarSlice', points }] }, role)
      }
    }
    const report = record(receipt.report)
    if (receipt.analysis === 'vsp_study' || receipt.analysis === 'vsp_trim') {
      const trim = receipt.analysis === 'vsp_trim'
      const configuration = record(report.configuration)
      const metric = trim ? 'cl' : String(report.metric ?? configuration.metric ?? '')
      const groups = new Map<string, PlotSeries>()
      for (const sample of rows(report.samples)) {
        const vector = Array.isArray(sample.x) ? sample.x : []
        const x = trim ? sample.alpha_deg : vector[0]
        const y = sample[metric]
        if (!numeric(x) || !numeric(y)) continue
        const second = vector[1]
        const label = numeric(second) ? `${trim ? 'δ' : 'x₂'}=${second}` : metric
        const series = groups.get(label) ?? { label, points: [] }
        series.points.push({ x, y })
        groups.set(label, series)
      }
      if (groups.size) add({ id: trim ? 'trim' : 'study', title: trim ? 'Trim' : 'Study',
        x: trim ? 'α (deg)' : 'x₁', y: metric,
        series: [...groups.values()].map(item => ({ ...item, points: item.points.sort((a, b) => a.x - b.x) })),
      }, role || receipt.analysis)
    }
  }
  const waveSeries = receipts.filter(item => item.analysis === 'wave_drag').flatMap(receipt => {
    const fields = nativeScalars(receipt)
    return numeric(fields.Mach) && numeric(fields.CDWave) ? [{
      label: `M=${fields.Mach}`, points: [{ x: fields.Mach, y: fields.CDWave }],
    }] : []
  })
  if (waveSeries.length) plots.push({ id: 'wave', title: 'WaveDrag', x: 'Mach', y: 'CDWave', series: waveSeries })
  const mission = Array.isArray(payload.segments) ? payload : record(receipts[0]?.data)
  const masses: [string, unknown][] = [['Empty', mission.empty_mass_kg], ['Battery', mission.battery_mass_kg], ['Fuel burn', mission.fuel_burn_kg], ['Reserve fuel', mission.reserve_fuel_kg]]
  const parts = masses.filter((item): item is [string, number] => numeric(item[1]) && item[1] >= 0)
  if (parts.length) plots.push({ id: 'mass', title: 'Mission mass', x: 'Recorded components (payload excluded if absent)', y: 'kg', bars: true,
    series: parts.map(([label,y],x) => ({ label, points: [{ x, y }] })) })
  return plots
}
