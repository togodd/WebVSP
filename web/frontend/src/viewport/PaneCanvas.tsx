import { Line } from '@react-three/drei'
import { useThree } from '@react-three/fiber'
import { useEffect, useMemo, useRef, type ReactNode } from 'react'
import * as THREE from 'three'
import type { OrbitControls as OrbitControlsImpl } from 'three-stdlib'
import { useCandidateView } from '../agent/candidateView'
import { api } from '../api/client'
import { engineWriteFile } from '../api/wasmEngine'
import { sendMirror, useMirror } from '../mirror/store'
import { NO_GEOMS, useStore, type ViewName } from '../store'
import { useViewer } from '../viewer/store'
import { useWorkspaceFiles } from '../workspace/store'
import { Background3DPlanes } from './Background3DPlanes'
import { Navigation } from './camera'
import { CandidateView } from './CandidateView'
import { GeomMesh } from './GeomMesh'
import { GroundGrid } from './GroundGrid'
import { type GridPlace } from './useGridPlace'
import { MoveGizmo } from './MoveGizmo'
import { Overlay } from './Overlay'
import { isAlignedWithNamedView, type PaneView, PaneViewContext } from './paneContext'
import { TransformAxisLine, TransformDriver } from './transform'

const MANAGE_VIEW_TAN_HALF_FOV = Math.tan(THREE.MathUtils.degToRad(35 / 2))

/**
 * Synchronizes OpenVSP native ViewState (COR, ManageView Pan/Zoom/Rot, View Normal To,
 * viewport pixel dimensions, and Measure location-offset clicks) with the active Three.js pane.
 */
