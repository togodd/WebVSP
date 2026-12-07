import { useThree } from '@react-three/fiber'
import { useEffect, useMemo, useRef, type ReactNode } from 'react'
import * as THREE from 'three'
import type { OrbitControls as OrbitControlsImpl } from 'three-stdlib'
import { useCandidateView } from '../agent/candidateView'
import { api } from '../api/client'
import { useMirror } from '../mirror/store'
import { NO_GEOMS, useStore, type ViewName } from '../store'
import { useViewer } from '../viewer/store'
import { Navigation } from './camera'
import { CandidateView } from './CandidateView'
import { GeomMesh } from './GeomMesh'
import { type GridPlace, GroundGrid } from './GroundGrid'
import { MoveGizmo } from './MoveGizmo'
import { Overlay } from './Overlay'
import { type PaneView, PaneViewContext } from './paneContext'
import { TransformAxisLine, TransformDriver } from './transform'

/**
 * Synchronizes OpenVSP native ViewState (COR, View Normal To, and Measure location-offset clicks)
 * into the active Three.js pane's camera and raycaster.
 */
function ViewStateBridge({ active }: { active: boolean }) {
  const { camera, controls, gl, invalidate } = useThree()
  const viewState = useMirror((s) => s.viewState)
  const prevCor = useRef<string | null>(null)
  const prevVnSeq = useRef<number>(0)

  // Sync COR changes coming from ManageCORScreen / ManageViewScreen
  useEffect(() => {
    if (!viewState?.cor) return
    const key = viewState.cor.map((v) => v.toFixed(4)).join(',')
    if (prevCor.current === null) {
      prevCor.current = key
      return
    }
    if (key === prevCor.current) return
    prevCor.current = key
    const ctl = controls as unknown as OrbitControlsImpl | null
    if (!ctl) return
    const nextTarget = new THREE.Vector3(viewState.cor[0], viewState.cor[1], viewState.cor[2])
    const offset = camera.position.clone().sub(ctl.target)
    ctl.target.copy(nextTarget)
    camera.position.copy(nextTarget).add(offset)
    ctl.update()
    invalidate()
  }, [viewState?.cor, camera, controls, invalidate])

  // Align camera along surface normal on View -> View Normal To
  useEffect(() => {
    if (!active || !viewState) return
    const seq = viewState.viewNormalSeq ?? 0
    if (seq === prevVnSeq.current || seq === 0) return
    prevVnSeq.current = seq
    const vn = viewState.viewNormal
    const ctl = controls as unknown as OrbitControlsImpl | null
    if (!vn || !ctl) return
    const dir = new THREE.Vector3(vn[0], vn[1], vn[2])
    if (dir.lengthSq() < 1e-9) return
    dir.normalize()
    const target = new THREE.Vector3(viewState.cor[0], viewState.cor[1], viewState.cor[2])
    const dist = Math.max(1, camera.position.distanceTo(ctl.target))
    ctl.target.copy(target)
    camera.position.copy(target).addScaledVector(dir, dist)
    ctl.update()
    invalidate()
  }, [active, viewState, camera, controls, invalidate])

  // In measure_location mode (placing Ruler/Probe/Protractor offset label), project any canvas click
  // onto the camera-facing plane through OpenVSP's anchor point.
  const pickMode = viewState?.pickMode ?? 'none'
  const anchor = viewState?.pickAnchor
  useEffect(() => {
    if (pickMode !== 'measure_location') return
    const el = gl.domElement
    let downPos: [number, number] | null = null
    const onDown = (e: PointerEvent) => {
      if (e.button === 0) downPos = [e.clientX, e.clientY]
    }
    const onUp = (e: PointerEvent) => {
      if (e.button !== 0 || !downPos) return
      const dist = Math.hypot(e.clientX - downPos[0], e.clientY - downPos[1])
      downPos = null
      if (dist > 4) return
      const rect = el.getBoundingClientRect()
      const ndc = new THREE.Vector2(
        ((e.clientX - rect.left) / rect.width) * 2 - 1,
        -((e.clientY - rect.top) / rect.height) * 2 + 1,
      )
      const raycaster = new THREE.Raycaster()
      raycaster.setFromCamera(ndc, camera)
      const normal = new THREE.Vector3()
      camera.getWorldDirection(normal).negate()
      const anchorPt = anchor
        ? new THREE.Vector3(anchor[0], anchor[1], anchor[2])
        : (controls as unknown as OrbitControlsImpl | null)?.target.clone() ?? new THREE.Vector3()
      const plane = new THREE.Plane().setFromNormalAndCoplanarPoint(normal, anchorPt)
      const hit = new THREE.Vector3()
      if (raycaster.ray.intersectPlane(plane, hit)) {
        void api.pickPoint('', [hit.x, hit.y, hit.z], false)
      }
    }
    el.addEventListener('pointerdown', onDown)
    el.addEventListener('pointerup', onUp)
    return () => {
      el.removeEventListener('pointerdown', onDown)
      el.removeEventListener('pointerup', onUp)
    }
  }, [pickMode, anchor, gl, camera, controls])

  return null
}

export interface BoxSelectRequest {
  seq: number
  paneIdx: number
  x0: number
  y0: number
  x1: number
  y1: number
  append: boolean
}

