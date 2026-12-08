/** Pure-SVG T/W vs W/S constraint envelope chart with interactive draggable design-point cursor. */
import { useEffect, useRef, useState } from 'react'
import { convertFromSi, displayUnit, M2_PER_FT2, useUnitStore } from '../../../domain/units/unitSystem'
import { useT } from '../../../i18n'
import type { LedgerBuildup, LedgerConstraintEnvelope } from '../../../agent/transport/ledgerClient'

const G = 9.80665

function fmt(value: number | null | undefined, digits = 3): string {
  return typeof value === 'number' && Number.isFinite(value) ? Number(value.toPrecision(digits)).toString() : '—'
}

export function ConstraintEnvelopeSvg({
  envelope,
  buildup,
  onDesignPointChange,
  onDesignPointCommit,
  onDesignPointClear,
}: {
  envelope: LedgerConstraintEnvelope
  buildup: LedgerBuildup | null
  onDesignPointChange?: (pt: { ws_pa: number; tw: number; feasible: boolean }) => void
  onDesignPointCommit?: (pt: { ws_pa: number; tw: number; feasible: boolean }) => void
  onDesignPointClear?: () => void
}) {
  const t = useT()
  const unitSystem = useUnitStore((s) => s.system)
  const wsU = displayUnit('Pa', unitSystem)
  const dWs = (v: number) => convertFromSi(v, 'Pa', unitSystem).value
  const ws = envelope.wing_loading_pa ?? []
  const reqTw = envelope.required_thrust_weight ?? []
  const curves = envelope.curves ?? []
  const feasible = envelope.feasible ?? []
  const svgRef = useRef<SVGSVGElement>(null)
  const probeRef = useRef<{ ws: number; tw: number; feasible: boolean } | null>(null)
  const draggingRef = useRef(false)
  const [dragging, setDragging] = useState(false)
  const [probeState, setProbeState] = useState<{
    envelope: LedgerConstraintEnvelope
    ws: number
    tw: number
  } | null>(null)
  const probe = probeState?.envelope === envelope ? probeState : null

  // Clear local uncommitted probe ref whenever envelope updates or project switches
  useEffect(() => {
    probeRef.current = null
  }, [envelope])

  if (ws.length < 2) return null

  const twAvail = envelope.assumptions?.thrust_weight_available ?? Math.max(...reqTw, 0.35)
  const clMax = envelope.assumptions?.cl_max
  const w = 320
  const h = 152
  const pad = { l: 38, r: 12, t: 12, b: 26 }
  const pw = w - pad.l - pad.r
  const ph = h - pad.t - pad.b

  const xMin = Math.min(...ws)
  const xMax = Math.max(...ws)
  const allTw = [...reqTw, twAvail, ...curves.flatMap((c) => c.thrust_weight)].filter(Number.isFinite)
  const yMin = 0
  const yMax = Math.max(twAvail * 1.25, ...allTw, 0.1)

  const sx = (v: number) => pad.l + ((v - xMin) / Math.max(xMax - xMin, 1e-6)) * pw
  const sy = (v: number) => pad.t + ph - ((v - yMin) / Math.max(yMax - yMin, 1e-6)) * ph
  const invX = (px: number) => xMin + Math.min(1, Math.max(0, (px - pad.l) / pw)) * (xMax - xMin)
  const invY = (py: number) => yMin + Math.min(1, Math.max(0, (pad.t + ph - py) / ph)) * (yMax - yMin)

  const interpSeries = (arr: number[], wsVal: number): number => {
    if (wsVal <= ws[0]) return arr[0] ?? 0
    for (let i = 1; i < ws.length; i++) {
      if (wsVal <= ws[i]) {
        const t = (wsVal - ws[i - 1]) / Math.max(1e-6, ws[i] - ws[i - 1])
        return (arr[i - 1] ?? 0) + t * ((arr[i] ?? 0) - (arr[i - 1] ?? 0))
      }
    }
    return arr[arr.length - 1] ?? 0
  }

  const isStallOk = (wsVal: number): boolean => {
    if (typeof clMax === 'number' && Number.isFinite(clMax) && curves.length > 0) {
      for (const c of curves) {
        if (Array.isArray(c.cl) && c.cl.length === ws.length) {
          if (interpSeries(c.cl, wsVal) > clMax + 1e-6) return false
        }
      }
      return true
    }
    if (feasible.length === ws.length) {
      let nearest = 0
      let bestDist = Infinity
      for (let i = 0; i < ws.length; i++) {
        const dist = Math.abs(ws[i] - wsVal)
        if (dist < bestDist) {
          bestDist = dist
          nearest = i
        }
      }
      return Boolean(feasible[nearest])
    }
    return true
  }

  const isPointFeasible = (wsVal: number, twVal: number): boolean =>
    twVal >= interpSeries(reqTw, wsVal) && twVal <= twAvail * 1.001 && isStallOk(wsVal)

  const updateProbeFromPointer = (e: React.PointerEvent<SVGSVGElement>) => {
    const svg = svgRef.current
    if (!svg) return
    const rect = svg.getBoundingClientRect()
    if (rect.width <= 0 || rect.height <= 0) return
    const px = ((e.clientX - rect.left) / rect.width) * w
    const py = ((e.clientY - rect.top) / rect.height) * h
    const wsVal = Math.min(1e6, Math.max(1e-3, invX(px)))
    const twVal = Math.min(5.0, Math.max(1e-4, invY(py)))
    setProbeState({ envelope, ws: wsVal, tw: twVal })
    const ok = isPointFeasible(wsVal, twVal)
    probeRef.current = { ws: wsVal, tw: twVal, feasible: ok }
    onDesignPointChange?.({ ws_pa: wsVal, tw: twVal, feasible: ok })
  }

  const finishDrag = (e: React.PointerEvent<SVGSVGElement>, commit: boolean) => {
    if (!draggingRef.current) return
    draggingRef.current = false
    setDragging(false)
    if (e.currentTarget.hasPointerCapture(e.pointerId)) {
      e.currentTarget.releasePointerCapture(e.pointerId)
    }
    if (commit && probeRef.current) {
      const pt = probeRef.current
      onDesignPointCommit?.({ ws_pa: pt.ws, tw: pt.tw, feasible: pt.feasible })
    }
  }

  const feasIdxs = ws.map((_, i) => i).filter((i) => feasible[i])
  let feasPath = ''
  if (feasIdxs.length >= 2) {
    const top = feasIdxs.map((i) => `${sx(ws[i]).toFixed(1)},${sy(twAvail).toFixed(1)}`).join(' ')
    const bot = [...feasIdxs].reverse().map((i) => `${sx(ws[i]).toFixed(1)},${sy(reqTw[i] ?? 0).toFixed(1)}`).join(' ')
    feasPath = `M ${top.replace(/ /g, ' L ')} L ${bot.replace(/ /g, ' L ')} Z`
  }

  let designPt: { x: number; y: number; ws: number; tw: number } | null = null
  if (buildup?.mass?.mass_kg && buildup.reference?.sref && buildup.lift && buildup.drag?.total) {
    const srefM2 = buildup.length_unit === 'ft' ? buildup.reference.sref * M2_PER_FT2 : buildup.reference.sref
    const curWs = srefM2 > 0 ? (buildup.mass.mass_kg * G) / srefM2 : NaN
    const curTw = buildup.drag.total / Math.max(Math.abs(buildup.lift), 1e-4)
    if (Number.isFinite(curWs) && curWs >= xMin * 0.5 && curWs <= xMax * 1.5 && Number.isFinite(curTw)) {
      designPt = {
        x: Math.min(pad.l + pw, Math.max(pad.l, sx(curWs))),
        y: Math.min(pad.t + ph, Math.max(pad.t, sy(curTw))),
        ws: curWs,
        tw: curTw,
      }
    }
  }

  const persisted = envelope.selected_design_point
  const effectiveProbe =
    probe ??
    (persisted && Number.isFinite(persisted.ws_pa) && Number.isFinite(persisted.tw)
      ? { ws: persisted.ws_pa, tw: persisted.tw }
      : null)

  const activeProbe = effectiveProbe
    ? {
        x: Math.min(pad.l + pw, Math.max(pad.l, sx(effectiveProbe.ws))),
        y: Math.min(pad.t + ph, Math.max(pad.t, sy(effectiveProbe.tw))),
        ws: effectiveProbe.ws,
        tw: effectiveProbe.tw,
        req: interpSeries(reqTw, effectiveProbe.ws),
        feasible: isPointFeasible(effectiveProbe.ws, effectiveProbe.tw),
      }
    : null

  const palette = ['#38bdf8', '#a78bfa', '#f59e0b', '#fb7185']

  return (
    <div className="wb-led-chart" data-testid="wb-svg-constraint">
      <div className="wb-led-chart-title">
        <span>{t('chart.constraint.title')}</span>
        <small style={{ display: 'inline-flex', alignItems: 'center', gap: 6 }}>
          {activeProbe ? (
            <>
              <span>
                W/S={fmt(dWs(activeProbe.ws), 3)} {wsU} · T/W={fmt(activeProbe.tw, 3)} (
                {activeProbe.feasible ? t('chart.constraint.feasible') : t('chart.constraint.infeasible')})
              </span>
              {onDesignPointClear && (
                <button
                  type="button"
                  className="deck-icon-del"
                  data-testid="constraint-probe-clear"
                  title={t('chart.constraint.clearPoint')}
                  onClick={() => {
                    probeRef.current = null
                    setProbeState(null)
                    onDesignPointClear()
                  }}
                >
                  ×
                </button>
              )}
            </>
          ) : (
            t('chart.constraint.dragHint')
          )}
        </small>
      </div>
      <svg
        ref={svgRef}
        viewBox={`0 0 ${w} ${h}`}
        className="wb-led-svg"
        style={{ cursor: dragging ? 'grabbing' : 'crosshair', touchAction: 'none' }}
        role="img"
        aria-label="T/W vs W/S constraint envelope"
        onPointerDown={(e) => {
          if (e.button !== 0) return
          e.currentTarget.setPointerCapture(e.pointerId)
          draggingRef.current = true
          setDragging(true)
          updateProbeFromPointer(e)
        }}
        onPointerMove={(e) => {
          if (draggingRef.current) updateProbeFromPointer(e)
        }}
        onPointerUp={(e) => finishDrag(e, true)}
        onPointerCancel={(e) => finishDrag(e, false)}
        onLostPointerCapture={() => {
          draggingRef.current = false
          setDragging(false)
        }}
      >
        <line x1={pad.l} y1={pad.t} x2={pad.l} y2={pad.t + ph} stroke="currentColor" strokeOpacity="0.35" />
        <line x1={pad.l} y1={pad.t + ph} x2={pad.l + pw} y2={pad.t + ph} stroke="currentColor" strokeOpacity="0.35" />
        {feasPath && <path d={feasPath} fill="#22c55e" fillOpacity="0.18" />}
        <line
          x1={pad.l}
          y1={sy(twAvail)}
          x2={pad.l + pw}
          y2={sy(twAvail)}
          stroke="#22c55e"
          strokeDasharray="4 2"
          strokeWidth="1.2"
        />
        <text x={pad.l + pw - 2} y={Math.max(pad.t + 9, sy(twAvail) - 3)} textAnchor="end" fontSize="8.5" fill="#22c55e">
          T/W avail={fmt(twAvail, 2)}
        </text>
        {curves.map((curve, idx) => {
          const pts = curve.thrust_weight.map((tw, i) => `${sx(ws[i]).toFixed(1)},${sy(tw).toFixed(1)}`).join(' ')
          return (
            <polyline key={curve.name} fill="none" stroke={palette[idx % palette.length]} strokeWidth="1.6" points={pts} />
          )
        })}
        {designPt && (
          <g>
            <circle cx={designPt.x} cy={designPt.y} r="3.8" fill="#facc15" stroke="#0f172a" strokeWidth="1" />
            <text x={Math.min(pad.l + pw - 2, designPt.x + 5)} y={Math.max(pad.t + 10, designPt.y - 4)} fontSize="8.5" fill="#facc15">
              {t('chart.constraint.currentDesign')} ({fmt(dWs(designPt.ws), 3)} {wsU})
            </text>
          </g>
        )}
        {activeProbe && (
          <g data-testid="constraint-probe-marker">
            <line x1={activeProbe.x} y1={pad.t} x2={activeProbe.x} y2={pad.t + ph} stroke="#f8fafc" strokeOpacity="0.3" strokeDasharray="2 2" />
            <line x1={pad.l} y1={activeProbe.y} x2={pad.l + pw} y2={activeProbe.y} stroke="#f8fafc" strokeOpacity="0.3" strokeDasharray="2 2" />
            <circle
              cx={activeProbe.x}
              cy={activeProbe.y}
              r="4.2"
              fill={activeProbe.feasible ? '#22c55e' : '#ef4444'}
              stroke="#0f172a"
              strokeWidth="1.2"
            />
          </g>
        )}
        <text x={pad.l} y={h - 6} fontSize="8.5" fill="currentColor" fillOpacity="0.7">{fmt(dWs(xMin), 3)}</text>
        <text x={pad.l + pw / 2} y={h - 6} textAnchor="middle" fontSize="8.5" fill="currentColor" fillOpacity="0.8">W/S ({wsU})</text>
        <text x={pad.l + pw} y={h - 6} textAnchor="end" fontSize="8.5" fill="currentColor" fillOpacity="0.7">{fmt(dWs(xMax), 3)}</text>
        <text x={4} y={pad.t + 9} fontSize="8.5" fill="currentColor" fillOpacity="0.7">{fmt(yMax, 2)}</text>
        <text x={4} y={pad.t + ph} fontSize="8.5" fill="currentColor" fillOpacity="0.7">0</text>
      </svg>
    </div>
  )
}
