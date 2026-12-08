import { createContext } from 'react'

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