function ViewStateBridge({
  active,
  viewName,
  ortho,
  publishRef,
}: {
  active: boolean
  viewName: string
  ortho: boolean
  publishRef: { current: (() => void) | null }
}) {
  const { camera, controls, gl, size, invalidate, get: getThree } = useThree()
  const viewState = useMirror((s) => s.viewState)
  const prevCor = useRef<string | null>(null)
  const prevCameraSig = useRef<string | null>(null)
  const prevVnSeq = useRef<number>(0)

  // Publish settled active-pane camera snapshot to Zustand ONLY on OrbitControls 'end',
  // CameraRig settle (snap/animation end/projection switch), ManageView updates, or pane activation
  // (never per-frame) so Agent UI context stays accurate and lightweight.
  useEffect(() => {
    if (!active) {
      publishRef.current = null
      return
    }
    const ctl = controls as unknown as OrbitControlsImpl | null
    const round3 = (v: number) => Math.round(v * 1000) / 1000
    const publish = () => {
      const activeCam = getThree().camera
      const isOrthoCam = (activeCam as THREE.OrthographicCamera).isOrthographicCamera === true
      const target = ctl ? ctl.target : new THREE.Vector3()
      const offset = activeCam.position.clone().sub(target)
      const dir = offset.lengthSq() > 1e-9
        ? offset.normalize()
        : new THREE.Vector3(0, 0, 1)
      if (![dir.x, dir.y, dir.z, target.x, target.y, target.z].every(Number.isFinite)) return
      const resolvedName = viewName && isAlignedWithNamedView(viewName, dir) ? viewName : 'custom'
      useStore.getState().setActiveView({
        name: resolvedName,
        ortho: isOrthoCam,
        dir: [round3(dir.x), round3(dir.y), round3(dir.z)],
        target: [round3(target.x), round3(target.y), round3(target.z)],
      })
    }
    publishRef.current = publish
    publish()
    if (!ctl) {
      return () => {
        if (publishRef.current === publish) publishRef.current = null
      }
    }
    ctl.addEventListener('end', publish)
    return () => {
      ctl.removeEventListener('end', publish)
      if (publishRef.current === publish) publishRef.current = null
    }
  }, [active, viewName, ortho, camera, controls, getThree, publishRef])

  // Keep OpenVSP's MainGLWindow pixel dimensions aligned with the active browser viewport
  // so ManageView Viewport Size & Screenshot defaults match actual browser pixels.
  useEffect(() => {
    if (!active) return
    const w = Math.max(64, Math.min(8192, Math.round(size.width)))
    const h = Math.max(64, Math.min(8192, Math.round(size.height)))
    const timer = setTimeout(() => {
      sendMirror({ op: 'viewport_size', w, h })
    }, 120)
    return () => clearTimeout(timer)
  }, [active, size.width, size.height])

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
    publishRef.current?.()
  }, [viewState?.cor, camera, controls, invalidate, publishRef])

  // Sync ManageViewScreen Pan / Zoom / Rotation edits into the active Three.js camera
  useEffect(() => {
    if (!viewState?.pan || !viewState?.rot || viewState.zoom === undefined) return
    const sig = `${viewState.pan[0].toFixed(4)},${viewState.pan[1].toFixed(4)}|${viewState.zoom.toFixed(6)}|${viewState.rot[0].toFixed(3)},${viewState.rot[1].toFixed(3)},${viewState.rot[2].toFixed(3)}`
    if (prevCameraSig.current === null) {
      // Skip initial snapshot so startup auto-fit frames the model normally.
      prevCameraSig.current = sig
      return
    }
    if (sig === prevCameraSig.current) return
    if (!active) {
      // Keep inactive panes synchronized with latest seq so focusing them later does not replay stale edits.
      prevCameraSig.current = sig
      return
    }

    const ctl = controls as unknown as OrbitControlsImpl | null
    if (!ctl) return
    prevCameraSig.current = sig

    const [rxDeg, ryDeg, rzDeg] = viewState.rot
    const euler = new THREE.Euler(
      THREE.MathUtils.degToRad(rxDeg),
      THREE.MathUtils.degToRad(ryDeg),
      THREE.MathUtils.degToRad(rzDeg),
      'YXZ',
    )
    const q = new THREE.Quaternion().setFromEuler(euler)
    const camDir = new THREE.Vector3(0, 0, 1).applyQuaternion(q).normalize()
    const camRight = new THREE.Vector3(1, 0, 0).applyQuaternion(q).normalize()
    const camUp = new THREE.Vector3(0, 1, 0).applyQuaternion(q).normalize()
    if (Math.abs(camDir.z) > 0.9999) {
      camDir.x = -1e-4
      camDir.normalize()
    }

    const cor = viewState.cor ?? [0, 0, 0]
    const [panX, panY] = viewState.pan
    const effectiveTarget = new THREE.Vector3(cor[0], cor[1], cor[2])
      .addScaledVector(camRight, -panX)
      .addScaledVector(camUp, -panY)

    const zoomVal = Math.max(1e-6, viewState.zoom)
    const activeCam = getThree().camera
    const isOrtho = (activeCam as THREE.OrthographicCamera).isOrthographicCamera === true
    const dist = Math.max(0.2, (Math.max(size.height, 1) * zoomVal) / (2 * MANAGE_VIEW_TAN_HALF_FOV))
    if (isOrtho) {
      const o = activeCam as THREE.OrthographicCamera
      o.zoom = 1 / zoomVal
      o.updateProjectionMatrix()
    }
    activeCam.up.set(0, 0, 1)
    ctl.target.copy(effectiveTarget)
    activeCam.position.copy(effectiveTarget).addScaledVector(camDir, dist)
    ctl.update()
    invalidate()
    publishRef.current?.()
  }, [active, viewState?.pan, viewState?.zoom, viewState?.rot, viewState?.cor, getThree, controls, size.height, invalidate, publishRef])

  // Align camera along surface normal on View -> View Normal To
  useEffect(() => {
    if (!viewState) return
    const seq = viewState.viewNormalSeq ?? 0
    if (seq === prevVnSeq.current || seq === 0) return
    if (!active) {
      prevVnSeq.current = seq
      return
    }
    const vn = viewState.viewNormal
    if (!vn) {
      prevVnSeq.current = seq
      return
    }
    const ctl = controls as unknown as OrbitControlsImpl | null
    if (!ctl) return
    prevVnSeq.current = seq
    const dir = new THREE.Vector3(vn[0], vn[1], vn[2])
    if (dir.lengthSq() < 1e-9) return
    dir.normalize()
    if (Math.abs(dir.z) > 0.9999) {
      dir.x = -1e-4
      dir.normalize()
    }
    const target = new THREE.Vector3(viewState.cor[0], viewState.cor[1], viewState.cor[2])
    const dist = Math.max(1, camera.position.distanceTo(ctl.target))
    camera.up.set(0, 0, 1)
    ctl.target.copy(target)
    camera.position.copy(target).addScaledVector(dir, dist)
    ctl.update()
    invalidate()
    publishRef.current?.()
  }, [active, viewState, camera, controls, invalidate, publishRef])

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

