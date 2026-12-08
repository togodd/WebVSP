/** Pure SVG charts for Drag Polar (CL-CD) and VSPAERO Convergence History (.history). */
import type { HistoryCase } from '../../viewer/adb'

export function PolarSvg({ points }: { points: Array<{ cl: number; cd: number; alpha: number }> }) {
  const w = 320
  const h = 148
  const pad = { l: 36, r: 12, t: 12, b: 24 }
  const pw = w - pad.l - pad.r
  const ph = h - pad.t - pad.b

  const cds = points.map((p) => p.cd)
  const cls = points.map((p) => p.cl)
  const xMin = Math.min(...cds) * 0.92
  const xMax = Math.max(...cds) * 1.08 + 1e-4
  const yMin = Math.min(...cls) - 0.05
  const yMax = Math.max(...cls) + 0.05

  const sx = (cd: number) => pad.l + ((cd - xMin) / Math.max(1e-6, xMax - xMin)) * pw
  const sy = (cl: number) => pad.t + ph - ((cl - yMin) / Math.max(1e-6, yMax - yMin)) * ph

  const d = points
    .map((p, i) => `${i === 0 ? 'M' : 'L'}${sx(p.cd).toFixed(1)},${sy(p.cl).toFixed(1)}`)
    .join(' ')

  return (
    <svg viewBox={`0 0 ${w} ${h}`} style={{ width: '100%', height: 148 }}>
      <line x1={pad.l} y1={pad.t + ph} x2={pad.l + pw} y2={pad.t + ph} stroke="var(--border-default)" />
      <line x1={pad.l} y1={pad.t} x2={pad.l} y2={pad.t + ph} stroke="var(--border-default)" />
      <path d={d} fill="none" stroke="var(--accent)" strokeWidth="1.8" />
      {points.map((p, idx) => (
        <circle key={idx} cx={sx(p.cd)} cy={sy(p.cl)} r="2.6" fill="var(--accent)">
          <title>{`α=${p.alpha}° CL=${p.cl.toFixed(3)} CD=${p.cd.toFixed(4)}`}</title>
        </circle>
      ))}
      <text x={pad.l + pw / 2} y={h - 4} fill="var(--text-muted)" fontSize="9.5" textAnchor="middle">
        CDtot
      </text>
      <text
        x={10}
        y={pad.t + ph / 2}
        fill="var(--text-muted)"
        fontSize="9.5"
        textAnchor="middle"
        transform={`rotate(-90 10 ${pad.t + ph / 2})`}
      >
        CL
      </text>
    </svg>
  )
}

export function ConvergenceHistorySvg({ cases }: { cases: HistoryCase[] }) {
  const w = 320
  const h = 112
  const pad = { l: 38, r: 10, t: 10, b: 22 }
  const pw = w - pad.l - pad.r
  const ph = h - pad.t - pad.b
  const allPts = cases.flatMap((c) => c.points)
  const iters = allPts.map((p) => p.iter)
  const ress = allPts.map((p) => p.maxResidual ?? p.l2Residual).filter((v): v is number => v !== null && Number.isFinite(v))
  if (iters.length < 2 || ress.length < 2) return null

  const xMin = Math.min(...iters)
  const xMax = Math.max(...iters, xMin + 1)
  const yMin = Math.min(...ress, -4)
  const yMax = Math.max(...ress, 0)
  const sx = (it: number) => pad.l + ((it - xMin) / Math.max(1e-6, xMax - xMin)) * pw
  const sy = (r: number) => pad.t + ph - ((r - yMin) / Math.max(1e-6, yMax - yMin)) * ph
  const colors = ['#38bdf8', '#22c55e', '#f59e0b', '#a78bfa', '#fb7185']

  return (
    <svg viewBox={`0 0 ${w} ${h}`} style={{ width: '100%', height: 112 }} role="img" aria-label="VSPAERO convergence residual history">
      <line x1={pad.l} y1={pad.t + ph} x2={pad.l + pw} y2={pad.t + ph} stroke="var(--border-default)" />
      <line x1={pad.l} y1={pad.t} x2={pad.l} y2={pad.t + ph} stroke="var(--border-default)" />
      {cases.slice(0, 5).map((c, idx) => {
        const pts = c.points
          .map((p) => {
            const rv = p.maxResidual ?? p.l2Residual
            return rv !== null && Number.isFinite(rv) ? `${sx(p.iter).toFixed(1)},${sy(rv).toFixed(1)}` : null
          })
          .filter(Boolean)
          .join(' ')
        if (!pts) return null
        return (
          <polyline key={c.caseNumber} fill="none" stroke={colors[idx % colors.length]} strokeWidth="1.4" points={pts}>
            <title>{`Case ${c.caseNumber} (α=${c.alpha}°)`}</title>
          </polyline>
        )
      })}
      <text x={pad.l + pw / 2} y={h - 4} fill="var(--text-muted)" fontSize="8.5" textAnchor="middle">Wake Iter</text>
      <text x={4} y={pad.t + 8} fill="var(--text-muted)" fontSize="8">{yMax.toFixed(1)}</text>
      <text x={4} y={pad.t + ph} fill="var(--text-muted)" fontSize="8">{yMin.toFixed(1)}</text>
    </svg>
  )
}
