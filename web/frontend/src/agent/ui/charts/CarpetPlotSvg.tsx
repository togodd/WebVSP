/** Pure-SVG 2D Parameter Sweep Carpet Plot (MTOW vs staggered X/Y iso-lines). */
import { useEffect, useState } from 'react'
import { convertFromSi, displayUnit, useUnitStore } from '../../../domain/units/unitSystem'
import type { LedgerParameterSweep, LedgerParameterSweepCell } from '../../transport/ledgerClient'

const PARAM_LABELS: Record<string, { zh: string; en: string; siUnit?: string; unitLabel?: string }> = {
  aspect_ratio: { zh: 'AR', en: 'AR' },
  wing_loading_pa: { zh: 'W/S', en: 'W/S', siUnit: 'Pa' },
  cd0: { zh: 'CD0', en: 'CD0' },
  oswald_e: { zh: 'e', en: 'e' },
  speed_m_s: { zh: 'V', en: 'V', siUnit: 'm/s' },
  altitude_m: { zh: 'h', en: 'h', siUnit: 'm' },
  battery_specific_energy_wh_kg: { zh: 'E_batt', en: 'E_batt', unitLabel: 'Wh/kg' },
  empty_weight_fraction: { zh: 'We/W0', en: 'We/W0' },
}

function fmtVal(v: number | null | undefined, digits = 3): string {
  return typeof v === 'number' && Number.isFinite(v) ? Number(v.toPrecision(digits)).toString() : '—'
}

