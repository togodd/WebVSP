import { createContext } from 'react'
import * as THREE from 'three'

export type AbsoluteView = 'top' | 'bottom' | 'front' | 'rear' | 'left' | 'right' | 'leftiso' | 'rightiso'

// Directions point from the model toward the camera. The tiny X offsets on top/bottom pick
// which way is "up" on screen: the nose (-X) faces down in both, like Blender's numpad 7.
export const VIEW_DIRS: Record<AbsoluteView, THREE.Vector3> = {
  top: new THREE.Vector3(-1e-4, 0, 1).normalize(),
  bottom: new THREE.Vector3(1e-4, 0, -1).normalize(),
  front: new THREE.Vector3(-1, 0, 0),
  rear: new THREE.Vector3(1, 0, 0),
  left: new THREE.Vector3(0, -1, 0),
  right: new THREE.Vector3(0, 1, 0),
  leftiso: new THREE.Vector3(-1, -1, 1).normalize(),
  rightiso: new THREE.Vector3(-1, 1, 1).normalize(),
}

export function isAlignedWithNamedView(viewName: string, dir: THREE.Vector3): boolean {
  const ref = VIEW_DIRS[viewName as AbsoluteView]
  return ref ? ref.dot(dir) >= 0.995 : false
}

/** Shift- or Ctrl-click (Cmd on a Mac) adds a geom to the selection or takes it out. */
export const isToggleClick = (e: { shiftKey: boolean; ctrlKey: boolean; metaKey: boolean }) => e.shiftKey || e.ctrlKey || e.metaKey

/** When the move gizmo was last pressed: a click on it isn't a click on nothing. */
export const gizmoInteraction = { pressedAt: 0 }

export const ZERO: [number, number, number] = [0, 0, 0]

export const NO_IDS: string[] = []

/** Per-frame view state of one pane, written by its camera rig, read by its meshes (avoids
 *  React re-renders). */
export interface PaneView {
  /** 1 when close, 0 when zoomed far out: dense wireframe on a tiny model reads as noise. */
  getWireFade: () => number
  setWireFade: (value: number) => void
}

export const PaneViewContext = createContext<PaneView>({
  getWireFade: () => 1,
  setWireFade: () => {},
})