/** Projects every rendered GeomMesh bounding box into screen space and selects those intersecting the marquee. */
function BoxSelectDriver({ paneIdx, req }: { paneIdx: number; req: BoxSelectRequest | null }) {
  const { scene, camera, size } = useThree()
  const handled = useRef(0)

  useEffect(() => {
    if (!req || req.paneIdx !== paneIdx || req.seq === handled.current) return
    handled.current = req.seq
    const minX = Math.min(req.x0, req.x1)
    const maxX = Math.max(req.x0, req.x1)
    const minY = Math.min(req.y0, req.y1)
    const maxY = Math.max(req.y0, req.y1)
    if (maxX - minX < 3 && maxY - minY < 3) return

    const matched: string[] = []
    const box = new THREE.Box3()
    const corner = new THREE.Vector3()
    scene.traverse((obj) => {
      const gid = obj.userData?.geomId
      if (typeof gid !== 'string' || !gid) return
      box.setFromObject(obj)
      if (box.isEmpty()) return
      let sxMin = Infinity
      let sxMax = -Infinity
      let syMin = Infinity
      let syMax = -Infinity
      let anyInFront = false
      const xs = [box.min.x, box.max.x]
      const ys = [box.min.y, box.max.y]
      const zs = [box.min.z, box.max.z]
      for (const x of xs) {
        for (const y of ys) {
          for (const z of zs) {
            corner.set(x, y, z).project(camera)
            if (corner.z <= 1) anyInFront = true
            const sx = (corner.x * 0.5 + 0.5) * size.width
            const sy = (-corner.y * 0.5 + 0.5) * size.height
            if (sx < sxMin) sxMin = sx
            if (sx > sxMax) sxMax = sx
            if (sy < syMin) syMin = sy
            if (sy > syMax) syMax = sy
          }
        }
      }
      if (anyInFront && sxMax >= minX && sxMin <= maxX && syMax >= minY && syMin <= maxY) {
        matched.push(gid)
      }
    })
    void api.pickMany(matched, req.append)
  }, [req, paneIdx, scene, camera, size])

  return null
}

/** One pane's 3D scene: its own camera (view and projection), the shared model. */
export function Scene({
  paneIdx = 0,
  ortho,
  request,
  gridPlace,
  active,
  bgHex = '#0b0e13',
  lightBg = false,
  extraContent,
  boxSelectReq = null,
  onRotate,
  onAxisView,
}: {
  paneIdx?: number
  ortho: boolean
  /** The pane the keys and G / R act in */
  active: boolean
  request: { name: ViewName; n: number }
  gridPlace: GridPlace
  bgHex?: string
  lightBg?: boolean
  extraContent?: ReactNode
  boxSelectReq?: BoxSelectRequest | null
  onRotate: () => void
  onAxisView: (view: ViewName) => void
}) {
  const geoms = useStore((s) => s.tree?.geoms ?? NO_GEOMS)
  const shown = geoms.filter((g) => g.shown)
  const setBounds = useStore((s) => s.setBounds)
  const showGrid = useStore((s) => s.grid)
  const candidateOnly = useCandidateView((s) => s.mode === 'candidate' && s.meshes.length > 0)
  const deepClip = useViewer((s) => s.open && (s.wakes || s.wakeSurfaces))
  const vspLights = useMirror((s) => s.viewState?.lights)
  const activeVspLights = useMemo(
    () => (vspLights ?? []).filter((l) => l.a && Math.hypot(l.x, l.y, l.z) > 1e-6),
    [vspLights],
  )
  const paneView = useMemo<PaneView>(() => ({ wireFade: 1 }), [])

  return (
    <PaneViewContext.Provider value={paneView}>
      <color attach="background" args={[bgHex]} />
      <hemisphereLight args={['#ffffff', lightBg ? '#7a8492' : '#3a3a3a', lightBg ? 1.05 : 0.85]} />
      {activeVspLights.length > 0 ? (
        activeVspLights.map((lt, idx) => (
          <directionalLight
            key={idx}
            position={[lt.x * 20, lt.y * 20, lt.z * 20]}
            intensity={Math.max(0.15, Math.min(1.5, lt.diff * (lightBg ? 0.85 : 0.7)))}
          />
        ))
      ) : (
        <directionalLight position={[12, -10, 14]} intensity={lightBg ? 0.55 : 0.45} />
      )}
      <Navigation
        openVspMouse
        ortho={ortho}
        clipScale={deepClip ? 12 : 3}
        request={request}
        onRotate={onRotate}
        onAxisView={onAxisView}
        getBounds={async () => {
          const preview = useCandidateView.getState()
          if (preview.focusBounds) return preview.focusBounds
          if (preview.mode === 'candidate' && preview.bounds) return preview.bounds
          const live = await api.bbox()
          let acc = live
          const mergeBox = (b: { min: [number, number, number]; max: [number, number, number] } | null) => {
            if (!b) return
            if (!acc) {
              acc = b
              return
            }
            acc = {
              min: acc.min.map((v, i) => Math.min(v, b.min[i])) as [number, number, number],
              max: acc.max.map((v, i) => Math.max(v, b.max[i])) as [number, number, number],
            }
          }
          if (preview.mode === 'overlay') mergeBox(preview.bounds)
          for (const ov of preview.compareOverlays) {
            if (ov.visible) mergeBox(ov.bounds)
          }
          return acc
        }}
        onBounds={setBounds}
        // Fade dense wireframe as the model gets small on screen.
        onFrame={(radii) => (paneView.wireFade = THREE.MathUtils.clamp((14 - radii) / 8, 0, 1))}
      />
      <ViewStateBridge active={active} />
      <BoxSelectDriver paneIdx={paneIdx} req={boxSelectReq} />
      {showGrid && <GroundGrid center={gridPlace.center} size={gridPlace.size} />}
      {!candidateOnly && shown.map((g) => (
        <GeomMesh key={g.id} id={g.id} />
      ))}
      {!candidateOnly && <Overlay />}
      <CandidateView />
      {extraContent}
      {!candidateOnly && (
        <>
          <MoveGizmo />
          <TransformDriver active={active} />
          <TransformAxisLine />
        </>
      )}
    </PaneViewContext.Provider>
  )
}
