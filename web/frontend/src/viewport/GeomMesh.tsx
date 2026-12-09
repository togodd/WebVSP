import { useFrame, useThree, type ThreeEvent } from '@react-three/fiber'
import { useContext, useEffect, useLayoutEffect, useMemo, useRef, useState } from 'react'
import * as THREE from 'three'
import { api } from '../api/client'
import { decodeMesh, gridLineIndices, type SurfaceCopy } from '../api/mesh'
import { useMirror } from '../mirror/store'
import { useStore } from '../store'
import { useClippingPlanes } from './clipping'
import { isToggleClick, PaneViewContext } from './paneContext'
import { previewMatrix, usePreview } from './transformStore'

/** Opacity of disks (propellers in disk mode) when shaded. */
const DISK_ALPHA = 0.25

const SHADE = new THREE.Color('#a6a6a6')

const SHADE_SEL = new THREE.Color('#dedede')

const LINE_ON_SHADE = new THREE.Color('#202020')

const LINE_WIRE = new THREE.Color('#8f8f8f')

const LINE_SEL = new THREE.Color('#f2f2f2')

/** The outline (OpenVSP's feature lines): black and 1 px, like the desktop's. */
const OUTLINE_COLOR = '#000000'

const OUTLINE_WIDTH = 1

/** A geom's mesh fetched once for the panes asking for it together (the same revision, within
 *  a moment of each other); asked again later, it's fetched fresh, so a pane never gets one
 *  that's out of date (a reopened model reuses its geoms' IDs, and revisions start over). */
const meshFetches = new Map<string, { rev: number; at: number; buf: Promise<ArrayBuffer> }>()

function fetchMesh(id: string, rev: number) {
  const have = meshFetches.get(id)
  if (have && have.rev === rev && performance.now() - have.at < 2000) return have.buf
  const buf = api.mesh(id)
  meshFetches.set(id, { rev, at: performance.now(), buf })
  // This is a short same-revision coalescing window, not a permanent mesh cache.
  // A long session must not retain every VSPM ArrayBuffer it has ever fetched.
  const expire = setTimeout(() => {
    if (meshFetches.get(id)?.buf === buf) meshFetches.delete(id)
  }, 2100)
  buf.catch(() => {
    clearTimeout(expire)
    if (meshFetches.get(id)?.buf === buf) meshFetches.delete(id)
  })
  return buf
}

export interface Built {
  /** The meshRev it was built for */
  rev?: number
  surfaces: {
    mesh: THREE.BufferGeometry
    lines: THREE.BufferGeometry
    /** The desktop's colour for this surface (a Mesh / NGon Mesh tag) */
    color?: THREE.Color
    /** A disk (a propeller in disk mode): see-through when shaded */
    disk?: boolean
    /** A symmetric copy: the map from its original onto it (world to world) */
    symm?: THREE.Matrix4
  }[]
  /** The outline (feature lines) as segment end points, x,y,z flat: per surface when known,
   *  each with its symmetric copy's map */
  outline: { points: number[]; symm?: THREE.Matrix4 }[]
}

function FeatureLines({ points, matrix, material }: {
  points: number[]
  matrix: THREE.Matrix4
  material: THREE.LineBasicMaterial
}) {
  const geometry = useMemo(() => {
    const result = new THREE.BufferGeometry()
    result.setAttribute('position', new THREE.Float32BufferAttribute(points, 3))
    return result
  }, [points])
  useEffect(() => () => geometry.dispose(), [geometry])
  return (
    <group matrix={matrix} matrixAutoUpdate={false}>
      <lineSegments geometry={geometry} material={material} />
    </group>
  )
}

/** The map from each OpenVSP surface's original onto it (undefined for an original): its
 *  transform times the inverse of the original's. */
function copyMaps(copies: SurfaceCopy[] | undefined): (THREE.Matrix4 | undefined)[] {
  return (copies ?? []).map((c, k) => {
    const o = copies![c.original]
    if (c.original === k || !o) return undefined
    return new THREE.Matrix4().fromArray(c.transform).multiply(new THREE.Matrix4().fromArray(o.transform).invert())
  })
}