export function CarpetPlotSvg({
  sweep,
  l,
}: {
  sweep: LedgerParameterSweep
  l: (cn: string, en: string) => string
}) {
  const unitSystem = useUnitStore((s) => s.system)
  const massU = displayUnit('kg', unitSystem)
  const [hovered, setHovered] = useState<LedgerParameterSweepCell | null>(null)

  useEffect(() => {
    setHovered(null)
  }, [sweep])

  const grid = sweep.grid ?? []
  const nx = sweep.x_values?.length ?? 0
  const ny = sweep.y_values?.length ?? 0
  if (nx < 2 || ny < 2 || grid.length < 2) return null

  const cells: Array<{ cell: LedgerParameterSweepCell; ix: number; iy: number; carpetX: number; mtowDisp: number }> = []
  for (let iy = 0; iy < ny; iy++) {
    const row = grid[iy] ?? []
    for (let ix = 0; ix < nx; ix++) {
      const cell = row[ix]
      if (!cell || typeof cell.mtow_kg !== 'number' || !Number.isFinite(cell.mtow_kg)) continue
      const u = ix / Math.max(1, nx - 1)
      const v = iy / Math.max(1, ny - 1)
      const carpetX = u + 0.55 * v
      const mtowDisp = convertFromSi(cell.mtow_kg, 'kg', unitSystem).value
      cells.push({ cell, ix, iy, carpetX, mtowDisp })
    }
  }
  if (cells.length === 0) {
    return (
      <div className="wb-led-reason" data-testid="wb-svg-carpet">
        {l('扫描范围内所有网格点均未闭合（不可行），请放宽约束或翼载/展弦比范围。', 'No closed design points in sweep bounds; widen AR / W/S or propulsion limits.')}
      </div>
    )
  }

  const w = 340
  const h = 184
  const pad = { l: 48, r: 16, t: 20, b: 28 }
  const pw = w - pad.l - pad.r
  const ph = h - pad.t - pad.b

  const cxMin = Math.min(...cells.map((c) => c.carpetX))
  const cxMax = Math.max(...cells.map((c) => c.carpetX))
  const yVals = cells.map((c) => c.mtowDisp)
  const yRawMin = Math.min(...yVals)
  const yRawMax = Math.max(...yVals)
  const invariantMtow = Math.abs(yRawMax - yRawMin) <= Math.max(1e-6, yRawMax * 1e-5)
  const yMin = yRawMin * 0.94
  const yMax = yRawMax * 1.06

  const sx = (cx: number) =>
    cxMax - cxMin <= 1e-6 ? pad.l + pw * 0.5 : pad.l + ((cx - cxMin) / (cxMax - cxMin)) * pw
  const sy = (mtow: number) => pad.t + ph - ((mtow - yMin) / Math.max(1e-6, yMax - yMin)) * ph

  const byIdx = new Map<string, (typeof cells)[number]>()
  for (const item of cells) byIdx.set(`${item.iy}:${item.ix}`, item)

  // Flush subpaths whenever an interior null cell breaks contiguity
  const yIsoPaths: string[] = []
  for (let iy = 0; iy < ny; iy++) {
    let seg: string[] = []
    for (let ix = 0; ix < nx; ix++) {
      const it = byIdx.get(`${iy}:${ix}`)
      if (it) {
        seg.push(`${sx(it.carpetX).toFixed(1)},${sy(it.mtowDisp).toFixed(1)}`)
      } else {
        if (seg.length >= 2) yIsoPaths.push(`M ${seg.join(' L ')}`)
        seg = []
      }
    }
    if (seg.length >= 2) yIsoPaths.push(`M ${seg.join(' L ')}`)
  }

  const xIsoPaths: string[] = []
  for (let ix = 0; ix < nx; ix++) {
    let seg: string[] = []
    for (let iy = 0; iy < ny; iy++) {
      const it = byIdx.get(`${iy}:${ix}`)
      if (it) {
        seg.push(`${sx(it.carpetX).toFixed(1)},${sy(it.mtowDisp).toFixed(1)}`)
      } else {
        if (seg.length >= 2) xIsoPaths.push(`M ${seg.join(' L ')}`)
        seg = []
      }
    }
    if (seg.length >= 2) xIsoPaths.push(`M ${seg.join(' L ')}`)
  }

  const xMeta = PARAM_LABELS[sweep.x_param] ?? { zh: sweep.x_param, en: sweep.x_param }
  const yMeta = PARAM_LABELS[sweep.y_param] ?? { zh: sweep.y_param, en: sweep.y_param }
  const fmtAxis = (meta: { siUnit?: string; unitLabel?: string }, raw: number) => {
    if (meta.siUnit) {
      const c = convertFromSi(raw, meta.siUnit, unitSystem)
      return `${fmtVal(c.value, 3)} ${c.unit}`
    }
    return meta.unitLabel ? `${fmtVal(raw, 3)} ${meta.unitLabel}` : fmtVal(raw, 3)
  }

  const active = hovered ?? sweep.best_point
  const activeStatus = active
    ? active.feasible
      ? l('可行', 'Feasible')
      : !active.stall_ok
        ? l('失速受限', 'Stall')
        : !active.thrust_ok
          ? l('推力不足', 'Thrust')
          : l('不可行', 'Infeasible')
    : ''

  return (
    <div className="wb-led-chart" data-testid="wb-svg-carpet">
      <div className="wb-led-chart-title">
        <span>{l(`地毯图 · ${xMeta.zh} × ${yMeta.zh} → MTOW (${massU})`, `Carpet Plot · ${xMeta.en} × ${yMeta.en} → MTOW (${massU})`)}</span>
        <small>
          {active
            ? `${xMeta.en}=${fmtAxis(xMeta, active.x)} · ${yMeta.en}=${fmtAxis(yMeta, active.y)} · MTOW=${
                active.mtow_kg != null ? fmtVal(convertFromSi(active.mtow_kg, 'kg', unitSystem).value, 3) : '—'
              } ${massU} · L/D=${fmtVal(active.ld_cruise, 3)} (${activeStatus})`
            : `${sweep.feasible_count}/${sweep.total_count} ${l('可行', 'feasible')}`}
        </small>
      </div>
      <svg viewBox={`0 0 ${w} ${h}`} className="wb-led-svg" role="img" aria-label="Parameter sweep carpet plot">
        <text x={pad.l} y={12} fontSize="8" fill="currentColor" fillOpacity="0.8">MTOW ({massU})</text>
        <g fontSize="7.5" fill="currentColor" fillOpacity="0.75">
          <circle cx={w - 134} cy={9} r="2.6" fill="#22c55e" />
          <text x={w - 129} y={11.5}>{l('可行', 'Feasible')}</text>
          <circle cx={w - 86} cy={9} r="2.6" fill="#ef4444" />
          <text x={w - 81} y={11.5}>{l('受限', 'Infeas')}</text>
          <circle cx={w - 40} cy={9} r="3.2" fill="#facc15" />
          <text x={w - 34} y={11.5}>{l('最优', 'Best')}</text>
        </g>
        <line x1={pad.l} y1={pad.t} x2={pad.l} y2={pad.t + ph} stroke="currentColor" strokeOpacity="0.35" />
        <line x1={pad.l} y1={pad.t + ph} x2={pad.l + pw} y2={pad.t + ph} stroke="currentColor" strokeOpacity="0.35" />
        {yIsoPaths.map((d, i) => (
          <path key={`y-${i}`} d={d} fill="none" stroke="#38bdf8" strokeWidth="1.25" strokeOpacity="0.72" />
        ))}
        {xIsoPaths.map((d, i) => (
          <path key={`x-${i}`} d={d} fill="none" stroke="#a78bfa" strokeWidth="1.25" strokeOpacity="0.72" strokeDasharray="3 2" />
        ))}
        {cells.map((it) => {
          const isBest =
            sweep.best_point &&
            Math.abs(it.cell.x - sweep.best_point.x) < 1e-6 &&
            Math.abs(it.cell.y - sweep.best_point.y) < 1e-6
          const tip = `${xMeta.en}=${fmtAxis(xMeta, it.cell.x)}, ${yMeta.en}=${fmtAxis(yMeta, it.cell.y)} | MTOW=${fmtVal(it.mtowDisp, 3)} ${massU} | L/D=${fmtVal(it.cell.ld_cruise, 3)} | ${it.cell.feasible ? 'Feasible' : 'Infeasible'}`
          return (
            <circle
              key={`${it.iy}-${it.ix}`}
              cx={sx(it.carpetX)}
              cy={sy(it.mtowDisp)}
              r={isBest ? 4.8 : 3.2}
              fill={isBest ? '#facc15' : it.cell.feasible ? '#22c55e' : '#ef4444'}
              stroke="#0f172a"
              strokeWidth={isBest ? 1.2 : 0.7}
              tabIndex={0}
              style={{ cursor: 'pointer' }}
              onMouseEnter={() => setHovered(it.cell)}
              onMouseLeave={() => setHovered(null)}
              onFocus={() => setHovered(it.cell)}
              onBlur={() => setHovered(null)}
            >
              <title>{tip}</title>
            </circle>
          )
        })}
        <text x={pad.l} y={h - 6} fontSize="8" fill="#38bdf8">
          ― {xMeta.en}: {fmtAxis(xMeta, sweep.x_values[0])}..{fmtAxis(xMeta, sweep.x_values[nx - 1])}
        </text>
        <text x={pad.l + pw} y={h - 6} textAnchor="end" fontSize="8" fill="#a78bfa">
          ┈ {yMeta.en}: {fmtAxis(yMeta, sweep.y_values[0])}..{fmtAxis(yMeta, sweep.y_values[ny - 1])}
        </text>
        <text x={4} y={pad.t + 9} fontSize="8" fill="currentColor" fillOpacity="0.75">{fmtVal(yMax, 3)}</text>
        <text x={4} y={pad.t + ph} fontSize="8" fill="currentColor" fillOpacity="0.75">{fmtVal(yMin, 3)}</text>
      </svg>
      {invariantMtow && (
        <div className="deck-card-sub" style={{ marginTop: 4 }}>
          {l('注：当前扫参体制下 MTOW 为常数（如无动力滑翔机），最优点按最小下沉率与最大 L/D 选取。', 'Note: MTOW is invariant across these axes (e.g., unpowered glider); best point minimizes sink rate / maximizes L/D.')}
        </div>
      )}
      {sweep.warnings && sweep.warnings.length > 0 && (
        <div className="deck-card-sub" style={{ marginTop: 4, color: '#f59e0b' }}>
          {sweep.warnings.join(' · ')}
        </div>
      )}
    </div>
  )
}
