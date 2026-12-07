import { Html, Line } from '@react-three/drei'
import { useEffect, useMemo } from 'react'
import * as THREE from 'three'
import { api } from '../api/client'
import { useMirror } from '../mirror/store'
import type { GlDrawObj } from '../mirror/types'
import { useStore } from '../store'
import { isToggleClick } from './paneContext'

/** Opacity of the selected geom's bounding box (red) and of the active wing section's box (green). */
export const BBOX_ALPHA = 0.5

export const SECTION_BOX_ALPHA = 0.5

type Vec3 = [number, number, number]

function vadd(a: Vec3, b: Vec3): Vec3 {
  return [a[0] + b[0], a[1] + b[1], a[2] + b[2]]
}

function vsub(a: Vec3, b: Vec3): Vec3 {
  return [a[0] - b[0], a[1] - b[1], a[2] - b[2]]
}

function vscale(a: Vec3, k: number): Vec3 {
  return [a[0] * k, a[1] * k, a[2] * k]
}

function vmid(a: Vec3, b: Vec3): Vec3 {
  return [(a[0] + b[0]) * 0.5, (a[1] + b[1]) * 0.5, (a[2] + b[2]) * 0.5]
}

function liftMeasureColor(hex: string): string {
  if (!hex || !hex.startsWith('#') || hex.length < 7) return '#f59e0b'
  const r = parseInt(hex.slice(1, 3), 16)
  const g = parseInt(hex.slice(3, 5), 16)
  const b = parseInt(hex.slice(5, 7), 16)
  const lum = 0.299 * r + 0.587 * g + 0.114 * b
  return lum < 70 ? '#fbbf24' : hex
}

/** Native OpenVSP Ruler DrawObj: start->end dimension line, extension ticks, and exact OpenVSP label. */
function RulerOverlay({ o }: { o: GlDrawObj }) {
  const step = o.step ?? 0
  if (step < 1 || !o.s) return null
  const color = liftMeasureColor(o.c)
  const s = o.s
  const e = o.e ?? s
  const off = o.o ?? vmid(s, e)

  // Step 1: only start point placed
  if (step === 1) {
    return (
      <Html position={s} center zIndexRange={[8, 0]}>
        <div className="vp-measure-dot" style={{ borderColor: color }} />
      </Html>
    )
  }

  // Compute offset displacement perpendicular/shifted for completed ruler (step === 3), else direct line
  const mid = vmid(s, e)
  const shift = step >= 3 ? vsub(off, mid) : ([0, 0, 0] as Vec3)
  const sDim = vadd(s, shift)
  const eDim = vadd(e, shift)
  const labelPos = step >= 3 ? off : mid
  const segs: Vec3[] = [sDim, eDim]
  if (step >= 3 && Math.hypot(shift[0], shift[1], shift[2]) > 1e-5) {
    segs.push(s, sDim, e, eDim)
  }

  return (
    <group>
      <Line points={segs} segments color={color} lineWidth={2} depthTest={false} transparent renderOrder={14} />
      <Html position={labelPos} center zIndexRange={[9, 0]}>
        <div
          className="vp-measure-label"
          data-testid={`measure-ruler-label-${o.id ?? 'ruler'}`}
          style={{
            padding: '2px 6px',
            borderRadius: 4,
            background: 'rgba(15, 23, 42, 0.88)',
            border: `1px solid ${color}`,
            color: '#f8fafc',
            fontSize: 11,
            fontFamily: 'var(--font-mono)',
            whiteSpace: 'nowrap',
            pointerEvents: 'none',
          }}
        >
          {o.label || 'Ruler'}
        </div>
      </Html>
    </group>
  )
}

/** Native OpenVSP Probe / RSTProbe DrawObj: surface point, normal leader vector, and readout label. */
function ProbeOverlay({ o }: { o: GlDrawObj }) {
  if ((o.step ?? 0) < 1 || !o.pt) return null
  const color = liftMeasureColor(o.c)
  const pt = o.pt
  const norm = o.norm ?? ([0, 0, 1] as Vec3)
  const len = Math.max(0.2, o.len || 1)
  const tip = vadd(pt, vscale(norm, len))
  return (
    <group>
      <Line points={[pt, tip]} color={color} lineWidth={2} depthTest={false} transparent renderOrder={14} />
      <Html position={tip} center zIndexRange={[9, 0]}>
        <div
          className="vp-measure-label"
          data-testid={`measure-probe-label-${o.id ?? 'probe'}`}
          style={{
            padding: '2px 6px',
            borderRadius: 4,
            background: 'rgba(15, 23, 42, 0.88)',
            border: `1px solid ${color}`,
            color: '#f8fafc',
            fontSize: 11,
            fontFamily: 'var(--font-mono)',
            whiteSpace: 'pre',
            pointerEvents: 'none',
          }}
        >
          {o.label || 'Probe'}
        </div>
      </Html>
    </group>
  )
}