function buildGeometry(buf: ArrayBuffer): Built {
  const decoded = decodeMesh(buf)
  const maps = copyMaps(decoded.copies)
  const symmOfDrawn = new Map<number, THREE.Matrix4 | undefined>()
  decoded.copies?.forEach((c, k) => c.drawn >= 0 && symmOfDrawn.set(c.drawn, maps[k]))
  // The outline split by surface, when the engine could; otherwise whole.
  const features = decoded.features ? Array.from(decoded.features) : []
  const counts = decoded.copies?.map((c) => c.outline) ?? []
  const split = counts.length > 0 && counts.reduce((a, b) => a + b, 0) * 3 === features.length && features.length > 0
  let at = 0
  const outline = split
    ? counts.map((n, k) => ({ points: features.slice(at * 3, (at += n) * 3), symm: maps[k] })).filter((g) => g.points.length >= 6)
    : [{ points: features }]
  return {
    outline,
    surfaces: decoded.map((s, i) => {
      const pos = new THREE.BufferAttribute(s.positions, 3)
      const mesh = new THREE.BufferGeometry()
      mesh.setAttribute('position', pos)
      mesh.setAttribute('normal', new THREE.BufferAttribute(s.normals, 3))
      mesh.setIndex(new THREE.BufferAttribute(s.indices, 1))
      mesh.computeBoundingSphere()
      const lines = new THREE.BufferGeometry()
      if (s.edges) {
        // NGon faces: their polygon edges, not the triangles'.
        lines.setAttribute('position', new THREE.BufferAttribute(s.edges, 3))
      } else {
        lines.setAttribute('position', pos)
        lines.setIndex(new THREE.BufferAttribute(gridLineIndices(s.nu, s.nw), 1))
      }
      return { mesh, lines, color: s.color ? new THREE.Color(...s.color) : undefined, disk: s.disk, symm: symmOfDrawn.get(i) }
    }),
  }
}

function applyWireOpacity(
  lineMat: THREE.LineBasicMaterial,
  tagMats: Array<{ line: THREE.LineBasicMaterial } | null>,
  opacity: number,
) {
  const visible = opacity > 0.02
  lineMat.opacity = opacity
  lineMat.visible = visible
  for (const m of tagMats) {
    if (!m) continue
    m.line.opacity = opacity
    m.line.visible = visible
  }
}

function applyShadeTransparency(
  mat: THREE.MeshStandardMaterial,
  transparent: boolean,
  opacity: number,
  depthWrite: boolean,
) {
  if (mat.transparent !== transparent || mat.depthWrite !== depthWrite) {
    mat.transparent = transparent
    mat.depthWrite = depthWrite
    mat.needsUpdate = true
  }
  mat.opacity = opacity
}