/** World origin XYZ axis triad scaled live by OpenVSP ManageView AxisLength. */
function OriginAxesTriad() {
  const axisLen = useMirror((s) => s.viewState?.axisLen)
  const len = axisLen !== undefined && Number.isFinite(axisLen) && axisLen > 0 ? Math.min(1000, Math.max(0.05, axisLen)) : 0
  if (len <= 0) return null
  return (
    <group name="vsp-origin-axes" userData={{ axisLen: len }}>
      <Line points={[[0, 0, 0], [len, 0, 0]]} color="#ef4444" lineWidth={1.6} depthTest={false} transparent opacity={0.8} renderOrder={6} />
      <Line points={[[0, 0, 0], [0, len, 0]]} color="#22c55e" lineWidth={1.6} depthTest={false} transparent opacity={0.8} renderOrder={6} />
      <Line points={[[0, 0, 0], [0, 0, len]]} color="#3b82f6" lineWidth={1.6} depthTest={false} transparent opacity={0.8} renderOrder={6} />
    </group>
  )
}

function cropTransparentCanvas(src: HTMLCanvasElement): HTMLCanvasElement {
  const ctx = src.getContext('2d', { willReadFrequently: true })
  if (!ctx) return src
  const { width, height } = src
  const { data } = ctx.getImageData(0, 0, width, height)
  let minX = width
  let minY = height
  let maxX = -1
  let maxY = -1
  for (let y = 0; y < height; y++) {
    const row = y * width * 4
    for (let x = 0; x < width; x++) {
      if (data[row + x * 4 + 3] > 0) {
        if (x < minX) minX = x
        if (x > maxX) maxX = x
        if (y < minY) minY = y
        if (y > maxY) maxY = y
      }
    }
  }
  if (maxX < minX || maxY < minY) return src
  const cw = maxX - minX + 1
  const ch = maxY - minY + 1
  const out = document.createElement('canvas')
  out.width = cw
  out.height = ch
  const outCtx = out.getContext('2d')
  if (!outCtx) return src
  outCtx.drawImage(src, minX, minY, cw, ch, 0, 0, cw, ch)
  return out
}

/** Module-level guard preventing duplicate screenshot captures across multi-pane focus switches. */
const claimedScreenshotSeqs = new Set<number>()