/** Native OpenVSP Protractor DrawObj: rays from vertex mid to start & end + angle label. */
function ProtractorOverlay({ o }: { o: GlDrawObj }) {
  const step = o.step ?? 0
  if (step < 2 || !o.s || !o.m) return null
  const color = liftMeasureColor(o.c)
  const segs: Vec3[] = [o.m, o.s]
  if (step >= 3 && o.e) segs.push(o.m, o.e)
  const labelPos = o.ld && Math.hypot(o.ld[0], o.ld[1], o.ld[2]) > 1e-6
    ? vadd(o.m, vscale(o.ld, Math.max(0.3, o.off || 1)))
    : o.e
      ? vmid(vmid(o.s, o.e), o.m)
      : vmid(o.s, o.m)
  return (
    <group>
      <Line points={segs} segments color={color} lineWidth={2} depthTest={false} transparent renderOrder={14} />
      {step >= 3 && (
        <Html position={labelPos} center zIndexRange={[9, 0]}>
          <div
            className="vp-measure-label"
            data-testid={`measure-protractor-label-${o.id ?? 'protractor'}`}
            style={{
              padding: '2px 6px',
              borderRadius: 4,
              background: 'rgba(15, 23, 42, 0.88)',
              border: `1px solid ${color}`,
              color: '#f8fafc',
              fontSize: 11,
              fontFamily: 'var(--font-mono)',
              whiteSpace: 'nowrap',
              pointerEvents: 'none',
            }}
          >
            {o.label || 'Angle'}
          </div>
        </Html>
      )}
    </group>
  )
}

/**
 * A blank geom: a circle at its origin (and each symmetric copy), gray, or red when it's
 * selected. Clicking one selects it, like clicking a surface.
 */
export function BlankMarkers({ o }: { o: GlDrawObj }) {
  const name = useStore((s) => (o.id ? s.geomsById[o.id]?.name : undefined))
  const pts = o.p ?? []
  const at: Vec3[] = []
  for (let i = 0; i + 2 < pts.length; i += 3) at.push([pts[i], pts[i + 1], pts[i + 2]])
  return (
    <>
      {at.map((p, i) => (
        <Html key={i} position={p} center zIndexRange={[5, 0]}>
          <div
            className={'blank-marker' + (o.sel ? ' sel' : '')}
            title={name}
            onClick={(e) => {
              e.stopPropagation()
              const pickMode = useMirror.getState().viewState?.pickMode
              if (pickMode && pickMode !== 'none') {
                void api.pickPoint(o.id ?? '', p, true)
                return
              }
              if (o.id) void api.pick(o.id, isToggleClick(e))
            }}
          />
        </Html>
      ))}
    </>
  )
}

/** A draw object's lines as segment end points (strips and loops joined up). */
export function segmentPoints(o: GlDrawObj): Vec3[] {
  const p = o.p ?? []
  const n = p.length / 3
  const v = (i: number): Vec3 => [p[3 * i], p[3 * i + 1], p[3 * i + 2]]
  const out: Vec3[] = []
  if (o.t === 'lines') {
    for (let i = 0; i + 1 < n; i += 2) out.push(v(i), v(i + 1))
  } else {
    for (let i = 0; i + 1 < n; i++) out.push(v(i), v(i + 1))
    if (o.t === 'loop' && n > 2) out.push(v(n - 1), v(0))
  }
  return out
}

/**
 * What the main 3D view shows besides the model, mirrored from OpenVSP: the screens' draw
 * objects (the CG from Mass Properties, measures, CFD sources, ...), blank and hinge geoms,
 * and the selected geom's boxes, cross sections and skinning/blending tangents. Drawn on top,
 * like a highlight, so a CG inside the model or a section on its surface still shows.
 */
export function Overlay() {
  const objs = useMirror((s) => s.overlay)
  const items = useMemo(
    () =>
      objs.map((o) => {
        if (o.t === 'blank' || o.t === 'ruler' || o.t === 'probe' || o.t === 'protractor') {
          return { o, geo: null, seg: null }
        }
        const p = o.p ?? []
        if (o.t === 'points' || o.t === 'tris') {
          const geo = new THREE.BufferGeometry()
          geo.setAttribute('position', new THREE.Float32BufferAttribute(p, 3))
          if (o.t === 'tris') geo.computeVertexNormals()
          return { o, geo, seg: null }
        }
        const seg = segmentPoints(o)
        let len = 0
        for (let i = 0; i + 1 < seg.length; i += 2) {
          const [a, b] = [seg[i], seg[i + 1]]
          len += Math.hypot(a[0] - b[0], a[1] - b[1], a[2] - b[2])
        }
        const dash = seg.length ? len / (seg.length / 2) / 8 : 1
        return { o, geo: null, seg, dash }
      }),
    [objs],
  )
  useEffect(() => () => items.forEach((i) => i.geo?.dispose()), [items])
  return (
    <>
      {items.map((it, k) => {
        const o = it.o
        if (o.t === 'blank') return <BlankMarkers key={k} o={o} />
        if (o.t === 'ruler') return <RulerOverlay key={`r-${o.id ?? k}`} o={o} />
        if (o.t === 'probe') return <ProbeOverlay key={`p-${o.id ?? k}`} o={o} />
        if (o.t === 'protractor') return <ProtractorOverlay key={`a-${o.id ?? k}`} o={o} />
        if (o.t === 'points')
          return (
            <points key={k} geometry={it.geo!} renderOrder={12}>
              <pointsMaterial color={o.pc} size={Math.max(4, o.ps || 6)} sizeAttenuation={false} depthTest={false} transparent />
            </points>
          )
        if (o.t === 'tris')
          return (
            <mesh key={k} geometry={it.geo!} renderOrder={11}>
              <meshBasicMaterial color={o.c} side={THREE.DoubleSide} depthTest={false} transparent />
            </mesh>
          )
        if (!it.seg?.length) return null
        return (
          <Line
            key={k}
            points={it.seg}
            segments
            color={o.c}
            lineWidth={Math.max(1, o.lw || 1)}
            dashed={!!o.dash}
            opacity={o.box === 1 ? BBOX_ALPHA : o.box === 2 ? SECTION_BOX_ALPHA : 1}
            dashSize={it.dash}
            gapSize={it.dash}
            depthTest={false}
            transparent
            renderOrder={10}
          />
        )
      })}
    </>
  )
}
