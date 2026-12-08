import * as THREE from 'three'
import { create } from 'zustand'
import { api } from '../api/client'
import { useStore } from '../store'

export type Vec3 = [number, number, number]
export const ZERO: Vec3 = [0, 0, 0]
export const AXES: Vec3[] = [
  [1, 0, 0],
  [0, 1, 0],
  [0, 0, 1],
]
export const AXIS_NAMES = ['X', 'Y', 'Z']

/** Holding Ctrl while moving the mouse snaps a move to this (model units) and a rotation to
 *  ROTATE_SNAP degrees, as Blender's increment snapping does. */
export const MOVE_SNAP = 1
export const ROTATE_SNAP = 5

/**
 * What the 3D view draws moved or turned before the geoms themselves change: the selected geoms
 * while the move gizmo is dragged or G / R runs. Each geom is drawn this way until its new mesh
 * arrives (its meshRev passes the one recorded here).
 */
export interface Preview {
  ids: readonly string[]
  /** Moved by */
  d: Vec3
  /** Turned about a world axis (degrees), each geom about its own origin */
  rot: { axis: Vec3; angle: number; origins: Record<string, Vec3> } | null
  revs: Record<string, number>
}
export const usePreview = create<Preview>(() => ({ ids: [], d: ZERO, rot: null, revs: {} }))

/** The preview as a matrix for one geom (identity when it isn't moved). */
export function previewMatrix(p: Preview | null, id: string, out: THREE.Matrix4) {
  out.identity()
  if (!p) return out
  if (p.rot) {
    const o = p.rot.origins[id] ?? ZERO
    const r = new THREE.Matrix4().makeRotationAxis(new THREE.Vector3(...p.rot.axis).normalize(), THREE.MathUtils.degToRad(p.rot.angle))
    out.makeTranslation(o[0], o[1], o[2]).multiply(r).multiply(new THREE.Matrix4().makeTranslation(-o[0], -o[1], -o[2]))
  }
  if (p.d.some((v) => v !== 0)) out.premultiply(new THREE.Matrix4().makeTranslation(p.d[0], p.d[1], p.d[2]))
  return out
}

/** The meshRevs of these geoms now: the preview lasts until each one's mesh is newer. */
export const revsOf = (ids: readonly string[]) => {
  const r = useStore.getState().meshRev
  return Object.fromEntries(ids.map((id) => [id, r[id] ?? 0]))
}

/**
 * Blender's G (move) and R (rotate) on the selected geoms. The mouse drives it (moving in the
 * view's plane, or turning about the view's axis around the selection); X, Y or Z holds it to
 * that world axis (again: free); typing a number gives the exact distance or angle (along X when
 * no axis is held, about the view's axis for R). Enter or a click applies it, Esc or a right
 * click cancels. Rotation turns each geom about its own origin.
 */
export interface TransformState {
  mode: 'move' | 'rotate' | null
  /** Bumped per run: the mouse's start is taken again */
  run: number
  ids: string[]
  origins: Record<string, Vec3>
  /** Middle of the origins: what the mouse turns around, and the plane a free move slides in */
  pivot: Vec3
  axis: number | null
  /** Typed so far ('' when the mouse drives it) */
  typed: string
  /** From the mouse */
  mouseMove: Vec3
  mouseAngle: number
  /** Toward the viewer in the pane the mouse drives (rotation axis when none is held) */
  viewAxis: Vec3
}
export const useTransform = create<TransformState>(() => ({
  mode: null,
  run: 0,
  ids: [],
  origins: {},
  pivot: ZERO,
  axis: null,
  typed: '',
  mouseMove: ZERO,
  mouseAngle: 0,
  viewAxis: [0, 0, 1],
}))

const typedValue = (t: string) => {
  const v = parseFloat(t)
  return Number.isFinite(v) ? v : t.startsWith('-') ? -0 : 0
}

/** The move or rotation as it stands. */
export function transformResult(s: TransformState): { d: Vec3 } | { axis: Vec3; angle: number } {
  if (s.mode === 'move') {
    if (s.typed) {
      const a = AXES[s.axis ?? 0]
      const v = typedValue(s.typed)
      return { d: [a[0] * v, a[1] * v, a[2] * v] }
    }
    return { d: s.mouseMove }
  }
  const axis = s.axis === null ? s.viewAxis : AXES[s.axis]
  return { axis, angle: s.typed ? typedValue(s.typed) : s.mouseAngle }
}

// The preview follows the transform.
useTransform.subscribe((s, prev) => {
  if (!s.mode) return
  if (s === prev) return
  const r = transformResult(s)
  const revs = s.run !== prev.run ? revsOf(s.ids) : usePreview.getState().revs
  if ('d' in r) usePreview.setState({ ids: s.ids, d: r.d, rot: null, revs })
  else usePreview.setState({ ids: s.ids, d: ZERO, rot: { axis: r.axis, angle: r.angle, origins: s.origins }, revs })
})

/** Starts G or R on the selection, or on these geoms (none: nothing happens). */
export async function startTransform(mode: 'move' | 'rotate', geoms?: string[]) {
  const ids = geoms ?? useStore.getState().tree?.active ?? []
  if (!ids.length) return
  const ps = await Promise.all(ids.map((id) => api.geomOrigin(id)))
  const origins = Object.fromEntries(ids.map((id, i) => [id, ps[i]]))
  const pivot: Vec3 = [0, 0, 0]
  for (const p of ps) for (let k = 0; k < 3; k++) pivot[k] += p[k] / ps.length
  useTransform.setState((s) => ({ mode, run: s.run + 1, ids: [...ids], origins, pivot, axis: null, typed: '', mouseMove: ZERO, mouseAngle: 0 }))
}

export function cancelTransform() {
  if (!useTransform.getState().mode) return
  useTransform.setState({ mode: null })
  usePreview.setState({ ids: [], d: ZERO, rot: null })
}

export function applyTransform() {
  const s = useTransform.getState()
  if (!s.mode) return
  const r = transformResult(s)
  useTransform.setState({ mode: null })
  const clear = () => usePreview.setState({ ids: [], d: ZERO, rot: null })
  if ('d' in r) {
    if (r.d.every((v) => v === 0)) return clear()
    api.moveGeoms(s.ids, r.d).catch(clear)
  } else {
    if (r.angle === 0) return clear()
    api.rotateGeoms(s.ids, r.axis, r.angle).catch(clear)
  }
}

/** X / Y / Z: hold to that axis; the same again lets it go. */
export function setTransformAxis(axis: number) {
  useTransform.setState((s) => ({ axis: s.axis === axis ? null : axis }))
}

/** A key typed into the value: digits, '.', '-' (flips the sign), Backspace. */
export function typeTransform(key: string) {
  useTransform.setState((s) => {
    let t = s.typed
    if (key === 'Backspace') t = t.slice(0, -1)
    else if (key === '-') t = t.startsWith('-') ? t.slice(1) : '-' + t
    else if (key === '.' && t.includes('.')) return {}
    else t += key
    return { typed: t === '-' && key === 'Backspace' ? '' : t }
  })
}
