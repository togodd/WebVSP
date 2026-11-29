import { Html,Line } from '@react-three/drei'
import { useEffect,useMemo } from 'react'
import * as THREE from 'three'
import { api } from '../api/client'
import { useMirror } from '../mirror/store'
import type { GlDrawObj } from '../mirror/types'
import { useStore } from '../store'
import { isToggleClick } from './paneContext'

/** Opacity of the selected geom's bounding box (red) and of the active wing section's box (green). */
export const BBOX_ALPHA = 0.5

export const SECTION_BOX_ALPHA = 0.5

/**
 * A blank geom: a circle at its origin (and each symmetric copy), gray, or red when it's
 * selected. Clicking one selects it, like clicking a surface.
 */
export function BlankMarkers({ o }: { o: GlDrawObj }) {
  const name = useStore((s) => (o.id ? s.geomsById[o.id]?.name : undefined))
  const at: [number, number, number][] = []
  for (let i = 0; i + 2 < o.p.length; i += 3) at.push([o.p[i], o.p[i + 1], o.p[i + 2]])
  return (
    <>
      {at.map((p, i) => (
        <Html key={i} position={p} center zIndexRange={[5, 0]}>
          <div
            className={'blank-marker' + (o.sel ? ' sel' : '')}
            title={name}
            onClick={(e) => {
              e.stopPropagation()
              if (o.id) void api.pick(o.id, isToggleClick(e))
            }}
          />
        </Html>
      ))}
    </>
  )
}

/** A draw object's lines as segment end points (strips and loops joined up). */
export function segmentPoints(o: GlDrawObj): [number, number, number][] {
  const n = o.p.length / 3
  const v = (i: number): [number, number, number] => [o.p[3 * i], o.p[3 * i + 1], o.p[3 * i + 2]]
  const out: [number, number, number][] = []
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
        if (o.t === 'blank') return { o, geo: null, seg: null }
        if (o.t === 'points' || o.t === 'tris') {
          const geo = new THREE.BufferGeometry()
          geo.setAttribute('position', new THREE.Float32BufferAttribute(o.p, 3))
          if (o.t === 'tris') geo.computeVertexNormals()
          return { o, geo, seg: null }
        }
        const seg = segmentPoints(o)
        // Dashes about an eighth of the average segment, so short vectors still read as dashed.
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