export function GeomMesh({ id }: { id: string }) {
  const invalidate = useThree((state) => state.invalidate)
  const paneView = useContext(PaneViewContext)
  const rev = useStore((s) => s.meshRev[id] ?? 0)
  const selected = useStore((s) => s.tree?.active?.includes(id) ?? false)
  const displayMode = useStore((s) => s.displayMode)
  // Each geom's own draw type, as set in the Geom Browser (Wire / Hidden / Shade / Texture / None).
  const drawType = useStore((s) => s.geomsById[id]?.drawType ?? 2)
  const nativeMode: 'wire' | 'hidden' | 'shaded' | 'none' =
    drawType === 0 ? 'wire' : drawType === 1 ? 'hidden' : drawType === 4 ? 'none' : 'shaded'
  const isXray = displayMode === 'xray' && nativeMode !== 'none'
  const mode: 'wire' | 'hidden' | 'shaded' | 'none' =
    nativeMode === 'none'
      ? 'none'
      : displayMode === 'wire'
        ? 'wire'
        : isXray
          ? 'shaded'
          : nativeMode
  const [built, setBuilt] = useState<Built | null>(null)
  // Moved by the move gizmo or G / R: drawn moved until the moved geom's mesh arrives.
  const preview = usePreview((s) => (s.ids.includes(id) && (built?.rev ?? 0) <= (s.revs[id] ?? -1) ? s : null))
  const matrix = useMemo(() => previewMatrix(preview, id, new THREE.Matrix4()), [preview, id])
  // A symmetric copy follows the move mirrored (or turned) like OpenVSP will place it: the
  // preview conjugated by the map from its original onto it.
  const copyMatrices = useMemo(() => {
    const map = new Map<THREE.Matrix4, THREE.Matrix4>()
    if (!preview || !built) return map
    const add = (symm?: THREE.Matrix4) => {
      if (symm && !map.has(symm)) {
        map.set(symm, symm.clone().multiply(matrix).multiply(symm.clone().invert()))
      }
    }
    for (const s of built.surfaces) add(s.symm)
    for (const g of built.outline) add(g.symm)
    return map
  }, [built, matrix, preview])
  const forCopy = (symm?: THREE.Matrix4) => (symm ? (copyMatrices.get(symm) ?? matrix) : matrix)

  useEffect(() => {
    let cancelled = false
    fetchMesh(id, rev)
      .then((buf) => {
        if (!cancelled) setBuilt({ ...buildGeometry(buf), rev })
      })
      .catch(() => {})
    return () => {
      cancelled = true
    }
  }, [id, rev])

  useEffect(
    () => () => {
      built?.surfaces.forEach((s) => {
        s.mesh.dispose()
        s.lines.dispose()
      })
    },
    [built],
  )

  const shadeMat = useMemo(
    () =>
      new THREE.MeshStandardMaterial({
        side: THREE.DoubleSide,
        flatShading: true, // faceted, one normal per triangle
        roughness: 0.65,
        metalness: 0.05,
        polygonOffset: true,
        polygonOffsetFactor: 1,
        polygonOffsetUnits: 1,
      }),
    [],
  )
  const lineMat = useMemo(() => new THREE.LineBasicMaterial({ transparent: true }), [])
  const outlineMat = useMemo(
    () => new THREE.LineBasicMaterial({ color: OUTLINE_COLOR, linewidth: OUTLINE_WIDTH }),
    [],
  )
  useEffect(() => () => {
    shadeMat.dispose()
    lineMat.dispose()
    outlineMat.dispose()
  }, [shadeMat, lineMat, outlineMat])
  // Disks (propellers in disk mode) are shaded see-through, so what's behind them shows.
  const diskMat = useMemo(() => {
    const m = shadeMat.clone()
    m.transparent = true
    m.opacity = DISK_ALPHA
    m.depthWrite = false
    return m
  }, [shadeMat])
  useEffect(() => () => diskMat.dispose(), [diskMat])
  // Surfaces the desktop colours (Mesh / NGon Mesh tags) get materials of their own.
  const tagMats = useMemo(
    () =>
      built?.surfaces.map((s) =>
        s.color ? { color: s.color, shade: shadeMat.clone(), line: lineMat.clone() } : null,
      ) ?? [],
    [built, shadeMat, lineMat],
  )
  useEffect(() => () => tagMats.forEach((m) => {
    m?.shade.dispose()
    m?.line.dispose()
  }), [tagMats])
  const clippingPlanes = useClippingPlanes()
  useEffect(() => {
    const mats: THREE.Material[] = [shadeMat, diskMat, lineMat, outlineMat]
    for (const m of tagMats) {
      if (m) mats.push(m.shade, m.line)
    }
    for (const mat of mats) {
      mat.clippingPlanes = clippingPlanes
      mat.needsUpdate = true
    }
    invalidate()
  }, [clippingPlanes, shadeMat, diskMat, lineMat, outlineMat, tagMats, invalidate])
  useEffect(() => {
    if (built) invalidate()
  }, [built, invalidate])
  const frameMatsRef = useRef<{
    lineMat: THREE.LineBasicMaterial
    tagMats: Array<{ color: THREE.Color; shade: THREE.MeshStandardMaterial; line: THREE.LineBasicMaterial } | null>
  }>({ lineMat, tagMats })

  useLayoutEffect(() => {
    frameMatsRef.current = { lineMat, tagMats }
    if (mode === 'hidden') {
      // Hidden-line: surfaces in the background color occlude the lines behind them.
      shadeMat.color.set('#161616')
      shadeMat.emissive.set('#161616')
    } else {
      shadeMat.color.copy(selected ? SHADE_SEL : SHADE)
      shadeMat.emissive.set(selected ? '#262626' : '#000000')
    }
    const wantTransparent = isXray
    const xrayOpacity = selected ? 0.72 : 0.30
    // Keep depthWrite=false across all translucent X-Ray surfaces so selecting an outer skin
    // never depth-culls unselected internal packaging geometry drawn behind it.
    applyShadeTransparency(shadeMat, wantTransparent, wantTransparent ? xrayOpacity : 1, !wantTransparent)
    lineMat.color.copy(selected ? LINE_SEL : mode === 'shaded' ? LINE_ON_SHADE : LINE_WIRE)
    diskMat.color.copy(shadeMat.color)
    diskMat.emissive.copy(shadeMat.emissive)
    for (const m of tagMats) {
      if (!m) continue
      // Like the desktop's tag colours: shaded in a tint of the colour, edges in the colour.
      m.shade.color.copy(shadeMat.color)
      m.shade.emissive.copy(shadeMat.emissive)
      if (mode !== 'hidden') m.shade.color.lerp(m.color, selected ? 0.5 : 0.6)
      applyShadeTransparency(m.shade, wantTransparent, wantTransparent ? xrayOpacity : 1, !wantTransparent)
      m.line.color.copy(mode === 'shaded' ? lineMat.color : m.color)
      if (selected && mode !== 'shaded') m.line.color.lerp(LINE_SEL, 0.35)
    }
    invalidate()
  }, [mode, displayMode, isXray, selected, shadeMat, lineMat, diskMat, tagMats, matrix, preview, invalidate])

  useFrame(() => {
    // Pure wire mode keeps its lines; over shading they fade out as the model gets small.
    // Shaded geoms show their wireframe only when selected (or softly in X-Ray / Both modes).
    const { lineMat: activeLineMat, tagMats: activeTagMats } = frameMatsRef.current
    const base =
      mode === 'shaded'
        ? isXray
          ? selected ? 0.75 : 0.25
          : displayMode === 'both'
            ? selected ? 0.9 : 0.45
            : selected ? 0.9 : 0
        : 1
    const fade = mode === 'shaded' && !isXray ? paneView.getWireFade() : 1
    applyWireOpacity(activeLineMat, activeTagMats, base * fade)
  })

  const onClick = (e: ThreeEvent<MouseEvent>) => {
    if (e.delta > 4) return // was an orbit drag
    e.stopPropagation()
    const pickMode = useMirror.getState().viewState?.pickMode
    if (pickMode && pickMode !== 'none') {
      void api.pickPoint(id, [e.point.x, e.point.y, e.point.z], true)
      return
    }
    void api.pick(id, isToggleClick(e.nativeEvent))
  }

  if (!built || mode === 'none') return null
  return (
    <group userData={{ geomId: id }} onClick={onClick}>
      {built.surfaces.map((s, i) => (
        <group key={i} matrix={forCopy(s.symm)} matrixAutoUpdate={false}>
          {(mode === 'shaded' || mode === 'hidden') && <mesh geometry={s.mesh} material={s.disk && mode === 'shaded' ? diskMat : (tagMats[i]?.shade ?? shadeMat)} />}
          <lineSegments geometry={s.lines} material={tagMats[i]?.line ?? lineMat} />
          {mode === 'wire' && (
            // invisible surface so wireframe geoms remain clickable
            <mesh geometry={s.mesh} visible={false} />
          )}
        </group>
      ))}
      {built.outline.map((g, k) => g.points.length >= 6 && (
        <FeatureLines key={k} points={g.points} matrix={forCopy(g.symm)} material={outlineMat} />
      ))}
    </group>
  )
}
