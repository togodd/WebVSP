import { Line } from '@react-three/drei'
import { useThree } from '@react-three/fiber'
import { useEffect, useRef } from 'react'
import * as THREE from 'three'
import { t } from '../i18n'
import {
  AXES,
  AXIS_NAMES,
  MOVE_SNAP,
  ROTATE_SNAP,
  transformResult,
  useTransform,
  type Vec3,
} from './transformStore'

/** Where the pointer is (G or R starts from it). */
const pointer = { x: 0, y: 0 }
if (typeof window !== 'undefined') {
  window.addEventListener('pointermove', (e) => ((pointer.x = e.clientX), (pointer.y = e.clientY)), { capture: true, passive: true })
}

/**
 * Turns the mouse into a move or rotation with the camera of the pane it runs in (the active
 * one). Lives in each pane's scene.
 */
export function TransformDriver({ active }: { active: boolean }) {
  const { camera, gl } = useThree()
  const mode = useTransform((s) => s.mode)
  const run = useTransform((s) => s.run)
  const start = useRef<{ run: number; x: number; y: number; plane0: THREE.Vector3 | null; lastAngle: number; turned: number } | null>(null)

  useEffect(() => {
    if (!active || !mode) return
    const pivot = new THREE.Vector3(...useTransform.getState().pivot)
    const toViewer = () => camera.getWorldDirection(new THREE.Vector3()).negate()
    useTransform.setState({ viewAxis: toViewer().toArray() as Vec3 })
    const rect = () => gl.domElement.getBoundingClientRect()
    // A point on screen (client pixels) to normalized device coordinates, and back.
    const ndc = (x: number, y: number) => {
      const r = rect()
      return new THREE.Vector2(((x - r.left) / r.width) * 2 - 1, -((y - r.top) / r.height) * 2 + 1)
    }
    const screenOf = (p: THREE.Vector3) => {
      const v = p.clone().project(camera)
      const r = rect()
      return new THREE.Vector2(r.left + ((v.x + 1) / 2) * r.width, r.top + ((1 - v.y) / 2) * r.height)
    }
    // A free move slides in the plane through the pivot facing the viewer.
    const planePoint = (x: number, y: number) => {
      const ray = new THREE.Raycaster()
      ray.setFromCamera(ndc(x, y), camera)
      const plane = new THREE.Plane().setFromNormalAndCoplanarPoint(toViewer(), pivot)
      return ray.ray.intersectPlane(plane, new THREE.Vector3())
    }
    const angleAt = (x: number, y: number) => {
      const c = screenOf(pivot)
      return Math.atan2(-(y - c.y), x - c.x)
    }
    if (start.current?.run !== run) {
      start.current = { run, x: pointer.x, y: pointer.y, plane0: planePoint(pointer.x, pointer.y), lastAngle: angleAt(pointer.x, pointer.y), turned: 0 }
    }
    const onMove = (e: PointerEvent) => {
      const s0 = start.current
      if (!s0) return
      const t = useTransform.getState()
      if (t.mode === 'move') {
        let d: THREE.Vector3
        if (t.axis !== null) {
          // Along the axis: the mouse's travel along the axis as drawn on screen.
          const a = new THREE.Vector3(...AXES[t.axis])
          const sa = screenOf(pivot.clone().add(a)).sub(screenOf(pivot))
          const travel = new THREE.Vector2(e.clientX - s0.x, e.clientY - s0.y)
          const len2 = sa.lengthSq()
          d = a.multiplyScalar(len2 > 1e-6 ? travel.dot(sa) / len2 : 0)
        } else {
          const p = planePoint(e.clientX, e.clientY)
          d = p && s0.plane0 ? p.sub(s0.plane0) : new THREE.Vector3()
        }
        const v = d.toArray() as Vec3
        if (e.ctrlKey) for (let k = 0; k < 3; k++) v[k] = Math.round(v[k] / MOVE_SNAP) * MOVE_SNAP
        useTransform.setState({ mouseMove: v })
      } else if (t.mode === 'rotate') {
        // Turned so far on screen around the pivot (it can go round more than once).
        const a = angleAt(e.clientX, e.clientY)
        let step = a - s0.lastAngle
        if (step > Math.PI) step -= 2 * Math.PI
        if (step < -Math.PI) step += 2 * Math.PI
        s0.lastAngle = a
        s0.turned += step
        // Counterclockwise on screen is about the axis toward the viewer; an axis pointing away
        // turns the other way.
        const facing = t.axis === null ? 1 : Math.sign(new THREE.Vector3(...AXES[t.axis]).dot(toViewer())) || 1
        let deg = THREE.MathUtils.radToDeg(s0.turned) * facing
        if (e.ctrlKey) deg = Math.round(deg / ROTATE_SNAP) * ROTATE_SNAP
        useTransform.setState({ mouseAngle: deg })
      }
    }
    window.addEventListener('pointermove', onMove)
    return () => window.removeEventListener('pointermove', onMove)
  }, [active, mode, run, camera, gl])

  return null
}

/** The locked axis's colour, Blender's. */
const AXIS_COLORS = ['#ff3352', '#8bdc00', '#2890ff']
/** How far the locked axis line reaches each way from the selection (model units): off screen. */
const AXIS_LINE_REACH = 1e5

/** While G / R is locked to an axis: that axis through the selection, in its colour. */
export function TransformAxisLine() {
  const axis = useTransform((s) => (s.mode ? s.axis : null))
  const pivot = useTransform((s) => s.pivot)
  if (axis === null) return null
  const a = AXES[axis]
  const end = (sign: number): Vec3 => [pivot[0] + sign * a[0] * AXIS_LINE_REACH, pivot[1] + sign * a[1] * AXIS_LINE_REACH, pivot[2] + sign * a[2] * AXIS_LINE_REACH]
  return <Line points={[end(-1), end(1)]} color={AXIS_COLORS[axis]} lineWidth={1.5} depthTest={false} transparent opacity={0.85} renderOrder={13} raycast={() => null} />
}

/** What G / R is doing, at the top of the 3D view (like Blender's header text). */
export function TransformHud() {
  const s = useTransform()
  if (!s.mode) return null
  const r = transformResult(s)
  // The axis it's held to (a typed move with none goes along X), in the axis's colour.
  const k = s.axis ?? ('d' in r && s.typed ? 0 : null)
  const axis = k === null ? null : <span style={{ color: AXIS_COLORS[k], fontWeight: 600 }}>{AXIS_NAMES[k]}</span>
  const value =
    'd' in r ? (
      k !== null ? (
        <>{axis} {s.typed || fmt(r.d[k])}</>
      ) : (
        `D ${fmt(r.d[0])}, ${fmt(r.d[1])}, ${fmt(r.d[2])}`
      )
    ) : (
      <>
        {s.typed || fmt(r.angle)}°{axis && <> about {axis}</>}
      </>
    )
  return (
    <div className="transform-hud" role="status">
      <b>{s.mode === 'move' ? t('transform.move') : t('transform.rotate')}</b> <span>{value}</span>
      <span className="hint">{t('transform.hint')}</span>
    </div>
  )
}

const fmt = (v: number) => (Math.abs(v) < 1e-9 ? '0' : Number(v.toFixed(3)).toString())
