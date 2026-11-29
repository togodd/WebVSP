import { useThree } from '@react-three/fiber'
import { useCallback,useEffect,useLayoutEffect,useRef,useState } from 'react'
import * as THREE from 'three'
import { TransformControls as TransformControlsImpl } from 'three-stdlib'
import { api } from '../api/client'
import { useStore } from '../store'
import { ownGizmo } from './guardGizmoMouse'
import { gizmoInteraction,NO_IDS,ZERO } from './paneContext'
import { revsOf,usePreview,useTransform } from './transform'

/** The move gizmo snaps a geom's origin to this grid (model units). */
export const MOVE_SNAP = 1

/** Radius of the move gizmo's axis lines, in gizmo units (its cones are 0.05 at the base). */
export const GIZMO_AXIS_RADIUS = 0.008

export type GizmoHandle = THREE.Object3D & { tag?: string }

export interface Gizmo extends THREE.Object3D {
  showX: boolean
  showY: boolean
  showZ: boolean
  gizmo: Record<string, THREE.Object3D>
  picker: Record<string, THREE.Object3D>
  outward?: boolean
}

/**
 * Keep the move arrows (lines and cones) pointing the positive way along their axes wherever
 * the camera is. three.js mirrors them to the camera's side; undo that after each update.
 */
export function keepArrowsOutward(controls: TransformControlsImpl) {
  const gz = (controls as unknown as { gizmo: Gizmo }).gizmo
  if (!gz || gz.outward) return
  gz.outward = true
  // WebGL draws lines 1 px wide: thicken each axis line with a thin cylinder along it, drawn
  // like the line (same colour and highlighting, always on top).
  const thick: [THREE.Line, THREE.Mesh<THREE.BufferGeometry, THREE.MeshBasicMaterial>][] = []
  for (const h of gz.gizmo.translate.children) {
    if (!(h instanceof THREE.Line) || !['X', 'Y', 'Z'].includes(h.name)) continue
    const geo = new THREE.CylinderGeometry(GIZMO_AXIS_RADIUS, GIZMO_AXIS_RADIUS, 1, 12, 1, true)
    geo.rotateZ(-Math.PI / 2) // along +X, like the line's geometry (0,0,0)-(1,0,0)
    geo.translate(0.5, 0, 0)
    const mat = new THREE.MeshBasicMaterial({ depthTest: false, depthWrite: false, transparent: true, fog: false, toneMapped: false })
    const tube = new THREE.Mesh(geo, mat)
    tube.raycast = () => {} // picking stays with the gizmo's own pick areas
    h.add(tube)
    thick.push([h, tube])
  }
  const update = gz.updateMatrixWorld.bind(gz)
  gz.updateMatrixWorld = (force?: boolean) => {
    update(force)
    for (const [line, tube] of thick) {
      const m = line.material as THREE.LineBasicMaterial
      tube.material.color.copy(m.color)
      tube.material.opacity = m.opacity
    }
    for (const group of [gz.gizmo.translate, gz.picker.translate]) {
      for (const h of group.children as GizmoHandle[]) {
        h.scale.set(Math.abs(h.scale.x), Math.abs(h.scale.y), Math.abs(h.scale.z))
        // An axis pointing at the camera is shrunk to nothing; leave it hidden.
        const shrunk = h.scale.x < 1e-8
        const a = h.name
        const shown = (!a.includes('X') || gz.showX) && (!a.includes('Y') || gz.showY) && (!a.includes('Z') || gz.showZ)
        if (h.tag === 'bwd') h.visible = false
        else if (h.tag === 'fwd') h.visible = shown && !shrunk
        h.updateMatrixWorld(true)
      }
    }
  }
}