/** Captures WebGL PNG screenshots requested by OpenVSP ScreenshotScreen or vsp.ScreenGrab into /work. */
function ScreenshotBridge({ active }: { active: boolean }) {
  const { gl, scene, camera, size, invalidate } = useThree()
  const req = useMirror((s) => s.screenshotQueue[0] ?? null)
  const screenshotDone = useMirror((s) => s.screenshotDone)

  useEffect(() => {
    if (!active || !req || claimedScreenshotSeqs.has(req.seq)) return
    const seq = req.seq
    claimedScreenshotSeqs.add(seq)

    void (async () => {
      try {
        const targetW = Math.max(16, Math.min(4096, Math.round(req.w > 0 ? req.w : size.width)))
        const targetH = Math.max(16, Math.min(4096, Math.round(req.h > 0 ? req.h : size.height)))
        const prevPixelRatio = gl.getPixelRatio()
        const prevSize = new THREE.Vector2()
        gl.getSize(prevSize)
        const prevBg = scene.background
        const prevClearAlpha = gl.getClearAlpha()
        const isOrtho = (camera as THREE.OrthographicCamera).isOrthographicCamera === true
        const prevAspect = !isOrtho ? (camera as THREE.PerspectiveCamera).aspect : 1
        const prevOrtho = isOrtho
          ? {
              left: (camera as THREE.OrthographicCamera).left,
              right: (camera as THREE.OrthographicCamera).right,
              top: (camera as THREE.OrthographicCamera).top,
              bottom: (camera as THREE.OrthographicCamera).bottom,
              zoom: (camera as THREE.OrthographicCamera).zoom,
            }
          : null

        let captureCanvas = document.createElement('canvas')
        captureCanvas.width = targetW
        captureCanvas.height = targetH

        try {
          gl.setPixelRatio(1)
          gl.setSize(targetW, targetH, false)
          if (isOrtho && prevOrtho) {
            const o = camera as THREE.OrthographicCamera
            o.left = -targetW / 2
            o.right = targetW / 2
            o.top = targetH / 2
            o.bottom = -targetH / 2
            o.zoom = prevOrtho.zoom * (targetH / Math.max(prevSize.y, 1))
            o.updateProjectionMatrix()
          } else {
            const p = camera as THREE.PerspectiveCamera
            p.aspect = targetW / targetH
            p.updateProjectionMatrix()
          }
          if (req.transparent) {
            scene.background = null
            gl.setClearAlpha(0)
            gl.clear(true, true, true)
          }
          gl.render(scene, camera)
          const ctx = captureCanvas.getContext('2d', { willReadFrequently: req.transparent && req.autocrop })
          if (ctx) {
            ctx.drawImage(gl.domElement, 0, 0, targetW, targetH)
          }
        } finally {
          scene.background = prevBg
          gl.setClearAlpha(prevClearAlpha)
          gl.setPixelRatio(prevPixelRatio)
          gl.setSize(prevSize.x, prevSize.y, false)
          if (isOrtho && prevOrtho) {
            const o = camera as THREE.OrthographicCamera
            o.left = prevOrtho.left
            o.right = prevOrtho.right
            o.top = prevOrtho.top
            o.bottom = prevOrtho.bottom
            o.zoom = prevOrtho.zoom
            o.updateProjectionMatrix()
          } else if (!isOrtho) {
            const p = camera as THREE.PerspectiveCamera
            p.aspect = prevAspect
            p.updateProjectionMatrix()
          }
          gl.render(scene, camera)
          invalidate()
        }

        if (req.transparent && req.autocrop) {
          captureCanvas = cropTransparentCanvas(captureCanvas)
        }

        const blob = await new Promise<Blob | null>((resolve) => captureCanvas.toBlob(resolve, 'image/png'))
        if (blob) {
          const bytes = new Uint8Array(await blob.arrayBuffer())
          await engineWriteFile(req.path, bytes)
          void useWorkspaceFiles.getState().refresh(true).catch(() => {})
        }
      } catch (err) {
        console.warn('[WebVSP ScreenshotBridge] capture failed:', err)
      } finally {
        claimedScreenshotSeqs.delete(seq)
        screenshotDone(seq)
      }
    })()
  }, [active, req, gl, scene, camera, size.width, size.height, invalidate, screenshotDone])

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
  viewName = 'leftiso',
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
  viewName?: string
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
  const showBlueprints = useStore((s) => s.showBlueprints)
  const candidateOnly = useCandidateView((s) => s.mode === 'candidate' && s.meshes.length > 0)
  const deepClip = useViewer((s) => s.open && (s.wakes || s.wakeSurfaces))
  const vspLights = useMirror((s) => s.viewState?.lights)
  const activeVspLights = useMemo(
    () => (vspLights ?? []).filter((l) => l.a && Math.hypot(l.x, l.y, l.z) > 1e-6),
    [vspLights],
  )
  const wireFadeRef = useRef(1)
  const publishActiveViewRef = useRef<(() => void) | null>(null)
  const paneView = useMemo<PaneView>(
    () => ({
      getWireFade: () => wireFadeRef.current,
      setWireFade: (value: number) => {
        wireFadeRef.current = value
      },
    }),
    [],
  )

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
        onSettled={() => publishActiveViewRef.current?.()}
        // Fade dense wireframe as the model gets small on screen.
        onFrame={(radii) => paneView.setWireFade(THREE.MathUtils.clamp((14 - radii) / 8, 0, 1))}
      />
      <ViewStateBridge active={active} viewName={viewName} ortho={ortho} publishRef={publishActiveViewRef} />
      <ScreenshotBridge active={active} />
      <BoxSelectDriver paneIdx={paneIdx} req={boxSelectReq} />
      {showGrid && <GroundGrid center={gridPlace.center} size={gridPlace.size} />}
      <OriginAxesTriad />
      {showBlueprints && <Background3DPlanes />}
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
