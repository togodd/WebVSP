export interface GeomNode {
  id: string
  name: string
  type: string
  parent: string | null
  children: string[]
  shown: boolean
  /** GEOM_DRAW_WIRE=0, HIDDEN=1, SHADE=2, TEXTURE=3, NONE=4 */
  drawType: number
  color: [number, number, number]
  numXSecSurfs: number
}

export interface UndoState {
  canUndo: boolean
  canRedo: boolean
  undoLabel: string | null
  redoLabel: string | null
  undoDepth?: number
  redoDepth?: number
}

export interface NativeUndoStep {
  id: string
  label: string
  fromVal: number
  toVal: number
  count: number
}

export interface NativeUndoHistory {
  undo: NativeUndoStep[]
  redo: NativeUndoStep[]
  state: UndoState
}

export interface ModelTree {
  geoms: GeomNode[]
  /** Geoms selected in the GUI */
  active: string[]
  vehicleId: string
  fileName: string
  /** Unmodified engine filename; unlike fileName this is suitable for path identity. */
  rawFileName?: string
  version: string
  rev: number
  /** Captured with this snapshot. Optional for compatibility with older adapters. */
  modelEpoch?: string
  modelEpochValid?: boolean
  dirty: boolean
  undo: UndoState
}

export interface ModelChangedEvent {
  type: 'model_changed'
  rev: number
  tree: boolean
  changed: string[]
  removed: string[]
  label: string | null
  undo: UndoState
}

export interface SavedEvent {
  type: 'saved'
  fileName: string
}

export type ServerEvent = ModelChangedEvent | SavedEvent

export interface BBox {
  min: [number, number, number]
  max: [number, number, number]
}