/** Construct controls only after commit: their constructor connects DOM listeners. */
export function OwnedMoveControls({ object, cancel, onMouseDown, onMouseUp, onObjectChange }: {
  object: React.RefObject<THREE.Group | null>
  cancel: () => void
  onMouseDown: () => void
  onMouseUp: () => void
  onObjectChange: () => void
}) {
  const { camera, gl, events, scene, invalidate, controls: orbit } = useThree()
  const callbacks = useRef({ cancel, onMouseDown, onMouseUp, onObjectChange })
  useLayoutEffect(() => { callbacks.current = { cancel, onMouseDown, onMouseUp, onObjectChange } })
  const element = (events.connected || gl.domElement) as HTMLElement
  useLayoutEffect(() => {
    if (!object.current) return
    const c = new TransformControlsImpl(camera, element)
    c.attach(object.current)
    c.setMode('translate')
    c.setSpace('world')
    c.setTranslationSnap(MOVE_SNAP)
    c.setSize(0.9)
    keepArrowsOutward(c)
    const changed = () => invalidate()
    const down = () => callbacks.current.onMouseDown()
    const up = () => callbacks.current.onMouseUp()
    const objectChanged = () => callbacks.current.onObjectChange()
    const dragChanged = (e: { value?: unknown }) => { if (orbit) (orbit as unknown as { enabled: boolean }).enabled = !e.value }
    // three-stdlib's declarations omit the TransformControls-specific event map.
    const emitter = c as unknown as {
      addEventListener: (name: string, listener: (event: { value?: unknown }) => void) => void
      removeEventListener: (name: string, listener: (event: { value?: unknown }) => void) => void
    }
    emitter.addEventListener('change', changed)
    emitter.addEventListener('mouseDown', down)
    emitter.addEventListener('mouseUp', up)
    emitter.addEventListener('objectChange', objectChanged)
    emitter.addEventListener('dragging-changed', dragChanged)
    scene.add(c)
    const cleanup = ownGizmo(c, element, () => callbacks.current.cancel())
    invalidate()
    return () => {
      cleanup()
      scene.remove(c)
      emitter.removeEventListener('change', changed)
      emitter.removeEventListener('mouseDown', down)
      emitter.removeEventListener('mouseUp', up)
      emitter.removeEventListener('objectChange', objectChanged)
      emitter.removeEventListener('dragging-changed', dragChanged)
      invalidate()
    }
  }, [camera, element, scene, invalidate, object, orbit])
  return null
}

/**
 * Blender-style move arrows on the selection, at the middle of the selected geoms' origins:
 * dragging an arrow moves them all along that axis, the arrows snapped to the grid, by setting
 * their XForm locations (one step of Edit > Undo).
 */
export function MoveGizmo() {
  const ids = useStore((s) => s.tree?.active ?? NO_IDS)
  const key = ids.join(',')
  // Out of the way while G / R moves the selection.
  const transforming = useTransform((s) => !!s.mode)
  // Re-read the origins when any of the selected geoms changes.
  const revs = useStore((s) => ids.map((id) => s.meshRev[id] ?? 0).join(','))
  const [center, setCenter] = useState<[number, number, number] | null>(null)
  const obj = useRef<THREE.Group>(null)
  const dragging = useRef(false)
  const start = useRef<[number, number, number]>(ZERO)

  const refresh = useCallback(() => {
    const sel = key ? key.split(',') : []
    if (!sel.length) return setCenter(null)
    Promise.all(sel.map((id) => api.geomOrigin(id))).then(
      (ps) => {
        if (dragging.current) return
        const c: [number, number, number] = [0, 0, 0]
        for (const p of ps) for (let k = 0; k < 3; k++) c[k] += p[k] / ps.length
        setCenter(c)
      },
      () => undefined,
    )
  }, [key])

  useEffect(() => {
    if (!dragging.current) refresh()
  }, [revs, refresh])

  const where = (): [number, number, number] => {
    const p = obj.current?.position
    return p ? [p.x, p.y, p.z] : start.current
  }
  const delta = (): [number, number, number] => {
    const p = where()
    const s = start.current
    return [p[0] - s[0], p[1] - s[1], p[2] - s[2]]
  }

  // While dragging, only the drawing moves; the geoms are moved when the arrow is let go,
  // since every move re-tessellates them.
  const onChange = () => {
    if (!dragging.current) return
    usePreview.setState({ ids, d: delta(), rot: null, revs: revsOf(ids) })
  }

  if (!ids.length || !center || transforming) return null
  return (
    <>
      <group ref={obj} position={center} />
      <OwnedMoveControls
        object={obj}
        cancel={() => {
          dragging.current = false
          obj.current?.position.set(...start.current)
          usePreview.setState({ ids: [] })
        }}
        onMouseDown={() => {
          gizmoInteraction.pressedAt = performance.now()
          dragging.current = true
          start.current = where()
        }}
        onMouseUp={() => {
          gizmoInteraction.pressedAt = performance.now()
          dragging.current = false
          const d = delta()
          if (d.every((v) => v === 0)) return usePreview.setState({ ids: [] })
          api.moveGeoms(ids, d).then(refresh, () => {
            usePreview.setState({ ids: [] })
            refresh()
          })
        }}
        onObjectChange={onChange}
      />
    </>
  )
}
