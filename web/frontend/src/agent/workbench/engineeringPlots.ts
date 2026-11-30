/** Plot only finite receipt values. Keep native surfaces and flight conditions separate. */
export type PlotSeries = { label: string; points: { x: number; y: number }[] }
export type EvidencePlot = { id: string; title: string; x: string; y: string; bars?: boolean; series: PlotSeries[] }
export const record = (value: unknown): Record<string, unknown> => value !== null && typeof value === 'object' ? value as Record<string, unknown> : {}
const rows = (value: unknown) => Array.isArray(value) ? value.map(record) : []
const numeric = (value: unknown): value is number => typeof value === 'number' && Number.isFinite(value)

export function engineeringPlots(data: Record<string, unknown>): EvidencePlot[] {
  const native = record(data.data)
  const cases = rows(native.cases)
  const plots: EvidencePlot[] = []
  for (const [id, title, x, y, xlabel, ylabel] of [
    ['lift', 'CL–α', 'alpha_deg', 'cl', 'α (deg)', 'CL'],
    ['drag', 'CD–CL', 'cl', 'cd', 'CL', 'CD'],
    ['moment', 'Cm–α', 'alpha_deg', 'cmy', 'α (deg)', 'Cm'],
  ]) {
    const groups = new Map<string, PlotSeries>()
    for (const row of cases) {
      if (!numeric(row[x]) || !numeric(row[y])) continue
      const label = `Mach ${row.mach ?? 'native'} · β ${row.beta_deg ?? 0} · δ ${row.deflection_deg ?? 'native'}`
      const series = groups.get(label) ?? { label, points: [] }
      series.points.push({ x: row[x], y: row[y] }); groups.set(label, series)
    }
    if (groups.size) plots.push({ id, title, x: xlabel, y: ylabel, series: [...groups.values()].map(s => ({ ...s, points: s.points.sort((a,b) => a.x-b.x) })) })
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
      const series = sheets.get(sheet) ?? { label: `α ${Array.isArray(f.FC_AoA_) ? f.FC_AoA_[0] : '?'} · sheet ${sheet}`, points: [] }
      series.points.push({ x, y }); sheets.set(sheet, series)
    }
    spanwise.push(...[...sheets.values()].map(s => ({ ...s, points: s.points.sort((a,b) => a.x-b.x) })))
  }
  if (spanwise.length) plots.push({ id: 'spanwise', title: 'Cl(y)', x: 'y (native length)', y: 'section cl', series: spanwise })
  const mission = Array.isArray(data.segments) ? data : native
  const masses: [string, unknown][] = [['Empty', mission.empty_mass_kg], ['Battery', mission.battery_mass_kg], ['Fuel burn', mission.fuel_burn_kg], ['Reserve fuel', mission.reserve_fuel_kg]]
  const parts = masses.filter((item): item is [string, number] => numeric(item[1]) && item[1] >= 0)
  if (parts.length) plots.push({ id: 'mass', title: 'Mission mass', x: 'Recorded components (payload excluded if absent)', y: 'kg', bars: true,
    series: parts.map(([label,y],x) => ({ label, points: [{ x, y }] })) })
  return plots
}
